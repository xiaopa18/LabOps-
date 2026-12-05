from __future__ import annotations

import json
import re
import time
from typing import Any

from ..db.connection import Database
from ..errors import LabOpsError
from ..events import EventBus
from ..seed_data import SEED_GROUPS
from .reconciler import WorkspaceManager
from .schemas import is_safe_leaf, parse_tags, validate_dataset_tree
from .workspace_fs import safe_workspace_path, write_dataset_files, write_text_lf


def _slugify_id(name: str, prefix: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9._\-]+", "-", name.strip().lower()).strip("-")
    if cleaned and is_safe_leaf(cleaned):
        return cleaned[:48]
    return f"{prefix}-{int(time.time() * 1000)}"


class CatalogManager:
    """管理研究组、算法库程序配置、数据集与实验报告元数据。"""

    def __init__(self, db: Database, workspace: WorkspaceManager, events: EventBus) -> None:
        self.db = db
        self.workspace = workspace
        self.events = events

    async def list_workspaces_and_tags(self) -> dict[str, Any]:
        ws_rows = await self.db.fetch_all("SELECT * FROM workspaces ORDER BY updated_at ASC, name ASC")
        algo_rows = await self.db.fetch_all("SELECT tags_json FROM algorithms")
        ds_rows = await self.db.fetch_all("SELECT tags_json FROM datasets")

        algo_tag_sets = [set(json.loads(r["tags_json"] or "[]")) for r in algo_rows]
        ds_tag_sets = [set(json.loads(r["tags_json"] or "[]")) for r in ds_rows]

        all_tags: list[str] = []
        seen: set[str] = set()
        for source in (
            SEED_GROUPS,
            *(json.loads(r["tags_json"] or "[]") for r in algo_rows),
            *(json.loads(r["tags_json"] or "[]") for r in ds_rows),
            *(json.loads(r["tags_json"] or "[]") for r in ws_rows),
        ):
            for t in source:
                if t and t not in seen:
                    seen.add(t)
                    all_tags.append(t)

        active_id = ""
        workspaces: list[dict[str, Any]] = []
        for row in ws_rows:
            req_tags: list[str] = json.loads(row["tags_json"] or "[]")
            req_set = set(req_tags)
            algo_cnt = sum(1 for s in algo_tag_sets if req_set.issubset(s))
            ds_cnt = sum(1 for s in ds_tag_sets if req_set.issubset(s))
            if row["is_active"]:
                active_id = row["id"]
            workspaces.append(
                {
                    "id": row["id"],
                    "name": row["name"],
                    "tags": req_tags,
                    "algorithmCount": algo_cnt,
                    "datasetCount": ds_cnt,
                }
            )
        return {"workspaces": workspaces, "activeGroup": active_id, "tags": all_tags}

    async def set_active_workspace(self, workspace_id: str) -> str:
        now = int(time.time() * 1000)
        if workspace_id:
            exists = await self.db.fetch_one("SELECT id FROM workspaces WHERE id = ?", (workspace_id,))
            if exists is None:
                raise LabOpsError(404, "找不到指定的研究组。")
        async with self.db.transaction() as conn:
            await conn.execute("UPDATE workspaces SET is_active = 0")
            if workspace_id:
                await conn.execute("UPDATE workspaces SET is_active = 1, updated_at = ? WHERE id = ?", (now, workspace_id))
        self.events.publish("catalog.updated", {"activeGroup": workspace_id})
        return workspace_id

    async def upsert_workspace(self, name: str, tags: list[str], ws_id: str | None = None) -> dict[str, Any]:
        clean_name = (name or "").strip()
        clean_tags = parse_tags(tags)
        if not clean_name or not clean_tags:
            raise LabOpsError(400, "请输入研究组名称，并至少选择一个标签。")

        dup = await self.db.fetch_one(
            "SELECT id FROM workspaces WHERE name = ? AND (? IS NULL OR id != ?)",
            (clean_name, ws_id, ws_id),
        )
        if dup is not None:
            raise LabOpsError(409, "研究组名称已存在。")

        now = int(time.time() * 1000)
        if ws_id:
            target = await self.db.fetch_one("SELECT id FROM workspaces WHERE id = ?", (ws_id,))
            if target is None:
                raise LabOpsError(404, "找不到待编辑的研究组。")
            async with self.db.transaction() as conn:
                await conn.execute(
                    "UPDATE workspaces SET name = ?, tags_json = ?, updated_at = ? WHERE id = ?",
                    (clean_name, json.dumps(clean_tags, ensure_ascii=False), now, ws_id),
                )
            final_id = ws_id
        else:
            final_id = f"workspace-{now}"
            async with self.db.transaction() as conn:
                await conn.execute(
                    "INSERT INTO workspaces (id, name, tags_json, is_active, updated_at) VALUES (?, ?, ?, 0, ?)",
                    (final_id, clean_name, json.dumps(clean_tags, ensure_ascii=False), now),
                )

        state = await self.list_workspaces_and_tags()
        self.events.publish("catalog.updated", {"workspace": final_id})
        return next(w for w in state["workspaces"] if w["id"] == final_id)

    async def list_algorithms(self) -> list[dict[str, Any]]:
        algo_rows = await self.db.fetch_all("SELECT * FROM algorithms ORDER BY id ASC")
        ver_rows = await self.db.fetch_all(
            "SELECT * FROM algorithm_versions ORDER BY created_at ASC, version_id ASC"
        )
        vers_by_algo: dict[str, list[dict[str, Any]]] = {}
        for v in ver_rows:
            vers_by_algo.setdefault(v["algo_id"], []).append(
                {
                    "id": v["version_id"],
                    "parent": v["parent_id"],
                    "date": v["date_label"],
                    "note": v["commit_summary"],
                    "message": v["commit_body"],
                    "auto": bool(v["is_auto"]),
                    "workspace": True,
                    "changedAt": v["created_at"],
                    "diffPatch": v["diff_patch_rel"],
                }
            )
        result: list[dict[str, Any]] = []
        for a in algo_rows:
            result.append(
                {
                    "id": a["id"],
                    "name": a["name"],
                    "description": a["description"],
                    "lang": a["lang"],
                    "tags": json.loads(a["tags_json"] or "[]"),
                    "path": a["rel_path"],
                    "build": a["build_cmd"],
                    "launch": a["launch_template"],
                    "versions": vers_by_algo.get(a["id"], []),
                }
            )
        return result

    async def update_program_config(
        self,
        algo_id: str,
        *,
        lang: str,
        tags: list[str] | str,
        build: str,
        launch: str,
    ) -> dict[str, Any]:
        row = await self.db.fetch_one("SELECT * FROM algorithms WHERE id = ?", (algo_id,))
        if row is None:
            raise LabOpsError(404, f"找不到算法 {algo_id}。")
        if lang not in ("C++", "Python"):
            raise LabOpsError(400, "运行语言仅支持 C++ 或 Python。")
        clean_launch = (launch or "").strip()
        if "{config_path}" not in clean_launch or "{output_path}" not in clean_launch:
            raise LabOpsError(400, "请在启动模板中声明 {config_path} 和 {output_path} 两个路径参数。")
        clean_build = "" if lang == "Python" else (build or "").strip()
        if lang == "C++" and not clean_build:
            raise LabOpsError(400, "C++ 程序必须填写编译命令。")
        clean_tags = parse_tags(tags)

        algo_dir = safe_workspace_path(self.workspace.root, "algos", algo_id)
        algo_dir.mkdir(parents=True, exist_ok=True)
        algo_json = {
            "id": algo_id,
            "name": row["name"],
            "description": row["description"],
            "lang": lang,
            "tags": clean_tags,
            "build": clean_build,
            "launch": clean_launch,
        }
        write_text_lf(algo_dir / "algo.json", json.dumps(algo_json, ensure_ascii=False, indent=2) + "\n")

        now = int(time.time() * 1000)
        async with self.db.transaction() as conn:
            await conn.execute(
                """
                UPDATE algorithms
                SET lang = ?, tags_json = ?, build_cmd = ?, launch_template = ?, updated_at = ?
                WHERE id = ?
                """,
                (lang, json.dumps(clean_tags, ensure_ascii=False), clean_build, clean_launch, now, algo_id),
            )
        self.events.publish("catalog.updated", {"algorithm": algo_id})
        algos = await self.list_algorithms()
        return next(a for a in algos if a["id"] == algo_id)

    async def list_datasets(self) -> list[dict[str, Any]]:
        rows = await self.db.fetch_all("SELECT * FROM datasets ORDER BY id ASC")
        result: list[dict[str, Any]] = []
        for r in rows:
            tree_nodes: list[dict[str, Any]] | None = None
            try:
                tree_nodes = validate_dataset_tree(r["tree_spec"])
            except LabOpsError:
                tree_nodes = None
            result.append(
                {
                    "id": r["id"],
                    "name": r["name"],
                    "type": r["data_type"],
                    "size": r["size_label"],
                    "desc": r["description"],
                    "tree": r["tree_spec"],
                    "treeNodes": tree_nodes,
                    "loading": r["loading_guide"],
                    "tags": json.loads(r["tags_json"] or "[]"),
                    "paths": json.loads(r["server_paths_json"] or "{}"),
                }
            )
        return result

    async def upsert_dataset(
        self,
        *,
        name: str,
        data_type: str,
        size: str,
        desc: str,
        tree: str,
        loading: str,
        tags: list[str] | str,
        paths: dict[str, str],
        ds_id: str | None = None,
    ) -> dict[str, Any]:
        fields = [name, data_type, size, desc, tree, loading]
        if any(not str(f or "").strip() for f in fields):
            raise LabOpsError(400, "请填写数据集名称、类型、大小、背景、目录和读取流程。")

        clean_name = name.strip()
        clean_tree = tree.strip()
        validate_dataset_tree(clean_tree)

        dup = await self.db.fetch_one(
            "SELECT id FROM datasets WHERE name = ? AND (? IS NULL OR id != ?)",
            (clean_name, ds_id, ds_id),
        )
        if dup is not None:
            raise LabOpsError(409, "数据集名称已存在。")

        if not isinstance(paths, dict):
            raise LabOpsError(400, "服务器路径需为 JSON 对象，键为服务器别名，值为绝对路径。")

        srv_rows = await self.db.fetch_all("SELECT alias FROM servers")
        known_servers = {r["alias"].lower(): r["alias"] for r in srv_rows}
        normalized_paths: dict[str, str] = {}
        for host_key, host_path in paths.items():
            exact_host = known_servers.get(str(host_key).lower())
            if not exact_host or not isinstance(host_path, str) or not host_path.startswith("/"):
                raise LabOpsError(400, "服务器路径需为 JSON 对象，键为已登记服务器别名，值为以 / 开头的绝对路径。")
            normalized_paths[exact_host] = host_path.strip()

        clean_tags = parse_tags(tags)
        now = int(time.time() * 1000)

        if ds_id:
            existing = await self.db.fetch_one("SELECT id FROM datasets WHERE id = ?", (ds_id,))
            if existing is None:
                raise LabOpsError(404, f"找不到数据集 {ds_id}。")
            final_id = ds_id
        else:
            candidate = _slugify_id(clean_name, "dataset")
            while await self.db.fetch_one("SELECT id FROM datasets WHERE id = ?", (candidate,)) is not None:
                candidate = f"{candidate}-{now % 10000}"
            final_id = candidate

        record = {
            "id": final_id,
            "name": clean_name,
            "type": data_type.strip(),
            "size": size.strip(),
            "desc": desc.strip(),
            "tree": clean_tree,
            "loading": loading.strip(),
            "tags": clean_tags,
            "paths": normalized_paths,
        }
        write_dataset_files(self.workspace.root, record)

        async with self.db.transaction() as conn:
            await conn.execute(
                """
                INSERT INTO datasets
                (id, name, data_type, size_label, description, tree_spec, loading_guide, tags_json, server_paths_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    data_type = excluded.data_type,
                    size_label = excluded.size_label,
                    description = excluded.description,
                    tree_spec = excluded.tree_spec,
                    loading_guide = excluded.loading_guide,
                    tags_json = excluded.tags_json,
                    server_paths_json = excluded.server_paths_json,
                    updated_at = excluded.updated_at
                """,
                (
                    final_id,
                    record["name"],
                    record["type"],
                    record["size"],
                    record["desc"],
                    record["tree"],
                    record["loading"],
                    json.dumps(clean_tags, ensure_ascii=False),
                    json.dumps(normalized_paths, ensure_ascii=False),
                    now,
                ),
            )

        self.events.publish("catalog.updated", {"dataset": final_id})
        datasets = await self.list_datasets()
        return next(d for d in datasets if d["id"] == final_id)

    async def list_reports(self) -> list[dict[str, Any]]:
        rows = await self.db.fetch_all("SELECT * FROM reports ORDER BY mtime_ms DESC, rel_path ASC")
        return [
            {
                "path": r["rel_path"],
                "name": r["name"],
                "tags": json.loads(r["tags_json"] or "[]"),
                "desc": r["summary"],
                "body": r["body_md"],
                "runs": json.loads(r["run_ids_json"] or "[]"),
                "date": r["date_label"],
            }
            for r in rows
        ]
