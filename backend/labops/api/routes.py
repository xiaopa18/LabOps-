from __future__ import annotations

import asyncio
from pathlib import PurePosixPath
from typing import Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse

from ..domain.schemas import (
    ActiveWorkspaceRequest,
    AlgorithmCreateRequest,
    ArchiveVersionRequest,
    DatasetUpsertRequest,
    ModeDisableRequest,
    ModeEnableRequest,
    PairBenchmarkRequest,
    ProbeIntervalRequest,
    ProgramConfigRequest,
    RejectDraftRequest,
    ReportUpsertRequest,
    ServerCreateRequest,
    ServerUpdateRequest,
    SimulateAutoRequest,
    TaskSubmitRequest,
    WorkspaceUpsertRequest,
    is_safe_leaf,
    is_valid_version_id,
)
from ..domain.workspace_fs import (
    diff_snapshots,
    parse_csv_rfc4180,
    read_run_output_dir,
    read_snapshot,
    safe_workspace_path,
)
from ..errors import LabOpsError

router = APIRouter(prefix="/api")


async def _services(request: Request) -> Any:
    pool = request.app.state.pool
    env_flag = (
        request.headers.get("x-labops-env", "").lower() == "demo"
        or request.query_params.get("env", "").lower() == "demo"
    )
    return await pool.get_or_start_demo() if env_flag else await pool.get_prod()


async def _build_bootstrap_payload(c: Any) -> dict[str, Any]:
    ws_info, algos, datasets, srv_state, inbox, runs, reports, mode = await asyncio.gather(
        c.catalog.list_workspaces_and_tags(),
        c.catalog.list_algorithms(),
        c.catalog.list_datasets(),
        c.servers.list_servers_state(),
        c.workspace.get_inbox_items(),
        c.scheduler.list_runs(),
        c.catalog.list_reports(),
        c.auto_mode.get_mode_state(),
    )
    return {
        "isDemo": bool(c.settings.is_demo),
        "workspaceLabel": "demo_workspace/" if c.settings.is_demo else "exp_workspace/",
        **ws_info,
        "algorithms": algos,
        "datasets": datasets,
        **srv_state,
        "inbox": inbox,
        "runs": runs,
        "reports": reports,
        "mode": mode,
        "scannedAt": c.workspace.last_scanned_at,
    }


