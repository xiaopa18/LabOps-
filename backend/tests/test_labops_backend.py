from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from labops.config import LabOpsSettings
from labops.domain.ssh_transport import CommandResult
from labops.main import create_app


@pytest.fixture
async def app_client(tmp_path: Path):
    ws_root = tmp_path / "exp_workspace"
    settings = LabOpsSettings(
        workspace_root=ws_root,
        host="127.0.0.1",
        port=4185,
        seed_sample_data=True,
    )
    app = create_app(settings, start_workers=False)
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://127.0.0.1:4185") as client:
            yield app, client, ws_root


async def test_bootstrap_and_same_origin_security(app_client: Any) -> None:
    app, client, ws_root = app_client
    res = await client.get("/api/bootstrap")
    assert res.status_code == 200
    data = res.json()
    assert len(data["algorithms"]) == 3
    assert len(data["datasets"]) == 4
    assert len(data["servers"]) == 4
    assert (ws_root / "AGENT_PROTOCOL.md").is_file()

    # 非本机 Host 头必须被拦截
    bad_host = await client.get("/api/bootstrap", headers={"Host": "evil.example.com"})
    assert bad_host.status_code == 403


async def test_acceptance_1_draft_diff_archive_and_restart_recovery(tmp_path: Path) -> None:
    ws_root = tmp_path / "exp_workspace"
    settings = LabOpsSettings(workspace_root=ws_root, seed_sample_data=True)
    app = create_app(settings, start_workers=False)

    async with app.router.lifespan_context(app):
        client = AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:4185")
        # 新增含多个变更文件的草稿
        draft_dir = ws_root / "algos" / "vector-hnsw" / "drafts" / "multi-file-opt"
        (draft_dir / "src").mkdir(parents=True)
        (draft_dir / "include").mkdir(parents=True)
        (draft_dir / "src" / "search.cpp").write_text(
            '#include "search.hpp"\nvoid HNSW::search_layer() { int prefetch = 8; }\n', encoding="utf-8"
        )
        (draft_dir / "include" / "search.hpp").write_text(
            "#pragma once\nstruct SearchOptions { int search_width = 64; };\n", encoding="utf-8"
        )
        (draft_dir / "src" / "prefetch.hpp").write_text("#pragma once\ninline void hint() {}\n", encoding="utf-8")
        (draft_dir / "commit.md").write_text("多文件预取与候选集宽度优化\n补充预取头与测试说明。\n", encoding="utf-8")

        refresh_res = await client.post("/api/inbox/refresh")
        assert refresh_res.status_code == 200
        inbox = refresh_res.json()["items"]
        found = next(i for i in inbox if i.get("folder") == "multi-file-opt")
        assert found["fileCount"] == 3

        # 对比前驱 v0.4.1
        diff_res = await client.get(
            "/api/diff/draft",
            params={"algo": "vector-hnsw", "folder": "multi-file-opt", "parent": "v0.4.1"},
        )
        assert diff_res.status_code == 200
        diff_data = diff_res.json()
        assert len(diff_data["files"]) >= 3

        # 归档为 v0.4.2
        arch_res = await client.post(
            "/api/workspace/archive",
            json={
                "algo": "vector-hnsw",
                "folder": "multi-file-opt",
                "parent": "v0.4.1",
                "version": "v0.4.2",
                "revision": diff_data["draftRevision"],
                "parentRevision": diff_data["parentRevision"],
                "message": "多文件预取与候选集宽度优化\n通过审阅归档。",
            },
        )
        assert arch_res.status_code == 200
        ver_dir = ws_root / "algos" / "vector-hnsw" / "versions" / "v0.4.2"
        assert (ver_dir / "version.json").is_file()
        assert (ver_dir / "diff.patch").is_file()
        assert "prefetch" in (ver_dir / "diff.patch").read_text(encoding="utf-8")
        # 检查代码文件只读属性
        mode_bits = (ver_dir / "src" / "search.cpp").stat().st_mode
        assert not (mode_bits & stat.S_IWUSR)
        await client.aclose()

    # 模拟删除 SQLite 后重启服务，验证从磁盘不可变目录无损恢复版本关系
    for db_file in (ws_root / ".labops").glob("labops.db*"):
        if os.name != "nt":
            db_file.unlink(missing_ok=True)
    app2 = create_app(settings, start_workers=False)
    async with app2.router.lifespan_context(app2):
        async with AsyncClient(transport=ASGITransport(app=app2), base_url="http://127.0.0.1:4185") as client2:
            algos = (await client2.get("/api/algorithms")).json()["algorithms"]
            hnsw = next(a for a in algos if a["id"] == "vector-hnsw")
            v042 = next(v for v in hnsw["versions"] if v["id"] == "v0.4.2")
            assert v042["parent"] == "v0.4.1"


