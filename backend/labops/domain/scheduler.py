from __future__ import annotations

import asyncio
import json
import shlex
import time
from typing import Any, Callable, Coroutine

from ..config import LabOpsSettings
from ..db.connection import Database
from ..demo.seed_data import build_seed_csv
from ..errors import LabOpsError
from ..events import EventBus
from .reconciler import WorkspaceManager
from .schemas import AUTO_OPTIONAL_JOB_KEYS, REQUIRED_JOB_KEYS, parse_job_resources
from .server_manager import ServerManager
from .ssh_transport import SSHTransport
from .workspace_fs import read_run_output_dir, safe_rmtree, safe_workspace_path, sha256_text, write_text_lf

TERMINAL_STATES = ("已完成", "失败", "已取消")


def format_elapsed(seconds: float | None) -> str:
    if seconds is None or seconds < 0:
        return ""
    total = max(0, int(round(seconds)))
    mins, secs = divmod(total, 60)
    hours, mins = divmod(mins, 60)
    if hours > 0:
        return f"{hours:02d}h {mins:02d}m {secs:02d}s"
    return f"{mins:02d}m {secs:02d}s"


def format_binding_label(numa_ids: list[int], gpu_ids: list[int]) -> str:
    cpu_part = f"NUMA {', '.join(str(x) for x in numa_ids)}" if numa_ids else "共享 CPU"
    return f"{cpu_part} / GPU {', '.join(str(x) for x in gpu_ids)}" if gpu_ids else cpu_part


def format_waiting_label(numa_count: int, req_numa_ids: list[int] | None, gpu_count: int) -> str:
    parts: list[str] = []
    if req_numa_ids:
        parts.append(f"NUMA {', '.join(str(x) for x in req_numa_ids)}")
    elif numa_count > 0:
        parts.append(f"{numa_count} 个空闲 NUMA 节点")
    if gpu_count > 0:
        parts.append(f"{gpu_count} 块 GPU")
    return f"等待 {' 和 '.join(parts)}" if parts else "等待实时负载空闲"


