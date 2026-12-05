from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, Field

from ..errors import LabOpsError

SAFE_LEAF_DISABLED_CHARS = re.compile(r'[\\/:<>"|?*\x00-\x1f]')
WINDOWS_RESERVED_NAMES = re.compile(r"^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)", re.IGNORECASE)
VERSION_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._+\-]{0,79}$", re.IGNORECASE)
SSH_ALIAS_RE = re.compile(r"^[\w.\-]+$")

ALLOWED_RESOURCE_KEYS = {"server", "gpu_count", "numa_count", "numa_ids", "exclusive_numa"}
REQUIRED_JOB_KEYS = {"algorithm_id", "version_id", "dataset_name", "resources", "config"}
AUTO_OPTIONAL_JOB_KEYS = {"draft_folder", "parent_id", "commit_message"}


def is_safe_leaf(name: Any) -> bool:
    if not isinstance(name, str) or not name or name in {".", ".."}:
        return False
    if SAFE_LEAF_DISABLED_CHARS.search(name):
        return False
    if name[-1] in {" ", "."}:
        return False
    if WINDOWS_RESERVED_NAMES.match(name):
        return False
    return True


def is_valid_version_id(value: Any) -> bool:
    return is_safe_leaf(value) and bool(VERSION_ID_RE.match(value))


def parse_tags(raw: str | list[str]) -> list[str]:
    if isinstance(raw, list):
        items = [str(item).strip() for item in raw]
    else:
        items = [part.strip() for part in re.split(r"[,，]", str(raw))]
    seen: set[str] = set()
    result: list[str] = []
    for tag in items:
        if tag and tag not in seen:
            seen.add(tag)
            result.append(tag)
    return result


