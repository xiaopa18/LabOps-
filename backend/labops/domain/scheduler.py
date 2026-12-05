from __future__ import annotations

import asyncio
import json
import shlex
import time
from pathlib import Path
from typing import Any, Callable, Coroutine

from ..config import LabOpsSettings
from ..db.connection import Database
from ..errors import LabOpsError
from ..events import EventBus
from ..demo.seed_data import build_seed_csv
from .reconciler import WorkspaceManager
from .schemas import AUTO_OPTIONAL_JOB_KEYS, REQUIRED_JOB_KEYS, parse_job_resources
from .server_manager import ServerManager
from .ssh_transport import SSHTransport, list_ssh_config_hosts
from .workspace_fs import read_run_output_dir, safe_rmtree, safe_workspace_path, sha256_text, write_text_lf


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
    return f"等待 {' 和 '.join(parts)}" if parts else "等待调度"


class RunScheduler:
    """统一管理任务校验入队、按服务器队首拓扑感知调度、远端 tmux 执行与产物归档。"""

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
        self._sched_lock = asyncio.Lock()
        self._wakeup = asyncio.Event()
        self._bg_tasks: list[asyncio.Task[Any]] = []
        self._on_auto_timeout: Callable[[str], Coroutine[Any, Any, None]] | None = None

    def set_auto_timeout_callback(self, cb: Callable[[str], Coroutine[Any, Any, None]]) -> None:
        self._on_auto_timeout = cb

    def wake(self) -> None:
        self._wakeup.set()

    async def start_background_workers(self) -> None:
        await self._recover_active_remote_runs()
        self._bg_tasks.append(asyncio.create_task(self._scheduler_loop(), name="run-scheduler-loop"))
        self._bg_tasks.append(asyncio.create_task(self._monitor_loop(), name="run-monitor-loop"))

    async def stop_background_workers(self) -> None:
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

    async def validate_job_item(self, job: Any, *, allow_auto_fields: bool = False) -> dict[str, Any]:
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
        if ver_row is None:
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
            "algo_id": ver_row["algo_id"],
            "version_id": ver_row["version_id"],
            "dataset_id": ds_row["id"],
            "dataset_name": ds_row["name"],
            "dataset_server_path": matched_path,
            "target_server": exact_alias,
            "gpu_count": parsed_res["gpu_count"],
            "numa_count": parsed_res["numa_count"],
            "numa_ids": parsed_res["numa_ids"],
            "config": job["config"],
        }

    async def validate_payload(self, payload: Any, *, allow_auto_fields: bool = False) -> list[dict[str, Any]]:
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
                validated.append(await self.validate_job_item(entry, allow_auto_fields=allow_auto_fields))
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
                allow_numa = allow_numa_by_server.get(srv) if allow_numa_by_server else None
                allow_gpu = allow_gpu_by_server.get(srv) if allow_gpu_by_server else None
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
            "numa": row["req_numa_count"] > 0,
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
        # 若本地磁盘有 result.csv 预览，也附带前 256 KiB 以便详情直接渲染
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
        """按拓扑亲和性挑选空闲 NUMA 与 GPU；不齐备时返回缺失描述列表。"""
        cpu_thresh = srv["cpuThreshold"]
        gpu_thresh = srv["gpuThreshold"]
        req_numa_count: int = job_row["req_numa_count"]
        req_gpu_count: int = job_row["req_gpu_count"]
        req_numa_ids: list[int] | None = (
            json.loads(job_row["req_numa_ids_json"]) if job_row["req_numa_ids_json"] else None
        )
        allow_numa: set[int] | None = (
            set(json.loads(job_row["allow_numa_ids_json"])) if job_row["allow_numa_ids_json"] else None
        )
        allow_gpu: set[int] | None = (
            set(json.loads(job_row["allow_gpu_ids_json"])) if job_row["allow_gpu_ids_json"] else None
        )

        free_numa: list[int] = []
        for nid, node in enumerate(srv["numa"]):
            if nid in occupied_numa or node.get("cpu", 0) >= cpu_thresh:
                continue
            if allow_numa is not None and nid not in allow_numa:
                continue
            if req_numa_ids is not None and nid not in req_numa_ids:
                continue
            free_numa.append(nid)

        free_gpu: list[int] = []
        for gid in range(len(srv["gpu"])):
            busy = srv["gpuBusy"][gid] if gid < len(srv["gpuBusy"]) else 0
            if gid in occupied_gpu or busy >= gpu_thresh:
                continue
            if allow_gpu is not None and gid not in allow_gpu:
                continue
            free_gpu.append(gid)

        missing: list[str] = []
        if len(free_numa) < req_numa_count:
            numa_label = (
                f"NUMA {', '.join(str(i) for i in req_numa_ids)}"
                if req_numa_ids
                else f"{req_numa_count} 个 NUMA 节点"
            )
            missing.append(f"{numa_label}（可用 {len(free_numa)}）")
        if len(free_gpu) < req_gpu_count:
            missing.append(f"{req_gpu_count} 块 GPU（可用 {len(free_gpu)}）")
        if missing:
            return [], [], missing

        # 拓扑亲和配对选择
        gpu_numa_map: list[int] = srv.get("gpuNuma") or []
        if req_numa_ids is not None:
            chosen_numa = list(req_numa_ids)
        elif req_numa_count > 0 and req_gpu_count > 0 and gpu_numa_map:
            # 优先挑选拥有空闲 GPU 的空闲 NUMA 节点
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

        return chosen_numa, chosen_gpu, []

    async def schedule_real_queues(self) -> int:
        """检查真实 SSH 服务器的队首任务，资源齐备时启动远端编译与 tmux 执行。"""
        async with self._sched_lock:
            configured_hosts = list_ssh_config_hosts()
            queued_rows = await self.db.fetch_all(
                "SELECT * FROM runs WHERE state = '排队中' ORDER BY seq ASC"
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

                srv_row = await self.db.fetch_one("SELECT * FROM servers WHERE alias = ?", (srv_alias,))
                if srv_row is None or not srv_row["online"]:
                    continue
                if self.settings.is_demo and srv_row["is_mock"] and srv_alias not in configured_hosts:
                    continue

                # 启动前刷新一次真实主机负载快照
                srv = await self.servers.probe_server(srv_alias)
                if not srv["ready"]:
                    continue
                bindings = await self.servers.get_running_bindings()
                srv_bind = bindings.get(srv_alias, {"numa": {}, "gpu": {}})
                chosen_numa, chosen_gpu, missing = self._select_topology_resources(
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
                                "UPDATE runs SET binding_label = ? WHERE id = ?",
                                (wait_msg, job["id"]),
                            )
                        self.events.publish("run.updated", {"id": job["id"], "state": "排队中"})
                    continue

                await self._launch_remote_job(job, srv, chosen_numa, chosen_gpu)
                launched += 1
            return launched

    async def _launch_remote_job(
        self,
        job_row: dict[str, Any],
        srv: dict[str, Any],
        numa_ids: list[int],
        gpu_ids: list[int],
    ) -> None:
        run_id = job_row["id"]
        alias = srv["id"]
        algo_row = await self.db.fetch_one("SELECT * FROM algorithms WHERE id = ?", (job_row["algo_id"],))
        if algo_row is None:
            raise LabOpsError(404, f"找不到算法 {job_row['algo_id']}")

        version_dir = safe_workspace_path(
            self.workspace.root, "algos", job_row["algo_id"], "versions", job_row["version_id"]
        )
        build_cmd = (algo_row["build_cmd"] or "").strip()
        lang = algo_row["lang"]
        build_hash = sha256_text(f"{lang}:{build_cmd}")[:10]
        remote_build_dir = f"{self.settings.remote_cache_root}/builds/{job_row['algo_id']}/{job_row['version_id']}-{build_hash}"
        remote_run_dir = f"{self.settings.remote_cache_root}/runs/{run_id}"
        tmux_session = f"labops-{run_id}"
        binding_str = format_binding_label(numa_ids, gpu_ids)
        now = int(time.time() * 1000)

        # 先在数据库中登记占位与运行中状态
        async with self.db.transaction() as conn:
            await conn.execute(
                """
                UPDATE runs
                SET state = '运行中', executed_server = ?, bound_numa_ids_json = ?, bound_gpu_ids_json = ?,
                    binding_label = ?, tmux_session = ?, remote_run_dir = ?, started_at = ?
                WHERE id = ?
                """,
                (
                    alias,
                    json.dumps(numa_ids),
                    json.dumps(gpu_ids),
                    binding_str,
                    tmux_session,
                    remote_run_dir,
                    now,
                    run_id,
                ),
            )
        self.events.publish("run.updated", {"id": run_id, "state": "运行中"})

        try:
            # 1. 检查或上传并编译版本缓存
            quoted_build = self.ssh._quote_remote_dir(remote_build_dir)
            check_res = await self.ssh.exec_command(
                alias,
                f"test -f {quoted_build}/.ready && echo HIT || echo MISS",
                timeout=15.0,
            )
            cache_hit = "HIT" in check_res.stdout_text
            build_log = ""
            if not cache_hit:
                await self.ssh.push_directory(alias, version_dir, remote_build_dir, timeout=90.0)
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
                    if comp_res.returncode != 0:
                        err_log = comp_res.stdout_text + "\n" + comp_res.stderr_text
                        await self._finalize_run(
                            run_id,
                            state="失败",
                            exit_code=comp_res.returncode,
                            error_tail=f"[build] 远端编译失败\n{err_log[-1500:]}",
                            build_log=err_log[-4000:],
                        )
                        return
                    build_log = f"[runner] 首次在 {alias} 编译 {job_row['version_id']}\n$ {build_cmd}\n{comp_res.stdout_text[-2000:]}"
                else:
                    await self.ssh.exec_command(alias, f"touch {quoted_build}/.ready", timeout=10.0)
            else:
                if lang == "C++":
                    build_log = f"[runner] 命中服务器端编译缓存 ({remote_build_dir})"

            # 2. 生成运行时 config.json 与 runner.sh，拉起 tmux
            user_cfg = json.loads(job_row["config_json"] or "{}")
            runtime_cfg = dict(user_cfg)
            runtime_cfg.setdefault("dataset_path", job_row["dataset_server_path"])

            quoted_run = self.ssh._quote_remote_dir(remote_run_dir)
            cfg_path_expr = f"{remote_run_dir}/config.json"
            out_path_expr = f"{remote_run_dir}/output"

            launch_tpl = algo_row["launch_template"]
            # 在 runner.sh 中使用展开后的绝对路径
            cuda_env = ",".join(str(g) for g in gpu_ids) if gpu_ids else ""
            numa_prefix = ""
            if numa_ids:
                nid_csv = ",".join(str(n) for n in numa_ids)
                numa_prefix = f"if command -v numactl >/dev/null 2>&1; then NUMACTL_CMD='numactl --cpunodebind={nid_csv} --membind={nid_csv}'; else NUMACTL_CMD=''; fi"
            else:
                numa_prefix = "NUMACTL_CMD=''"

            timeout_prefix = ""
            if job_row["is_auto"] and job_row["timeout_min"]:
                sec = int(job_row["timeout_min"]) * 60
                timeout_prefix = f"timeout --signal=TERM --kill-after=15s {sec}s "

            runner_sh = (
                "#!/usr/bin/env bash\n"
                "set -u\n"
                f"RUN_DIR={quoted_run}\n"
                f"BUILD_DIR={quoted_build}\n"
                'mkdir -p "$RUN_DIR/output"\n'
                f"export CUDA_VISIBLE_DEVICES={shlex.quote(cuda_env)}\n"
                f"export LABOPS_DATASET_PATH={shlex.quote(job_row['dataset_server_path'])}\n"
                f"export LABOPS_DATASET_NAME={shlex.quote(job_row['dataset_name'])}\n"
                f"export LABOPS_RUN_ID={shlex.quote(run_id)}\n"
                f"{numa_prefix}\n"
                'cd "$BUILD_DIR"\n'
                'CFG_FILE="$RUN_DIR/config.json"\n'
                'OUT_DIR="$RUN_DIR/output"\n'
            )
            rendered_cmd = (
                launch_tpl.replace("{config_path}", '"$CFG_FILE"')
                .replace("{output_path}", '"$OUT_DIR"')
                .replace("{dataset_path}", shlex.quote(job_row["dataset_server_path"]))
            )
            runner_sh += (
                f"$NUMACTL_CMD {timeout_prefix}bash -c {shlex.quote(rendered_cmd)} > \"$RUN_DIR/stdout.log\" 2> \"$RUN_DIR/stderr.log\"\n"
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
                await self._finalize_run(
                    run_id,
                    state="失败",
                    exit_code=tmux_res.returncode,
                    error_tail=f"[runner] 启动远端 tmux 会话失败：{tmux_res.stderr_text.strip()}",
                    build_log=build_log,
                )
                return

            if build_log:
                async with self.db.transaction() as conn:
                    await conn.execute("UPDATE runs SET build_log = ? WHERE id = ?", (build_log, run_id))
        except Exception as exc:
            msg = exc.message if isinstance(exc, LabOpsError) else str(exc)
            await self._finalize_run(run_id, state="失败", exit_code=1, error_tail=f"[runner] {msg}")

    async def _recover_active_remote_runs(self) -> None:
        await self.poll_active_remote_runs()

    async def poll_active_remote_runs(self) -> None:
        configured_hosts = list_ssh_config_hosts()
        active_rows = await self.db.fetch_all("SELECT * FROM runs WHERE state = '运行中'")
        for row in active_rows:
            srv_alias = row["executed_server"] or row["target_server"]
            srv_db = await self.db.fetch_one("SELECT is_mock FROM servers WHERE alias = ?", (srv_alias,))
            if self.settings.is_demo and srv_db and srv_db["is_mock"] and srv_alias not in configured_hosts:
                continue
            remote_dir = row["remote_run_dir"]
            tmux_session = row["tmux_session"]
            if not remote_dir or not tmux_session:
                continue

            now_ms = int(time.time() * 1000)
            if row["is_auto"] and row["timeout_min"] and row["started_at"]:
                elapsed_s = (now_ms - row["started_at"]) / 1000.0
                if elapsed_s > row["timeout_min"] * 60 + 10:
                    await self._kill_remote_tmux(srv_alias, tmux_session)
                    await self._finalize_run(
                        row["id"],
                        state="失败",
                        exit_code=124,
                        error_tail="[runner] 超过自主探索单任务超时上限",
                    )
                    if self._on_auto_timeout:
                        await self._on_auto_timeout(row["id"])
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
        if remote_dir:
            try:
                await self.ssh.pull_directory_items(
                    srv_alias,
                    remote_dir,
                    ["output", "error.tail", "stdout.log", "stderr.log"],
                    local_run_dir,
                    timeout=90.0,
                )
            except LabOpsError:
                pass

        err_tail = ""
        err_file = local_run_dir / "error.tail"
        if err_file.is_file():
            err_tail = err_file.read_text(encoding="utf-8", errors="replace").strip()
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

        final_state = "已完成" if exit_code == 0 else "失败"
        await self._finalize_run(
            run_id,
            state=final_state,
            exit_code=exit_code,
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
        row = await self.db.fetch_one("SELECT * FROM runs WHERE id = ?", (run_id,))
        if row is None:
            raise LabOpsError(404, f"找不到运行 {run_id}")

        now_ms = int(time.time() * 1000)
        elapsed_sec = override_elapsed_sec
        if elapsed_sec is None and row["started_at"]:
            elapsed_sec = max(1.0, (now_ms - row["started_at"]) / 1000.0)
        elapsed_str = format_elapsed(elapsed_sec) if elapsed_sec is not None else "—"
        date_str = time.strftime("%m-%d %H:%M", time.localtime(now_ms / 1000))

        async with self.db.transaction() as conn:
            await conn.execute(
                """
                UPDATE runs
                SET state = ?, exit_code = ?, metrics_json = COALESCE(?, metrics_json),
                    artifacts_json = COALESCE(?, artifacts_json),
                    error_tail = CASE WHEN ? != '' THEN ? ELSE error_tail END,
                    build_log = COALESCE(?, build_log),
                    elapsed_sec = ?, elapsed_label = ?, date_label = ?, finished_at = ?
                WHERE id = ?
                """,
                (
                    state,
                    exit_code,
                    json.dumps(metrics, ensure_ascii=False) if metrics is not None else None,
                    json.dumps(artifacts, ensure_ascii=False) if artifacts is not None else None,
                    error_tail,
                    error_tail,
                    build_log,
                    elapsed_sec,
                    elapsed_str,
                    date_str,
                    now_ms,
                    run_id,
                ),
            )

        updated = await self.db.fetch_one("SELECT * FROM runs WHERE id = ?", (run_id,))
        assert updated is not None
        self._write_local_run_archive_files(updated)
        self.events.publish("run.updated", {"id": run_id, "state": state})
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

    async def _kill_remote_tmux(self, alias: str, tmux_session: str) -> None:
        kill_cmd = (
            f"PANE_PID=$(tmux list-panes -t {shlex.quote(tmux_session)} -F '#{{pane_pid}}' 2>/dev/null | head -n 1); "
            'if [ -n "$PANE_PID" ]; then kill -TERM -"$PANE_PID" 2>/dev/null || kill -TERM "$PANE_PID" 2>/dev/null || true; sleep 1; '
            'kill -KILL -"$PANE_PID" 2>/dev/null || true; fi; '
            f"tmux kill-session -t {shlex.quote(tmux_session)} 2>/dev/null || true"
        )
        try:
            await self.ssh.exec_command(alias, kill_cmd, timeout=12.0)
        except LabOpsError:
            pass

    async def cancel_run(self, run_id: str) -> dict[str, Any]:
        row = await self.db.fetch_one("SELECT * FROM runs WHERE id = ?", (run_id,))
        if row is None:
            raise LabOpsError(404, f"找不到运行记录 {run_id}。")
        if row["state"] not in ("排队中", "运行中"):
            raise LabOpsError(409, "只能取消排队中或运行中的任务。")

        configured_hosts = list_ssh_config_hosts()
        if row["state"] == "运行中" and row["tmux_session"]:
            srv_alias = row["executed_server"] or row["target_server"]
            srv_db = await self.db.fetch_one("SELECT is_mock FROM servers WHERE alias = ?", (srv_alias,))
            if not (self.settings.is_demo and srv_db and srv_db["is_mock"] and srv_alias not in configured_hosts):
                await self._kill_remote_tmux(srv_alias, row["tmux_session"])

        if self.settings.is_demo and run_id == "RUN-108":
            await self._release_demo_run108_load()

        return await self._finalize_run(run_id, state="已取消", exit_code=None, override_elapsed_sec=None)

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
        self.events.publish("run.updated", {"deleted": run_id})

    async def _release_demo_run108_load(self) -> None:
        srv_row = await self.db.fetch_one("SELECT * FROM servers WHERE alias = 'gpu-a100-01'")
        if srv_row and srv_row["is_mock"]:
            topo = json.loads(srv_row["topology_json"] or "{}")
            if topo.get("gpuBusy"):
                topo["gpuBusy"][0] = 3
            if topo.get("gpuMemory"):
                topo["gpuMemory"][0]["used"] = 1
            if topo.get("numa"):
                topo["numa"][0]["cpu"] = 11
            async with self.db.transaction() as conn:
                await conn.execute(
                    "UPDATE servers SET topology_json = ? WHERE alias = 'gpu-a100-01'",
                    (json.dumps(topo, ensure_ascii=False),),
                )

    async def advance_simulation_step(self) -> dict[str, Any]:
        """推进模拟调度（仅在独立演示沙箱模式下可用）。"""
        if not self.settings.is_demo:
            raise LabOpsError(403, "正式工作区不支持模拟调度，请切换至演示沙箱体验。")
        configured_hosts = list_ssh_config_hosts()
        running_rows = await self.db.fetch_all("SELECT * FROM runs WHERE state = '运行中' ORDER BY seq ASC")
        archived_count = 0
        tripped_run_id: str | None = None

        sample_metrics = {
            "vector-hnsw": {"Recall@10": 0.979, "QPS": 17960, "P99 (ms)": 3.85},
            "query-optimizer": {"查询完成数": 113, "P99 (ms)": 57.14},
            "lsm-tuning": {"吞吐 (ops/s)": 28750, "写放大": 3.1},
        }

        for r in running_rows:
            srv_alias = r["executed_server"] or r["target_server"]
            srv_db = await self.db.fetch_one("SELECT is_mock FROM servers WHERE alias = ?", (srv_alias,))
            if not (srv_db and srv_db["is_mock"] and srv_alias not in configured_hosts):
                continue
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
            if r["id"] == "RUN-108":
                await self._release_demo_run108_load()
            archived_count += 1

        if tripped_run_id and self._on_auto_timeout:
            await self._on_auto_timeout(tripped_run_id)

        # 检查每个目标服务器的队首任务
        queued_rows = await self.db.fetch_all("SELECT * FROM runs WHERE state = '排队中' ORDER BY seq ASC")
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
            if not (srv_row["is_mock"] and srv_alias not in configured_hosts):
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
                    await conn.execute("UPDATE runs SET binding_label = ? WHERE id = ?", (wait_msg, job["id"]))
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
                await conn.execute(
                    """
                    UPDATE runs
                    SET state = '运行中', executed_server = ?, bound_numa_ids_json = ?, bound_gpu_ids_json = ?,
                        binding_label = ?, build_log = COALESCE(?, build_log), started_at = ?
                    WHERE id = ?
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
            srv_bind_entry = bindings.setdefault(srv_alias, {"numa": {}, "gpu": {}})
            for nid in chosen_numa:
                srv_bind_entry["numa"][nid] = job["id"]
            for gid in chosen_gpu:
                srv_bind_entry["gpu"][gid] = job["id"]
            launched_count += 1

        real_launched = await self.schedule_real_queues()
        total_launched = launched_count + real_launched

        if tripped_run_id:
            message = "单任务已达到超时上限，系统切回审阅模式。"
        elif archived_count or total_launched:
            message = f"已归档 {archived_count} 项，已启动 {total_launched} 项"
        else:
            message = "暂无满足空闲阈值的排队任务"

        self.events.publish("run.updated", {"archived": archived_count, "launched": total_launched})
        return {"message": message, "archived": archived_count, "launched": total_launched}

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