async def test_acceptance_2_auto_mode_and_circuit_breakers(app_client: Any) -> None:
    app, client, ws_root = app_client
    # 开启自主探索：允许 gpu-h100-04 的 NUMA 0,1 和 GPU 0,1，上限 2 次
    en_res = await client.post(
        "/api/mode/enable",
        json={
            "limit": 2,
            "timeout": 20,
            "allowed": ["gpu-h100-04"],
            "numa": ["gpu-h100-04/n0", "gpu-h100-04/n1"],
            "gpu": ["gpu-h100-04/g0", "gpu-h100-04/g1"],
        },
    )
    assert en_res.status_code == 200
    assert en_res.json()["active"] is True

    # 通过真实 tasks/auto_inbox/ 写入有效任务（含自动冻结草稿）
    auto_draft = ws_root / "algos" / "vector-hnsw" / "drafts" / "agent-step-1"
    (auto_draft / "src").mkdir(parents=True)
    (auto_draft / "src" / "search.cpp").write_text("// auto step 1\n", encoding="utf-8")
    auto_task_file = ws_root / "tasks" / "auto_inbox" / "step1.json"
    auto_task_file.write_text(
        json.dumps(
            {
                "algorithm_id": "vector-hnsw",
                "version_id": "v0.4.1-auto.99",
                "draft_folder": "agent-step-1",
                "parent_id": "v0.4.1",
                "dataset_name": "SIFT1M",
                "resources": {"server": "gpu-h100-04", "gpu_count": 1, "numa_count": 1, "numa_ids": [1]},
                "config": {"ef_search": 80},
            }
        ),
        encoding="utf-8",
    )
    await app.state.container.auto_mode.process_auto_inbox_files()
    mode_after_1 = (await client.get("/api/mode")).json()
    assert mode_after_1["active"] is True
    assert mode_after_1["submitted"] == 1

    # 写入请求白名单外资源 (numa_ids: [5] 不在 [0, 1]) 的任务 -> 触发熔断切回审阅模式
    bad_task_file = ws_root / "tasks" / "auto_inbox" / "step2_illegal.json"
    bad_task_file.write_text(
        json.dumps(
            {
                "algorithm_id": "vector-hnsw",
                "version_id": "v0.4.1",
                "dataset_name": "SIFT1M",
                "resources": {"server": "gpu-h100-04", "gpu_count": 0, "numa_count": 1, "numa_ids": [5]},
                "config": {"ef_search": 120},
            }
        ),
        encoding="utf-8",
    )
    await app.state.container.auto_mode.process_auto_inbox_files()
    mode_tripped = (await client.get("/api/mode")).json()
    assert mode_tripped["active"] is False
    assert "白名单" in mode_tripped["last"]