class RunScheduler:
    """统一管理任务校验入队、实时负载感知调度、取消与启动协调、远端 tmux 执行与流式产物归档。"""

    def __init__(
        self,
        settings: LabOpsSettings,
        db: Database,
        ssh: SSHTransport,
        workspace: WorkspaceManager,
        servers: ServerManager,
        events: EventBus,
    ) -> None:
        self.settings = settings
        self.db = db
        self.ssh = ssh
        self.workspace = workspace
        self.servers = servers
        self.events = events
        self._ws_namespace = sha256_text(str(self.workspace.root.resolve()))[:8]
        self._sched_lock = asyncio.Lock()
        self._run_locks: dict[str, asyncio.Lock] = {}
        self._inflight_launches: dict[str, asyncio.Task[bool]] = {}
        self._wakeup = asyncio.Event()
        self._bg_tasks: list[asyncio.Task[Any]] = []
        self._on_auto_timeout: Callable[[str], Coroutine[Any, Any, None]] | None = None

    def _get_run_lock(self, run_id: str) -> asyncio.Lock:
        lock = self._run_locks.get(run_id)
        if lock is None:
            lock = asyncio.Lock()
            self._run_locks[run_id] = lock
        return lock

    def set_auto_timeout_callback(self, cb: Callable[[str], Coroutine[Any, Any, None]]) -> None:
        self._on_auto_timeout = cb

    def wake(self) -> None:
        self._wakeup.set()

    async def start_background_workers(self) -> None:
        if self.settings.is_demo:
            return
        await self._recover_active_remote_runs()
        self._bg_tasks.append(asyncio.create_task(self._scheduler_loop(), name="run-scheduler-loop"))
        self._bg_tasks.append(asyncio.create_task(self._monitor_loop(), name="run-monitor-loop"))

    async def stop_background_workers(self) -> None:
        for t in list(self._inflight_launches.values()):
            t.cancel()
        if self._inflight_launches:
            await asyncio.gather(*self._inflight_launches.values(), return_exceptions=True)
        self._inflight_launches.clear()

        for t in self._bg_tasks:
            t.cancel()
        if self._bg_tasks:
            await asyncio.gather(*self._bg_tasks, return_exceptions=True)
        self._bg_tasks.clear()

    async def _scheduler_loop(self) -> None:
        while True:
            self._wakeup.clear()
            try:
                await self.schedule_real_queues()
            except asyncio.CancelledError:
                raise
            except Exception:
                pass
            try:
                await asyncio.wait_for(self._wakeup.wait(), timeout=5.0)
            except asyncio.TimeoutError:
                pass
            except asyncio.CancelledError:
                raise

    async def _monitor_loop(self) -> None:
        while True:
            await asyncio.sleep(self.settings.run_poll_interval_sec)
            try:
                await self.poll_active_remote_runs()
            except asyncio.CancelledError:
                raise
            except Exception:
                pass

    async def _next_run_id(self, conn: Any) -> str:
        row = await self.db.fetch_one("SELECT value_json FROM system_kv WHERE key = 'next_run_number'")
        num = int(json.loads(row["value_json"])) if row else 111
        while True:
            candidate = f"RUN-{num}"
            exists = await self.db.fetch_one("SELECT id FROM runs WHERE id = ?", (candidate,))
            num += 1
            if exists is None:
                break
        now = int(time.time() * 1000)
        await conn.execute(
            """
            INSERT INTO system_kv (key, value_json, updated_at) VALUES ('next_run_number', ?, ?)
            ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at
            """,
            (json.dumps(num), now),
        )
        return candidate

    async def validate_job_item(
        self,
        job: Any,
        *,
        allow_auto_fields: bool = False,
        planned_versions: dict[tuple[str, str], str] | None = None,
    ) -> dict[str, Any]:
        if not isinstance(job, dict) or isinstance(job, list):
            raise LabOpsError(400, "任务项必须是 JSON 对象。")
        keys = set(job.keys())
        allowed_keys = REQUIRED_JOB_KEYS | (AUTO_OPTIONAL_JOB_KEYS if allow_auto_fields else set())
        missing = REQUIRED_JOB_KEYS - keys
        extra = keys - allowed_keys
        if missing or extra:
            raise LabOpsError(
                400,
                "必填字段为 algorithm_id、version_id、dataset_name、resources 和 config，且不可包含额外字段。",
            )
        if not isinstance(job.get("config"), dict) or isinstance(job.get("config"), list):
            raise LabOpsError(400, "config 必须是 JSON 对象。")

        algo_id = str(job.get("algorithm_id") or "").strip()
        ver_id = str(job.get("version_id") or "").strip()
        ver_row = await self.db.fetch_one(
            "SELECT algo_id, version_id FROM algorithm_versions WHERE algo_id = ? AND version_id = ?",
            (algo_id, ver_id),
        )
        resolved_algo_id: str
        resolved_ver_id: str
        if ver_row is not None:
            resolved_algo_id = ver_row["algo_id"]
            resolved_ver_id = ver_row["version_id"]
        elif planned_versions and (algo_id, ver_id.lower()) in planned_versions:
            algo_row = await self.db.fetch_one("SELECT id FROM algorithms WHERE id = ?", (algo_id,))
            if algo_row is None:
                raise LabOpsError(400, "请选择已登记的有效算法。")
            resolved_algo_id = algo_row["id"]
            resolved_ver_id = planned_versions[(algo_id, ver_id.lower())]
        else:
            raise LabOpsError(400, "请选择已冻结的有效算法版本。")

        ds_name = job.get("dataset_name")
        if not isinstance(ds_name, str) or not ds_name.strip():
            raise LabOpsError(400, "每次运行只能指定一个数据集。dataset_name 必须是单个名称字符串。")
        ds_row = await self.db.fetch_one(
            "SELECT id, name, server_paths_json FROM datasets WHERE name = ?",
            (ds_name.strip(),),
        )
        if ds_row is None:
            raise LabOpsError(400, "dataset_name 必须与已登记数据集名称一致。")

        resources = job.get("resources")
        if not isinstance(resources, dict) or isinstance(resources, list):
            raise LabOpsError(400, "resources 必须是 JSON 对象。")
        server_alias = str(resources.get("server") or "").strip()
        srv_row = await self.db.fetch_one(
            "SELECT * FROM servers WHERE alias = ? AND online = 1",
            (server_alias,),
        )
        if srv_row is None:
            raise LabOpsError(400, "resources.server 必须是在线服务器的别名。")
        exact_alias = srv_row["alias"]

        ds_paths: dict[str, str] = json.loads(ds_row["server_paths_json"] or "{}")
        matched_path = next((p for h, p in ds_paths.items() if h.lower() == exact_alias.lower()), None)
        if not matched_path:
            raise LabOpsError(400, f"数据集 {ds_row['name']} 尚未在 {exact_alias} 上配置路径。")

        topo = json.loads(srv_row["topology_json"] or "{}")
        parsed_res = parse_job_resources(resources, topo, exact_alias)

        return {
            "algo_id": resolved_algo_id,
            "version_id": resolved_ver_id,
            "dataset_id": ds_row["id"],
            "dataset_name": ds_row["name"],
            "dataset_server_path": matched_path,
            "target_server": exact_alias,
            "gpu_count": parsed_res["gpu_count"],
            "numa_count": parsed_res["numa_count"],
            "numa_ids": parsed_res["numa_ids"],
            "config": job["config"],
        }

    async def validate_payload(
        self,
        payload: Any,
        *,
        allow_auto_fields: bool = False,
        planned_versions: dict[tuple[str, str], str] | None = None,
    ) -> list[dict[str, Any]]:
        if isinstance(payload, list):
            items = payload
        elif isinstance(payload, dict):
            items = [payload]
        else:
            raise LabOpsError(400, "任务 JSON 需要是单个对象或对象数组。")
        if not items:
            raise LabOpsError(400, "批量任务必须至少包含一组。")

        validated: list[dict[str, Any]] = []
        for idx, entry in enumerate(items):
            try:
                validated.append(
                    await self.validate_job_item(
                        entry,
                        allow_auto_fields=allow_auto_fields,
                        planned_versions=planned_versions,
                    )
                )
            except LabOpsError as exc:
                prefix = f"第 {idx + 1} 组：" if len(items) > 1 else ""
                raise LabOpsError(exc.status_code, f"{prefix}{exc.message}") from exc
        return validated

    async def enqueue_jobs(
        self,
        validated_jobs: list[dict[str, Any]],
        *,
        draft_id: str | None = None,
        is_auto: bool = False,
        timeout_min: int | None = None,
        allow_numa_by_server: dict[str, list[int]] | None = None,
        allow_gpu_by_server: dict[str, list[int]] | None = None,
    ) -> list[dict[str, Any]]:
        now = int(time.time() * 1000)
        created_ids: list[str] = []
        async with self.db.transaction() as conn:
            for job in validated_jobs:
                run_id = await self._next_run_id(conn)
                srv = job["target_server"]
                allow_numa = None
                allow_gpu = None
                if allow_numa_by_server is not None:
                    matched_key = next((k for k in allow_numa_by_server if k.lower() == srv.lower()), None)
                    allow_numa = allow_numa_by_server[matched_key] if matched_key is not None else []
                if allow_gpu_by_server is not None:
                    matched_gkey = next((k for k in allow_gpu_by_server if k.lower() == srv.lower()), None)
                    allow_gpu = allow_gpu_by_server[matched_gkey] if matched_gkey is not None else []
                waiting = format_waiting_label(job["numa_count"], job["numa_ids"], job["gpu_count"])
                output_rel = f"runs/{run_id}/output/"
                await conn.execute(
                    """
                    INSERT INTO runs
                    (id, algo_id, version_id, dataset_id, dataset_name, dataset_server_path,
                     target_server, state, is_auto, timeout_min, req_gpu_count, req_numa_count,
                     req_numa_ids_json, allow_numa_ids_json, allow_gpu_ids_json, binding_label,
                     config_json, output_path, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, '排队中', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        job["algo_id"],
                        job["version_id"],
                        job["dataset_id"],
                        job["dataset_name"],
                        job["dataset_server_path"],
                        srv,
                        1 if is_auto else 0,
                        timeout_min,
                        job["gpu_count"],
                        job["numa_count"],
                        json.dumps(job["numa_ids"]) if job["numa_ids"] is not None else None,
                        json.dumps(allow_numa) if allow_numa is not None else None,
                        json.dumps(allow_gpu) if allow_gpu is not None else None,
                        waiting,
                        json.dumps(job["config"], ensure_ascii=False),
                        output_rel,
                        now,
                    ),
                )
                created_ids.append(run_id)

        if draft_id:
            await self.workspace.consume_task_draft(draft_id)

        self.events.publish("run.updated", {"enqueued": created_ids})
        self.wake()
        return [await self.get_run_serialized(rid) for rid in created_ids]

    def serialize_run_row(self, row: dict[str, Any]) -> dict[str, Any]:
        req_numa_ids = json.loads(row["req_numa_ids_json"]) if row["req_numa_ids_json"] else None
        bound_numa = json.loads(row["bound_numa_ids_json"] or "[]")
        bound_gpu = json.loads(row["bound_gpu_ids_json"] or "[]")
        metrics = json.loads(row["metrics_json"]) if row["metrics_json"] else {}
        artifacts = json.loads(row["artifacts_json"]) if row["artifacts_json"] else {}
        config = json.loads(row["config_json"] or "{}")

        elapsed_label = row["elapsed_label"]
        if row["state"] == "运行中" and row["started_at"]:
            elapsed_label = format_elapsed((int(time.time() * 1000) - row["started_at"]) / 1000.0)

        out: dict[str, Any] = {
            "id": row["id"],
            "algo": row["algo_id"],
            "version": row["version_id"],
            "dataset": row["dataset_id"],
            "datasetLabel": row["dataset_name"],
            "datasetPath": row["dataset_server_path"],
            "server": row["target_server"],
            "executedOn": row["executed_server"],
            "state": row["state"],
            "auto": bool(row["is_auto"]),
            "timeout": row["timeout_min"],
            "gpu": row["req_gpu_count"],
            "numaCount": row["req_numa_count"],
            "numa": bool(bound_numa) or row["req_numa_count"] > 0,
            "numaIds": bound_numa,
            "gpuIds": bound_gpu,
            "binding": row["binding_label"],
            "config": config,
            "outputPath": row["output_path"],
            "metrics": metrics,
            "artifacts": artifacts,
            "exitCode": row["exit_code"],
            "elapsed": elapsed_label or "",
            "date": row["date_label"] or "",
            "error": row["error_tail"] or "",
            "buildLog": row["build_log"] or "",
        }
        if req_numa_ids is not None:
            out["requestedNumaIds"] = req_numa_ids
        return out

    async def get_run_serialized(self, run_id: str) -> dict[str, Any]:
        row = await self.db.fetch_one("SELECT * FROM runs WHERE id = ?", (run_id,))
        if row is None:
            raise LabOpsError(404, f"找不到运行记录 {run_id}。")
        data = self.serialize_run_row(row)
        try:
            disk_out = read_run_output_dir(self.workspace.root, row["output_path"])
            data["metricsDocument"] = disk_out["metricsDocument"]
            data["metrics"] = disk_out["metrics"]
            data["artifacts"] = disk_out["artifacts"]
            data["resultCsv"] = disk_out["resultCsv"]
            data["csvTruncated"] = disk_out["csvTruncated"]
        except LabOpsError:
            pass
        return data

    async def list_runs(self) -> list[dict[str, Any]]:
        running = await self.db.fetch_all("SELECT * FROM runs WHERE state = '运行中' ORDER BY seq ASC")
        queued = await self.db.fetch_all("SELECT * FROM runs WHERE state = '排队中' ORDER BY seq ASC")
        finished = await self.db.fetch_all(
            "SELECT * FROM runs WHERE state IN ('已完成', '失败', '已取消') ORDER BY COALESCE(finished_at, created_at) DESC, seq DESC"
        )
        return [self.serialize_run_row(r) for r in (*running, *queued, *finished)]

    def _select_topology_resources(
        self,
        srv: dict[str, Any],
        occupied_numa: set[int],
        occupied_gpu: set[int],
        job_row: dict[str, Any],
    ) -> tuple[list[int], list[int], list[str]]:
        """基于实时探测到的 CPU/GPU 占用率与拓扑亲和性挑选可用 NUMA 与 GPU；不满足时返回等待原因。"""
        cpu_thresh = srv["cpuThreshold"]
        gpu_thresh = srv["gpuThreshold"]
        req_numa_count: int = job_row["req_numa_count"]
        req_gpu_count: int = job_row["req_gpu_count"]
        is_auto = bool(job_row["is_auto"])
        req_numa_ids: list[int] | None = (
            json.loads(job_row["req_numa_ids_json"]) if job_row["req_numa_ids_json"] else None
        )
        allow_numa: set[int] | None = (
            set(json.loads(job_row["allow_numa_ids_json"])) if job_row["allow_numa_ids_json"] is not None else None
        )
        allow_gpu: set[int] | None = (
            set(json.loads(job_row["allow_gpu_ids_json"])) if job_row["allow_gpu_ids_json"] is not None else None
        )

        free_numa: list[int] = []
        any_idle_host_numa = False
        for nid, node in enumerate(srv["numa"]):
            cpu_busy = node.get("cpu", 0)
            if cpu_busy < cpu_thresh and nid not in occupied_numa:
                any_idle_host_numa = True
            else:
                continue
            if allow_numa is not None and len(allow_numa) > 0 and nid not in allow_numa:
                continue
            if req_numa_ids is not None and nid not in req_numa_ids:
                continue
            free_numa.append(nid)

        gpu_error = str(srv.get("gpuError") or "").strip()
        free_gpu: list[int] = []
        if not gpu_error:
            for gid in range(len(srv["gpu"])):
                busy = srv["gpuBusy"][gid] if gid < len(srv["gpuBusy"]) else -1
                if busy < 0 or gid in occupied_gpu or busy >= gpu_thresh:
                    continue
                if allow_gpu is not None and gid not in allow_gpu:
                    continue
                free_gpu.append(gid)

        missing: list[str] = []
        if req_numa_count > 0:
            if len(free_numa) < req_numa_count:
                numa_label = (
                    f"NUMA {', '.join(str(i) for i in req_numa_ids)}"
                    if req_numa_ids
                    else f"{req_numa_count} 个 NUMA 节点"
                )
                missing.append(f"{numa_label}（实时空闲 {len(free_numa)}）")
        else:
            # 共享 CPU 请求 (req_numa_count == 0)：仍须检查实时 CPU 负载，且自主探索模式下须严格受白名单约束
            if allow_numa is not None and len(allow_numa) > 0:
                if not free_numa:
                    missing.append("白名单内空闲 NUMA 节点（实时空闲 0）")
            elif srv["numa"] and not any_idle_host_numa:
                missing.append("空闲 CPU（整机实时负载高于阈值）")

        if len(free_gpu) < req_gpu_count:
            if gpu_error:
                missing.append(f"{req_gpu_count} 块 GPU（驱动异常暂不可调度）")
            else:
                missing.append(f"{req_gpu_count} 块 GPU（实时空闲 {len(free_gpu)}）")
        if missing:
            return [], [], missing

        gpu_numa_map: list[int] = srv.get("gpuNuma") or []
        chosen_numa: list[int] = []
        chosen_gpu: list[int] = []

        if req_numa_count > 0:
            if req_numa_ids is not None:
                chosen_numa = list(req_numa_ids)
            elif req_gpu_count > 0 and gpu_numa_map:
                gpu_count_on_numa = {
                    nid: sum(1 for gid in free_gpu if gid < len(gpu_numa_map) and gpu_numa_map[gid] == nid)
                    for nid in free_numa
                }
                ordered_numa = sorted(free_numa, key=lambda nid: (-gpu_count_on_numa.get(nid, 0), nid))
                chosen_numa = sorted(ordered_numa[:req_numa_count])
            else:
                chosen_numa = free_numa[:req_numa_count]

            if req_gpu_count > 0 and chosen_numa and gpu_numa_map:
                chosen_set = set(chosen_numa)
                ordered_gpu = sorted(
                    free_gpu,
                    key=lambda gid: (0 if (gid < len(gpu_numa_map) and gpu_numa_map[gid] in chosen_set) else 1, gid),
                )
                chosen_gpu = sorted(ordered_gpu[:req_gpu_count])
            else:
                chosen_gpu = free_gpu[:req_gpu_count]
        else:
            # req_numa_count == 0
            if req_gpu_count > 0 and allow_numa and gpu_numa_map:
                allowed_idle_set = set(free_numa)
                ordered_gpu = sorted(
                    free_gpu,
                    key=lambda gid: (0 if (gid < len(gpu_numa_map) and gpu_numa_map[gid] in allowed_idle_set) else 1, gid),
                )
                chosen_gpu = sorted(ordered_gpu[:req_gpu_count])
            else:
                chosen_gpu = free_gpu[:req_gpu_count]

            if is_auto or (allow_numa is not None and len(allow_numa) > 0):
                # 自主探索模式绝不允许无绑定跨全机裸跑：优先按白名单空闲 NUMA 绑定；若仅配置了 GPU 白名单则按所选 GPU 亲和 NUMA 绑定
                if allow_numa is not None and len(allow_numa) > 0:
                    chosen_numa = sorted(free_numa)
                elif chosen_gpu and gpu_numa_map and srv["numa"]:
                    affine = sorted(
                        {
                            gpu_numa_map[g]
                            for g in chosen_gpu
                            if 0 <= g < len(gpu_numa_map) and 0 <= gpu_numa_map[g] < len(srv["numa"])
                        }
                    )
                    busy_affine = [
                        nid
                        for nid in affine
                        if nid in occupied_numa or srv["numa"][nid].get("cpu", 0) >= cpu_thresh
                    ]
                    if busy_affine:
                        return [], [], [f"GPU 亲和 NUMA {', '.join(str(x) for x in busy_affine)} 实时负载繁忙"]
                    chosen_numa = affine

        return chosen_numa, chosen_gpu, []

    async def schedule_real_queues(self) -> int:
        """检查真实 SSH 服务器的队首任务：完全依据实时探测负载判定是否运行，上传/编译期间不预占资源。"""
        if self.settings.is_demo:
            return 0
        async with self._sched_lock:
            queued_rows = await self.db.fetch_all(
                "SELECT * FROM runs WHERE state = '排队中' AND cancel_requested = 0 ORDER BY seq ASC"
            )
            if not queued_rows:
                return 0

            seen_servers: set[str] = set()
            launched = 0
            for job in queued_rows:
                srv_alias = job["target_server"]
                if srv_alias in seen_servers:
                    continue
                seen_servers.add(srv_alias)
                if job["id"] in self._inflight_launches:
                    continue

                srv_row = await self.db.fetch_one("SELECT * FROM servers WHERE alias = ?", (srv_alias,))
                if srv_row is None or not srv_row["online"]:
                    continue

                # 实时探测主机当前真实 CPU/GPU 占用率
                srv = await self.servers.probe_server(srv_alias)
                if not srv["ready"]:
                    continue
                bindings = await self.servers.get_running_bindings()
                srv_bind = bindings.get(srv_alias, {"numa": {}, "gpu": {}})
                _, _, missing = self._select_topology_resources(
                    srv,
                    set(srv_bind["numa"].keys()),
                    set(srv_bind["gpu"].keys()),
                    job,
                )
                if missing:
                    wait_msg = f"等待 {' 和 '.join(missing)}"
                    if wait_msg != job["binding_label"]:
                        async with self.db.transaction() as conn:
                            await conn.execute(
                                "UPDATE runs SET binding_label = ? WHERE id = ? AND state = '排队中' AND cancel_requested = 0",
                                (wait_msg, job["id"]),
                            )
                        self.events.publish("run.updated", {"id": job["id"], "state": "排队中"})
                    continue

                launch_task = asyncio.create_task(
                    self._prepare_and_launch_remote_job(job["id"], srv_alias, srv),
                    name=f"launch-{job['id']}",
                )
                self._inflight_launches[job["id"]] = launch_task
                try:
                    if await launch_task:
                        launched += 1
                except asyncio.CancelledError:
                    # 若是用户对该单任务发起 cancel_run，则仅中止该任务启动，继续调度其余主机
                    current_task = asyncio.current_task()
                    if current_task is not None and current_task.cancelled():
                        raise
                finally:
                    self._inflight_launches.pop(job["id"], None)
            return launched

    async def _is_launch_aborted(self, run_id: str) -> bool:
        row = await self.db.fetch_one("SELECT state, cancel_requested FROM runs WHERE id = ?", (run_id,))
        return row is None or row["state"] != "排队中" or bool(row["cancel_requested"])

    async def _prepare_and_launch_remote_job(
        self,
        run_id: str,
        alias: str,
        initial_srv: dict[str, Any],
    ) -> bool:
        """第一阶段：不占机完成代码上传与远端编译；第二阶段：加锁复检取消状态与实时占用率，预检 numactl 后启动 tmux。"""
        job_row = await self.db.fetch_one("SELECT * FROM runs WHERE id = ?", (run_id,))
        if job_row is None or job_row["state"] != "排队中" or job_row["cancel_requested"]:
            return False

        algo_row = await self.db.fetch_one("SELECT * FROM algorithms WHERE id = ?", (job_row["algo_id"],))
        if algo_row is None:
            async with self._get_run_lock(run_id):
                await self._finalize_run_locked(
                    run_id,
                    state="失败",
                    exit_code=1,
                    error_tail=f"[runner] 找不到算法 {job_row['algo_id']}",
                )
            return False

        version_dir = safe_workspace_path(
            self.workspace.root, "algos", job_row["algo_id"], "versions", job_row["version_id"]
        )
        build_cmd = (algo_row["build_cmd"] or "").strip()
        lang = algo_row["lang"]
        build_hash = sha256_text(f"{lang}:{build_cmd}")[:10]
        remote_build_dir = f"{self.settings.remote_cache_root}/builds/{job_row['algo_id']}/{job_row['version_id']}-{build_hash}"
        quoted_build = self.ssh._quote_remote_dir(remote_build_dir)

        did_heavy_prep = False
        build_log = ""

        try:
            check_res = await self.ssh.exec_command(
                alias,
                f"test -f {quoted_build}/.ready && echo HIT || echo MISS",
                timeout=15.0,
            )
            cache_hit = "HIT" in check_res.stdout_text
            if not cache_hit:
                did_heavy_prep = True
                if await self._is_launch_aborted(run_id):
                    return False
                await self.ssh.push_directory(alias, version_dir, remote_build_dir, timeout=90.0)
                if await self._is_launch_aborted(run_id):
                    return False
                if lang == "C++" and build_cmd:
                    compile_sh = (
                        f"set -e\ncd {quoted_build}\n"
                        "exec 9>.build.lock\nflock 9\n"
                        "if [ ! -f .ready ]; then\n"
                        f"  ({build_cmd}) > build.log 2>&1\n"
                        "  touch .ready\n"
                        "fi\n"
                        "tail -n 80 build.log || true\n"
                    )
                    comp_res = await self.ssh.run_script(alias, compile_sh, interpreter="bash -s", timeout=600.0)
                    if await self._is_launch_aborted(run_id):
                        return False
                    if comp_res.returncode != 0:
                        err_log = comp_res.stdout_text + "\n" + comp_res.stderr_text
                        async with self._get_run_lock(run_id):
                            await self._finalize_run_locked(
                                run_id,
                                state="失败",
                                exit_code=comp_res.returncode,
                                error_tail=f"[build] 远端编译失败\n{err_log[-1500:]}",
                                build_log=err_log[-4000:],
                            )
                        return False
                    build_log = f"[runner] 首次在 {alias} 编译 {job_row['version_id']}\n$ {build_cmd}\n{comp_res.stdout_text[-2000:]}"
                else:
                    await self.ssh.exec_command(alias, f"touch {quoted_build}/.ready", timeout=10.0)
            elif lang == "C++":
                build_log = f"[runner] 命中服务器端编译缓存 ({remote_build_dir})"
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            msg = exc.message if isinstance(exc, LabOpsError) else str(exc)
            async with self._get_run_lock(run_id):
                if not await self._is_launch_aborted(run_id):
                    await self._finalize_run_locked(run_id, state="失败", exit_code=1, error_tail=f"[runner] {msg}")
            return False

        # 第二阶段：进入与 cancel_run 互斥的启动临界区，复检取消、复测实时负载、预检 numactl/tmux 后正式启动
        async with self._get_run_lock(run_id):
            fresh_job = await self.db.fetch_one("SELECT * FROM runs WHERE id = ?", (run_id,))
            if fresh_job is None or fresh_job["state"] != "排队中":
                return False
            if fresh_job["cancel_requested"]:
                await self._finalize_run_locked(run_id, state="已取消", exit_code=None)
                return False

            try:
                live_srv = await self.servers.probe_server(alias) if did_heavy_prep else initial_srv
                if not live_srv["ready"]:
                    async with self.db.transaction() as conn:
                        await conn.execute(
                            "UPDATE runs SET binding_label = '等待目标服务器恢复在线', build_log = COALESCE(?, build_log) "
                            "WHERE id = ? AND state = '排队中'",
                            (build_log or None, run_id),
                        )
                    return False

                bindings = await self.servers.get_running_bindings()
                srv_bind = bindings.get(alias, {"numa": {}, "gpu": {}})
                numa_ids, gpu_ids, missing = self._select_topology_resources(
                    live_srv,
                    set(srv_bind["numa"].keys()),
                    set(srv_bind["gpu"].keys()),
                    fresh_job,
                )
                if missing:
                    wait_msg = f"等待 {' 和 '.join(missing)}"
                    async with self.db.transaction() as conn:
                        await conn.execute(
                            "UPDATE runs SET binding_label = ?, build_log = COALESCE(?, build_log) "
                            "WHERE id = ? AND state = '排队中'",
                            (wait_msg, build_log or None, run_id),
                        )
                    self.events.publish("run.updated", {"id": run_id, "state": "排队中"})
                    return False

                # 启动前严格验证远端 tmux / timeout / numactl 绑定能力，绝不静默降级无绑定运行
                preflight_parts = ["command -v tmux >/dev/null 2>&1 || { echo '缺少 tmux' >&2; exit 21; }"]
                if fresh_job["is_auto"] and fresh_job["timeout_min"]:
                    preflight_parts.append("command -v timeout >/dev/null 2>&1 || { echo '缺少 coreutils timeout' >&2; exit 22; }")
                nid_csv = ",".join(str(n) for n in numa_ids)
                if numa_ids:
                    preflight_parts.append(
                        f"(command -v numactl >/dev/null 2>&1 && numactl --cpunodebind={nid_csv} --membind={nid_csv} true) "
                        f"|| {{ echo '缺少 numactl 或无法绑定 NUMA ({nid_csv})' >&2; exit 23; }}"
                    )
                pre_res = await self.ssh.exec_command(alias, " && ".join(preflight_parts), timeout=15.0)
                if pre_res.returncode != 0:
                    reason = pre_res.stderr_text.strip() or f"环境预检退出码 {pre_res.returncode}"
                    await self._finalize_run_locked(
                        run_id,
                        state="失败",
                        exit_code=pre_res.returncode,
                        error_tail=f"[runner] 远端执行环境或 NUMA 绑定预检失败：{reason}",
                        build_log=build_log or None,
                    )
                    return False

                remote_run_dir = f"{self.settings.remote_cache_root}/runs/{self._ws_namespace}/{run_id}"
                tmux_session = f"labops-{self._ws_namespace}-{run_id}"
                quoted_run = self.ssh._quote_remote_dir(remote_run_dir)

                user_cfg = json.loads(fresh_job["config_json"] or "{}")
                runtime_cfg = dict(user_cfg)
                runtime_cfg.setdefault("dataset_path", fresh_job["dataset_server_path"])

                launch_tpl = algo_row["launch_template"]
                cuda_env = ",".join(str(g) for g in gpu_ids) if gpu_ids else ""
                numa_exec = f"numactl --cpunodebind={nid_csv} --membind={nid_csv} " if numa_ids else ""
                timeout_exec = ""
                if fresh_job["is_auto"] and fresh_job["timeout_min"]:
                    sec = int(fresh_job["timeout_min"]) * 60
                    timeout_exec = f"timeout --signal=TERM --kill-after=15s {sec}s "

                rendered_cmd = (
                    launch_tpl.replace("{config_path}", '"$CFG_FILE"')
                    .replace("{output_path}", '"$OUT_DIR"')
                    .replace("{dataset_path}", shlex.quote(fresh_job["dataset_server_path"]))
                )
                runner_sh = (
                    "#!/usr/bin/env bash\n"
                    "set -u\n"
                    f"RUN_DIR={quoted_run}\n"
                    f"BUILD_DIR={quoted_build}\n"
                    'mkdir -p "$RUN_DIR/output"\n'
                    'echo "$$" > "$RUN_DIR/runner.pid"\n'
                    f"export CUDA_VISIBLE_DEVICES={shlex.quote(cuda_env)}\n"
                    f"export LABOPS_DATASET_PATH={shlex.quote(fresh_job['dataset_server_path'])}\n"
                    f"export LABOPS_DATASET_NAME={shlex.quote(fresh_job['dataset_name'])}\n"
                    f"export LABOPS_RUN_ID={shlex.quote(run_id)}\n"
                    'cd "$BUILD_DIR"\n'
                    'CFG_FILE="$RUN_DIR/config.json"\n'
                    'OUT_DIR="$RUN_DIR/output"\n'
                    f"{numa_exec}{timeout_exec}bash -c {shlex.quote(rendered_cmd)} > \"$RUN_DIR/stdout.log\" 2> \"$RUN_DIR/stderr.log\"\n"
                    "RC=$?\n"
                    'if [ "$RC" -ne 0 ]; then\n'
                    '  tail -n 60 "$RUN_DIR/stderr.log" "$RUN_DIR/stdout.log" > "$RUN_DIR/error.tail" 2>/dev/null || true\n'
                    "fi\n"
                    'echo "$RC" > "$RUN_DIR/exit_code.tmp" && mv "$RUN_DIR/exit_code.tmp" "$RUN_DIR/exit_code"\n'
                    "exit $RC\n"
                )

                empty_tmp = safe_workspace_path(self.workspace.root, ".labops", "tmp_empty")
                empty_tmp.mkdir(parents=True, exist_ok=True)
                await self.ssh.push_directory(
                    alias,
                    empty_tmp,
                    remote_run_dir,
                    extra_files={
                        "config.json": (json.dumps(runtime_cfg, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
                        "runner.sh": runner_sh.encode("utf-8"),
                    },
                    timeout=30.0,
                )

                start_tmux_cmd = (
                    f"tmux kill-session -t {shlex.quote(tmux_session)} 2>/dev/null || true; "
                    f"tmux new-session -d -s {shlex.quote(tmux_session)} \"bash {quoted_run}/runner.sh\""
                )
                tmux_res = await self.ssh.exec_command(alias, start_tmux_cmd, timeout=20.0)
                if tmux_res.returncode != 0:
                    await self._finalize_run_locked(
                        run_id,
                        state="失败",
                        exit_code=tmux_res.returncode,
                        error_tail=f"[runner] 启动远端 tmux 会话失败：{tmux_res.stderr_text.strip()}",
                        build_log=build_log or None,
                    )
                    return False

                now_ms = int(time.time() * 1000)
                binding_str = format_binding_label(numa_ids, gpu_ids)
                async with self.db.transaction() as conn:
                    # 一旦远端 tmux 已成功拉起，必须如实登记「运行中」与会话信息；
                    # 若并发期间 cancel_requested 已置 1，释放锁后将由 cancel_run 或巡检协程执行带退出确认的终止流程
                    cur = await conn.execute(
                        """
                        UPDATE runs
                        SET state = '运行中', executed_server = ?, bound_numa_ids_json = ?, bound_gpu_ids_json = ?,
                            binding_label = ?, tmux_session = ?, remote_run_dir = ?,
                            build_log = COALESCE(?, build_log), started_at = ?
                        WHERE id = ? AND state = '排队中'
                        """,
                        (
                            alias,
                            json.dumps(numa_ids),
                            json.dumps(gpu_ids),
                            binding_str,
                            tmux_session,
                            remote_run_dir,
                            build_log or None,
                            now_ms,
                            run_id,
                        ),
                    )
                    updated_count = cur.rowcount

                if updated_count == 0:
                    await self._kill_remote_tmux_verified(alias, tmux_session, remote_run_dir)
                    return False

                after_launch = await self.db.fetch_one("SELECT cancel_requested FROM runs WHERE id = ?", (run_id,))
                if after_launch and after_launch["cancel_requested"]:
                    if await self._kill_remote_tmux_verified(alias, tmux_session, remote_run_dir):
                        await self._finalize_run_locked(run_id, state="已取消", exit_code=None)
                    return False

                self.events.publish("run.updated", {"id": run_id, "state": "运行中"})
                return True
            except Exception as exc:
                msg = exc.message if isinstance(exc, LabOpsError) else str(exc)
                await self._finalize_run_locked(
                    run_id,
                    state="失败",
                    exit_code=1,
                    error_tail=f"[runner] {msg}",
                    build_log=build_log or None,
                )
                return False

    async def _recover_active_remote_runs(self) -> None:
        await self.poll_active_remote_runs()

    async def poll_active_remote_runs(self) -> None:
        if self.settings.is_demo:
            return
        active_rows = await self.db.fetch_all("SELECT * FROM runs WHERE state = '运行中'")
        for row in active_rows:
            run_id = row["id"]
            srv_alias = row["executed_server"] or row["target_server"]
            remote_dir = row["remote_run_dir"]
            tmux_session = row["tmux_session"]
            if not remote_dir or not tmux_session:
                continue

            now_ms = int(time.time() * 1000)
            timed_out_now = bool(
                row["is_auto"]
                and row["timeout_min"]
                and row["started_at"]
                and (now_ms - row["started_at"]) / 1000.0 > row["timeout_min"] * 60 + 10
            )
            if timed_out_now and row["stop_reason"] != "timeout":
                async with self.db.transaction() as conn:
                    await conn.execute(
                        "UPDATE runs SET cancel_requested = 1, stop_reason = 'timeout', "
                        "binding_label = '超时终止远端进程中…' WHERE id = ? AND state = '运行中'",
                        (run_id,),
                    )
                row = await self.db.fetch_one("SELECT * FROM runs WHERE id = ?", (run_id,)) or row
                if self._on_auto_timeout:
                    await self._on_auto_timeout(run_id)

            # 对所有请求了取消或超时的任务，必须确认远端进程真正退出后才允许进入终态并释放资源
            if row["cancel_requested"]:
                confirmed = await self._kill_remote_tmux_verified(srv_alias, tmux_session, remote_dir)
                if not confirmed:
                    continue
                async with self._get_run_lock(run_id):
                    latest = await self.db.fetch_one("SELECT * FROM runs WHERE id = ?", (run_id,))
                    if latest and latest["state"] == "运行中":
                        if latest["stop_reason"] == "timeout":
                            await self._finalize_run_locked(
                                run_id,
                                state="失败",
                                exit_code=124,
                                error_tail="[runner] 超过自主探索单任务超时上限",
                            )
                        else:
                            await self._finalize_run_locked(
                                run_id,
                                state="已取消",
                                exit_code=None,
                                override_elapsed_sec=None,
                            )
                continue

            quoted_run = self.ssh._quote_remote_dir(remote_dir)
            check_cmd = (
                f"if [ -f {quoted_run}/exit_code ]; then "
                f"echo DONE:$(cat {quoted_run}/exit_code); "
                f"elif tmux has-session -t {shlex.quote(tmux_session)} 2>/dev/null; then "
                "echo RUNNING; "
                "else echo LOST; fi"
            )
            try:
                res = await self.ssh.exec_command(srv_alias, check_cmd, timeout=12.0)
            except LabOpsError:
                continue
            status_line = res.stdout_text.strip().splitlines()[-1] if res.stdout_text.strip() else ""
            if status_line == "RUNNING":
                continue
            if status_line.startswith("DONE:"):
                try:
                    rc = int(status_line.split(":", 1)[1].strip())
                except ValueError:
                    rc = 1
                await self._collect_and_finish_remote_run(row, rc)
            elif status_line == "LOST":
                await self._collect_and_finish_remote_run(row, 1, fallback_err="[runner] 远端 tmux 会话异常终止。")

    async def _collect_and_finish_remote_run(
        self,
        row: dict[str, Any],
        exit_code: int,
        fallback_err: str = "",
    ) -> None:
        run_id = row["id"]
        srv_alias = row["executed_server"] or row["target_server"]
        remote_dir = row["remote_run_dir"]
        local_run_dir = safe_workspace_path(self.workspace.root, "runs", run_id)
        local_run_dir.mkdir(parents=True, exist_ok=True)
        pull_error_note = ""
        if remote_dir:
            try:
                await self.ssh.pull_directory_items(
                    srv_alias,
                    remote_dir,
                    ["output", "error.tail", "stdout.log", "stderr.log"],
                    local_run_dir,
                    timeout=90.0,
                    max_compressed_bytes=self.settings.max_pull_compressed_bytes,
                    max_extracted_bytes=self.settings.max_pull_extracted_bytes,
                    max_single_file_bytes=self.settings.max_pull_single_file_bytes,
                    max_files=self.settings.max_pull_files,
                )
            except LabOpsError as exc:
                pull_error_note = f"[collector] {exc.message}"

        err_tail = ""
        err_file = local_run_dir / "error.tail"
        if err_file.is_file():
            err_tail = err_file.read_text(encoding="utf-8", errors="replace").strip()
        if pull_error_note:
            err_tail = f"{pull_error_note}\n{err_tail}".strip()
        if exit_code == 124 and row["is_auto"]:
            err_tail = "[runner] 超过自主探索单任务超时上限\n" + err_tail
        elif exit_code != 0 and not err_tail:
            err_tail = fallback_err or f"[runner] 进程退出码 {exit_code}"

        metrics_summary: dict[str, Any] | None = None
        artifacts_map: dict[str, Any] | None = None
        try:
            parsed_out = read_run_output_dir(self.workspace.root, row["output_path"])
            metrics_summary = parsed_out["metrics"]
            artifacts_map = parsed_out["artifacts"]
        except LabOpsError:
            pass

        final_state = "已完成" if (exit_code == 0 and not pull_error_note) else "失败"
        async with self._get_run_lock(run_id):
            await self._finalize_run_locked(
                run_id,
                state=final_state,
                exit_code=exit_code if final_state == "已完成" else (exit_code or 1),
                metrics=metrics_summary,
                artifacts=artifacts_map,
                error_tail=err_tail.strip(),
            )
        if exit_code == 124 and row["is_auto"] and self._on_auto_timeout:
            await self._on_auto_timeout(run_id)

    async def _finalize_run(
        self,
        run_id: str,
        *,
        state: str,
        exit_code: int | None = None,
        metrics: dict[str, Any] | None = None,
        artifacts: dict[str, Any] | None = None,
        error_tail: str = "",
        build_log: str | None = None,
        override_elapsed_sec: float | None = None,
    ) -> dict[str, Any]:
        async with self._get_run_lock(run_id):
            return await self._finalize_run_locked(
                run_id,
                state=state,
                exit_code=exit_code,
                metrics=metrics,
                artifacts=artifacts,
                error_tail=error_tail,
                build_log=build_log,
                override_elapsed_sec=override_elapsed_sec,
            )

    async def _finalize_run_locked(
        self,
        run_id: str,
        *,
        state: str,
        exit_code: int | None = None,
        metrics: dict[str, Any] | None = None,
        artifacts: dict[str, Any] | None = None,
        error_tail: str = "",
        build_log: str | None = None,
        override_elapsed_sec: float | None = None,
    ) -> dict[str, Any]:
        row = await self.db.fetch_one("SELECT * FROM runs WHERE id = ?", (run_id,))
        if row is None:
            raise LabOpsError(404, f"找不到运行 {run_id}")
        # 严格保护终态幂等性：绝不允许并发轮询或异常回调覆盖已落定的终态
        if row["state"] in TERMINAL_STATES:
            return self.serialize_run_row(row)

        effective_state = state
        effective_exit_code = exit_code
        effective_error = error_tail
        if row["cancel_requested"]:
            if row["stop_reason"] == "timeout":
                effective_state = "失败"
                effective_exit_code = 124
                if "[runner] 超过自主探索单任务超时上限" not in effective_error:
                    effective_error = ("[runner] 超过自主探索单任务超时上限\n" + effective_error).strip()
            elif row["stop_reason"] == "cancel":
                effective_state = "已取消"
                effective_exit_code = None

        now_ms = int(time.time() * 1000)
        elapsed_sec = override_elapsed_sec
        if elapsed_sec is None and row["started_at"] and effective_state != "已取消":
            elapsed_sec = max(1.0, (now_ms - row["started_at"]) / 1000.0)
        elapsed_str = format_elapsed(elapsed_sec) if elapsed_sec is not None else "—"
        date_str = time.strftime("%m-%d %H:%M", time.localtime(now_ms / 1000))

        async with self.db.transaction() as conn:
            cur = await conn.execute(
                """
                UPDATE runs
                SET state = ?, exit_code = ?, metrics_json = COALESCE(?, metrics_json),
                    artifacts_json = COALESCE(?, artifacts_json),
                    error_tail = CASE WHEN ? != '' THEN ? ELSE error_tail END,
                    build_log = COALESCE(?, build_log),
                    elapsed_sec = ?, elapsed_label = ?, date_label = ?, finished_at = ?
                WHERE id = ? AND state IN ('排队中', '运行中')
                """,
                (
                    effective_state,
                    effective_exit_code,
                    json.dumps(metrics, ensure_ascii=False) if metrics is not None else None,
                    json.dumps(artifacts, ensure_ascii=False) if artifacts is not None else None,
                    effective_error,
                    effective_error,
                    build_log,
                    elapsed_sec,
                    elapsed_str,
                    date_str,
                    now_ms,
                    run_id,
                ),
            )
            changed = cur.rowcount

        updated = await self.db.fetch_one("SELECT * FROM runs WHERE id = ?", (run_id,))
        assert updated is not None
        if changed > 0:
            self._write_local_run_archive_files(updated)
            self.events.publish("run.updated", {"id": run_id, "state": updated["state"]})
            self.wake()
        return self.serialize_run_row(updated)

    def _write_local_run_archive_files(self, row: dict[str, Any]) -> None:
        run_dir = safe_workspace_path(self.workspace.root, "runs", row["id"])
        run_dir.mkdir(parents=True, exist_ok=True)
        write_text_lf(run_dir / "config.json", json.dumps(json.loads(row["config_json"]), ensure_ascii=False, indent=2) + "\n")
        req_numa = json.loads(row["req_numa_ids_json"]) if row["req_numa_ids_json"] else None
        meta = {
            "run_id": row["id"],
            "algorithm_id": row["algo_id"],
            "version_id": row["version_id"],
            "server": row["executed_server"],
            "target_server": row["target_server"],
            "dataset_id": row["dataset_id"],
            "dataset_name": row["dataset_name"],
            "dataset_path": row["dataset_server_path"],
            "output_path": row["output_path"],
            "requested_numa_count": row["req_numa_count"],
            **({"requested_numa_ids": req_numa} if req_numa is not None else {}),
            "numa_ids": json.loads(row["bound_numa_ids_json"] or "[]") if row["executed_server"] else [],
            "gpu_ids": json.loads(row["bound_gpu_ids_json"] or "[]") if row["executed_server"] else [],
            "binding": row["binding_label"] if row["executed_server"] else None,
            "elapsed": row["elapsed_label"] or "—",
            "exit_code": row["exit_code"],
            "status": row["state"],
            "date": row["date_label"],
        }
        write_text_lf(run_dir / "run_meta.json", json.dumps(meta, ensure_ascii=False, indent=2) + "\n")
        if row["build_log"]:
            write_text_lf(run_dir / "build.log", row["build_log"] + "\n")
        if row["error_tail"]:
            write_text_lf(run_dir / "error.log", row["error_tail"] + "\n")

    async def _kill_remote_tmux_verified(
        self,
        alias: str,
        tmux_session: str,
        remote_run_dir: str | None = None,
    ) -> bool:
        """终止远端 tmux 会话与关联进程组，并显式验证会话及进程已彻底退出；失败返回 False。"""
        quoted_sess = shlex.quote(tmux_session)
        pid_file_part = ""
        if remote_run_dir:
            quoted_run = self.ssh._quote_remote_dir(remote_run_dir)
            pid_file_part = f'if [ -f {quoted_run}/runner.pid ]; then RUNNER_PID=$(cat {quoted_run}/runner.pid 2>/dev/null || true); else RUNNER_PID=""; fi; '
        else:
            pid_file_part = 'RUNNER_PID=""; '

        kill_cmd = (
            f"{pid_file_part}"
            f"PANE_PID=$(tmux list-panes -t {quoted_sess} -F '#{{pane_pid}}' 2>/dev/null | head -n 1 || true); "
            'for P in $PANE_PID $RUNNER_PID; do '
            '  [ -n "$P" ] && { kill -TERM -"$P" 2>/dev/null || kill -TERM "$P" 2>/dev/null || true; }; '
            "done; "
            'for _ in 1 2 3 4 5; do '
            '  ALIVE=0; '
            '  for P in $PANE_PID $RUNNER_PID; do '
            '    if [ -n "$P" ] && kill -0 "$P" 2>/dev/null; then ALIVE=1; fi; '
            '  done; '
            '  [ "$ALIVE" -eq 0 ] && break; '
            '  sleep 0.2; '
            'done; '
            'for P in $PANE_PID $RUNNER_PID; do '
            '  [ -n "$P" ] && { kill -KILL -"$P" 2>/dev/null || kill -KILL "$P" 2>/dev/null || true; }; '
            "done; "
            f"tmux kill-session -t {quoted_sess} 2>/dev/null || true; "
            "STILL_ALIVE=0; "
            f"if tmux has-session -t {quoted_sess} 2>/dev/null; then STILL_ALIVE=1; fi; "
            'for P in $PANE_PID $RUNNER_PID; do '
            '  if [ -n "$P" ] && kill -0 "$P" 2>/dev/null; then STILL_ALIVE=1; fi; '
            'done; '
            'if [ "$STILL_ALIVE" -eq 0 ]; then echo LABOPS_STOP_CONFIRMED; else echo LABOPS_STOP_PENDING; exit 1; fi'
        )
        try:
            res = await self.ssh.exec_command(alias, kill_cmd, timeout=15.0)
        except LabOpsError:
            return False
        return res.returncode == 0 and "LABOPS_STOP_CONFIRMED" in res.stdout_text

    async def cancel_run(self, run_id: str) -> dict[str, Any]:
        row = await self.db.fetch_one("SELECT * FROM runs WHERE id = ?", (run_id,))
        if row is None:
            raise LabOpsError(404, f"找不到运行记录 {run_id}。")
        if row["state"] not in ("排队中", "运行中"):
            raise LabOpsError(409, "只能取消排队中或运行中的任务。")

        # 先持久化取消意图，并打断可能正在执行上传/编译但尚未加锁启动 tmux 的准备协程
        async with self.db.transaction() as conn:
            await conn.execute(
                "UPDATE runs SET cancel_requested = 1, stop_reason = COALESCE(stop_reason, 'cancel') "
                "WHERE id = ? AND state IN ('排队中', '运行中')",
                (run_id,),
            )
        inflight = self._inflight_launches.get(run_id)
        if inflight is not None and not inflight.done() and not self._get_run_lock(run_id).locked():
            inflight.cancel()
            await asyncio.gather(inflight, return_exceptions=True)

        async with self._get_run_lock(run_id):
            latest = await self.db.fetch_one("SELECT * FROM runs WHERE id = ?", (run_id,))
            if latest is None:
                raise LabOpsError(404, f"找不到运行记录 {run_id}。")
            if latest["state"] not in ("排队中", "运行中"):
                if latest["state"] == "已取消":
                    return self.serialize_run_row(latest)
                raise LabOpsError(409, "任务已进入终态，无法取消。")

            if latest["state"] == "排队中":
                return await self._finalize_run_locked(
                    run_id,
                    state="已取消",
                    exit_code=None,
                    override_elapsed_sec=None,
                )

            # state == '运行中'
            if self.settings.is_demo:
                await self._adjust_demo_server_load(latest, release=True)
                return await self._finalize_run_locked(
                    run_id,
                    state="已取消",
                    exit_code=None,
                    override_elapsed_sec=None,
                )

            srv_alias = latest["executed_server"] or latest["target_server"]
            if latest["tmux_session"]:
                async with self.db.transaction() as conn:
                    await conn.execute(
                        "UPDATE runs SET binding_label = '正在终止远端进程…' WHERE id = ? AND state = '运行中'",
                        (run_id,),
                    )
                confirmed = await self._kill_remote_tmux_verified(
                    srv_alias,
                    latest["tmux_session"],
                    latest["remote_run_dir"],
                )
                if not confirmed:
                    self.events.publish("run.updated", {"id": run_id, "state": "运行中"})
                    raise LabOpsError(
                        502,
                        f"暂无法确认远端主机 {srv_alias} 上的任务进程已退出，已保持资源占用并在后台持续重试终止。",
                    )

            return await self._finalize_run_locked(
                run_id,
                state="已取消",
                exit_code=None,
                override_elapsed_sec=None,
            )

    async def delete_run(self, run_id: str) -> None:
        row = await self.db.fetch_one("SELECT * FROM runs WHERE id = ?", (run_id,))
        if row is None:
            raise LabOpsError(404, f"找不到运行记录 {run_id}。")
        if row["state"] in ("排队中", "运行中"):
            raise LabOpsError(409, "排队中或运行中的任务请先取消后再删除记录。")
        run_dir = safe_workspace_path(self.workspace.root, "runs", run_id)
        if run_dir.exists():
            await asyncio.to_thread(safe_rmtree, run_dir)
        async with self.db.transaction() as conn:
            await conn.execute("DELETE FROM runs WHERE id = ?", (run_id,))
        self._run_locks.pop(run_id, None)
        self.events.publish("run.updated", {"deleted": run_id})

    async def _adjust_demo_server_load(
        self,
        run_row: dict[str, Any],
        *,
        release: bool,
        numa_ids: list[int] | None = None,
        gpu_ids: list[int] | None = None,
    ) -> None:
        """在演示沙箱中同步模拟节点的实时 CPU/GPU 占用率，使演示调度同样由实时占用率驱动。"""
        srv_alias = run_row.get("executed_server") or run_row.get("target_server")
        if not srv_alias:
            return
        srv_row = await self.db.fetch_one("SELECT * FROM servers WHERE alias = ?", (srv_alias,))
        if not srv_row:
            return
        topo = json.loads(srv_row["topology_json"] or "{}")
        n_ids = numa_ids if numa_ids is not None else json.loads(run_row.get("bound_numa_ids_json") or "[]")
        g_ids = gpu_ids if gpu_ids is not None else json.loads(run_row.get("bound_gpu_ids_json") or "[]")

        numa_list = topo.get("numa") or []
        for nid in n_ids:
            if 0 <= int(nid) < len(numa_list):
                numa_list[int(nid)]["cpu"] = 11 if release else max(58, int(numa_list[int(nid)].get("cpu", 10)))

        gpu_busy = topo.get("gpuBusy") or []
        gpu_mem = topo.get("gpuMemory") or []
        for gid in g_ids:
            idx = int(gid)
            if 0 <= idx < len(gpu_busy):
                gpu_busy[idx] = 3 if release else max(82, int(gpu_busy[idx]))
            if 0 <= idx < len(gpu_mem) and isinstance(gpu_mem[idx], dict):
                cap = int(gpu_mem[idx].get("capacity", 80))
                gpu_mem[idx]["used"] = 1 if release else min(cap, max(16, int(gpu_mem[idx].get("used", 1))))

        async with self.db.transaction() as conn:
            await conn.execute(
                "UPDATE servers SET topology_json = ? WHERE alias = ?",
                (json.dumps(topo, ensure_ascii=False), srv_row["alias"]),
            )

    async def advance_simulation_step(self) -> dict[str, Any]:
        """推进模拟调度（仅在独立演示沙箱模式下可用，100% 物理隔离，绝不触发真实 SSH 队列）。"""
        if not self.settings.is_demo:
            raise LabOpsError(403, "正式工作区不支持模拟调度，请切换至演示沙箱体验。")

        running_rows = await self.db.fetch_all("SELECT * FROM runs WHERE state = '运行中' ORDER BY seq ASC")
        archived_count = 0
        tripped_run_id: str | None = None

        sample_metrics = {
            "vector-hnsw": {"Recall@10": 0.979, "QPS": 17960, "P99 (ms)": 3.85},
            "query-optimizer": {"查询完成数": 113, "P99 (ms)": 57.14},
            "lsm-tuning": {"吞吐 (ops/s)": 28750, "写放大": 3.1},
        }

        for r in running_rows:
            timed_out = bool(r["is_auto"] and r["timeout_min"] and int(r["timeout_min"]) * 60 < 266)
            if timed_out:
                await self._finalize_run(
                    r["id"],
                    state="失败",
                    exit_code=124,
                    error_tail="[runner] 超过自主探索单任务超时上限",
                    override_elapsed_sec=float(r["timeout_min"] * 60),
                )
                tripped_run_id = r["id"]
            else:
                metrics = sample_metrics.get(r["algo_id"], {"completed": 1})
                out_dir = safe_workspace_path(self.workspace.root, "runs", r["id"], "output")
                out_dir.mkdir(parents=True, exist_ok=True)
                artifacts = {"stdout": "stdout.log"}
                write_text_lf(
                    out_dir / "metrics.json",
                    json.dumps({"summary": metrics, "artifacts": artifacts}, ensure_ascii=False, indent=2) + "\n",
                )
                write_text_lf(out_dir / "result.csv", build_seed_csv(r["algo_id"], metrics))
                await self._finalize_run(
                    r["id"],
                    state="已完成",
                    exit_code=0,
                    metrics=metrics,
                    artifacts=artifacts,
                    override_elapsed_sec=266.0,
                )
            await self._adjust_demo_server_load(r, release=True)
            archived_count += 1

        if tripped_run_id and self._on_auto_timeout:
            await self._on_auto_timeout(tripped_run_id)

        # 检查每个模拟服务器的队首任务（按实时模拟占用率判定是否可启动）
        queued_rows = await self.db.fetch_all(
            "SELECT * FROM runs WHERE state = '排队中' AND cancel_requested = 0 ORDER BY seq ASC"
        )
        bindings = await self.servers.get_running_bindings()
        seen_hosts: set[str] = set()
        launched_count = 0
        now_ms = int(time.time() * 1000)

        for job in queued_rows:
            srv_alias = job["target_server"]
            if srv_alias in seen_hosts:
                continue
            seen_hosts.add(srv_alias)
            srv_row = await self.db.fetch_one("SELECT * FROM servers WHERE alias = ? AND online = 1", (srv_alias,))
            if srv_row is None:
                continue

            srv = self.servers.serialize_server_row(srv_row)
            srv_bind = bindings.get(srv_alias, {"numa": {}, "gpu": {}})
            chosen_numa, chosen_gpu, missing = self._select_topology_resources(
                srv,
                set(srv_bind["numa"].keys()),
                set(srv_bind["gpu"].keys()),
                job,
            )
            if missing:
                wait_msg = f"等待 {' 和 '.join(missing)}"
                async with self.db.transaction() as conn:
                    await conn.execute(
                        "UPDATE runs SET binding_label = ? WHERE id = ? AND state = '排队中'",
                        (wait_msg, job["id"]),
                    )
                continue

            algo_row = await self.db.fetch_one("SELECT * FROM algorithms WHERE id = ?", (job["algo_id"],))
            build_log = None
            if algo_row and algo_row["lang"] == "C++":
                cached_hit = await self.db.fetch_one(
                    "SELECT id FROM runs WHERE executed_server = ? AND algo_id = ? AND version_id = ? AND state = '已完成'",
                    (srv_alias, job["algo_id"], job["version_id"]),
                )
                build_log = (
                    "[runner] 命中服务器端编译缓存"
                    if cached_hit
                    else f"[runner] 首次运行，执行远程编译\n$ {algo_row['build_cmd']}\n[build] 编译完成，已登记缓存产物"
                )

            binding_str = format_binding_label(chosen_numa, chosen_gpu)
            async with self.db.transaction() as conn:
                cur = await conn.execute(
                    """
                    UPDATE runs
                    SET state = '运行中', executed_server = ?, bound_numa_ids_json = ?, bound_gpu_ids_json = ?,
                        binding_label = ?, build_log = COALESCE(?, build_log), started_at = ?
                    WHERE id = ? AND state = '排队中' AND cancel_requested = 0
                    """,
                    (
                        srv_alias,
                        json.dumps(chosen_numa),
                        json.dumps(chosen_gpu),
                        binding_str,
                        build_log,
                        now_ms,
                        job["id"],
                    ),
                )
                if cur.rowcount == 0:
                    continue

            await self._adjust_demo_server_load(
                job,
                release=False,
                numa_ids=chosen_numa,
                gpu_ids=chosen_gpu,
            )
            srv_bind_entry = bindings.setdefault(srv_alias, {"numa": {}, "gpu": {}})
            for nid in chosen_numa:
                srv_bind_entry["numa"][nid] = job["id"]
            for gid in chosen_gpu:
                srv_bind_entry["gpu"][gid] = job["id"]
            launched_count += 1

        if tripped_run_id:
            message = "单任务已达到超时上限，系统切回审阅模式。"
        elif archived_count or launched_count:
            message = f"已归档 {archived_count} 项，已启动 {launched_count} 项"
        else:
            message = "暂无满足空闲阈值的排队任务"

        self.events.publish("run.updated", {"archived": archived_count, "launched": launched_count})
        return {"message": message, "archived": archived_count, "launched": launched_count}

    async def refresh_run_output_from_disk(self, run_id: str) -> dict[str, Any]:
        row = await self.db.fetch_one("SELECT * FROM runs WHERE id = ?", (run_id,))
        if row is None:
            raise LabOpsError(404, f"找不到运行记录 {run_id}。")
        parsed = read_run_output_dir(self.workspace.root, row["output_path"])
        async with self.db.transaction() as conn:
            await conn.execute(
                "UPDATE runs SET metrics_json = ?, artifacts_json = ? WHERE id = ?",
                (
                    json.dumps(parsed["metrics"], ensure_ascii=False),
                    json.dumps(parsed["artifacts"], ensure_ascii=False),
                    run_id,
                ),
            )
        self.events.publish("run.updated", {"id": run_id, "outputRefreshed": True})
        return await self.get_run_serialized(run_id)
