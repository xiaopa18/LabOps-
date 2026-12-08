from __future__ import annotations

import asyncio
import io
import json
import os
import shutil
import stat
import sys
import tarfile
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from labops.config import LabOpsSettings
from labops.domain.ssh_transport import CommandResult, SSHTransport
from labops.domain.workspace_fs import safe_rmtree, set_readonly
from labops.errors import LabOpsError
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

    async def fake_pull(alias: str, remote_dir: str, items: list[str], local_dest: Path, **kwargs: Any) -> list[str]:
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


async def test_issue1_realtime_load_launch_cancel_coordination_and_verified_stop(
    app_client: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证评审项 1：上传/编译期间不提前占机、编译期取消绝不拉起 tmux、按实时负载决定运行、远端退出确认后才释放资源并防终态覆盖。"""
    app, client, _, _ = app_client
    prod_c = await app.state.pool.get_prod()

    live_gpu_busy = [2]
    live_cpu_busy = [6]
    build_started = asyncio.Event()
    allow_build_finish = asyncio.Event()
    tmux_launches: list[str] = []
    stop_should_succeed = [False]

    async def fake_inspect(alias: str) -> dict[str, str]:
        return {"alias": alias, "hostname": "10.0.0.99", "user": "lab", "port": "22"}

    async def fake_run_script(alias: str, script_text: str, *, interpreter: str = "sh -s", timeout: float = 30.0) -> CommandResult:
        if "probe_gpus" in script_text:
            topo = {
                "numa": [{"id": 0, "cpu": live_cpu_busy[0], "mem": 15, "cores": 16, "capacity": 128, "cpulist": "0-15"}],
                "gpu": ["NVIDIA A100 80GB"],
                "gpuBusy": [live_gpu_busy[0]],
                "gpuMemory": [{"used": 1, "capacity": 80}],
                "gpuNuma": [0],
                "drives": [],
                "disk": 10,
            }
            return CommandResult(0, json.dumps(topo).encode("utf-8"), b"")
        # 模拟耗时 C++ 编译过程
        build_started.set()
        await allow_build_finish.wait()
        return CommandResult(0, b"[build] compiled\n", b"")

    async def fake_push_dir(alias: str, source_dir: Path, remote_dir: str, *, extra_files: dict[str, bytes] | None = None, timeout: float = 90.0) -> None:
        return None

    async def fake_exec(alias: str, remote_command: str, *, stdin_bytes: bytes | None = None, timeout: float = 30.0, connect_timeout: int = 8) -> CommandResult:
        if "test -f" in remote_command:
            return CommandResult(0, b"MISS\n", b"")
        if "tmux new-session" in remote_command:
            tmux_launches.append(remote_command)
            return CommandResult(0, b"", b"")
        if "LABOPS_STOP_CONFIRMED" in remote_command:
            if stop_should_succeed[0]:
                return CommandResult(0, b"LABOPS_STOP_CONFIRMED\n", b"")
            raise LabOpsError(502, "SSH 网络中断，无法连接远端停止进程")
        if "DONE:" in remote_command:
            return CommandResult(0, b"RUNNING\n", b"")
        return CommandResult(0, b"", b"")

    monkeypatch.setattr(prod_c.ssh, "inspect_host_config", fake_inspect)
    monkeypatch.setattr(prod_c.ssh, "run_script", fake_run_script)
    monkeypatch.setattr(prod_c.ssh, "push_directory", fake_push_dir)
    monkeypatch.setattr(prod_c.ssh, "exec_command", fake_exec)

    # 准备基础算法版本、服务器与数据集
    await client.post(
        "/api/algorithms",
        json={
            "id": "cpp-hnsw",
            "name": "C++ HNSW",
            "lang": "C++",
            "tags": ["向量"],
            "build": "g++ -O3 main.cpp -o app",
            "launch": "./app {config_path} {output_path}",
            "createStarterDraft": True,
        },
    )
    diff = (await client.get("/api/diff/draft", params={"algo": "cpp-hnsw", "folder": "initial", "parent": ""})).json()
    await client.post(
        "/api/workspace/archive",
        json={
            "algo": "cpp-hnsw",
            "folder": "initial",
            "parent": "",
            "version": "v0.1.0",
            "revision": diff["draftRevision"],
            "parentRevision": diff["parentRevision"],
            "message": "基线",
        },
    )
    await client.post("/api/servers", json={"alias": "lab-node-01"})
    await client.post(
        "/api/datasets",
        json={
            "name": "SIFT",
            "type": "Vector",
            "size": "1GB",
            "desc": "bench",
            "tree": "base.fvecs",
            "loading": "read",
            "tags": ["向量"],
            "paths": {"lab-node-01": "/data/sift"},
        },
    )

    # 场景 A：编译期间不提前占机，且编译途中取消绝不启动 tmux
    sub1 = await client.post(
        "/api/runs",
        json={
            "payload": {
                "algorithm_id": "cpp-hnsw",
                "version_id": "v0.1.0",
                "dataset_name": "SIFT",
                "resources": {"server": "lab-node-01", "gpu_count": 1, "numa_count": 1},
                "config": {},
            }
        },
    )
    run1_id = sub1.json()["created"][0]["id"]

    sched_task = asyncio.create_task(prod_c.scheduler.schedule_real_queues())
    await asyncio.wait_for(build_started.wait(), timeout=5.0)

    # 编译进行中：任务必须仍为「排队中」，没有任何提前绑定的 GPU/NUMA 占位
    mid_row = (await client.get(f"/api/runs/{run1_id}")).json()["run"]
    assert mid_row["state"] == "排队中"
    assert mid_row["numaIds"] == []
    assert mid_row["gpuIds"] == []
    assert await prod_c.servers.get_running_bindings() == {}

    # 编译途中用户点击取消
    cancel_res = await client.post(f"/api/runs/{run1_id}/cancel")
    assert cancel_res.status_code == 200
    assert cancel_res.json()["run"]["state"] == "已取消"
    allow_build_finish.set()
    await sched_task
    assert tmux_launches == []

    # 场景 B：编译期间若外部实时占用率升高（GPU 利用率 85% >= 阈值 10%），复检实时负载后不启动，继续排队等待
    build_started.clear()
    allow_build_finish.clear()
    sub2 = await client.post(
        "/api/runs",
        json={
            "payload": {
                "algorithm_id": "cpp-hnsw",
                "version_id": "v0.1.0",
                "dataset_name": "SIFT",
                "resources": {"server": "lab-node-01", "gpu_count": 1, "numa_count": 1},
                "config": {},
            }
        },
    )
    run2_id = sub2.json()["created"][0]["id"]
    sched_task2 = asyncio.create_task(prod_c.scheduler.schedule_real_queues())
    await asyncio.wait_for(build_started.wait(), timeout=5.0)
    live_gpu_busy[0] = 85
    allow_build_finish.set()
    launched_cnt = await sched_task2
    assert launched_cnt == 0
    assert tmux_launches == []
    still_queued = (await client.get(f"/api/runs/{run2_id}")).json()["run"]
    assert still_queued["state"] == "排队中"
    assert "GPU" in still_queued["binding"]

    # 场景 C：外部实时占用率回落至 2% -> 正常启动；随后取消时若 SSH 失败，不得提前释放资源或进入终态
    live_gpu_busy[0] = 2
    allow_build_finish.set()
    assert await prod_c.scheduler.schedule_real_queues() == 1
    assert len(tmux_launches) == 1
    running_r2 = (await client.get(f"/api/runs/{run2_id}")).json()["run"]
    assert running_r2["state"] == "运行中"
    assert running_r2["gpuIds"] == [0]

    # SSH 停止失败 -> 返回 502，状态维持「运行中」，GPU 0 仍被锁定不释放给后续排队任务
    stop_should_succeed[0] = False
    fail_cancel = await client.post(f"/api/runs/{run2_id}/cancel")
    assert fail_cancel.status_code == 502
    assert (await client.get(f"/api/runs/{run2_id}")).json()["run"]["state"] == "运行中"
    assert 0 in (await prod_c.servers.get_running_bindings())["lab-node-01"]["gpu"]

    # 网络恢复后后台轮询重试终止确认成功 -> 安全进入「已取消」并释放资源，且后续并发终态写入不可覆盖「已取消」
    stop_should_succeed[0] = True
    await prod_c.scheduler.poll_active_remote_runs()
    confirmed_r2 = (await client.get(f"/api/runs/{run2_id}")).json()["run"]
    assert confirmed_r2["state"] == "已取消"
    assert await prod_c.servers.get_running_bindings() == {}

    await prod_c.scheduler._finalize_run(run2_id, state="已完成", exit_code=0)
    assert (await client.get(f"/api/runs/{run2_id}")).json()["run"]["state"] == "已取消"


async def test_issue2_demo_sandbox_never_touches_real_ssh_and_isolated_namespaces(
    app_client: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证评审项 2：演示沙箱即使主机名与 ~/.ssh/config 重名或在沙箱内新增服务器，也 100% 走模拟路径，传输层硬阻断真实 SSH。"""
    app, client, _, _ = app_client
    await client.post("/api/demo/enter")
    demo_c = await app.state.pool.get_or_start_demo()
    prod_c = await app.state.pool.get_prod()

    assert demo_c.ssh.allow_real_ssh is False
    assert prod_c.ssh.allow_real_ssh is True
    assert demo_c.scheduler._ws_namespace != prod_c.scheduler._ws_namespace

    with pytest.raises(LabOpsError) as exc_info:
        await demo_c.ssh.exec_command("gpu-h100-04", "hostname")
    assert exc_info.value.status_code == 403

    def forbid_subprocess(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("演示沙箱绝不允许派生真实 ssh 子进程")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", forbid_subprocess)
    demo_headers = {"X-LabOps-Env": "demo"}

    # 在演示沙箱内新增服务器、探测、跑基准、推进队列 -> 全部纯内存/沙箱模拟，零 subprocess 调用
    add_srv = await client.post("/api/servers", headers=demo_headers, json={"alias": "gpu-real-conflict", "title": "重名主机测试"})
    assert add_srv.status_code == 200
    assert add_srv.json()["server"]["isMock"] is True
    assert (await client.post("/api/servers/gpu-real-conflict/probe", headers=demo_headers)).status_code == 200
    assert (await client.post("/api/servers/gpu-real-conflict/benchmarks/single", headers=demo_headers)).status_code == 200
    assert (await client.post("/api/runs/advance", headers=demo_headers)).status_code == 200


async def test_issue3_numa_preflight_enforcement_and_auto_whitelist_zero_numa_binding(
    app_client: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证评审项 3：缺少 numactl 时启动前直接失败绝不静默去绑定运行；自主探索模式下零 NUMA 请求仍按白名单绑定并记录实际分配。"""
    app, client, ws_root, _ = app_client
    prod_c = await app.state.pool.get_prod()

    numactl_available = [False]
    pushed_runner_scripts: list[str] = []

    async def fake_inspect(alias: str) -> dict[str, str]:
        return {"alias": alias, "hostname": "10.0.0.77", "user": "lab", "port": "22"}

    async def fake_run_script(alias: str, script_text: str, *, interpreter: str = "sh -s", timeout: float = 30.0) -> CommandResult:
        topo = {
            "numa": [
                {"id": 0, "cpu": 4, "mem": 12, "cores": 16, "capacity": 128, "cpulist": "0-15"},
                {"id": 1, "cpu": 5, "mem": 14, "cores": 16, "capacity": 128, "cpulist": "16-31"},
                {"id": 2, "cpu": 3, "mem": 10, "cores": 16, "capacity": 128, "cpulist": "32-47"},
            ],
            "gpu": ["NVIDIA H100", "NVIDIA H100"],
            "gpuBusy": [1, 2],
            "gpuMemory": [{"used": 1, "capacity": 80}, {"used": 1, "capacity": 80}],
            "gpuNuma": [0, 1],
            "drives": [],
            "disk": 15,
        }
        return CommandResult(0, json.dumps(topo).encode("utf-8"), b"")

    async def fake_push_dir(alias: str, source_dir: Path, remote_dir: str, *, extra_files: dict[str, bytes] | None = None, timeout: float = 90.0) -> None:
        if extra_files and "runner.sh" in extra_files:
            pushed_runner_scripts.append(extra_files["runner.sh"].decode("utf-8"))

    async def fake_exec(alias: str, remote_command: str, *, stdin_bytes: bytes | None = None, timeout: float = 30.0, connect_timeout: int = 8) -> CommandResult:
        if "test -f" in remote_command:
            return CommandResult(0, b"HIT\n", b"")
        if "numactl --cpunodebind=" in remote_command and "command -v numactl" in remote_command:
            if not numactl_available[0]:
                return CommandResult(23, b"", "缺少 numactl 或无法绑定 NUMA".encode("utf-8"))
            return CommandResult(0, b"", b"")
        return CommandResult(0, b"", b"")

    monkeypatch.setattr(prod_c.ssh, "inspect_host_config", fake_inspect)
    monkeypatch.setattr(prod_c.ssh, "run_script", fake_run_script)
    monkeypatch.setattr(prod_c.ssh, "push_directory", fake_push_dir)
    monkeypatch.setattr(prod_c.ssh, "exec_command", fake_exec)

    await client.post(
        "/api/algorithms",
        json={"id": "py-opt", "name": "Py Opt", "lang": "Python", "launch": "python3 main.py {config_path} {output_path}", "createStarterDraft": True},
    )
    diff = (await client.get("/api/diff/draft", params={"algo": "py-opt", "folder": "initial", "parent": ""})).json()
    await client.post(
        "/api/workspace/archive",
        json={"algo": "py-opt", "folder": "initial", "parent": "", "version": "v0.1.0", "revision": diff["draftRevision"], "parentRevision": diff["parentRevision"], "message": "init"},
    )
    await client.post("/api/servers", json={"alias": "numa-host"})
    await client.post(
        "/api/datasets",
        json={"name": "TPCH", "type": "SQL", "size": "1G", "desc": "d", "tree": "lineitem.tbl", "loading": "l", "paths": {"numa-host": "/data/tpch"}},
    )

    # 1. 目标机无 numactl -> 请求 NUMA 绑定的任务在启动前失败，绝不生成无绑定 runner.sh，也不记录假绑定
    sub_fail = await client.post(
        "/api/runs",
        json={
            "payload": {
                "algorithm_id": "py-opt",
                "version_id": "v0.1.0",
                "dataset_name": "TPCH",
                "resources": {"server": "numa-host", "gpu_count": 0, "numa_count": 1},
                "config": {},
            }
        },
    )
    fail_id = sub_fail.json()["created"][0]["id"]
    assert await prod_c.scheduler.schedule_real_queues() == 0
    failed_run = (await client.get(f"/api/runs/{fail_id}")).json()["run"]
    assert failed_run["state"] == "失败"
    assert "numactl" in failed_run["error"]
    assert pushed_runner_scripts == []

    # 2. 开启自主探索模式（白名单允许 NUMA 0, 1 与 GPU 0，不允许 NUMA 2）
    numactl_available[0] = True
    en = await client.post(
        "/api/mode/enable",
        json={"limit": 3, "timeout": 15, "allowed": ["numa-host"], "numa": ["numa-host/n0", "numa-host/n1"], "gpu": ["numa-host/g0"]},
    )
    assert en.status_code == 200

    # 写入 numa_count: 0 的自动任务 -> 启动时必须强制约束在白名单 NUMA 0,1 上并如实记录 numaIds=[0, 1]
    auto_file = ws_root / "tasks" / "auto_inbox" / "zero_numa_auto.json"
    auto_file.write_text(
        json.dumps(
            {
                "algorithm_id": "py-opt",
                "version_id": "v0.1.0",
                "dataset_name": "TPCH",
                "resources": {"server": "numa-host", "gpu_count": 1, "numa_count": 0},
                "config": {},
            }
        ),
        encoding="utf-8",
    )
    await prod_c.auto_mode.process_auto_inbox_files()
    assert await prod_c.scheduler.schedule_real_queues() == 1
    assert len(pushed_runner_scripts) == 1
    assert "numactl --cpunodebind=0,1 --membind=0,1 " in pushed_runner_scripts[0]
    runs_list = (await client.get("/api/runs")).json()["runs"]
    auto_run = next(r for r in runs_list if r["id"] != fail_id)
    assert auto_run["state"] == "运行中"
    assert auto_run["numaIds"] == [0, 1]
    assert auto_run["gpuIds"] == [0]


def test_issue4_and_issue5_bench_source_safety_and_py311_rmtree_compat(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证评审项 4 与评审项 5：host_bench.cpp 独占临时文件与完整读写校验，以及 safe_rmtree 在 Python 3.11 下的兼容删除。"""
    bench_cpp = (Path(__file__).resolve().parents[1] / "labops" / "bench_src" / "host_bench.cpp").read_text(encoding="utf-8")
    assert "mkostemp(" in bench_cpp
    assert "O_TRUNC" not in bench_cpp
    assert "actual_written != total_bytes" in bench_cpp
    assert "actual_read != actual_written" in bench_cpp

    # 验证只读文件在当前 Python 版本及模拟 Python 3.11 (拒绝 onexc 参数) 下均可被 safe_rmtree 正常解锁并清理
    ro_dir1 = tmp_path / "ro_py312"
    ro_dir1.mkdir()
    f1 = ro_dir1 / "locked.txt"
    f1.write_text("readonly", encoding="utf-8")
    set_readonly(f1)
    safe_rmtree(ro_dir1)
    assert not ro_dir1.exists()

    ro_dir2 = tmp_path / "ro_py311"
    ro_dir2.mkdir()
    f2 = ro_dir2 / "locked311.txt"
    f2.write_text("readonly311", encoding="utf-8")
    set_readonly(f2)

    real_rmtree = shutil.rmtree
    called_onerror = [False]

    def py311_only_rmtree(path: Any, ignore_errors: bool = False, onerror: Any = None) -> None:
        assert onerror is not None
        called_onerror[0] = True
        real_rmtree(path, ignore_errors=ignore_errors, onerror=onerror)

    monkeypatch.setattr(sys, "version_info", (3, 11, 9, "final", 0))
    monkeypatch.setattr(shutil, "rmtree", py311_only_rmtree)
    safe_rmtree(ro_dir2)
    assert called_onerror[0] is True
    assert not ro_dir2.exists()


def test_issue6_streaming_tar_pull_enforces_size_and_file_count_quotas(tmp_path: Path) -> None:
    """验证评审项 6：流式 Tar 解包对单文件大小、解包总字节数、伪造 Header 解压流与文件总数的强限额保护。"""
    def make_tar_gz(entries: list[tuple[str, bytes, int | None]]) -> Path:
        tar_path = tmp_path / f"sample-{len(entries)}-{os.urandom(4).hex()}.tar.gz"
        with tarfile.open(tar_path, mode="w:gz") as tar:
            for name, payload, declared_size in entries:
                info = tarfile.TarInfo(name=name)
                info.size = len(payload) if declared_size is None else declared_size
                tar.addfile(info, io.BytesIO(payload))
        return tar_path

    # 1. 正常小产物完整解包
    ok_tar = make_tar_gz([("output/metrics.json", b'{"summary":{"qps":1}}', None), ("output/result.csv", b"a,b\n1,2\n", None)])
    dest_ok = tmp_path / "dest_ok"
    extracted = SSHTransport._safe_stream_extract_tar_gz(ok_tar, dest_ok)
    assert set(extracted) == {"output/metrics.json", "output/result.csv"}

    # 2. 单文件超限被拦截并清理残留文件
    big_single = make_tar_gz([("output/huge.bin", b"x" * 4096, None)])
    dest_big = tmp_path / "dest_big"
    with pytest.raises(LabOpsError) as exc1:
        SSHTransport._safe_stream_extract_tar_gz(big_single, dest_big, max_single_file_bytes=1024)
    assert exc1.value.status_code == 413
    assert not (dest_big / "output" / "huge.bin").exists()

    # 3. 多文件累计解包总量超限被拦截
    multi_tar = make_tar_gz([("output/a.bin", b"a" * 900, None), ("output/b.bin", b"b" * 900, None)])
    with pytest.raises(LabOpsError) as exc2:
        SSHTransport._safe_stream_extract_tar_gz(multi_tar, tmp_path / "dest_total", max_single_file_bytes=2048, max_extracted_bytes=1500)
    assert exc2.value.status_code == 413

    # 4. 文件条目总数超限被拦截
    many_tar = make_tar_gz([(f"output/f{i}.txt", b"ok", None) for i in range(6)])
    with pytest.raises(LabOpsError) as exc3:
        SSHTransport._safe_stream_extract_tar_gz(many_tar, tmp_path / "dest_files", max_files=3)
    assert exc3.value.status_code == 413


async def test_issue7_auto_inbox_prevalidates_before_archiving_and_rolls_back_on_error(
    app_client: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证评审项 7：自主探索在写入任何正式归档目录前完成整批预校验，且入队失败时完整回滚已冻结版本。"""
    app, client, _, demo_root = app_client
    await client.post("/api/demo/enter")
    demo_c = await app.state.pool.get_or_start_demo()
    demo_headers = {"X-LabOps-Env": "demo"}

    en_res = await client.post(
        "/api/mode/enable",
        headers=demo_headers,
        json={
            "limit": 3,
            "timeout": 20,
            "allowed": ["gpu-h100-04"],
            "numa": ["gpu-h100-04/n0"],
            "gpu": ["gpu-h100-04/g0"],
        },
    )
    assert en_res.status_code == 200

    # 1. 第一组带 draft_folder，第二组引用不存在的数据集 -> 整批拒绝，且绝不留下已冻结的 v0.9.1-auto 版本！
    bad_batch_file = demo_root / "tasks" / "auto_inbox" / "atomic_reject.json"
    bad_batch_file.write_text(
        json.dumps(
            [
                {
                    "algorithm_id": "vector-hnsw",
                    "draft_folder": "search-layer",
                    "parent_id": "v0.4.1",
                    "version_id": "v0.9.1-auto",
                    "dataset_name": "SIFT1M",
                    "resources": {"server": "gpu-h100-04", "gpu_count": 1, "numa_count": 1},
                    "config": {"ef": 64},
                },
                {
                    "algorithm_id": "vector-hnsw",
                    "draft_folder": "search-layer",
                    "parent_id": "v0.4.1",
                    "version_id": "v0.9.1-auto",
                    "dataset_name": "INVALID_DATASET_NAME",
                    "resources": {"server": "gpu-h100-04", "gpu_count": 1, "numa_count": 1},
                    "config": {"ef": 128},
                },
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    await demo_c.auto_mode.process_auto_inbox_files()
    assert not bad_batch_file.exists()
    assert not (demo_root / "algos" / "vector-hnsw" / "versions" / "v0.9.1-auto").exists()
    algos_now = (await client.get("/api/algorithms", headers=demo_headers)).json()["algorithms"]
    hnsw_vers = [v["id"] for v in next(a for a in algos_now if a["id"] == "vector-hnsw")["versions"]]
    assert "v0.9.1-auto" not in hnsw_vers

    # 2. 模拟归档成功后 enqueue_jobs 异常 -> 验证自动补偿回滚机制把新建版本彻底撤回
    orig_enqueue = demo_c.scheduler.enqueue_jobs

    async def broken_enqueue(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        raise LabOpsError(500, "模拟数据库入队异常")

    monkeypatch.setattr(demo_c.scheduler, "enqueue_jobs", broken_enqueue)
    rollback_file = demo_root / "tasks" / "auto_inbox" / "rollback_check.json"
    rollback_file.write_text(
        json.dumps(
            {
                "algorithm_id": "vector-hnsw",
                "draft_folder": "search-layer",
                "parent_id": "v0.4.1",
                "version_id": "v0.9.2-auto",
                "dataset_name": "SIFT1M",
                "resources": {"server": "gpu-h100-04", "gpu_count": 1, "numa_count": 1},
                "config": {"ef": 96},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    await demo_c.auto_mode.process_auto_inbox_files()
    assert not (demo_root / "algos" / "vector-hnsw" / "versions" / "v0.9.2-auto").exists()
    algos_after = (await client.get("/api/algorithms", headers=demo_headers)).json()["algorithms"]
    hnsw_vers_after = [v["id"] for v in next(a for a in algos_after if a["id"] == "vector-hnsw")["versions"]]
    assert "v0.9.2-auto" not in hnsw_vers_after
    monkeypatch.setattr(demo_c.scheduler, "enqueue_jobs", orig_enqueue)


async def test_bilingual_agent_protocol_and_open_source_docs(app_client: Any) -> None:
    """验证 v0.3.0 中英文 AGENT_PROTOCOL 端点、工作区双语协议文件初始化，以及开源 LICENSE 与双语 Markdown 文档完整性。"""
    _, client, ws_root, demo_root = app_client

    # 1. 正式工作区默认同时生成中英文两份 AGENT_PROTOCOL
    assert (ws_root / "AGENT_PROTOCOL.md").exists()
    assert (ws_root / "AGENT_PROTOCOL.en.md").exists()

    zh_res = await client.get("/AGENT_PROTOCOL.md")
    assert zh_res.status_code == 200
    assert "科研实验管理平台的工作区协议 (AGENT_PROTOCOL)" in zh_res.text
    assert "./AGENT_PROTOCOL.en.md" in zh_res.text

    en_res = await client.get("/AGENT_PROTOCOL.en.md")
    assert en_res.status_code == 200
    assert "LabOps Workspace Protocol (AGENT_PROTOCOL)" in en_res.text
    assert "./AGENT_PROTOCOL.md" in en_res.text

    en_query_res = await client.get("/AGENT_PROTOCOL.md?lang=en")
    assert en_query_res.status_code == 200
    assert "LabOps Workspace Protocol (AGENT_PROTOCOL)" in en_query_res.text

    api_zh = await client.get("/api/protocol")
    assert api_zh.status_code == 200
    assert "科研实验管理平台的工作区协议 (AGENT_PROTOCOL)" in api_zh.text

    api_en = await client.get("/api/protocol?lang=en")
    assert api_en.status_code == 200
    assert "LabOps Workspace Protocol (AGENT_PROTOCOL)" in api_en.text

    # 2. 进入演示沙箱后同样同时具备双语协议文件
    await client.post("/api/demo/enter")
    assert (demo_root / "AGENT_PROTOCOL.md").exists()
    assert (demo_root / "AGENT_PROTOCOL.en.md").exists()

    # 3. 仓库根目录 LICENSE (Apache-2.0) 与中英文双语文档全部就位且互相链接
    repo_root = Path(__file__).resolve().parents[2]
    assert (repo_root / "LICENSE").exists()
    assert "Apache License" in (repo_root / "LICENSE").read_text(encoding="utf-8")

    readme_en = (repo_root / "README.md").read_text(encoding="utf-8")
    readme_zh = (repo_root / "README.zh-CN.md").read_text(encoding="utf-8")
    assert "./README.zh-CN.md" in readme_en
    assert "./README.md" in readme_zh

    for rel_path in [
        "软件功能.md",
        "docs/LabOps-Features.en.md",
        "docs/LabOps-原型功能与交互规格.md",
        "docs/LabOps-Functional-Specification.en.md",
        "docs/LabOps-技术方案设计.md",
        "docs/LabOps-Technical-Design.en.md",
    ]:
        assert (repo_root / rel_path).exists(), f"Missing bilingual doc: {rel_path}"


async def test_probe_host_stale_nfs_multipartition_drives_and_gpu_driver_fallback(
    app_client: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证磁盘容量探测容忍 df 非零退出码并正确汇总多分区主挂载点，以及 nvidia-smi 版本不匹配时回退识别物理显卡且禁止错误调度。"""
    import subprocess as std_subprocess
    from labops.remote_scripts import probe_host

    # 1. 模拟存在失效 NFS 挂载导致 df 退出码为 1，且 sdb 同时包含 /boot/efi (1GB) 与 /data (12TB) 两个分区
    sample_df_stdout = (
        "Filesystem           1-blocks          Used     Available Capacity Mounted on\n"
        "/dev/sda1        943940464640  867141521408   28772487168      97% /\n"
        "/dev/sdb1          1124995072       6438912    1118556160       1% /boot/efi\n"
        "/dev/sdb2      11903259082752 8495871631360 2807420211200      76% /data\n"
        "/dev/nvme0n1     943971160064  823579254784   72365273088      92% /nvme0\n"
    )
    sample_lsblk_stdout = json.dumps(
        {
            "blockdevices": [
                {
                    "name": "sda",
                    "type": "disk",
                    "rota": False,
                    "tran": None,
                    "mountpoint": None,
                    "size": 960197124096,
                    "children": [{"name": "sda1", "type": "part", "rota": False, "tran": None, "mountpoint": "/", "size": 960194674688}],
                },
                {
                    "name": "sdb",
                    "type": "disk",
                    "rota": True,
                    "tran": None,
                    "mountpoint": None,
                    "size": 12000138625024,
                    "children": [
                        {"name": "sdb1", "type": "part", "rota": True, "tran": None, "mountpoint": "/boot/efi", "size": 1127219200},
                        {"name": "sdb2", "type": "part", "rota": True, "tran": None, "mountpoint": "/data", "size": 11999009308672},
                    ],
                },
                {
                    "name": "nvme0n1",
                    "type": "disk",
                    "rota": False,
                    "tran": "nvme",
                    "mountpoint": "/nvme0",
                    "size": 960197124096,
                },
            ]
        }
    )

    def fake_drive_run(cmd: list[str], **kwargs: Any) -> std_subprocess.CompletedProcess[str]:
        if cmd[0] == "lsblk":
            return std_subprocess.CompletedProcess(cmd, 0, sample_lsblk_stdout, "")
        # 模拟 df 因 Stale file handle 返回退出码 1，但 stdout 仍完整输出本地磁盘记录
        return std_subprocess.CompletedProcess(cmd, 1, sample_df_stdout, "df: /3t: Stale file handle\n")

    monkeypatch.setattr(probe_host.subprocess, "run", fake_drive_run)
    drives, disk_pct = probe_host.probe_drives({}, {}, 0.2)
    assert len(drives) == 3
    by_id = {d["id"]: d for d in drives}
    assert by_id["sda"]["used"] > 800
    assert by_id["nvme0n1"]["used"] > 750
    # sdb 必须选取大容量主数据挂载点 /data 而非 1GB 的 /boot/efi，且累加真实已用容量
    assert by_id["sdb"]["mount"] == "/data"
    assert by_id["sdb"]["used"] > 7900
    assert by_id["sdb"]["capacity"] > 11000
    assert disk_pct > 70

    # 2. 模拟 nvidia-smi 驱动版本不匹配报错退出 (returncode=1)，验证捕获 gpuError 并回退枚举 8 张 RTX 3090 且绝不误判为空闲可调度
    def fake_gpu_run(cmd: list[str], **kwargs: Any) -> std_subprocess.CompletedProcess[str]:
        return std_subprocess.CompletedProcess(
            cmd,
            1,
            "Failed to initialize NVML: Driver/library version mismatch\nNVML library version: 595.112\n",
            "",
        )

    monkeypatch.setattr(probe_host.shutil, "which", lambda _: "/usr/bin/nvidia-smi")
    monkeypatch.setattr(probe_host.subprocess, "run", fake_gpu_run)
    monkeypatch.setattr(probe_host, "_read_kernel_nvidia_version", lambda: "595.99.02")
    monkeypatch.setattr(
        probe_host,
        "_fallback_discover_physical_gpus",
        lambda: [("NVIDIA GeForce RTX 3090", 0 if i < 3 else 1) for i in range(8)],
    )
    g_models, g_busy, g_mem, g_numa, g_err = probe_host.probe_gpus()
    assert len(g_models) == 8
    assert g_models[0] == "NVIDIA GeForce RTX 3090"
    assert g_busy == [-1] * 8
    assert g_numa == [0, 0, 0, 1, 1, 1, 1, 1]
    assert "Driver/library version mismatch" in g_err
    assert "595.99.02" in g_err

    # 3. 验证调度器在存在 gpuError / busy=-1 时绝不将驱动故障显卡当作空闲显卡分配
    app, _, _, _ = app_client
    prod_c = await app.state.pool.get_prod()
    fake_srv = {
        "cpuThreshold": 25.0,
        "gpuThreshold": 10.0,
        "numa": [{"id": 0, "cpu": 5}, {"id": 1, "cpu": 5}],
        "gpu": g_models,
        "gpuBusy": g_busy,
        "gpuMemory": g_mem,
        "gpuNuma": g_numa,
        "gpuError": g_err,
    }
    fake_job = {
        "req_numa_count": 0,
        "req_gpu_count": 1,
        "is_auto": 0,
        "req_numa_ids_json": None,
        "allow_numa_ids_json": None,
        "allow_gpu_ids_json": None,
    }
    c_numa, c_gpu, missing = prod_c.scheduler._select_topology_resources(fake_srv, set(), set(), fake_job)
    assert c_numa == []
    assert c_gpu == []
    assert any("驱动异常暂不可调度" in m for m in missing)


