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
    demo_root = tmp_path / "demo_workspace"
    settings = LabOpsSettings(
        workspace_root=ws_root,
        demo_workspace_root=demo_root,
        host="127.0.0.1",
        port=4185,
    )
    app = create_app(settings, start_workers=False)
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://127.0.0.1:4185") as client:
            yield app, client, ws_root, demo_root


async def test_clean_production_default_and_demo_isolation(app_client: Any) -> None:
    """验证正式工作区默认 100% 纯净无模拟数据，且进入/操作独立演示沙箱绝不污染 exp_workspace/。"""
    app, client, ws_root, demo_root = app_client

    # 1. 正式环境启动后完全空白（仅有 AGENT_PROTOCOL.md）
    prod_boot = (await client.get("/api/bootstrap")).json()
    assert prod_boot["isDemo"] is False
    assert prod_boot["workspaceLabel"] == "exp_workspace/"
    assert prod_boot["algorithms"] == []
    assert prod_boot["datasets"] == []
    assert prod_boot["servers"] == []
    assert prod_boot["runs"] == []
    assert prod_boot["reports"] == []
    assert prod_boot["inbox"] == []
    assert not demo_root.exists()

    # 正式环境禁止调用模拟调度与模拟接收任务接口
    assert (await client.post("/api/runs/advance")).status_code == 403
    assert (await client.post("/api/mode/simulate", json={"scenario": "normal"})).status_code == 403

    # Non-local Host 请求必须被拦截
    assert (await client.get("/api/bootstrap", headers={"Host": "evil.example.com"})).status_code == 403

    # 2. 显式进入演示沙箱 -> 数据落入独立的 demo_workspace/
    demo_enter = await client.post("/api/demo/enter")
    assert demo_enter.status_code == 200
    demo_boot = demo_enter.json()
    assert demo_boot["isDemo"] is True
    assert demo_boot["workspaceLabel"] == "demo_workspace/"
    assert len(demo_boot["algorithms"]) == 3
    assert len(demo_boot["datasets"]) == 4
    assert len(demo_boot["servers"]) == 4
    assert demo_root.is_dir()

    # 3. 再次查询正式环境 -> 依然 100% 干净零污染
    prod_after = (await client.get("/api/bootstrap")).json()
    assert prod_after["algorithms"] == []
    assert prod_after["servers"] == []
    assert list((ws_root / "algos").iterdir()) == []