def validate_dataset_tree(tree_text: str) -> list[dict[str, Any]]:
    """校验目录结构定义并构建多层树结构，检测非法路径及同路径文件/文件夹冲突。"""
    roots: dict[str, dict[str, Any]] = {}
    lines = [line.strip().replace("\\", "/") for line in (tree_text or "").splitlines()]
    non_empty = [line for line in lines if line]
    if not non_empty:
        raise LabOpsError(400, "请填写数据集目录结构。")
    for path in non_empty:
        is_dir_leaf = path.endswith("/")
        stripped = path[:-1] if is_dir_leaf else path
        parts = stripped.split("/")
        if any((not p or p in {".", ".."} or ":" in p or any(ord(c) < 32 for c in p)) for p in parts):
            raise LabOpsError(400, "目录结构需要使用相对路径，请检查空白路径及 “..”。")
        level = roots
        for idx, name in enumerate(parts):
            folder = idx < len(parts) - 1 or is_dir_leaf
            if name not in level:
                level[name] = {"name": name, "folder": folder, "children": {}}
            node = level[name]
            if node["folder"] != folder:
                raise LabOpsError(400, f"{name} 同时被登记为文件和文件夹，请检查目录结构。")
            level = node["children"]

    def serialize(level_map: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
        ordered = sorted(level_map.values(), key=lambda item: (0 if item["folder"] else 1, item["name"]))
        return [
            {"name": item["name"], "folder": item["folder"], "children": serialize(item["children"])}
            for item in ordered
        ]

    return serialize(roots)


def parse_job_resources(resources: Any, host_topology: dict[str, Any], server_alias: str) -> dict[str, Any]:
    if not isinstance(resources, dict) or isinstance(resources, list):
        raise LabOpsError(400, "resources 必须是 JSON 对象。")
    extra = set(resources.keys()) - ALLOWED_RESOURCE_KEYS
    if extra:
        raise LabOpsError(400, "resources 只接受 server、gpu_count、numa_count、numa_ids 和兼容字段 exclusive_numa。")

    has_count = "numa_count" in resources
    has_ids = "numa_ids" in resources
    has_legacy = "exclusive_numa" in resources
    if not has_count and not has_ids and not has_legacy:
        raise LabOpsError(400, "请用 numa_count 指定需要独占的 NUMA 节点数，0 表示共享 CPU。")
    if has_legacy and not isinstance(resources["exclusive_numa"], bool):
        raise LabOpsError(400, "exclusive_numa 必须是布尔值。")

    numa_total = len(host_topology.get("numa") or [])
    gpu_total = len(host_topology.get("gpu") or [])

    ids: list[int] | None = None
    if has_ids:
        raw_ids = resources["numa_ids"]
        if (
            not isinstance(raw_ids, list)
            or any(isinstance(x, bool) or not isinstance(x, int) or x < 0 or x >= numa_total for x in raw_ids)
            or len(set(raw_ids)) != len(raw_ids)
        ):
            raise LabOpsError(400, "numa_ids 必须是目标服务器上存在且不重复的 NUMA 节点编号数组。")
        ids = list(raw_ids)

    if has_count:
        count = resources["numa_count"]
    elif ids is not None:
        count = len(ids)
    else:
        count = 1 if resources["exclusive_numa"] else 0

    if isinstance(count, bool) or not isinstance(count, int) or count < 0 or count > numa_total:
        raise LabOpsError(400, f"numa_count 必须是 0 至 {numa_total} 的整数。")
    if ids is not None and len(ids) != count:
        raise LabOpsError(400, "numa_ids 的长度必须等于 numa_count。")
    if has_legacy and resources["exclusive_numa"] != (count > 0):
        raise LabOpsError(400, "exclusive_numa 与请求的 NUMA 节点数冲突。")

    gpu_count = resources.get("gpu_count")
    if isinstance(gpu_count, bool) or not isinstance(gpu_count, int) or gpu_count < 0 or gpu_count > gpu_total:
        raise LabOpsError(400, f"gpu_count 必须是 0 至 {gpu_total} 的整数。")

    result: dict[str, Any] = {
        "server": server_alias,
        "gpu_count": gpu_count,
        "numa_count": count,
        "numa_ids": ids,
    }
    return result


class WorkspaceUpsertRequest(BaseModel):
    name: str
    tags: list[str]


class ActiveWorkspaceRequest(BaseModel):
    workspace_id: str = ""


class ServerCreateRequest(BaseModel):
    alias: str
    title: str = ""


class ServerUpdateRequest(BaseModel):
    title: str = ""
    cpuThreshold: float = Field(default=25.0, ge=1.0, le=100.0)
    gpuThreshold: float = Field(default=10.0, ge=1.0, le=100.0)


class ProbeIntervalRequest(BaseModel):
    interval: int = Field(..., ge=5)


class PairBenchmarkRequest(BaseModel):
    kind: str
    batch: bool = False
    source: int | None = None
    target: int | None = None


class AlgorithmCreateRequest(BaseModel):
    id: str = ""
    name: str
    description: str = ""
    lang: str = "Python"
    tags: list[str] | str = Field(default_factory=list)
    build: str = ""
    launch: str = ""
    createStarterDraft: bool = False


class ProgramConfigRequest(BaseModel):
    name: str | None = None
    description: str | None = None
    lang: str
    tags: list[str] | str = Field(default_factory=list)
    build: str = ""
    launch: str


class DatasetUpsertRequest(BaseModel):
    name: str
    type: str
    size: str
    desc: str
    tree: str
    loading: str
    tags: list[str] | str = Field(default_factory=list)
    paths: dict[str, str] = Field(default_factory=dict)


class ArchiveVersionRequest(BaseModel):
    algo: str
    folder: str
    parent: str | None = None
    version: str
    revision: str
    parentRevision: str = ""
    message: str = ""


class ReportUpsertRequest(BaseModel):
    filename: str = ""
    name: str
    tags: list[str] | str = Field(default_factory=list)
    runs: list[str] = Field(default_factory=list)
    body: str


class RejectDraftRequest(BaseModel):
    id: str
    revision: str


class TaskSubmitRequest(BaseModel):
    payload: dict[str, Any] | list[dict[str, Any]]
    draft_id: str | None = None


class ModeEnableRequest(BaseModel):
    limit: int
    timeout: int
    allowed: list[str]
    numa: list[str] = Field(default_factory=list)
    gpu: list[str] = Field(default_factory=list)


class ModeDisableRequest(BaseModel):
    reason: str = "已手动切回审阅模式。"


class SimulateAutoRequest(BaseModel):
    scenario: str = "normal"