@router.get("/events")
async def sse_events(request: Request) -> StreamingResponse:
    c = await _services(request)
    return StreamingResponse(
        c.events.subscribe(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/bootstrap")
async def get_bootstrap(request: Request) -> dict[str, Any]:
    c = await _services(request)
    return await _build_bootstrap_payload(c)


# ==================== 独立演示沙箱控制接口 ====================


@router.post("/demo/enter")
async def enter_demo_sandbox(request: Request) -> dict[str, Any]:
    pool = request.app.state.pool
    demo_c = await pool.get_or_start_demo()
    return await _build_bootstrap_payload(demo_c)


@router.post("/demo/reset")
async def reset_demo_sandbox(request: Request) -> dict[str, Any]:
    pool = request.app.state.pool
    demo_c = await pool.reset_demo()
    return await _build_bootstrap_payload(demo_c)


# ==================== 原型兼容工作区接口 ====================


@router.get("/workspace")
async def get_workspace_compat(request: Request) -> dict[str, Any]:
    c = await _services(request)
    return await c.workspace.get_workspace_snapshot()


@router.post("/workspace/refresh")
async def refresh_workspace_compat(request: Request) -> dict[str, Any]:
    c = await _services(request)
    return await c.workspace.scan_and_reconcile()


@router.get("/workspace/draft")
async def preview_draft_compat(
    request: Request,
    algo: str = Query(...),
    folder: str = Query(...),
    revision: str | None = Query(None),
) -> dict[str, Any]:
    c = await _services(request)
    if not is_safe_leaf(algo) or not is_safe_leaf(folder):
        raise LabOpsError(404, "草稿目录已移走，请刷新收件箱。")
    target = safe_workspace_path(c.workspace.root, "algos", algo, "drafts", folder)
    if not target.is_dir():
        raise LabOpsError(404, "草稿目录已移走，请刷新收件箱。")
    return await asyncio.to_thread(read_snapshot, target, revision)


@router.get("/workspace/version")
async def preview_version_compat(
    request: Request,
    algo: str = Query(...),
    version: str = Query(...),
) -> dict[str, Any]:
    c = await _services(request)
    if not is_safe_leaf(algo) or not is_valid_version_id(version):
        raise LabOpsError(404, "找不到此版本的本地目录。")
    target = safe_workspace_path(c.workspace.root, "algos", algo, "versions", version)
    if not target.is_dir():
        raise LabOpsError(404, "找不到此版本的本地目录。")
    return await asyncio.to_thread(read_snapshot, target, None)


@router.post("/workspace/archive")
async def archive_version_compat(request: Request, body: ArchiveVersionRequest) -> dict[str, Any]:
    c = await _services(request)
    result = await c.workspace.archive_version(
        algo_id=body.algo,
        folder=body.folder,
        parent_id=body.parent,
        version_id=body.version,
        expected_draft_rev=body.revision,
        expected_parent_rev=body.parentRevision or None,
        message=body.message,
        is_auto=False,
    )
    snapshot = await c.workspace.get_workspace_snapshot()
    return {"result": result, "workspace": snapshot, "algorithms": await c.catalog.list_algorithms()}


@router.get("/workspace/output")
async def read_output_compat(request: Request, path: str = Query(...)) -> dict[str, Any]:
    c = await _services(request)
    return await asyncio.to_thread(read_run_output_dir, c.workspace.root, path)


# ==================== 收件箱与多文件 Diff ====================


@router.get("/inbox")
async def list_inbox(request: Request) -> dict[str, Any]:
    c = await _services(request)
    return {
        "items": await c.workspace.get_inbox_items(),
        "scannedAt": c.workspace.last_scanned_at,
    }


@router.post("/inbox/refresh")
async def refresh_inbox(request: Request) -> dict[str, Any]:
    c = await _services(request)
    await c.workspace.scan_and_reconcile()
    return {
        "items": await c.workspace.get_inbox_items(),
        "algorithms": await c.catalog.list_algorithms(),
        "datasets": await c.catalog.list_datasets(),
        "reports": await c.catalog.list_reports(),
        "scannedAt": c.workspace.last_scanned_at,
    }


@router.post("/inbox/reject")
async def reject_inbox_item(request: Request, body: RejectDraftRequest) -> dict[str, Any]:
    c = await _services(request)
    await c.workspace.reject_draft(body.id, body.revision)
    return {"items": await c.workspace.get_inbox_items()}


@router.get("/diff/draft")
async def get_draft_diff(
    request: Request,
    algo: str = Query(...),
    folder: str = Query(...),
    parent: str = Query(""),
) -> dict[str, Any]:
    c = await _services(request)
    if not is_safe_leaf(algo) or not is_safe_leaf(folder):
        raise LabOpsError(400, "参数格式无效。")
    draft_dir = safe_workspace_path(c.workspace.root, "algos", algo, "drafts", folder)
    if not draft_dir.is_dir():
        raise LabOpsError(404, "草稿目录已移走，请刷新收件箱。")

    clean_parent = parent.strip()
    parent_dir = None
    if clean_parent:
        if not is_valid_version_id(clean_parent):
            raise LabOpsError(400, "前驱版本号格式无效。")
        parent_dir = safe_workspace_path(c.workspace.root, "algos", algo, "versions", clean_parent)
        if not parent_dir.is_dir():
            raise LabOpsError(404, "找不到此前驱版本的本地目录。")

    def _compute() -> dict[str, Any]:
        parent_snap = read_snapshot(parent_dir) if parent_dir else {"snapshot": {}, "revision": "EMPTY"}
        draft_snap = read_snapshot(draft_dir)
        diff = diff_snapshots(parent_snap["snapshot"], draft_snap["snapshot"])
        return {
            **diff,
            "draftRevision": draft_snap["revision"],
            "parentRevision": parent_snap["revision"],
        }

    return await asyncio.to_thread(_compute)


@router.get("/diff/versions")
async def get_versions_diff(
    request: Request,
    algo: str = Query(...),
    head: str = Query(...),
    base: str = Query(""),
) -> dict[str, Any]:
    c = await _services(request)
    if not is_safe_leaf(algo) or not is_valid_version_id(head):
        raise LabOpsError(400, "目标版本无效。")
    head_dir = safe_workspace_path(c.workspace.root, "algos", algo, "versions", head)
    if not head_dir.is_dir():
        raise LabOpsError(404, "找不到目标版本的本地目录。")

    base_dir = None
    if base:
        if not is_valid_version_id(base):
            raise LabOpsError(400, "基准版本无效。")
        base_dir = safe_workspace_path(c.workspace.root, "algos", algo, "versions", base)
        if not base_dir.is_dir():
            raise LabOpsError(404, "找不到基准版本的本地目录。")

    def _compute() -> dict[str, Any]:
        before_snap = read_snapshot(base_dir)["snapshot"] if base_dir else {}
        after_snap = read_snapshot(head_dir)["snapshot"]
        return diff_snapshots(before_snap, after_snap)

    return await asyncio.to_thread(_compute)


# ==================== 研究组与工作区筛选 ====================


@router.get("/workspaces")
async def list_workspaces(request: Request) -> dict[str, Any]:
    c = await _services(request)
    return await c.catalog.list_workspaces_and_tags()


@router.post("/workspaces")
async def create_workspace(request: Request, body: WorkspaceUpsertRequest) -> dict[str, Any]:
    c = await _services(request)
    item = await c.catalog.upsert_workspace(body.name, body.tags)
    return {"item": item, **(await c.catalog.list_workspaces_and_tags())}


@router.put("/workspaces/{ws_id}")
async def update_workspace(request: Request, ws_id: str, body: WorkspaceUpsertRequest) -> dict[str, Any]:
    c = await _services(request)
    item = await c.catalog.upsert_workspace(body.name, body.tags, ws_id=ws_id)
    return {"item": item, **(await c.catalog.list_workspaces_and_tags())}


@router.delete("/workspaces/{ws_id}")
async def delete_workspace(request: Request, ws_id: str) -> dict[str, Any]:
    c = await _services(request)
    return await c.catalog.delete_workspace(ws_id)


@router.post("/workspaces/active")
async def set_active_workspace(request: Request, body: ActiveWorkspaceRequest) -> dict[str, Any]:
    c = await _services(request)
    active = await c.catalog.set_active_workspace(body.workspace_id)
    return {"activeGroup": active}


# ==================== 服务器探测与性能基准 ====================


@router.get("/servers")
async def list_servers(request: Request) -> dict[str, Any]:
    c = await _services(request)
    return await c.servers.list_servers_state()


@router.post("/servers")
async def add_server(request: Request, body: ServerCreateRequest) -> dict[str, Any]:
    c = await _services(request)
    server = await c.servers.add_server(body.alias, body.title)
    return {"server": server, **(await c.servers.list_servers_state())}


@router.put("/servers/probe-interval")
async def update_probe_interval(request: Request, body: ProbeIntervalRequest) -> dict[str, Any]:
    c = await _services(request)
    interval = await c.servers.set_probe_interval(body.interval)
    return {"probeInterval": interval}


@router.put("/servers/{alias}")
async def update_server_endpoint(request: Request, alias: str, body: ServerUpdateRequest) -> dict[str, Any]:
    c = await _services(request)
    server = await c.servers.update_server(
        alias,
        title=body.title,
        cpu_threshold=body.cpuThreshold,
        gpu_threshold=body.gpuThreshold,
    )
    return {"server": server, **(await c.servers.list_servers_state())}


@router.delete("/servers/{alias}")
async def delete_server_endpoint(request: Request, alias: str) -> dict[str, Any]:
    c = await _services(request)
    await c.servers.delete_server(alias)
    return {
        "datasets": await c.catalog.list_datasets(),
        **(await c.servers.list_servers_state()),
    }


@router.post("/servers/probe")
async def probe_all_servers(request: Request) -> dict[str, Any]:
    c = await _services(request)
    state = await c.servers.probe_all_servers()
    c.scheduler.wake()
    return state


@router.post("/servers/{alias}/probe")
async def probe_single_server(request: Request, alias: str) -> dict[str, Any]:
    c = await _services(request)
    server = await c.servers.probe_server(alias)
    c.scheduler.wake()
    return {"server": server, **(await c.servers.list_servers_state())}


@router.post("/servers/{alias}/benchmarks/single")
async def benchmark_server_devices(request: Request, alias: str) -> dict[str, Any]:
    c = await _services(request)
    return await c.servers.run_single_benchmarks(alias)


@router.post("/servers/{alias}/benchmarks/pair")
async def benchmark_server_pairs(request: Request, alias: str, body: PairBenchmarkRequest) -> dict[str, Any]:
    c = await _services(request)
    return await c.servers.run_pair_benchmarks(
        alias,
        body.kind,
        batch=body.batch,
        source=body.source,
        target=body.target,
    )


# ==================== 算法库与数据集 ====================


@router.get("/algorithms")
async def list_algorithms(request: Request) -> dict[str, Any]:
    c = await _services(request)
    return {"algorithms": await c.catalog.list_algorithms()}


@router.post("/algorithms")
async def create_algorithm_endpoint(request: Request, body: AlgorithmCreateRequest) -> dict[str, Any]:
    c = await _services(request)
    algo = await c.catalog.create_algorithm(
        algo_id=body.id,
        name=body.name,
        description=body.description,
        lang=body.lang,
        tags=body.tags,
        build=body.build,
        launch=body.launch,
        create_starter_draft=body.createStarterDraft,
    )
    return {
        "algorithm": algo,
        "algorithms": await c.catalog.list_algorithms(),
        "inbox": await c.workspace.get_inbox_items(),
        **(await c.catalog.list_workspaces_and_tags()),
    }


@router.put("/algorithms/{algo_id}/program")
async def update_algorithm_program(request: Request, algo_id: str, body: ProgramConfigRequest) -> dict[str, Any]:
    c = await _services(request)
    algo = await c.catalog.update_program_config(
        algo_id,
        name=body.name,
        description=body.description,
        lang=body.lang,
        tags=body.tags,
        build=body.build,
        launch=body.launch,
    )
    return {"algorithm": algo, **(await c.catalog.list_workspaces_and_tags())}


@router.delete("/algorithms/{algo_id}")
async def delete_algorithm_endpoint(request: Request, algo_id: str) -> dict[str, Any]:
    c = await _services(request)
    await c.catalog.delete_algorithm(algo_id)
    return {
        "algorithms": await c.catalog.list_algorithms(),
        "inbox": await c.workspace.get_inbox_items(),
        **(await c.catalog.list_workspaces_and_tags()),
    }


@router.get("/datasets")
async def list_datasets(request: Request) -> dict[str, Any]:
    c = await _services(request)
    return {"datasets": await c.catalog.list_datasets()}


@router.post("/datasets")
async def create_dataset(request: Request, body: DatasetUpsertRequest) -> dict[str, Any]:
    c = await _services(request)
    ds = await c.catalog.upsert_dataset(
        name=body.name,
        data_type=body.type,
        size=body.size,
        desc=body.desc,
        tree=body.tree,
        loading=body.loading,
        tags=body.tags,
        paths=body.paths,
    )
    return {"dataset": ds, "datasets": await c.catalog.list_datasets(), **(await c.catalog.list_workspaces_and_tags())}


@router.put("/datasets/{ds_id}")
async def update_dataset(request: Request, ds_id: str, body: DatasetUpsertRequest) -> dict[str, Any]:
    c = await _services(request)
    ds = await c.catalog.upsert_dataset(
        name=body.name,
        data_type=body.type,
        size=body.size,
        desc=body.desc,
        tree=body.tree,
        loading=body.loading,
        tags=body.tags,
        paths=body.paths,
        ds_id=ds_id,
    )
    return {"dataset": ds, "datasets": await c.catalog.list_datasets(), **(await c.catalog.list_workspaces_and_tags())}


@router.delete("/datasets/{ds_id}")
async def delete_dataset_endpoint(request: Request, ds_id: str) -> dict[str, Any]:
    c = await _services(request)
    await c.catalog.delete_dataset(ds_id)
    return {
        "datasets": await c.catalog.list_datasets(),
        **(await c.catalog.list_workspaces_and_tags()),
    }


# ==================== 实验运行与队列调度 ====================


@router.get("/runs")
async def list_runs(request: Request) -> dict[str, Any]:
    c = await _services(request)
    return {"runs": await c.scheduler.list_runs()}


@router.get("/runs/{run_id}")
async def get_run_detail(request: Request, run_id: str) -> dict[str, Any]:
    c = await _services(request)
    return {"run": await c.scheduler.get_run_serialized(run_id)}


@router.delete("/runs/{run_id}")
async def delete_run_endpoint(request: Request, run_id: str) -> dict[str, Any]:
    c = await _services(request)
    await c.scheduler.delete_run(run_id)
    return {"runs": await c.scheduler.list_runs()}


@router.get("/runs/{run_id}/csv")
async def get_run_csv_page(
    request: Request,
    run_id: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=200),
) -> dict[str, Any]:
    c = await _services(request)
    run = await c.scheduler.get_run_serialized(run_id)
    csv_path = safe_workspace_path(c.workspace.root, "runs", run_id, "output", "result.csv")
    if not csv_path.is_file():
        return {"headers": [], "rows": [], "totalRows": 0, "page": page, "totalPages": 1, "truncated": False}

    def _read_page() -> dict[str, Any]:
        size = csv_path.stat().st_size
        max_read = 8 * 1024 * 1024
        with open(csv_path, "rb") as fh:
            raw = fh.read(min(size, max_read))
        truncated = size > max_read
        parsed = parse_csv_rfc4180(raw.decode("utf-8", errors="replace"), truncated=truncated)
        total_rows = len(parsed["rows"])
        total_pages = max(1, (total_rows + page_size - 1) // page_size)
        safe_page = min(page, total_pages)
        start = (safe_page - 1) * page_size
        return {
            "headers": parsed["headers"],
            "rows": parsed["rows"][start : start + page_size],
            "totalRows": total_rows,
            "page": safe_page,
            "totalPages": total_pages,
            "truncated": truncated,
            "outputPath": run["outputPath"],
        }

    return await asyncio.to_thread(_read_page)


@router.post("/runs/validate")
async def validate_task_payload(request: Request, body: TaskSubmitRequest) -> dict[str, Any]:
    c = await _services(request)
    jobs = await c.scheduler.validate_payload(body.payload)
    return {"valid": True, "count": len(jobs), "message": f"校验通过，可以提交 {len(jobs)} 个任务。"}


@router.post("/runs")
async def submit_task_payload(request: Request, body: TaskSubmitRequest) -> dict[str, Any]:
    c = await _services(request)
    jobs = await c.scheduler.validate_payload(body.payload)
    created = await c.scheduler.enqueue_jobs(jobs, draft_id=body.draft_id)
    return {
        "created": created,
        "runs": await c.scheduler.list_runs(),
        "inbox": await c.workspace.get_inbox_items(),
    }


@router.post("/runs/{run_id}/cancel")
async def cancel_run_endpoint(request: Request, run_id: str) -> dict[str, Any]:
    c = await _services(request)
    cancelled = await c.scheduler.cancel_run(run_id)
    return {
        "run": cancelled,
        "runs": await c.scheduler.list_runs(),
        **(await c.servers.list_servers_state()),
    }


@router.post("/runs/{run_id}/refresh-output")
async def refresh_run_output_endpoint(request: Request, run_id: str) -> dict[str, Any]:
    c = await _services(request)
    run = await c.scheduler.refresh_run_output_from_disk(run_id)
    return {"run": run}


@router.post("/runs/advance")
async def advance_queue_endpoint(request: Request) -> dict[str, Any]:
    c = await _services(request)
    summary = await c.scheduler.advance_simulation_step()
    return {
        **summary,
        "runs": await c.scheduler.list_runs(),
        "mode": await c.auto_mode.get_mode_state(),
        **(await c.servers.list_servers_state()),
    }


# ==================== 运行模式与自主探索 ====================


@router.get("/mode")
async def get_mode_endpoint(request: Request) -> dict[str, Any]:
    c = await _services(request)
    return await c.auto_mode.get_mode_state()


@router.post("/mode/enable")
async def enable_mode_endpoint(request: Request, body: ModeEnableRequest) -> dict[str, Any]:
    c = await _services(request)
    return await c.auto_mode.enable_auto_mode(
        limit=body.limit,
        timeout=body.timeout,
        allowed=body.allowed,
        numa=body.numa,
        gpu=body.gpu,
    )


@router.post("/mode/disable")
async def disable_mode_endpoint(request: Request, body: ModeDisableRequest) -> dict[str, Any]:
    c = await _services(request)
    return await c.auto_mode.trip_to_review_mode(body.reason, event_type="MANUAL_OFF")


@router.post("/mode/clear-notice")
async def clear_mode_notice_endpoint(request: Request, body: dict[str, Any] | None = None) -> dict[str, Any]:
    c = await _services(request)
    return await c.auto_mode.clear_notice()


@router.post("/mode/simulate")
async def simulate_auto_endpoint(request: Request, body: SimulateAutoRequest) -> dict[str, Any]:
    c = await _services(request)
    res = await c.auto_mode.simulate_auto_scenario(body.scenario)
    return {
        **res,
        "algorithms": await c.catalog.list_algorithms(),
        "runs": await c.scheduler.list_runs(),
    }


@router.get("/mode/logs")
async def list_mode_audit_logs(request: Request) -> dict[str, Any]:
    c = await _services(request)
    logs = await c.db.fetch_all("SELECT * FROM mode_audit_logs ORDER BY id DESC LIMIT 50")
    return {"logs": logs}


# ==================== 报告归档与协议文件 ====================


@router.get("/reports")
async def list_reports_endpoint(request: Request) -> dict[str, Any]:
    c = await _services(request)
    return {"reports": await c.catalog.list_reports()}


@router.post("/reports")
async def upsert_report_endpoint(request: Request, body: ReportUpsertRequest) -> dict[str, Any]:
    c = await _services(request)
    rep = await c.catalog.upsert_report(
        filename=body.filename,
        name=body.name,
        tags=body.tags,
        runs=body.runs,
        body=body.body,
    )
    return {
        "report": rep,
        "reports": await c.catalog.list_reports(),
        **(await c.catalog.list_workspaces_and_tags()),
    }


@router.delete("/reports")
async def delete_report_endpoint(request: Request, path: str = Query(...)) -> dict[str, Any]:
    c = await _services(request)
    await c.catalog.delete_report(path)
    return {
        "reports": await c.catalog.list_reports(),
        **(await c.catalog.list_workspaces_and_tags()),
    }


@router.get("/reports-assets/{rel_path:path}")
async def get_report_asset(request: Request, rel_path: str) -> FileResponse:
    c = await _services(request)
    posix_rel = PurePosixPath(rel_path)
    if posix_rel.is_absolute() or ".." in posix_rel.parts:
        raise LabOpsError(403, "非法静态资源路径。")
    target = safe_workspace_path(c.workspace.root, "reports", *posix_rel.parts)
    if not target.is_file():
        raise LabOpsError(404, "报告附件不存在。")
    return FileResponse(target)


@router.get("/protocol", response_class=PlainTextResponse)
async def get_agent_protocol_md(request: Request, lang: str = Query("zh-CN")) -> str:
    from ..protocol_template import AGENT_PROTOCOL_EN_MD, AGENT_PROTOCOL_MD

    c = await _services(request)
    want_en = lang.lower().startswith("en")
    fname = "AGENT_PROTOCOL.en.md" if want_en else "AGENT_PROTOCOL.md"
    p = safe_workspace_path(c.workspace.root, fname)
    if p.is_file():
        return p.read_text(encoding="utf-8")
    return AGENT_PROTOCOL_EN_MD if want_en else AGENT_PROTOCOL_MD