async def test_blank_slate_zero_to_one_crud_lifecycle(app_client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """验证从纯空白正式工作区出发：研究组、算法登记+无前驱初始基线归档、服务器、数据集、真实任务与报告全套增删改查。"""
    app, client, ws_root, _ = app_client
    prod_c = await app.state.pool.get_prod()

    async def fake_inspect(alias: str) -> dict[str, str]:
        return {"alias": alias, "hostname": "10.0.0.88", "user": "ubuntu", "port": "22"}

    async def fake_run_script(alias: str, script_text: str, *, interpreter: str = "sh -s", timeout: float = 30.0) -> CommandResult:
        if "probe_gpus" in script_text:
            topo = {
                "numa": [{"id": 0, "cpu": 5, "mem": 18, "cores": 16, "capacity": 128, "cpulist": "0-15"}],
                "gpu": ["NVIDIA RTX 4090"],
                "gpuBusy": [1],
                "gpuMemory": [{"used": 1, "capacity": 24}],
                "gpuNuma": [0],
                "drives": [{"id": "nvme0n1", "mount": "/data", "media": "NVMe SSD", "used": 120, "capacity": 1000, "busy": 3, "io": [8, 2]}],
                "disk": 12,
            }
            return CommandResult(0, json.dumps(topo).encode("utf-8"), b"")
        return CommandResult(0, b"[build] ok\n", b"")

    async def fake_push_dir(alias: str, source_dir: Path, remote_dir: str, *, extra_files: dict[str, bytes] | None = None, timeout: float = 90.0) -> None:
        return None

    async def fake_exec(alias: str, remote_command: str, *, stdin_bytes: bytes | None = None, timeout: float = 30.0, connect_timeout: int = 8) -> CommandResult:
        if "test -f" in remote_command:
            return CommandResult(0, b"MISS\n", b"")
        if "DONE:" in remote_command:
            return CommandResult(0, b"DONE:0\n", b"")
        return CommandResult(0, b"", b"")

    async def fake_pull(alias: str, remote_dir: str, items: list[str], local_dest: Path, *, timeout: float = 90.0) -> list[str]:
        out = local_dest / "output"
        out.mkdir(parents=True, exist_ok=True)
        (out / "metrics.json").write_text(json.dumps({"summary": {"QPS": 31200}}), encoding="utf-8")
        (out / "result.csv").write_text("step,qps\n1,31200\n", encoding="utf-8")
        return ["output/metrics.json", "output/result.csv"]

    monkeypatch.setattr(prod_c.ssh, "inspect_host_config", fake_inspect)
    monkeypatch.setattr(prod_c.ssh, "run_script", fake_run_script)
    monkeypatch.setattr(prod_c.ssh, "push_directory", fake_push_dir)
    monkeypatch.setattr(prod_c.ssh, "exec_command", fake_exec)
    monkeypatch.setattr(prod_c.ssh, "pull_directory_items", fake_pull)

    # 1. 创建并编辑研究组
    ws_create = await client.post("/api/workspaces", json={"name": "系统组", "tags": ["索引优化"]})
    assert ws_create.status_code == 200
    ws_id = ws_create.json()["item"]["id"]

    # 2. 登记新算法并自动生成 starter draft
    algo_res = await client.post(
        "/api/algorithms",
        json={
            "id": "custom-index",
            "name": "Custom Index",
            "description": "从零创建的实验算法",
            "lang": "Python",
            "tags": "索引优化",
            "launch": "python3 main.py {config_path} {output_path}",
            "createStarterDraft": True,
        },
    )
    assert algo_res.status_code == 200
    assert len(algo_res.json()["inbox"]) == 1

    # 3. 无前驱 (parent="") 计算初始草稿 Diff 并归档首个基线版本 v0.1.0
    diff_res = await client.get(
        "/api/diff/draft",
        params={"algo": "custom-index", "folder": "initial", "parent": ""},
    )
    assert diff_res.status_code == 200
    assert diff_res.json()["parentRevision"] == "EMPTY"
    assert diff_res.json()["files"][0]["status"] == "added"

    arch_res = await client.post(
        "/api/workspace/archive",
        json={
            "algo": "custom-index",
            "folder": "initial",
            "parent": None,
            "version": "v0.1.0",
            "revision": diff_res.json()["draftRevision"],
            "parentRevision": "EMPTY",
            "message": "首个初始基线版本",
        },
    )
    assert arch_res.status_code == 200
    assert arch_res.json()["result"]["parent"] is None

    # 4. 新增真实 SSH 服务器并调整空闲阈值
    srv_res = await client.post("/api/servers", json={"alias": "lab-node-01", "title": "主力实验机"})
    assert srv_res.status_code == 200
    upd_srv = await client.put(
        "/api/servers/lab-node-01",
        json={"title": "主力 4090 节点", "cpuThreshold": 30, "gpuThreshold": 15},
    )
    assert upd_srv.status_code == 200
    assert upd_srv.json()["server"]["cpuThreshold"] == 30

    # 5. 登记数据集、提交运行、回收产物、撰写报告
    ds_res = await client.post(
        "/api/datasets",
        json={
            "name": "WikiVec",
            "type": "向量",
            "size": "1.2 GB",
            "desc": "百科向量集",
            "tree": "base.fbin\nempty_cache/",
            "loading": "分块读取 base.fbin",
            "tags": "索引优化",
            "paths": {"lab-node-01": "/data/wikivec"},
        },
    )
    assert ds_res.status_code == 200
    ds_id = ds_res.json()["dataset"]["id"]

    run_res = await client.post(
        "/api/runs",
        json={
            "payload": {
                "algorithm_id": "custom-index",
                "version_id": "v0.1.0",
                "dataset_name": "WikiVec",
                "resources": {"server": "lab-node-01", "gpu_count": 1, "numa_count": 1},
                "config": {"batch": 64},
            }
        },
    )
    assert run_res.status_code == 200
    run_id = run_res.json()["created"][0]["id"]
    assert await prod_c.scheduler.schedule_real_queues() == 1
    await prod_c.scheduler.poll_active_remote_runs()
    assert (await client.get(f"/api/runs/{run_id}")).json()["run"]["state"] == "已完成"

    rep_res = await client.post(
        "/api/reports",
        json={
            "name": "WikiVec 首轮报告",
            "filename": "wikivec-v1",
            "tags": "索引优化",
            "runs": [run_id],
            "body": f"完成基线验证，关联运行 {run_id}，峰值吞吐 31200 QPS。",
        },
    )
    assert rep_res.status_code == 200
    rep_path = rep_res.json()["report"]["path"]

    # 6. 按引用关系依次清理报告、运行记录、数据集、算法、服务器与研究组
    assert (await client.delete("/api/reports", params={"path": rep_path})).status_code == 200
    assert (await client.delete(f"/api/runs/{run_id}")).status_code == 200
    assert (await client.delete(f"/api/datasets/{ds_id}")).status_code == 200
    assert (await client.delete("/api/algorithms/custom-index")).status_code == 200
    assert (await client.delete("/api/servers/lab-node-01")).status_code == 200
    assert (await client.delete(f"/api/workspaces/{ws_id}")).status_code == 200


async def test_demo_sandbox_acceptance_workflows_and_reset(tmp_path: Path) -> None:
    """在独立 demo_workspace/ 沙箱中验证完整五项验收流程及一键重置能力。"""
    ws_root = tmp_path / "exp_workspace"
    demo_root = tmp_path / "demo_workspace"
    settings = LabOpsSettings(workspace_root=ws_root, demo_workspace_root=demo_root)
    app = create_app(settings, start_workers=False)
    demo_headers = {"X-LabOps-Env": "demo"}

    async with app.router.lifespan_context(app):
        client = AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:4185")
        await client.post("/api/demo/enter")

        # 1. 多文件草稿归档与只读校验
        draft_dir = demo_root / "algos" / "vector-hnsw" / "drafts" / "multi-file-opt"
        (draft_dir / "src").mkdir(parents=True)
        (draft_dir / "src" / "search.cpp").write_text("// demo opt\n", encoding="utf-8")
        (draft_dir / "src" / "prefetch.hpp").write_text("#pragma once\n", encoding="utf-8")
        await client.post("/api/inbox/refresh", headers=demo_headers)

        diff_data = (
            await client.get(
                "/api/diff/draft",
                params={"algo": "vector-hnsw", "folder": "multi-file-opt", "parent": "v0.4.1"},
                headers=demo_headers,
            )
        ).json()
        arch_res = await client.post(
            "/api/workspace/archive",
            headers=demo_headers,
            json={
                "algo": "vector-hnsw",
                "folder": "multi-file-opt",
                "parent": "v0.4.1",
                "version": "v0.4.2",
                "revision": diff_data["draftRevision"],
                "parentRevision": diff_data["parentRevision"],
                "message": "沙箱归档测试",
            },
        )
        assert arch_res.status_code == 200
        mode_bits = (demo_root / "algos" / "vector-hnsw" / "versions" / "v0.4.2" / "src" / "search.cpp").stat().st_mode
        assert not (mode_bits & stat.S_IWUSR)

        # 2. 自主探索开启、模拟有效入队与越权熔断
        en_res = await client.post(
            "/api/mode/enable",
            headers=demo_headers,
            json={
                "limit": 3,
                "timeout": 20,
                "allowed": ["gpu-h100-04"],
                "numa": ["gpu-h100-04/n0", "gpu-h100-04/n1"],
                "gpu": ["gpu-h100-04/g0"],
            },
        )
        assert en_res.status_code == 200
        sim_ok = await client.post("/api/mode/simulate", headers=demo_headers, json={"scenario": "normal"})
        assert sim_ok.status_code == 200
        assert sim_ok.json()["mode"]["submitted"] == 1
        sim_block = await client.post("/api/mode/simulate", headers=demo_headers, json={"scenario": "blocked"})
        assert sim_block.json()["mode"]["active"] is False

        # 3. 单机与跨设备基准测试（校验繁忙 GPU 保护与空闲 GPU 通过）+ 模拟调度与 CSV 分页
        assert (await client.post("/api/servers/gpu-h100-04/benchmarks/single", headers=demo_headers)).status_code == 200
        assert (
            await client.post(
                "/api/servers/gpu-h100-04/benchmarks/pair",
                headers=demo_headers,
                json={"kind": "gpu", "batch": False, "source": 0, "target": 2},
            )
        ).status_code == 409
        pair_ok = await client.post(
            "/api/servers/gpu-h100-04/benchmarks/pair",
            headers=demo_headers,
            json={"kind": "gpu", "batch": False, "source": 0, "target": 6},
        )
        assert pair_ok.status_code == 200
        assert "gpu-h100-04/gpu/0/6" in pair_ok.json()["pairBenchmarks"]
        assert (await client.post("/api/runs/advance", headers=demo_headers)).status_code == 200
        csv_p1 = (await client.get("/api/runs/RUN-107/csv", params={"page": 1, "page_size": 25}, headers=demo_headers)).json()
        assert csv_p1["totalPages"] == 2

        # 4. 一键重置演示沙箱，验证 v0.4.2 被还原为初始 4 个版本
        reset_res = await client.post("/api/demo/reset")
        assert reset_res.status_code == 200
        hnsw_after = next(a for a in reset_res.json()["algorithms"] if a["id"] == "vector-hnsw")
        assert all(v["id"] != "v0.4.2" for v in hnsw_after["versions"])
        await client.aclose()