async def test_acceptance_3_4_5_workspaces_datasets_runs_and_csv(app_client: Any) -> None:
    app, client, ws_root = app_client

    # 验收 3：多标签研究组 + 含根目录文件、嵌套文件和空文件夹的数据集
    ws_res = await client.post(
        "/api/workspaces",
        json={"name": "可复现向量组", "tags": ["向量检索", "可复现基准"]},
    )
    assert ws_res.status_code == 200
    assert ws_res.json()["item"]["algorithmCount"] == 1
    assert ws_res.json()["item"]["datasetCount"] == 1

    ds_res = await client.post(
        "/api/datasets",
        json={
            "name": "LAION-Subset",
            "type": "多模态向量",
            "size": "12.4 GB",
            "desc": "图文检索子集。",
            "tree": "manifest.json\nshards/00/part-0.fbin\ncache/",
            "loading": "先读 manifest.json，再流式读取 shards/。",
            "tags": ["向量检索", "可复现基准"],
            "paths": {"gpu-h100-04": "/data/bench/laion"},
        },
    )
    assert ds_res.status_code == 200
    ds_item = ds_res.json()["dataset"]
    assert any(n["name"] == "cache" and n["folder"] and n["children"] == [] for n in ds_item["treeNodes"])
    assert (ws_root / "datasets" / ds_item["id"] / "README.md").is_file()

    # 验收 4：批量校验错误定位 + 显式双 NUMA 节点入队、调度、取消与终态
    invalid_batch = [
        {
            "algorithm_id": "vector-hnsw",
            "version_id": "v0.4.1",
            "dataset_name": "SIFT1M",
            "resources": {"server": "gpu-h100-04", "gpu_count": 0, "numa_count": 2, "numa_ids": [1, 6]},
            "config": {"ef_search": 64},
        },
        {
            "algorithm_id": "vector-hnsw",
            "version_id": "v9.9.9",
            "dataset_name": "SIFT1M",
            "resources": {"server": "gpu-h100-04", "gpu_count": 0, "numa_count": 1},
            "config": {"ef_search": 96},
        },
    ]
    val_fail = await client.post("/api/runs/validate", json={"payload": invalid_batch})
    assert val_fail.status_code == 400
    assert "第 2 组" in val_fail.json()["error"]

    invalid_batch[1]["version_id"] = "v0.4.1"
    sub_res = await client.post("/api/runs", json={"payload": invalid_batch})
    assert sub_res.status_code == 200
    created = sub_res.json()["created"]
    assert len(created) == 2
    first_id, second_id = created[0]["id"], created[1]["id"]

    # 推进调度使队首 first_id 绑定 NUMA 1, 6 启动运行
    adv1 = await client.post("/api/runs/advance")
    assert adv1.status_code == 200
    r1 = (await client.get(f"/api/runs/{first_id}")).json()["run"]
    assert r1["state"] == "运行中"
    assert r1["numaIds"] == [1, 6]

    # 取消排队中的 second_id
    cancel_res = await client.post(f"/api/runs/{second_id}/cancel")
    assert cancel_res.status_code == 200
    assert cancel_res.json()["run"]["state"] == "已取消"

    # 再次推进调度使 first_id 完成归档
    await client.post("/api/runs/advance")
    r1_done = (await client.get(f"/api/runs/{first_id}")).json()["run"]
    assert r1_done["state"] == "已完成"

    # 验收 5：带引号与多页（30 行 > 25 行）的 result.csv 读取与分页
    out_dir = ws_root / "runs" / first_id / "output"
    csv_lines = ["query_id,note,latency_ms"] + [
        f'Q{i:02d},"plan, step {i}",{1.25 + i * 0.1:.2f}' for i in range(1, 31)
    ]
    (out_dir / "result.csv").write_text("\n".join(csv_lines) + "\n", encoding="utf-8")
    ref_out = await client.post(f"/api/runs/{first_id}/refresh-output")
    assert ref_out.status_code == 200

    p1 = (await client.get(f"/api/runs/{first_id}/csv", params={"page": 1, "page_size": 25})).json()
    p2 = (await client.get(f"/api/runs/{first_id}/csv", params={"page": 2, "page_size": 25})).json()
    assert p1["totalRows"] == 30
    assert p1["totalPages"] == 2
    assert len(p1["rows"]) == 25
    assert len(p2["rows"]) == 5
    assert p1["rows"][0][1] == "plan, step 1"


