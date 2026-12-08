from __future__ import annotations

import asyncio
import json
import time
from typing import Any

from watchfiles import awatch

from ..config import LabOpsSettings
from ..db.connection import Database
from ..demo.seeder import seed_demo_sandbox
from ..errors import LabOpsError
from ..events import EventBus
from ..protocol_template import AGENT_PROTOCOL_EN_MD, AGENT_PROTOCOL_MD
from .schemas import is_safe_leaf, is_valid_version_id, parse_tags
from .workspace_fs import (
    archive_draft_to_version,
    parse_dataset_files,
    parse_report_markdown,
    read_small_text,
    safe_rmtree,
    safe_workspace_path,
    scan_code_tree,
    sha256_bytes,
    write_text_lf,
)


class WorkspaceManager:
    """管理工作区物理文件与 SQLite 索引的双向同步、草稿发现及版本归档。"""

    def __init__(self, settings: LabOpsSettings, db: Database, events: EventBus) -> None:
        self.settings = settings
        self.root = settings.workspace_root
        self.db = db
        self.events = events
        self._scan_lock = asyncio.Lock()
        self._archive_locks: dict[str, asyncio.Lock] = {}
        self._cached_code_drafts: list[dict[str, Any]] = []
        self._cached_task_drafts: list[dict[str, Any]] = []
        self.last_scanned_at: int = 0
        self._bg_tasks: list[asyncio.Task[Any]] = []

    def _algo_lock(self, algo_id: str) -> asyncio.Lock:
        if algo_id not in self._archive_locks:
            self._archive_locks[algo_id] = asyncio.Lock()
        return self._archive_locks[algo_id]

    async def initialize(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        for sub in ("algos", "datasets", "tasks/drafts", "tasks/auto_inbox", "runs", "reports"):
            (self.root / sub).mkdir(parents=True, exist_ok=True)

        protocol_path = self.root / "AGENT_PROTOCOL.md"
        if not protocol_path.exists():
            write_text_lf(protocol_path, AGENT_PROTOCOL_MD)
        protocol_en_path = self.root / "AGENT_PROTOCOL.en.md"
        if not protocol_en_path.exists():
            write_text_lf(protocol_en_path, AGENT_PROTOCOL_EN_MD)

        # 仅在独立演示沙箱 (demo_workspace/) 首次初始化时写入模拟演示数据，正式环境保持纯净空白起步
        if self.settings.is_demo:
            seeded = await self.db.get_kv("demo_seeded_v1", False)
            has_any_algo = any((self.root / "algos").iterdir())
            if not seeded and not has_any_algo:
                await seed_demo_sandbox(self.root, self.db)
                await self.db.set_kv("demo_seeded_v1", True)

        await self.scan_and_reconcile()

    async def start_background_watchers(self) -> None:
        self._bg_tasks.append(asyncio.create_task(self._periodic_scan_loop(), name="workspace-periodic-scan"))
        self._bg_tasks.append(asyncio.create_task(self._fs_watch_loop(), name="workspace-fs-watch"))

    async def stop_background_watchers(self) -> None:
        for task in self._bg_tasks:
            task.cancel()
        if self._bg_tasks:
            await asyncio.gather(*self._bg_tasks, return_exceptions=True)
        self._bg_tasks.clear()

    async def _periodic_scan_loop(self) -> None:
        while True:
            await asyncio.sleep(self.settings.scan_interval_sec)
            try:
                await self.scan_and_reconcile()
            except Exception:
                pass

    async def _fs_watch_loop(self) -> None:
        watch_targets = [
            self.root / "algos",
            self.root / "datasets",
            self.root / "tasks",
            self.root / "reports",
        ]
        while True:
            try:
                async for changes in awatch(*watch_targets, debounce=400, step=150):
                    relevant = any(".labops" not in str(path) and ".archive-" not in str(path) for _, path in changes)
                    if relevant:
                        await self.scan_and_reconcile()
                        self.events.publish("inbox.updated", {"scannedAt": self.last_scanned_at})
            except asyncio.CancelledError:
                raise
            except Exception:
                await asyncio.sleep(2.0)

    async def scan_and_reconcile(self) -> dict[str, Any]:
        """扫描工作区目录，同步 SQLite 索引并刷新代码草稿与任务草稿。"""
        async with self._scan_lock:
            now = int(time.time() * 1000)

            algos_root = self.root / "algos"
            disk_algos: list[dict[str, Any]] = []
            disk_versions: list[dict[str, Any]] = []
            code_drafts: list[dict[str, Any]] = []

            if algos_root.is_dir():
                for entry in sorted(algos_root.iterdir(), key=lambda p: p.name):
                    if not entry.is_dir() or not is_safe_leaf(entry.name) or entry.name.startswith("."):
                        continue
                    algo_id = entry.name
                    algo_json_path = entry / "algo.json"
                    meta: dict[str, Any] = {}
                    raw_meta = read_small_text(algo_json_path)
                    if raw_meta:
                        try:
                            meta = json.loads(raw_meta)
                        except json.JSONDecodeError:
                            meta = {}
                    lang = meta.get("lang") if meta.get("lang") in ("C++", "Python") else "Python"
                    default_launch = (
                        "python3 main.py {config_path} {output_path}"
                        if lang == "Python"
                        else "./build/main {config_path} {output_path}"
                    )
                    algo_record = {
                        "id": algo_id,
                        "name": str(meta.get("name") or algo_id),
                        "description": str(meta.get("description") or ""),
                        "lang": lang,
                        "tags": parse_tags(meta.get("tags") or []),
                        "rel_path": f"algos/{algo_id}/",
                        "build_cmd": "" if lang == "Python" else str(meta.get("build") or ""),
                        "launch_template": str(meta.get("launch") or default_launch),
                    }
                    disk_algos.append(algo_record)

                    versions_dir = entry / "versions"
                    accepted_sources: set[str] = set()
                    if versions_dir.is_dir():
                        ver_items: list[dict[str, Any]] = []
                        for ver_entry in versions_dir.iterdir():
                            if not ver_entry.is_dir() or not is_valid_version_id(ver_entry.name) or ver_entry.name.startswith("."):
                                continue
                            try:
                                tree = scan_code_tree(ver_entry)
                            except LabOpsError:
                                continue
                            vmeta_raw = read_small_text(ver_entry / "version.json")
                            vmeta: dict[str, Any] = {}
                            if vmeta_raw:
                                try:
                                    vmeta = json.loads(vmeta_raw)
                                except json.JSONDecodeError:
                                    vmeta = {}
                            commit_msg = read_small_text(ver_entry / "commit.md").strip()
                            st = ver_entry.stat()
                            created_at = (
                                int(vmeta.get("created_at"))
                                if isinstance(vmeta.get("created_at"), (int, float))
                                else int(st.st_mtime * 1000)
                            )
                            date_label = (
                                str(vmeta.get("date"))
                                if isinstance(vmeta.get("date"), str) and vmeta.get("date")
                                else time.strftime("%m/%d", time.localtime(created_at / 1000))
                            )
                            raw_parent = vmeta.get("parent_id")
                            parent_id = raw_parent if is_valid_version_id(raw_parent) and raw_parent != ver_entry.name else None
                            src = vmeta.get("source") if isinstance(vmeta.get("source"), dict) else None
                            src_folder = src.get("folder") if src else None
                            src_rev = src.get("revision") if src else None
                            if src_folder and src_rev:
                                accepted_sources.add(f"{src_folder}/{src_rev}")
                            patch_path = ver_entry / "diff.patch"
                            ver_items.append(
                                {
                                    "algo_id": algo_id,
                                    "version_id": ver_entry.name,
                                    "parent_id": parent_id,
                                    "date_label": date_label,
                                    "is_auto": 1 if vmeta.get("auto") is True else 0,
                                    "commit_summary": (commit_msg.splitlines()[0] if commit_msg else "已登记版本"),
                                    "commit_body": commit_msg or "已登记版本",
                                    "source_folder": src_folder,
                                    "source_revision": src_rev,
                                    "tree_revision": tree["revision"],
                                    "diff_patch_rel": (
                                        f"algos/{algo_id}/versions/{ver_entry.name}/diff.patch"
                                        if patch_path.is_file()
                                        else None
                                    ),
                                    "created_at": created_at,
                                }
                            )
                        ver_items.sort(key=lambda item: (item["created_at"], item["version_id"]))
                        disk_versions.extend(ver_items)

                    drafts_dir = entry / "drafts"
                    if drafts_dir.is_dir():
                        for d_entry in drafts_dir.iterdir():
                            if not d_entry.is_dir() or not is_safe_leaf(d_entry.name) or d_entry.name.startswith("."):
                                continue
                            try:
                                d_tree = scan_code_tree(d_entry)
                            except LabOpsError:
                                continue
                            if not d_tree["files"] or f"{d_entry.name}/{d_tree['revision']}" in accepted_sources:
                                continue
                            summary = read_small_text(d_entry / "commit.md").strip()
                            code_drafts.append(
                                {
                                    "id": f"folder:{algo_id}/{d_entry.name}",
                                    "type": "version",
                                    "algo": algo_id,
                                    "folder": d_entry.name,
                                    "title": d_entry.name,
                                    "file": f"algos/{algo_id}/drafts/{d_entry.name}/",
                                    "revision": d_tree["revision"],
                                    "fileCount": len(d_tree["files"]),
                                    "changedAt": d_tree["changedAt"],
                                    "when": time.strftime("%m-%d %H:%M", time.localtime(d_tree["changedAt"] / 1000)),
                                    "summary": summary,
                                    "tags": algo_record["tags"],
                                    "workspace": True,
                                }
                            )

            code_drafts.sort(key=lambda d: (-d["changedAt"], d["file"]))

            datasets_root = self.root / "datasets"
            disk_datasets: list[dict[str, Any]] = []
            if datasets_root.is_dir():
                for ds_entry in sorted(datasets_root.iterdir(), key=lambda p: p.name):
                    if not ds_entry.is_dir() or not is_safe_leaf(ds_entry.name) or ds_entry.name.startswith("."):
                        continue
                    parsed_ds = parse_dataset_files(ds_entry)
                    if parsed_ds:
                        disk_datasets.append(parsed_ds)

            reports_root = self.root / "reports"
            disk_reports: list[dict[str, Any]] = []
            if reports_root.is_dir():
                for md_file in sorted(reports_root.rglob("*.md")):
                    if any(part.startswith(".") for part in md_file.relative_to(reports_root).parts):
                        continue
                    rep = parse_report_markdown(self.root, md_file)
                    if rep:
                        disk_reports.append(rep)

            task_drafts_dir = self.root / "tasks" / "drafts"
            task_drafts: list[dict[str, Any]] = []
            if task_drafts_dir.is_dir():
                for tf in sorted(task_drafts_dir.glob("*.json")):
                    if tf.name.startswith("."):
                        continue
                    try:
                        raw_bytes = tf.read_bytes()
                        st = tf.stat()
                    except OSError:
                        continue
                    if len(raw_bytes) > 256 * 1024:
                        continue
                    rev = sha256_bytes(raw_bytes)
                    try:
                        payload = json.loads(raw_bytes.decode("utf-8").lstrip("\ufeff"))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        payload = None

                    items = payload if isinstance(payload, list) else ([payload] if isinstance(payload, dict) else [])
                    first = items[0] if items and isinstance(items[0], dict) else {}
                    algo_id = str(first.get("algorithm_id") or "")
                    version_id = str(first.get("version_id") or "")
                    dataset_name = str(first.get("dataset_name") or "")
                    res = first.get("resources") if isinstance(first.get("resources"), dict) else {}
                    server = str(res.get("server") or "—")
                    gpu_count = res.get("gpu_count", 0) if isinstance(res.get("gpu_count"), int) else 0
                    numa_count = res.get("numa_count")
                    if not isinstance(numa_count, int):
                        numa_ids = res.get("numa_ids")
                        if isinstance(numa_ids, list):
                            numa_count = len(numa_ids)
                        elif isinstance(res.get("exclusive_numa"), bool):
                            numa_count = 1 if res.get("exclusive_numa") else 0
                        else:
                            numa_count = 0

                    task_drafts.append(
                        {
                            "id": f"task:{tf.name}",
                            "type": "task",
                            "filename": tf.name,
                            "title": tf.stem,
                            "file": f"tasks/drafts/{tf.name}",
                            "revision": rev,
                            "algo": algo_id,
                            "version": version_id,
                            "dataset_name": dataset_name,
                            "server": server,
                            "gpu": gpu_count,
                            "numaCount": numa_count,
                            "batchCount": max(1, len(items)),
                            "payload": payload,
                            "rawText": raw_bytes.decode("utf-8", errors="replace"),
                            "parseError": payload is None,
                            "changedAt": int(st.st_mtime * 1000),
                            "when": time.strftime("%m-%d %H:%M", time.localtime(st.st_mtime)),
                            "workspace": True,
                        }
                    )
            task_drafts.sort(key=lambda d: (-d["changedAt"], d["file"]))

            async with self.db.transaction() as conn:
                for algo in disk_algos:
                    existing = await self.db.fetch_one("SELECT id FROM algorithms WHERE id = ?", (algo["id"],))
                    if existing is None:
                        await conn.execute(
                            """
                            INSERT INTO algorithms
                            (id, name, description, lang, tags_json, rel_path, build_cmd, launch_template, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                algo["id"],
                                algo["name"],
                                algo["description"],
                                algo["lang"],
                                json.dumps(algo["tags"], ensure_ascii=False),
                                algo["rel_path"],
                                algo["build_cmd"],
                                algo["launch_template"],
                                now,
                            ),
                        )

                for algo in disk_algos:
                    algo_vers = [v for v in disk_versions if v["algo_id"] == algo["id"]]
                    disk_ver_ids = {v["version_id"].lower() for v in algo_vers}
                    db_vers = await self.db.fetch_all(
                        "SELECT version_id FROM algorithm_versions WHERE algo_id = ?", (algo["id"],)
                    )
                    for db_v in db_vers:
                        if db_v["version_id"].lower() not in disk_ver_ids:
                            await conn.execute(
                                "DELETE FROM algorithm_versions WHERE algo_id = ? AND version_id = ?",
                                (algo["id"], db_v["version_id"]),
                            )
                    for v in algo_vers:
                        await conn.execute(
                            """
                            INSERT INTO algorithm_versions
                            (algo_id, version_id, parent_id, date_label, is_auto, commit_summary, commit_body,
                             source_folder, source_revision, tree_revision, diff_patch_rel, created_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(algo_id, version_id) DO UPDATE SET
                                parent_id = excluded.parent_id,
                                date_label = excluded.date_label,
                                is_auto = excluded.is_auto,
                                commit_summary = excluded.commit_summary,
                                commit_body = excluded.commit_body,
                                source_folder = COALESCE(excluded.source_folder, algorithm_versions.source_folder),
                                source_revision = COALESCE(excluded.source_revision, algorithm_versions.source_revision),
                                tree_revision = excluded.tree_revision,
                                diff_patch_rel = excluded.diff_patch_rel
                            """,
                            (
                                v["algo_id"],
                                v["version_id"],
                                v["parent_id"],
                                v["date_label"],
                                v["is_auto"],
                                v["commit_summary"],
                                v["commit_body"],
                                v["source_folder"],
                                v["source_revision"],
                                v["tree_revision"],
                                v["diff_patch_rel"],
                                v["created_at"],
                            ),
                        )

                for ds in disk_datasets:
                    existing_ds = await self.db.fetch_one(
                        "SELECT id FROM datasets WHERE id = ? OR name = ?", (ds["id"], ds["name"])
                    )
                    if existing_ds is None:
                        await conn.execute(
                            """
                            INSERT INTO datasets
                            (id, name, data_type, size_label, description, tree_spec, loading_guide, tags_json, server_paths_json, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                ds["id"],
                                ds["name"],
                                ds["type"],
                                ds["size"],
                                ds["desc"],
                                ds["tree"],
                                ds["loading"],
                                json.dumps(ds["tags"], ensure_ascii=False),
                                json.dumps(ds["paths"], ensure_ascii=False),
                                now,
                            ),
                        )

                await conn.execute("DELETE FROM reports")
                for rep in disk_reports:
                    await conn.execute(
                        """
                        INSERT INTO reports
                        (rel_path, name, tags_json, summary, body_md, run_ids_json, date_label, mtime_ms, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            rep["path"],
                            rep["name"],
                            json.dumps(rep["tags"], ensure_ascii=False),
                            rep["desc"],
                            rep["body"],
                            json.dumps(rep["runs"], ensure_ascii=False),
                            rep["date"],
                            rep["mtime_ms"],
                            now,
                        ),
                    )

            algo_tags_map = {
                row["id"]: json.loads(row["tags_json"])
                for row in await self.db.fetch_all("SELECT id, tags_json FROM algorithms")
            }
            ds_by_name = {
                row["name"]: {"id": row["id"], "tags": json.loads(row["tags_json"])}
                for row in await self.db.fetch_all("SELECT id, name, tags_json FROM datasets")
            }
            for td in task_drafts:
                ds_info = ds_by_name.get(td["dataset_name"])
                td["dataset"] = ds_info["id"] if ds_info else td["dataset_name"]
                td["tags"] = algo_tags_map.get(td["algo"], [])

            self._cached_code_drafts = code_drafts
            self._cached_task_drafts = task_drafts
            self.last_scanned_at = now
            return await self.get_workspace_snapshot()

    async def get_inbox_items(self) -> list[dict[str, Any]]:
        dismissed = {
            row["draft_key"]: row["revision"]
            for row in await self.db.fetch_all("SELECT draft_key, revision FROM dismissed_drafts")
        }
        algo_tags_map = {
            row["id"]: json.loads(row["tags_json"])
            for row in await self.db.fetch_all("SELECT id, tags_json FROM algorithms")
        }
        items: list[dict[str, Any]] = []
        for cd in self._cached_code_drafts:
            if dismissed.get(cd["id"]) == cd["revision"]:
                continue
            item = dict(cd)
            item["tags"] = algo_tags_map.get(cd["algo"], cd.get("tags", []))
            items.append(item)
        for td in self._cached_task_drafts:
            if dismissed.get(td["id"]) == td["revision"]:
                continue
            item = dict(td)
            item["tags"] = algo_tags_map.get(td["algo"], td.get("tags", []))
            items.append(item)
        items.sort(key=lambda x: (-x["changedAt"], x["file"]))
        return items

    async def get_workspace_snapshot(self) -> dict[str, Any]:
        dismissed = {
            row["draft_key"]: row["revision"]
            for row in await self.db.fetch_all("SELECT draft_key, revision FROM dismissed_drafts")
        }
        ver_rows = await self.db.fetch_all(
            """
            SELECT algo_id, version_id, parent_id, date_label, is_auto,
                   commit_summary, commit_body, source_folder, source_revision, created_at
            FROM algorithm_versions
            ORDER BY created_at ASC, version_id ASC
            """
        )
        versions = [
            {
                "algo": r["algo_id"],
                "id": r["version_id"],
                "parent": r["parent_id"],
                "date": r["date_label"],
                "note": r["commit_summary"],
                "message": r["commit_body"],
                "auto": bool(r["is_auto"]),
                "workspace": True,
                "source": (
                    {"folder": r["source_folder"], "revision": r["source_revision"]}
                    if r["source_folder"] and r["source_revision"]
                    else None
                ),
                "changedAt": r["created_at"],
            }
            for r in ver_rows
        ]
        drafts = [d for d in self._cached_code_drafts if dismissed.get(d["id"]) != d["revision"]]
        task_drafts = [d for d in self._cached_task_drafts if dismissed.get(d["id"]) != d["revision"]]
        return {
            "versions": versions,
            "drafts": drafts,
            "taskDrafts": task_drafts,
            "scannedAt": self.last_scanned_at or int(time.time() * 1000),
        }

    async def reject_draft(self, draft_id: str, revision: str) -> None:
        now = int(time.time() * 1000)
        async with self.db.transaction() as conn:
            await conn.execute(
                """
                INSERT INTO dismissed_drafts (draft_key, revision, dismissed_at)
                VALUES (?, ?, ?)
                ON CONFLICT(draft_key) DO UPDATE SET revision = excluded.revision, dismissed_at = excluded.dismissed_at
                """,
                (draft_id, revision, now),
            )
        self.events.publish("inbox.updated", {"rejected": draft_id})

    async def consume_task_draft(self, draft_id: str) -> None:
        if not draft_id.startswith("task:"):
            return
        filename = draft_id.split("task:", 1)[1]
        if not is_safe_leaf(filename):
            return
        src = safe_workspace_path(self.root, "tasks", "drafts", filename)
        if src.is_file():
            submitted_dir = safe_workspace_path(self.root, "tasks", "drafts", ".submitted")
            submitted_dir.mkdir(parents=True, exist_ok=True)
            dst = submitted_dir / f"{int(time.time())}-{filename}"
            src.replace(dst)
        await self.scan_and_reconcile()
        self.events.publish("inbox.updated", {"consumed": draft_id})

    async def preflight_archive_version(
        self,
        *,
        algo_id: str,
        folder: str,
        parent_id: str | None,
        version_id: str,
        message: str = "",
    ) -> None:
        """在不写入磁盘与数据库的前提下，完整预校验草稿目录、前驱版本与目标版本号是否可合法归档。"""
        algo_row = await self.db.fetch_one("SELECT id FROM algorithms WHERE id = ?", (algo_id,))
        if algo_row is None:
            raise LabOpsError(404, f"找不到已登记算法 {algo_id}。")

        normalized_parent = parent_id.strip() if isinstance(parent_id, str) and parent_id.strip() else None
        if not is_safe_leaf(algo_id) or not is_safe_leaf(folder) or not is_valid_version_id(version_id):
            raise LabOpsError(400, "请检查算法标识、草稿目录和新版本号。")
        if normalized_parent is not None and not is_valid_version_id(normalized_parent):
            raise LabOpsError(400, "前驱版本号格式无效。")
        if len(message) > 12_000:
            raise LabOpsError(400, "提交说明最多 12000 字。")

        draft_dir = safe_workspace_path(self.root, "algos", algo_id, "drafts", folder)
        if not draft_dir.is_dir():
            raise LabOpsError(409, "草稿目录已移走或变更，请刷新收件箱。")
        draft_tree = await asyncio.to_thread(scan_code_tree, draft_dir)
        if not draft_tree["files"]:
            raise LabOpsError(409, "草稿目录中没有可归档的代码文件。")

        if normalized_parent:
            parent_dir = safe_workspace_path(self.root, "algos", algo_id, "versions", normalized_parent)
            if not parent_dir.is_dir():
                raise LabOpsError(409, "前驱版本目录不存在，请刷新收件箱。")

        versions_root = safe_workspace_path(self.root, "algos", algo_id, "versions")
        if versions_root.is_dir():
            existing_names = {entry.name.lower() for entry in versions_root.iterdir() if entry.is_dir()}
            if version_id.lower() in existing_names:
                raise LabOpsError(409, "此算法已经有该版本号，请填写新版本号。")
        existing_db = await self.db.fetch_one(
            "SELECT version_id FROM algorithm_versions WHERE algo_id = ? AND version_id = ?",
            (algo_id, version_id),
        )
        if existing_db is not None:
            raise LabOpsError(409, "此算法已经有该版本号，请填写新版本号。")

    async def rollback_archived_version(self, algo_id: str, version_id: str) -> None:
        """回滚并清理尚未完成入队事务的新建自动归档版本目录与索引。"""
        async with self._algo_lock(algo_id):
            ver_dir = safe_workspace_path(self.root, "algos", algo_id, "versions", version_id)
            if ver_dir.exists():
                await asyncio.to_thread(safe_rmtree, ver_dir)
            async with self.db.transaction() as conn:
                await conn.execute(
                    "DELETE FROM algorithm_versions WHERE algo_id = ? AND version_id = ?",
                    (algo_id, version_id),
                )
        await self.scan_and_reconcile()
        self.events.publish("inbox.updated", {"rolledBackVersion": version_id, "algo": algo_id})

    async def archive_version(
        self,
        *,
        algo_id: str,
        folder: str,
        parent_id: str | None,
        version_id: str,
        expected_draft_rev: str | None,
        expected_parent_rev: str | None,
        message: str,
        is_auto: bool = False,
    ) -> dict[str, Any]:
        algo_row = await self.db.fetch_one("SELECT id FROM algorithms WHERE id = ?", (algo_id,))
        if algo_row is None:
            raise LabOpsError(404, f"找不到已登记算法 {algo_id}。")

        normalized_parent = parent_id.strip() if isinstance(parent_id, str) and parent_id.strip() else None
        normalized_parent_rev = expected_parent_rev if normalized_parent else None

        async with self._algo_lock(algo_id):
            result = await asyncio.to_thread(
                archive_draft_to_version,
                self.root,
                algo_id=algo_id,
                draft_folder=folder,
                parent_id=normalized_parent,
                version_id=version_id,
                expected_draft_rev=expected_draft_rev,
                expected_parent_rev=normalized_parent_rev,
                message=message,
                is_auto=is_auto,
            )
            async with self.db.transaction() as conn:
                await conn.execute(
                    """
                    INSERT INTO algorithm_versions
                    (algo_id, version_id, parent_id, date_label, is_auto, commit_summary, commit_body,
                     source_folder, source_revision, tree_revision, diff_patch_rel, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        algo_id,
                        result["id"],
                        result["parent"],
                        result["date"],
                        1 if result["auto"] else 0,
                        result["note"],
                        result["message"],
                        result["source_folder"],
                        result["source_revision"],
                        result["tree_revision"],
                        result["diff_patch_rel"],
                        result["created_at"],
                    ),
                )
        await self.scan_and_reconcile()
        self.events.publish("inbox.updated", {"archivedVersion": result["id"], "algo": algo_id})
        return result
