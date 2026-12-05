from __future__ import annotations

import json
import time
from pathlib import Path

from ..db.connection import Database
from ..domain.workspace_fs import (
    generate_unified_patch,
    set_readonly,
    write_dataset_files,
    write_report_markdown,
    write_text_lf,
)
from .seed_data import (
    SEED_ALGORITHMS,
    SEED_DATASETS,
    SEED_GROUPS,
    SEED_REPORTS,
    SEED_RUNS,
    SEED_SERVERS,
    SEED_TASK_DRAFTS,
    build_seed_csv,
    mutate_seed_files,
)


async def seed_demo_sandbox(demo_root: Path, db: Database) -> None:
    """将完整演示数据集、算法演化树、待审草稿、模拟节点与历史运行写入独立的 demo_workspace/。"""
    now = int(time.time() * 1000)
    base_ts = now - 86_400_000 * 10
    step_idx = 0

    for algo in SEED_ALGORITHMS:
        algo_dir = demo_root / "algos" / algo["id"]
        (algo_dir / "drafts").mkdir(parents=True, exist_ok=True)
        (algo_dir / "versions").mkdir(parents=True, exist_ok=True)
        algo_meta = {
            "id": algo["id"],
            "name": algo["name"],
            "description": algo["description"],
            "lang": algo["lang"],
            "tags": algo["tags"],
            "build": algo["build"],
            "launch": algo["launch"],
        }
        write_text_lf(algo_dir / "algo.json", json.dumps(algo_meta, ensure_ascii=False, indent=2) + "\n")

        snapshots_by_ver: dict[str, dict[str, str]] = {}
        for ver in algo["versions"]:
            step_idx += 1
            parent_id = ver["parent"]
            base_files = snapshots_by_ver[parent_id] if parent_id else dict(algo["root_files"])
            ver_files = mutate_seed_files(base_files, ver["id"]) if parent_id else base_files
            snapshots_by_ver[ver["id"]] = ver_files

            ver_dir = algo_dir / "versions" / ver["id"]
            ver_dir.mkdir(parents=True, exist_ok=True)
            for rel_name, content in ver_files.items():
                write_text_lf(ver_dir.joinpath(*rel_name.split("/")), content)

            parent_dir = (algo_dir / "versions" / parent_id) if parent_id else None
            patch_text = generate_unified_patch(parent_dir, ver_dir, parent_id or "empty", ver["id"])
            created_at = base_ts + step_idx * 3600_000
            ver_json = {
                "id": ver["id"],
                "parent_id": parent_id,
                "date": ver["date"],
                "auto": bool(ver.get("auto")),
                "created_at": created_at,
            }
            write_text_lf(ver_dir / "version.json", json.dumps(ver_json, ensure_ascii=False, indent=2) + "\n")
            write_text_lf(ver_dir / "commit.md", ver["note"] + "\n")
            write_text_lf(ver_dir / "diff.patch", patch_text)
            for rel_name in ver_files:
                set_readonly(ver_dir.joinpath(*rel_name.split("/")))
            for meta_file in ("version.json", "commit.md", "diff.patch"):
                set_readonly(ver_dir / meta_file)

        for draft in algo["drafts"]:
            draft_dir = algo_dir / "drafts" / draft["folder"]
            draft_files = mutate_seed_files(snapshots_by_ver[draft["parent"]], draft["key"])
            for rel_name, content in draft_files.items():
                write_text_lf(draft_dir.joinpath(*rel_name.split("/")), content)
            write_text_lf(draft_dir / "commit.md", draft["summary"] + "\n")

    for ds in SEED_DATASETS:
        write_dataset_files(demo_root, ds)

    for td in SEED_TASK_DRAFTS:
        write_text_lf(
            demo_root / "tasks" / "drafts" / td["filename"],
            json.dumps(td["payload"], ensure_ascii=False, indent=2) + "\n",
        )

    for rep in SEED_REPORTS:
        write_report_markdown(demo_root, rep)

    async with db.transaction() as conn:
        for tag in SEED_GROUPS:
            await conn.execute(
                "INSERT OR IGNORE INTO workspaces (id, name, tags_json, is_active, updated_at) VALUES (?, ?, ?, 0, ?)",
                (tag, tag, json.dumps([tag], ensure_ascii=False), now),
            )
        for srv in SEED_SERVERS:
            await conn.execute(
                """
                INSERT OR IGNORE INTO servers
                (alias, title, host_cmd, online, is_mock, probe_interval_sec, topology_json, last_probe_at, created_at)
                VALUES (?, ?, ?, ?, 1, 30, ?, ?, ?)
                """,
                (
                    srv["id"],
                    srv["title"],
                    srv["host"],
                    1 if srv["ready"] else 0,
                    json.dumps(srv["topology"], ensure_ascii=False),
                    now if srv["ready"] else None,
                    now,
                ),
            )
        for algo in SEED_ALGORITHMS:
            await conn.execute(
                """
                INSERT OR IGNORE INTO algorithms
                (id, name, description, lang, tags_json, rel_path, build_cmd, launch_template, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    algo["id"],
                    algo["name"],
                    algo["description"],
                    algo["lang"],
                    json.dumps(algo["tags"], ensure_ascii=False),
                    f"algos/{algo['id']}/",
                    algo["build"],
                    algo["launch"],
                    now,
                ),
            )
        for ds in SEED_DATASETS:
            await conn.execute(
                """
                INSERT OR IGNORE INTO datasets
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

        for idx, run in enumerate(SEED_RUNS):
            run_dir = demo_root / "runs" / run["id"]
            out_dir = run_dir / "output"
            out_dir.mkdir(parents=True, exist_ok=True)
            output_rel = f"runs/{run['id']}/output/"
            write_text_lf(run_dir / "config.json", json.dumps(run["config"], ensure_ascii=False, indent=2) + "\n")
            run_meta = {
                "run_id": run["id"],
                "algorithm_id": run["algo_id"],
                "version_id": run["version_id"],
                "server": run["executed_server"],
                "target_server": run["target_server"],
                "dataset_id": run["dataset_id"],
                "dataset_name": run["dataset_name"],
                "dataset_path": run["dataset_server_path"],
                "output_path": output_rel,
                "requested_numa_count": run["req_numa_count"],
                "numa_ids": run["bound_numa_ids"],
                "gpu_ids": run["bound_gpu_ids"],
                "binding": run["binding_label"],
                "elapsed": run["elapsed_label"],
                "exit_code": run["exit_code"],
                "status": run["state"],
                "date": run["date_label"],
            }
            write_text_lf(run_dir / "run_meta.json", json.dumps(run_meta, ensure_ascii=False, indent=2) + "\n")
            if run.get("error_tail"):
                write_text_lf(run_dir / "error.log", run["error_tail"] + "\n")
            if run.get("metrics") is not None:
                metrics_doc = {"summary": run["metrics"], "artifacts": run.get("artifacts") or {}}
                write_text_lf(out_dir / "metrics.json", json.dumps(metrics_doc, ensure_ascii=False, indent=2) + "\n")
                csv_text = build_seed_csv(run.get("csv_kind", ""), run["metrics"])
                write_text_lf(out_dir / "result.csv", csv_text)

            created_ts = now - (len(SEED_RUNS) - idx) * 7200_000
            await conn.execute(
                """
                INSERT OR IGNORE INTO runs
                (id, algo_id, version_id, dataset_id, dataset_name, dataset_server_path,
                 target_server, executed_server, state, is_auto, req_gpu_count, req_numa_count,
                 bound_numa_ids_json, bound_gpu_ids_json, binding_label, config_json,
                 output_path, metrics_json, artifacts_json, exit_code, elapsed_sec, elapsed_label,
                 date_label, error_tail, created_at, started_at, finished_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run["id"],
                    run["algo_id"],
                    run["version_id"],
                    run["dataset_id"],
                    run["dataset_name"],
                    run["dataset_server_path"],
                    run["target_server"],
                    run["executed_server"],
                    run["state"],
                    run["req_gpu_count"],
                    run["req_numa_count"],
                    json.dumps(run["bound_numa_ids"]),
                    json.dumps(run["bound_gpu_ids"]),
                    run["binding_label"],
                    json.dumps(run["config"], ensure_ascii=False),
                    output_rel,
                    json.dumps(run["metrics"], ensure_ascii=False) if run.get("metrics") is not None else None,
                    json.dumps(run.get("artifacts") or {}, ensure_ascii=False) if run.get("artifacts") is not None else None,
                    run["exit_code"],
                    run["elapsed_sec"],
                    run["elapsed_label"],
                    run["date_label"],
                    run.get("error_tail"),
                    created_ts,
                    created_ts + 1000,
                    created_ts + int(run["elapsed_sec"] * 1000),
                ),
            )

        demo_queues = [
            (
                "RUN-108", "vector-hnsw", "v0.4.1", "deep10m", "DEEP10M", "/data/bench/deep10m",
                "gpu-a100-01", "gpu-a100-01", "运行中", 1, 1, None, [0], [0], "NUMA 0 / GPU 0",
                {"ef_search": 96, "top_k": 10}, "02m 16s",
            ),
            (
                "RUN-109", "query-optimizer", "v1.2.0", "job", "JOB / IMDb", "/mnt/datasets/job",
                "cpu-numa-02", None, "排队中", 0, 1, None, [], [], "等待 1 个 NUMA 节点（可用 1）",
                {"limit": 113}, "",
            ),
            (
                "RUN-110", "vector-hnsw", "v0.4.1", "sift1m", "SIFT1M", "/data/bench/sift1m",
                "gpu-a100-01", None, "排队中", 2, 0, None, [], [], "等待 2 块 GPU（可用 0）",
                {"ef_search": 128, "top_k": 10}, "",
            ),
        ]
        for q_idx, q in enumerate(demo_queues):
            await conn.execute(
                """
                INSERT OR IGNORE INTO runs
                (id, algo_id, version_id, dataset_id, dataset_name, dataset_server_path,
                 target_server, executed_server, state, is_auto, req_gpu_count, req_numa_count,
                 req_numa_ids_json, bound_numa_ids_json, bound_gpu_ids_json, binding_label,
                 config_json, output_path, elapsed_label, created_at, started_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    q[0], q[1], q[2], q[3], q[4], q[5],
                    q[6], q[7], q[8], q[9], q[10],
                    json.dumps(q[11]) if q[11] is not None else None,
                    json.dumps(q[12]),
                    json.dumps(q[13]),
                    q[14],
                    json.dumps(q[15], ensure_ascii=False),
                    f"runs/{q[0]}/output/",
                    q[16],
                    now + q_idx * 1000,
                    now if q[8] == "运行中" else None,
                ),
            )
    await db.set_kv("next_run_number", 111)
