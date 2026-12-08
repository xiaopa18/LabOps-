from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

from ..config import LabOpsSettings
from ..db.connection import Database
from ..errors import LabOpsError
from ..events import EventBus
from .reconciler import WorkspaceManager
from .scheduler import RunScheduler
from .workspace_fs import safe_rmtree, safe_workspace_path, write_text_lf


def _is_plain_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


class AutoModeManager:
    """管理运行模式切换（审阅模式 / 自主探索模式）、tasks/auto_inbox/ 自动消费与三道熔断器。"""

    def __init__(
        self,
        settings: LabOpsSettings,
        db: Database,
        workspace: WorkspaceManager,
        scheduler: RunScheduler,
        events: EventBus,
    ) -> None:
        self.settings = settings
        self.db = db
        self.workspace = workspace
        self.scheduler = scheduler
        self.events = events
        self.scheduler.set_auto_timeout_callback(self.on_auto_run_timed_out)
        self._inbox_task: asyncio.Task[Any] | None = None
        self._lock = asyncio.Lock()

    async def start_background_consumer(self) -> None:
        self._inbox_task = asyncio.create_task(self._auto_inbox_loop(), name="auto-inbox-consumer")

    async def stop_background_consumer(self) -> None:
        if self._inbox_task is not None:
            self._inbox_task.cancel()
            await asyncio.gather(self._inbox_task, return_exceptions=True)
            self._inbox_task = None

    async def _auto_inbox_loop(self) -> None:
        while True:
            await asyncio.sleep(2.0)
            try:
                mode = await self.get_mode_state()
                if mode["active"]:
                    await self.process_auto_inbox_files()
            except asyncio.CancelledError:
                raise
            except Exception:
                pass

    async def get_mode_state(self) -> dict[str, Any]:
        row = await self.db.fetch_one("SELECT * FROM mode_config WHERE singleton_id = 1")
        assert row is not None
        return {
            "active": bool(row["active"]),
            "limit": int(row["max_submissions"]),
            "submitted": int(row["submitted_count"]),
            "timeout": int(row["timeout_min"]),
            "allowed": json.loads(row["allowed_servers_json"] or "[]"),
            "numa": json.loads(row["allowed_numa_json"] or "[]"),
            "gpu": json.loads(row["allowed_gpu_json"] or "[]"),
            "last": row["last_notice"] or "",
        }

    async def clear_notice(self) -> dict[str, Any]:
        now = int(time.time() * 1000)
        async with self.db.transaction() as conn:
            await conn.execute("UPDATE mode_config SET last_notice = '', updated_at = ? WHERE singleton_id = 1", (now,))
        return await self.get_mode_state()

    async def enable_auto_mode(
        self,
        *,
        limit: int,
        timeout: int,
        allowed: list[str],
        numa: list[str],
        gpu: list[str],
    ) -> dict[str, Any]:
        if not _is_plain_int(limit) or limit < 1 or not _is_plain_int(timeout) or timeout < 1:
            raise LabOpsError(400, "提交上限和超时上限都必须为正整数。")
        if not allowed:
            raise LabOpsError(400, "请至少允许一台服务器，并为每台允许的服务器明确选择 NUMA 或 GPU。")

        online_rows = await self.db.fetch_all("SELECT alias, topology_json FROM servers WHERE online = 1")
        online_map = {r["alias"]: json.loads(r["topology_json"] or "{}") for r in online_rows}

        clean_allowed: list[str] = []
        for srv_id in allowed:
            if srv_id not in online_map:
                raise LabOpsError(400, f"服务器 {srv_id} 当前不在线，无法加入白名单。")
            if srv_id not in clean_allowed:
                clean_allowed.append(srv_id)

        allowed_set = set(clean_allowed)
        clean_numa = sorted({k for k in numa if k.split("/", 1)[0] in allowed_set})
        clean_gpu = sorted({k for k in gpu if k.split("/", 1)[0] in allowed_set})

        for srv_id in clean_allowed:
            has_n = any(k.startswith(f"{srv_id}/n") for k in clean_numa)
            has_g = any(k.startswith(f"{srv_id}/g") for k in clean_gpu)
            if not has_n and not has_g:
                raise LabOpsError(400, "请至少允许一台服务器，并为每台允许的服务器明确选择 NUMA 或 GPU。")

        now = int(time.time() * 1000)
        async with self.db.transaction() as conn:
            await conn.execute(
                """
                UPDATE mode_config
                SET active = 1, max_submissions = ?, submitted_count = 0, timeout_min = ?,
                    allowed_servers_json = ?, allowed_numa_json = ?, allowed_gpu_json = ?,
                    last_notice = '', updated_at = ?
                WHERE singleton_id = 1
                """,
                (
                    limit,
                    timeout,
                    json.dumps(clean_allowed, ensure_ascii=False),
                    json.dumps(clean_numa, ensure_ascii=False),
                    json.dumps(clean_gpu, ensure_ascii=False),
                    now,
                ),
            )
            await conn.execute(
                "INSERT INTO mode_audit_logs (event_type, detail, created_at) VALUES ('ENABLED', ?, ?)",
                (f"开启自主探索：上限 {limit} 次，超时 {timeout} 分钟，允许服务器 {', '.join(clean_allowed)}", now),
            )

        state = await self.get_mode_state()
        self.events.publish("mode.changed", state)
        return state

    async def trip_to_review_mode(self, reason: str, event_type: str = "MANUAL_OFF", related_run: str | None = None) -> dict[str, Any]:
        now = int(time.time() * 1000)
        async with self.db.transaction() as conn:
            await conn.execute(
                "UPDATE mode_config SET active = 0, last_notice = ?, updated_at = ? WHERE singleton_id = 1",
                (reason, now),
            )
            await conn.execute(
                "INSERT INTO mode_audit_logs (event_type, detail, related_run, created_at) VALUES (?, ?, ?, ?)",
                (event_type, reason, related_run, now),
            )
        state = await self.get_mode_state()
        self.events.publish("mode.changed", state)
        return state

    async def on_auto_run_timed_out(self, run_id: str) -> None:
        mode = await self.get_mode_state()
        if mode["active"]:
            await self.trip_to_review_mode(
                "单任务已达到超时上限，系统切回审阅模式。",
                event_type="TRIPPED_TIMEOUT",
                related_run=run_id,
            )

    @staticmethod
    def _whitelist_maps(mode: dict[str, Any]) -> tuple[set[str], dict[str, list[int]], dict[str, list[int]]]:
        allowed_servers = set(mode["allowed"])
        numa_by_srv: dict[str, list[int]] = {s: [] for s in allowed_servers}
        gpu_by_srv: dict[str, list[int]] = {s: [] for s in allowed_servers}
        for key in mode["numa"]:
            if "/n" in key:
                srv, idx_s = key.split("/n", 1)
                if srv in numa_by_srv and idx_s.isdigit():
                    numa_by_srv[srv].append(int(idx_s))
        for key in mode["gpu"]:
            if "/g" in key:
                srv, idx_s = key.split("/g", 1)
                if srv in gpu_by_srv and idx_s.isdigit():
                    gpu_by_srv[srv].append(int(idx_s))
        return allowed_servers, {k: sorted(v) for k, v in numa_by_srv.items()}, {k: sorted(v) for k, v in gpu_by_srv.items()}

    async def process_auto_inbox_files(self) -> None:
        async with self._lock:
            inbox_dir = safe_workspace_path(self.workspace.root, "tasks", "auto_inbox")
            if not inbox_dir.is_dir():
                return
            files = sorted(
                (f for f in inbox_dir.glob("*.json") if not f.name.startswith(".") and not f.name.endswith(".receipt.json")),
                key=lambda p: p.stat().st_mtime,
            )
            for task_file in files:
                mode = await self.get_mode_state()
                if not mode["active"]:
                    break
                await self._consume_single_auto_file(task_file, mode)

    def _reject_without_trip(self, task_file: Path, rejected_dir: Path, stamp: int, error_msg: str) -> None:
        dst = rejected_dir / f"{stamp}-{task_file.name}"
        if task_file.exists():
            task_file.replace(dst)
            write_text_lf(
                dst.with_suffix(".receipt.json"),
                json.dumps({"ok": False, "error": error_msg}, ensure_ascii=False, indent=2) + "\n",
            )

    async def _consume_single_auto_file(self, task_file: Path, mode: dict[str, Any]) -> None:
        processed_dir = safe_workspace_path(self.workspace.root, "tasks", "auto_inbox", "processed")
        rejected_dir = safe_workspace_path(self.workspace.root, "tasks", "auto_inbox", "rejected")
        processed_dir.mkdir(parents=True, exist_ok=True)
        rejected_dir.mkdir(parents=True, exist_ok=True)
        stamp = int(time.time())

        try:
            payload = json.loads(task_file.read_text(encoding="utf-8").lstrip("\ufeff"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._reject_without_trip(task_file, rejected_dir, stamp, f"JSON 解析失败: {exc}")
            return

        if isinstance(payload, list):
            raw_items = payload
        elif isinstance(payload, dict):
            raw_items = [payload]
        else:
            self._reject_without_trip(task_file, rejected_dir, stamp, "任务 JSON 需要是单个对象或对象数组。")
            return

        if not raw_items:
            self._reject_without_trip(task_file, rejected_dir, stamp, "批量任务必须至少包含一组。")
            return
        if any(not isinstance(entry, dict) or isinstance(entry, list) for entry in raw_items):
            self._reject_without_trip(task_file, rejected_dir, stamp, "任务项必须是 JSON 对象。")
            return

        allowed_servers, allow_numa, allow_gpu = self._whitelist_maps(mode)
        allowed_lower_map = {s.lower(): s for s in allowed_servers}

        # 1. 在任何磁盘归档前，先严格核查白名单与提交配额熔断条件
        for entry in raw_items:
            res = entry.get("resources") if isinstance(entry.get("resources"), dict) else {}
            raw_srv = str(res.get("server") or "").strip()
            matched_srv = allowed_lower_map.get(raw_srv.lower())
            if not matched_srv:
                await self._reject_and_trip(task_file, rejected_dir, stamp, "任务请求白名单之外的服务器，已切回审阅模式。")
                return

            srv_numa_allow = allow_numa.get(matched_srv, [])
            srv_gpu_allow = allow_gpu.get(matched_srv, [])
            gpu_cnt = res.get("gpu_count", 0)
            numa_ids = res.get("numa_ids")
            if "numa_count" in res:
                numa_cnt = res.get("numa_count")
            elif isinstance(numa_ids, list):
                numa_cnt = len(numa_ids)
            elif isinstance(res.get("exclusive_numa"), bool):
                numa_cnt = 1 if res.get("exclusive_numa") else 0
            else:
                numa_cnt = None

            if (
                (_is_plain_int(gpu_cnt) and gpu_cnt > len(srv_gpu_allow))
                or (_is_plain_int(numa_cnt) and numa_cnt > len(srv_numa_allow))
                or (
                    isinstance(numa_ids, list)
                    and any((not _is_plain_int(nid) or nid not in srv_numa_allow) for nid in numa_ids)
                )
            ):
                await self._reject_and_trip(task_file, rejected_dir, stamp, "任务请求白名单之外的资源，已切回审阅模式。")
                return

            # 若该服务器未授权任何白名单 NUMA 节点，且任务也未申请任何白名单 GPU，禁止无约束裸跑
            if _is_plain_int(gpu_cnt) and gpu_cnt == 0 and _is_plain_int(numa_cnt) and numa_cnt == 0 and not srv_numa_allow:
                await self._reject_and_trip(
                    task_file,
                    rejected_dir,
                    stamp,
                    "任务未申请任何白名单允许的 NUMA 或 GPU 资源，已切回审阅模式。",
                )
                return

        remaining_quota = mode["limit"] - mode["submitted"]
        if len(raw_items) > remaining_quota:
            await self._reject_and_trip(
                task_file,
                rejected_dir,
                stamp,
                "批量自动任务数量超出本轮剩余自动提交上限，系统切回审阅模式。",
                event_type="TRIPPED_LIMIT",
            )
            return

        # 2. 整批无副作用预校验（草稿可归档性 + 全字段/数据集/拓扑结构校验），通过前绝不写入正式目录
        prepared_items = [dict(entry) for entry in raw_items]
        archive_plan: list[dict[str, Any]] = []
        planned_versions: dict[tuple[str, str], str] = {}
        plan_sources: dict[tuple[str, str], tuple[str, str | None]] = {}

        try:
            for idx, entry in enumerate(prepared_items):
                draft_folder = entry.get("draft_folder")
                if draft_folder is not None:
                    if not isinstance(draft_folder, str) or not draft_folder.strip():
                        raise LabOpsError(400, f"第 {idx + 1} 组：draft_folder 必须是非空字符串。")
                    algo_id = str(entry.get("algorithm_id") or "").strip()
                    raw_parent = entry.get("parent_id")
                    norm_parent = str(raw_parent).strip() if isinstance(raw_parent, str) and raw_parent.strip() else None
                    ver_id = str(entry.get("version_id") or "").strip()
                    if not ver_id:
                        seq_val = int(time.time() * 1000) % 100000 + idx
                        ver_id = f"{norm_parent or 'v0.1.0'}-auto.{seq_val}"
                        entry["version_id"] = ver_id
                    msg = str(entry.get("commit_message") or "").strip() or "自主探索自动冻结版本"
                    vkey = (algo_id, ver_id.lower())
                    if vkey in plan_sources:
                        if plan_sources[vkey] != (draft_folder.strip(), norm_parent):
                            raise LabOpsError(409, f"批量任务中版本号 {ver_id} 被绑定到了不同的草稿或前驱。")
                    else:
                        await self.workspace.preflight_archive_version(
                            algo_id=algo_id,
                            folder=draft_folder.strip(),
                            parent_id=norm_parent,
                            version_id=ver_id,
                            message=msg,
                        )
                        planned_versions[vkey] = ver_id
                        plan_sources[vkey] = (draft_folder.strip(), norm_parent)
                        archive_plan.append(
                            {
                                "algo_id": algo_id,
                                "folder": draft_folder.strip(),
                                "parent_id": norm_parent,
                                "version_id": ver_id,
                                "message": msg,
                            }
                        )

            await self.scheduler.validate_payload(
                prepared_items,
                allow_auto_fields=True,
                planned_versions=planned_versions,
            )
        except LabOpsError as exc:
            self._reject_without_trip(task_file, rejected_dir, stamp, exc.message)
            return

        # 3. 正式执行自动归档与原子入队；若中途发生并发冲突或异常，完整回滚本批已归档版本
        created_archives: list[tuple[str, str]] = []
        frozen_versions: list[str] = []
        try:
            for plan in archive_plan:
                archived = await self.workspace.archive_version(
                    algo_id=plan["algo_id"],
                    folder=plan["folder"],
                    parent_id=plan["parent_id"],
                    version_id=plan["version_id"],
                    expected_draft_rev=None,
                    expected_parent_rev=None,
                    message=plan["message"],
                    is_auto=True,
                )
                created_archives.append((plan["algo_id"], archived["id"]))
                frozen_versions.append(archived["id"])

            validated = await self.scheduler.validate_payload(prepared_items, allow_auto_fields=True)
            runs = await self.scheduler.enqueue_jobs(
                validated,
                is_auto=True,
                timeout_min=mode["timeout"],
                allow_numa_by_server=allow_numa,
                allow_gpu_by_server=allow_gpu,
            )
        except Exception as exc:
            for a_id, v_id in reversed(created_archives):
                try:
                    await self.workspace.rollback_archived_version(a_id, v_id)
                except Exception:
                    pass
            err_msg = exc.message if isinstance(exc, LabOpsError) else f"自动归档入队异常: {exc}"
            self._reject_without_trip(task_file, rejected_dir, stamp, err_msg)
            return

        new_submitted = mode["submitted"] + len(runs)
        now_ms = int(time.time() * 1000)
        async with self.db.transaction() as conn:
            await conn.execute(
                "UPDATE mode_config SET submitted_count = ?, updated_at = ? WHERE singleton_id = 1",
                (new_submitted, now_ms),
            )
            await conn.execute(
                "INSERT INTO mode_audit_logs (event_type, detail, related_run, created_at) VALUES ('AUTO_SUBMITTED', ?, ?, ?)",
                (
                    f"自动入队 {len(runs)} 项任务 ({', '.join(r['id'] for r in runs)})",
                    runs[0]["id"] if runs else None,
                    now_ms,
                ),
            )

        dst = processed_dir / f"{stamp}-{task_file.name}"
        task_file.replace(dst)
        write_text_lf(
            dst.with_suffix(".receipt.json"),
            json.dumps(
                {
                    "ok": True,
                    "frozen_versions": frozen_versions,
                    "run_ids": [r["id"] for r in runs],
                    "output_paths": [r["outputPath"] for r in runs],
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
        )

        if new_submitted >= mode["limit"]:
            await self.trip_to_review_mode("已达到最大自动提交次数，系统切回审阅模式。", event_type="TRIPPED_LIMIT")
        else:
            self.events.publish("mode.changed", await self.get_mode_state())

    async def _reject_and_trip(
        self,
        task_file: Path,
        rejected_dir: Path,
        stamp: int,
        reason: str,
        event_type: str = "TRIPPED_RESOURCE",
    ) -> None:
        dst = rejected_dir / f"{stamp}-{task_file.name}"
        if task_file.exists():
            task_file.replace(dst)
            write_text_lf(
                dst.with_suffix(".receipt.json"),
                json.dumps({"ok": False, "tripped": True, "reason": reason}, ensure_ascii=False, indent=2) + "\n",
            )
        await self.trip_to_review_mode(reason, event_type=event_type)

    async def simulate_auto_scenario(self, scenario: str = "normal") -> dict[str, Any]:
        """支持演示沙箱内验证自主探索模式：有效任务自动冻结入队、单任务超时熔断、请求白名单外资源熔断。"""
        if not self.settings.is_demo:
            raise LabOpsError(403, "正式工作区不支持模拟接收任务，该演练仅在演示沙箱模式下可用。")
        mode = await self.get_mode_state()
        if not mode["active"]:
            raise LabOpsError(409, "当前未开启自主探索模式。")

        if scenario == "blocked":
            state = await self.trip_to_review_mode(
                "任务请求白名单之外的资源，已切回审阅模式。",
                event_type="TRIPPED_RESOURCE",
            )
            return {"tripped": True, "message": state["last"], "mode": state}

        _, allow_numa, allow_gpu = self._whitelist_maps(mode)
        srv_row = None
        for s_id in mode["allowed"]:
            candidate = await self.db.fetch_one("SELECT * FROM servers WHERE alias = ? AND online = 1", (s_id,))
            if candidate is not None:
                srv_row = candidate
                break
        if srv_row is None:
            state = await self.trip_to_review_mode("白名单服务器不可用，已切回审阅模式。", event_type="TRIPPED_RESOURCE")
            return {"tripped": True, "message": state["last"], "mode": state}

        srv_id = srv_row["alias"]
        numa_allow = allow_numa.get(srv_id, [])
        gpu_allow = allow_gpu.get(srv_id, [])
        if not numa_allow and not gpu_allow:
            state = await self.trip_to_review_mode("任务资源超出白名单，已切回审阅模式。", event_type="TRIPPED_RESOURCE")
            return {"tripped": True, "message": state["last"], "mode": state}

        ds_rows = await self.db.fetch_all("SELECT * FROM datasets ORDER BY updated_at ASC")
        chosen_ds = None
        for d in ds_rows:
            paths = json.loads(d["server_paths_json"] or "{}")
            if any(k.lower() == srv_id.lower() for k in paths):
                chosen_ds = d
                break
        if chosen_ds is None:
            state = await self.trip_to_review_mode(
                f"白名单服务器 {srv_id} 上没有已登记路径的数据集，已切回审阅模式。",
                event_type="TRIPPED_RESOURCE",
            )
            return {"tripped": True, "message": state["last"], "mode": state}

        algo_rows = await self.db.fetch_all("SELECT * FROM algorithms ORDER BY updated_at ASC")
        if not algo_rows:
            raise LabOpsError(400, "当前没有已登记的算法。")
        algo = algo_rows[0]
        vers = await self.db.fetch_all(
            "SELECT * FROM algorithm_versions WHERE algo_id = ? ORDER BY created_at ASC",
            (algo["id"],),
        )
        parent_ver = next((v for v in reversed(vers) if not v["is_auto"]), vers[-1] if vers else None)
        if parent_ver is None:
            raise LabOpsError(400, "算法暂无已冻结基线版本。")

        next_num = await self.db.get_kv("next_run_number", 111)
        new_ver_id = f"{parent_ver['version_id']}-auto.{next_num}"
        auto_draft_folder = f"auto-explore-{next_num}"

        job_payload = {
            "algorithm_id": algo["id"],
            "version_id": new_ver_id,
            "dataset_name": chosen_ds["name"],
            "resources": {
                "server": srv_id,
                "gpu_count": 1 if gpu_allow else 0,
                "numa_count": 1 if numa_allow else 0,
            },
            "config": {"ef_search": 96, "top_k": 10},
        }
        # 先预检任务载荷，确保入队参数 100% 合法后再落盘生成草稿与归档
        await self.scheduler.validate_payload(
            job_payload,
            planned_versions={(algo["id"], new_ver_id.lower()): new_ver_id},
        )

        parent_dir = safe_workspace_path(self.workspace.root, "algos", algo["id"], "versions", parent_ver["version_id"])
        draft_dir = safe_workspace_path(self.workspace.root, "algos", algo["id"], "drafts", auto_draft_folder)
        draft_dir.mkdir(parents=True, exist_ok=True)

        for item in parent_dir.rglob("*"):
            rel = item.relative_to(parent_dir)
            if rel.parts[0].lower() in {"version.json", "commit.md", "diff.patch"}:
                continue
            target = draft_dir / rel
            if item.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            elif item.is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(item.read_bytes())
        write_text_lf(draft_dir / "auto_params.ini", f"[auto]\nparent={parent_ver['version_id']}\nstep={next_num}\n")
        write_text_lf(draft_dir / "commit.md", "自主探索参数扫描自动冻结版本\n")

        archived_ok = False
        try:
            await self.workspace.archive_version(
                algo_id=algo["id"],
                folder=auto_draft_folder,
                parent_id=parent_ver["version_id"],
                version_id=new_ver_id,
                expected_draft_rev=None,
                expected_parent_rev=None,
                message="自主探索参数扫描",
                is_auto=True,
            )
            archived_ok = True
            validated = await self.scheduler.validate_payload(job_payload)
            runs = await self.scheduler.enqueue_jobs(
                validated,
                is_auto=True,
                timeout_min=mode["timeout"],
                allow_numa_by_server=allow_numa,
                allow_gpu_by_server=allow_gpu,
            )
        except Exception:
            if archived_ok:
                await self.workspace.rollback_archived_version(algo["id"], new_ver_id)
            if draft_dir.exists():
                await asyncio.to_thread(safe_rmtree, draft_dir)
            raise

        run = runs[0]
        new_submitted = mode["submitted"] + 1
        now_ms = int(time.time() * 1000)
        async with self.db.transaction() as conn:
            await conn.execute(
                "UPDATE mode_config SET submitted_count = ?, updated_at = ? WHERE singleton_id = 1",
                (new_submitted, now_ms),
            )

        if scenario == "timeout":
            topo = json.loads(srv_row["topology_json"] or "{}")
            gpu_numa = topo.get("gpuNuma") or []
            bound_g = gpu_allow[: (1 if gpu_allow else 0)]
            if numa_allow:
                bound_n = numa_allow[:1]
            elif bound_g and bound_g[0] < len(gpu_numa):
                bound_n = [int(gpu_numa[bound_g[0]])]
            else:
                bound_n = []
            from .scheduler import format_binding_label

            async with self.db.transaction() as conn:
                await conn.execute(
                    """
                    UPDATE runs
                    SET executed_server = ?, bound_numa_ids_json = ?, bound_gpu_ids_json = ?,
                        binding_label = ?, cancel_requested = 1, stop_reason = 'timeout', started_at = ?
                    WHERE id = ?
                    """,
                    (
                        srv_id,
                        json.dumps(bound_n),
                        json.dumps(bound_g),
                        format_binding_label(bound_n, bound_g),
                        now_ms - int(mode["timeout"]) * 60_000,
                        run["id"],
                    ),
                )
            await self.scheduler._finalize_run(
                run["id"],
                state="失败",
                exit_code=124,
                error_tail="[runner] 超过自主探索单任务超时上限",
                override_elapsed_sec=float(mode["timeout"] * 60),
            )
            state = await self.trip_to_review_mode(
                "单任务已达到超时上限，系统切回审阅模式。",
                event_type="TRIPPED_TIMEOUT",
                related_run=run["id"],
            )
            return {"tripped": True, "message": state["last"], "mode": state, "version": new_ver_id, "run": run}

        if new_submitted >= mode["limit"]:
            state = await self.trip_to_review_mode(
                "已达到最大自动提交次数，系统切回审阅模式。",
                event_type="TRIPPED_LIMIT",
                related_run=run["id"],
            )
            return {"tripped": True, "message": state["last"], "mode": state, "version": new_ver_id, "run": run}

        state = await self.get_mode_state()
        self.events.publish("mode.changed", state)
        return {
            "tripped": False,
            "message": f"{new_ver_id} 已自动冻结并进入队列",
            "mode": state,
            "version": new_ver_id,
            "run": run,
        }