async def test_real_ssh_server_probe_and_execution_flow(app_client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """使用模拟 SSH 子进程响应，验证真实无状态 SSH 服务器新增、探测、C++ 编译与 tmux 执行回收全链路。"""
    app, client, ws_root = app_client
    c = app.state.container

    pushed_dirs: list[str] = []

    async def fake_inspect(alias: str) -> dict[str, str]:
        return {"alias": alias, "hostname": "10.0.0.88", "user": "ubuntu", "port": "22"}

    async def fake_run_script(alias: str, script_text: str, *, interpreter: str = "sh -s", timeout: float = 30.0) -> CommandResult:
        if "probe_gpus" in script_text:
            fake_topo = {
                "numa": [{"id": 0, "cpu": 6, "mem": 20, "cores": 16, "capacity": 128, "cpulist": "0-15"}],
                "gpu": ["NVIDIA RTX 4090"],
                "gpuBusy": [2],
                "gpuMemory": [{"used": 1, "capacity": 24}],
                "gpuNuma": [0],
                "drives": [{"id": "nvme0n1", "mount": "/data", "media": "NVMe SSD", "used": 200, "capacity": 1000, "busy": 5, "io": [10, 4]}],
                "disk": 20,
            }
            return CommandResult(0, json.dumps(fake_topo).encode("utf-8"), b"")
        return CommandResult(0, b"[build] compiled ok\n", b"")

    async def fake_push_dir(alias: str, source_dir: Path, remote_dir: str, *, extra_files: dict[str, bytes] | None = None, timeout: float = 90.0) -> None:
        pushed_dirs.append(remote_dir)

    async def fake_exec(alias: str, remote_command: str, *, stdin_bytes: bytes | None = None, timeout: float = 30.0, connect_timeout: int = 8) -> CommandResult:
        if "test -f" in remote_command:
            return CommandResult(0, b"MISS\n", b"")
        if "tmux new-session" in remote_command:
            return CommandResult(0, b"", b"")
        if "DONE:" in remote_command:
            return CommandResult(0, b"DONE:0\n", b"")
        return CommandResult(0, b"", b"")

    async def fake_pull(alias: str, remote_dir: str, items: list[str], local_dest: Path, *, timeout: float = 90.0) -> list[str]:
        out = local_dest / "output"
        out.mkdir(parents=True, exist_ok=True)
        (out / "metrics.json").write_text(json.dumps({"summary": {"QPS": 25600, "Recall@10": 0.991}}), encoding="utf-8")
        (out / "result.csv").write_text("query_id,qps\n1,25600\n", encoding="utf-8")
        return ["output/metrics.json", "output/result.csv"]

    monkeypatch.setattr(c.ssh, "inspect_host_config", fake_inspect)
    monkeypatch.setattr(c.ssh, "run_script", fake_run_script)
    monkeypatch.setattr(c.ssh, "push_directory", fake_push_dir)
    monkeypatch.setattr(c.ssh, "exec_command", fake_exec)
    monkeypatch.setattr(c.ssh, "pull_directory_items", fake_pull)

    add_srv = await client.post("/api/servers", json={"alias": "lab-rtx4090"})
    assert add_srv.status_code == 200
    assert add_srv.json()["server"]["ready"] is True
    assert add_srv.json()["server"]["isMock"] is False

    # 为 SIFT1M 增加新服务器路径
    sift = next(d for d in (await client.get("/api/datasets")).json()["datasets"] if d["id"] == "sift1m")
    sift["paths"]["lab-rtx4090"] = "/data/sift1m"
    upd_ds = await client.put("/api/datasets/sift1m", json=sift)
    assert upd_ds.status_code == 200

    # 提交任务到真实 SSH 节点并触发真实队列调度与监控回收
    sub = await client.post(
        "/api/runs",
        json={
            "payload": {
                "algorithm_id": "vector-hnsw",
                "version_id": "v0.4.1",
                "dataset_name": "SIFT1M",
                "resources": {"server": "lab-rtx4090", "gpu_count": 1, "numa_count": 1},
                "config": {"ef_search": 128},
            }
        },
    )
    assert sub.status_code == 200
    run_id = sub.json()["created"][0]["id"]

    launched = await c.scheduler.schedule_real_queues()
    assert launched == 1
    assert any("builds/vector-hnsw" in d for d in pushed_dirs)

    await c.scheduler.poll_active_remote_runs()
    done_run = (await client.get(f"/api/runs/{run_id}")).json()["run"]
    assert done_run["state"] == "已完成"
    assert done_run["metrics"]["QPS"] == 25600


async def test_spa_static_hosting_benchmarks_and_program_config(app_client: Any) -> None:
    """验证前端构建产物托管、单机/跨设备基准持久化与算法程序配置同步。"""
    app, client, ws_root = app_client

    index_res = await client.get("/")
    assert index_res.status_code == 200
    assert "LabOps" in index_res.text

    proto_res = await client.get("/AGENT_PROTOCOL.md")
    assert proto_res.status_code == 200
    assert "AGENT_PROTOCOL" in proto_res.text

    single_bench = await client.post("/api/servers/gpu-h100-04/benchmarks/single")
    assert single_bench.status_code == 200
    assert "gpu-h100-04/numa/0" in single_bench.json()["deviceBenchmarks"]

    pair_bench = await client.post(
        "/api/servers/gpu-h100-04/benchmarks/pair",
        json={"kind": "gpu", "batch": False, "source": 0, "target": 6},
    )
    assert pair_bench.status_code == 200
    assert "gpu-h100-04/gpu/0/6" in pair_bench.json()["pairBenchmarks"]

    prog_res = await client.put(
        "/api/algorithms/query-optimizer/program",
        json={
            "lang": "Python",
            "tags": "查询优化, 可复现基准",
            "build": "ignored-for-python",
            "launch": "python3 main.py {config_path} {output_path}",
        },
    )
    assert prog_res.status_code == 200
    assert prog_res.json()["algorithm"]["build"] == ""
    algo_disk = json.loads((ws_root / "algos" / "query-optimizer" / "algo.json").read_text(encoding="utf-8"))
    assert "可复现基准" in algo_disk["tags"]
