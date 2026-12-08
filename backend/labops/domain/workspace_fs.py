from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import time
import uuid
from pathlib import Path, PurePosixPath
from typing import Any

from ..errors import LabOpsError
from .schemas import is_safe_leaf, is_valid_version_id, parse_tags, validate_dataset_tree

PROTOCOL_ROOT_FILES = {"version.json", "commit.md", "ready", "diff.patch"}
IGNORED_DIRECTORIES = {".git", ".venv", "__pycache__", "build", "node_modules", ".labops"}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def safe_workspace_path(root: Path, *parts: str) -> Path:
    root_resolved = root.resolve()
    candidate = root_resolved.joinpath(*parts).resolve()
    if candidate != root_resolved and not candidate.is_relative_to(root_resolved):
        raise LabOpsError(403, "非法的路径访问，已超出工作区范围。")
    return candidate


def set_readonly(path: Path) -> None:
    if os.name == "nt":
        os.chmod(path, stat.S_IREAD)
    else:
        os.chmod(path, 0o444)


def safe_rmtree(target: Path) -> None:
    if not target.exists():
        return

    def _unlock_and_retry(func: Any, path_str: str) -> None:
        try:
            os.chmod(path_str, stat.S_IWRITE | stat.S_IREAD)
            func(path_str)
        except OSError:
            pass

    if sys.version_info >= (3, 12):
        shutil.rmtree(target, onexc=lambda func, path_str, _exc: _unlock_and_retry(func, path_str))
    else:
        shutil.rmtree(target, onerror=lambda func, path_str, _exc_info: _unlock_and_retry(func, path_str))


def write_text_lf(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(content)


def read_small_text(path: Path, max_bytes: int = 64 * 1024) -> str:
    try:
        st = path.lstat()
    except OSError:
        return ""
    if not stat.S_ISREG(st.st_mode) or st.st_size > max_bytes:
        return ""
    try:
        return path.read_text(encoding="utf-8").lstrip("\ufeff")
    except (OSError, UnicodeDecodeError):
        return ""


def scan_code_tree(target_dir: Path) -> dict[str, Any]:
    """扫描草稿或版本目录，返回文件列表、文件夹列表、最新修改时间和确定性快照指纹。"""
    try:
        root_st = target_dir.lstat()
    except OSError as exc:
        raise LabOpsError(404, "版本或草稿目录已移走。") from exc
    if not stat.S_ISDIR(root_st.st_mode):
        raise LabOpsError(404, "版本或草稿目录已移走。")

    files: list[dict[str, Any]] = []
    folders: list[str] = []
    stamps: list[Any] = []
    changed_at = int(root_st.st_mtime * 1000)

    def visit(rel_posix: str) -> None:
        nonlocal changed_at
        here = target_dir if not rel_posix else target_dir.joinpath(*rel_posix.split("/"))
        try:
            entries = sorted(os.scandir(here), key=lambda e: e.name)
        except OSError:
            return
        for entry in entries:
            if not is_safe_leaf(entry.name):
                continue
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode):
                continue
            name_posix = f"{rel_posix}/{entry.name}" if rel_posix else entry.name
            root_lower = entry.name.lower() if not rel_posix else ""
            if root_lower in PROTOCOL_ROOT_FILES and root_lower != "commit.md":
                continue
            if stat.S_ISDIR(st.st_mode):
                if entry.name in IGNORED_DIRECTORIES or entry.name.startswith(".archive-"):
                    continue
                folders.append(name_posix)
                stamps.append([name_posix, "/"])
                visit(name_posix)
            elif stat.S_ISREG(st.st_mode):
                mtime_ms = int(st.st_mtime * 1000)
                changed_at = max(changed_at, mtime_ms)
                try:
                    file_hash = sha256_bytes(Path(entry.path).read_bytes()) if st.st_size <= 8 * 1024 * 1024 else f"size:{st.st_size}:{st.st_mtime_ns}"
                except OSError:
                    file_hash = f"size:{st.st_size}:{st.st_mtime_ns}"
                stamps.append([name_posix, st.st_size, file_hash])
                if root_lower != "commit.md":
                    files.append({"name": name_posix, "size": st.st_size, "mtime": mtime_ms, "hash": file_hash})

    visit("")
    revision = sha256_text(json.dumps(stamps, separators=(",", ":")))
    return {
        "files": files,
        "folders": folders,
        "changedAt": changed_at,
        "revision": revision,
    }


def read_snapshot(target_dir: Path, expected_revision: str | None = None) -> dict[str, Any]:
    tree = scan_code_tree(target_dir)
    if expected_revision and expected_revision != tree["revision"]:
        raise LabOpsError(409, "目录已更新，正在刷新文件变更。")

    snapshot: dict[str, Any] = {}
    remaining = 384 * 1024
    for file_info in tree["files"]:
        rel_name = file_info["name"]
        full_path = target_dir.joinpath(*rel_name.split("/"))
        if file_info["size"] > 8 * 1024 * 1024:
            snapshot[rel_name] = {
                "reason": "文件过大，已登记路径。",
                "size": file_info["size"],
                "lastModified": file_info["mtime"],
            }
            continue
        raw = full_path.read_bytes()
        if len(raw) <= min(remaining, 128 * 1024) and b"\x00" not in raw:
            try:
                text = raw.decode("utf-8")
                snapshot[rel_name] = text
                remaining -= len(raw)
                continue
            except UnicodeDecodeError:
                pass
        snapshot[rel_name] = {
            "digest": sha256_bytes(raw),
            "reason": "二进制、非 UTF-8 或超限文件已按内容指纹比较。",
        }

    if scan_code_tree(target_dir)["revision"] != tree["revision"]:
        raise LabOpsError(409, "读取期间目录发生变化，请刷新后核对。")
    return {"snapshot": snapshot, "revision": tree["revision"]}


def _split_lines(text: str) -> list[str]:
    if not text:
        return []
    normalized = text.replace("\r\n", "\n")
    parts = normalized.split("\n")
    if parts and parts[-1] == "":
        parts.pop()
    return parts


def _compact_context(rows: list[list[Any]]) -> list[list[Any]]:
    if len(rows) < 180:
        return rows
    compact: list[list[Any]] = []
    idx = 0
    total = len(rows)
    while idx < total:
        if rows[idx][0] != "same":
            compact.append(rows[idx])
            idx += 1
            continue
        start = idx
        while idx < total and rows[idx][0] == "same":
            idx += 1
        span = idx - start
        if span < 12:
            compact.extend(rows[start:idx])
        else:
            compact.extend(rows[start : start + 3])
            compact.append(["gap", None, None, span - 6])
            compact.extend(rows[idx - 3 : idx])
    return compact


def compare_text_lines(before: str, after: str) -> dict[str, Any] | None:
    a = _split_lines(before)
    b = _split_lines(after)
    if len(a) + len(b) > 8000:
        return None
    matcher = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
    rows: list[list[Any]] = []
    added = 0
    removed = 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for offset in range(i2 - i1):
                rows.append(["same", i1 + offset + 1, j1 + offset + 1, a[i1 + offset]])
        elif tag == "delete":
            for pos in range(i1, i2):
                rows.append(["minus", pos + 1, None, a[pos]])
                removed += 1
        elif tag == "insert":
            for pos in range(j1, j2):
                rows.append(["plus", None, pos + 1, b[pos]])
                added += 1
        elif tag == "replace":
            for pos in range(i1, i2):
                rows.append(["minus", pos + 1, None, a[pos]])
                removed += 1
            for pos in range(j1, j2):
                rows.append(["plus", None, pos + 1, b[pos]])
                added += 1
    return {"rows": _compact_context(rows), "added": added, "removed": removed}


def diff_snapshots(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    paths = sorted(set(before.keys()) | set(after.keys()))
    files: list[dict[str, Any]] = []
    total_added = 0
    total_removed = 0
    partial = False

    for path in paths:
        has_old = path in before
        has_new = path in after
        old_val = before.get(path)
        new_val = after.get(path)
        if has_old and has_new:
            if old_val == new_val:
                continue
            if isinstance(old_val, dict) and isinstance(new_val, dict) and old_val.get("digest") and old_val.get("digest") == new_val.get("digest"):
                continue

        status = "added" if not has_old else ("deleted" if not has_new else "modified")
        old_text = "" if not has_old else old_val
        new_text = "" if not has_new else new_val
        if not isinstance(old_text, str) or not isinstance(new_text, str):
            reason = (old_val.get("reason") if isinstance(old_val, dict) else None) or (
                new_val.get("reason") if isinstance(new_val, dict) else None
            )
            uncertain = any(isinstance(v, dict) and not v.get("digest") for v in (old_val, new_val))
            files.append(
                {
                    "path": path,
                    "status": "uncompared" if (status == "modified" and uncertain) else status,
                    "reason": reason or "此文件没有文本预览。",
                }
            )
            partial = True
            continue

        line_diff = compare_text_lines(old_text, new_text)
        if line_diff is None:
            files.append({"path": path, "status": status, "reason": "变更范围较大，已跳过逐行预览。"})
            partial = True
            continue
        if status == "modified" and line_diff["added"] == 0 and line_diff["removed"] == 0:
            files.append({"path": path, "status": status, "added": 0, "removed": 0, "reason": "仅行尾格式发生变化。"})
            continue

        total_added += line_diff["added"]
        total_removed += line_diff["removed"]
        files.append({"path": path, "status": status, **line_diff})

    return {
        "files": files,
        "totals": {"added": total_added, "removed": total_removed, "partial": partial},
    }


def generate_unified_patch(parent_dir: Path | None, target_dir: Path, parent_label: str, target_label: str) -> str:
    """生成兼容 diff -ruN 语义的统一补丁文本（跨平台纯 Python 实现）。"""
    old_snap = read_snapshot(parent_dir)["snapshot"] if parent_dir and parent_dir.exists() else {}
    new_snap = read_snapshot(target_dir)["snapshot"]
    paths = sorted(set(old_snap.keys()) | set(new_snap.keys()))
    chunks: list[str] = []

    for rel in paths:
        old_val = old_snap.get(rel)
        new_val = new_snap.get(rel)
        if old_val == new_val:
            continue
        if isinstance(old_val, dict) or isinstance(new_val, dict):
            old_digest = old_val.get("digest", "none") if isinstance(old_val, dict) else (sha256_text(old_val) if isinstance(old_val, str) else "none")
            new_digest = new_val.get("digest", "none") if isinstance(new_val, dict) else (sha256_text(new_val) if isinstance(new_val, str) else "none")
            if old_digest != new_digest:
                chunks.append(f"Binary files {parent_label}/{rel} ({old_digest[:12]}) and {target_label}/{rel} ({new_digest[:12]}) differ\n")
            continue
        old_lines = [f"{line}\n" for line in _split_lines(old_val or "")]
        new_lines = [f"{line}\n" for line in _split_lines(new_val or "")]
        from_file = "/dev/null" if rel not in old_snap else f"{parent_label}/{rel}"
        to_file = "/dev/null" if rel not in new_snap else f"{target_label}/{rel}"
        diff_iter = difflib.unified_diff(old_lines, new_lines, fromfile=from_file, tofile=to_file, lineterm="\n")
        chunks.extend(diff_iter)

    return "".join(chunks)


def write_dataset_files(workspace_root: Path, dataset: dict[str, Any]) -> None:
    ds_id = dataset["id"]
    if not is_safe_leaf(ds_id):
        raise LabOpsError(400, "数据集标识不合法。")
    ds_dir = safe_workspace_path(workspace_root, "datasets", ds_id)
    ds_dir.mkdir(parents=True, exist_ok=True)
    meta = {
        "id": ds_id,
        "name": dataset["name"],
        "type": dataset["type"],
        "size": dataset["size"],
        "tags": dataset["tags"],
        "paths": dataset["paths"],
    }
    readme = (
        f"# {dataset['name']}\n\n"
        f"## 构造背景\n\n{dataset['desc'].strip()}\n\n"
        f"## 目录结构\n\n```text\n{dataset['tree'].strip()}\n```\n\n"
        f"## 读取流程\n\n{dataset['loading'].strip()}\n"
    )
    write_text_lf(ds_dir / "meta.json", json.dumps(meta, ensure_ascii=False, indent=2) + "\n")
    write_text_lf(ds_dir / "README.md", readme)


def parse_dataset_files(ds_dir: Path) -> dict[str, Any] | None:
    meta_text = read_small_text(ds_dir / "meta.json")
    if not meta_text:
        return None
    try:
        meta = json.loads(meta_text)
    except json.JSONDecodeError:
        return None
    readme = read_small_text(ds_dir / "README.md", max_bytes=256 * 1024)
    desc = ""
    tree_spec = ""
    loading = ""

    bg_match = re.search(r"##\s*构造背景\s*\n+(.*?)(?=\n##\s|\Z)", readme, flags=re.DOTALL)
    tree_match = re.search(r"##\s*目录结构\s*\n+```(?:text)?\n(.*?)\n```", readme, flags=re.DOTALL)
    load_match = re.search(r"##\s*读取流程\s*\n+(.*?)(?=\n##\s|\Z)", readme, flags=re.DOTALL)
    if bg_match:
        desc = bg_match.group(1).strip()
    if tree_match:
        tree_spec = tree_match.group(1).strip()
    if load_match:
        loading = load_match.group(1).strip()
    if not desc and readme:
        desc = readme.strip()

    try:
        if tree_spec:
            validate_dataset_tree(tree_spec)
    except LabOpsError:
        pass

    return {
        "id": str(meta.get("id") or ds_dir.name),
        "name": str(meta.get("name") or ds_dir.name),
        "type": str(meta.get("type") or "未分类"),
        "size": str(meta.get("size") or "—"),
        "desc": desc or "未填写构造背景。",
        "tree": tree_spec or "README.md",
        "loading": loading or "按 meta.json 中登记的服务器路径读取。",
        "tags": parse_tags(meta.get("tags") or []),
        "paths": meta.get("paths") if isinstance(meta.get("paths"), dict) else {},
    }


def write_report_markdown(workspace_root: Path, report: dict[str, Any]) -> None:
    rel = PurePosixPath(report["rel_path"])
    if len(rel.parts) < 2 or rel.parts[0] != "reports":
        raise LabOpsError(400, "报告路径必须位于 reports/ 目录下。")
    target = safe_workspace_path(workspace_root, *rel.parts)
    frontmatter = (
        "---\n"
        f"title: {json.dumps(report['name'], ensure_ascii=False)}\n"
        f"tags: {json.dumps(report.get('tags', []), ensure_ascii=False)}\n"
        f"runs: {json.dumps(report.get('runs', []), ensure_ascii=False)}\n"
        f"date: {json.dumps(report.get('date', ''), ensure_ascii=False)}\n"
        "---\n\n"
    )
    body = report.get("body") or f"# {report['name']}\n\n{report['desc']}\n"
    write_text_lf(target, frontmatter + body)


def parse_report_markdown(workspace_root: Path, file_path: Path) -> dict[str, Any] | None:
    raw = read_small_text(file_path, max_bytes=512 * 1024)
    if not raw:
        return None
    st = file_path.stat()
    rel_posix = file_path.resolve().relative_to(workspace_root.resolve()).as_posix()

    title = file_path.stem
    tags: list[str] = []
    runs: list[str] = []
    date_label = time.strftime("%m-%d %H:%M", time.localtime(st.st_mtime))
    body = raw

    if raw.startswith("---\n"):
        end_idx = raw.find("\n---\n", 4)
        if end_idx != -1:
            fm_block = raw[4:end_idx]
            body = raw[end_idx + 5 :].strip()
            for line in fm_block.splitlines():
                if ":" not in line:
                    continue
                k, v = line.split(":", 1)
                k = k.strip().lower()
                v = v.strip()
                try:
                    parsed = json.loads(v)
                except json.JSONDecodeError:
                    parsed = v.strip("'\"")
                if k == "title" and isinstance(parsed, str) and parsed:
                    title = parsed
                elif k == "tags":
                    tags = parse_tags(parsed if isinstance(parsed, (list, str)) else [])
                elif k == "runs" and isinstance(parsed, list):
                    runs = [str(r) for r in parsed if str(r).strip()]
                elif k == "date" and isinstance(parsed, str) and parsed:
                    date_label = parsed

    heading_match = re.search(r"^#\s+(.+)$", body, flags=re.MULTILINE)
    if title == file_path.stem and heading_match:
        title = heading_match.group(1).strip()

    mentioned_runs = re.findall(r"\bRUN-\d+\b", body)
    for run_id in mentioned_runs:
        if run_id not in runs:
            runs.append(run_id)

    paragraphs = [
        line.strip()
        for line in body.splitlines()
        if line.strip() and not line.strip().startswith("#") and not line.strip().startswith("![")
    ]
    summary = paragraphs[0] if paragraphs else body[:240].strip()

    return {
        "path": rel_posix,
        "name": title,
        "tags": tags,
        "runs": runs,
        "date": date_label,
        "desc": summary,
        "body": body,
        "mtime_ms": int(st.st_mtime * 1000),
    }


def parse_csv_rfc4180(source: str, truncated: bool = False) -> dict[str, Any]:
    if not source:
        return {"headers": [], "rows": []}
    text = source.lstrip("\ufeff")
    records: list[list[str]] = []
    row: list[str] = []
    field_chars: list[str] = []
    quoted = False
    touched = False
    idx = 0
    length = len(text)

    while idx < length:
        ch = text[idx]
        if quoted:
            if ch == '"' and idx + 1 < length and text[idx + 1] == '"':
                field_chars.append('"')
                idx += 2
                continue
            if ch == '"':
                quoted = False
            else:
                field_chars.append(ch)
            idx += 1
            continue

        if ch == '"' and not field_chars:
            quoted = True
            touched = True
            idx += 1
            continue
        if ch == ",":
            row.append("".join(field_chars))
            field_chars = []
            touched = True
            idx += 1
            continue
        if ch in ("\n", "\r"):
            if ch == "\r" and idx + 1 < length and text[idx + 1] == "\n":
                idx += 1
            row.append("".join(field_chars))
            records.append(row)
            row = []
            field_chars = []
            touched = False
            idx += 1
            continue
        field_chars.append(ch)
        touched = True
        idx += 1

    if quoted and not truncated:
        raise LabOpsError(422, "result.csv 中有未闭合的引号。")
    if touched and not truncated:
        row.append("".join(field_chars))
        records.append(row)

    if not records:
        return {"headers": [], "rows": []}
    raw_headers = records[0]
    data_rows = records[1:]
    col_count = max([len(raw_headers), *(len(r) for r in data_rows)]) if data_rows else len(raw_headers)
    headers = [raw_headers[i] if i < len(raw_headers) and raw_headers[i] else f"列 {i + 1}" for i in range(col_count)]
    return {"headers": headers, "rows": data_rows}


def read_run_output_dir(workspace_root: Path, output_rel_path: str) -> dict[str, Any]:
    match = re.match(r"^runs/([a-z0-9._\-]+)/output/?$", (output_rel_path or "").strip(), flags=re.IGNORECASE)
    if not match:
        raise LabOpsError(404, f"请在 {output_rel_path or 'output_path'} 放置 metrics.json 和 result.csv。")
    run_id = match.group(1)
    out_dir = safe_workspace_path(workspace_root, "runs", run_id, "output")
    metrics_file = out_dir / "metrics.json"
    csv_file = out_dir / "result.csv"
    if not metrics_file.is_file() or not csv_file.is_file():
        raise LabOpsError(404, f"请在 {output_rel_path} 放置 metrics.json 和 result.csv。")

    limit = 256 * 1024
    if metrics_file.stat().st_size > limit:
        raise LabOpsError(422, "metrics.json 超出摘要预览大小限制。")
    try:
        metrics_doc = json.loads(metrics_file.read_text(encoding="utf-8").lstrip("\ufeff"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise LabOpsError(422, "无法解析 metrics.json。") from exc

    summary = metrics_doc.get("summary") if isinstance(metrics_doc, dict) else None
    if (
        not isinstance(summary, dict)
        or any(v is not None and not isinstance(v, (int, float, str, bool)) for v in summary.values())
    ):
        raise LabOpsError(422, "metrics.json 需要一个由标量值组成的 summary 对象。")

    csv_size = csv_file.stat().st_size
    with open(csv_file, "rb") as fh:
        raw_csv = fh.read(min(csv_size, limit))
    csv_text = raw_csv.decode("utf-8", errors="replace")
    csv_truncated = csv_size > limit
    parse_csv_rfc4180(csv_text, truncated=csv_truncated)

    return {
        "metricsDocument": metrics_doc,
        "metrics": summary,
        "artifacts": metrics_doc.get("artifacts") if isinstance(metrics_doc.get("artifacts"), dict) else {},
        "resultCsv": csv_text,
        "csvTruncated": csv_truncated,
    }


def archive_draft_to_version(
    workspace_root: Path,
    *,
    algo_id: str,
    draft_folder: str,
    parent_id: str | None,
    version_id: str,
    expected_draft_rev: str | None,
    expected_parent_rev: str | None,
    message: str,
    is_auto: bool = False,
) -> dict[str, Any]:
    """原子归档草稿目录为正式只读版本，生成 version.json、commit.md 与 diff.patch。"""
    if not is_safe_leaf(algo_id) or not is_safe_leaf(draft_folder) or not is_valid_version_id(version_id):
        raise LabOpsError(400, "请检查算法标识、草稿目录和新版本号。")
    if parent_id is not None and not is_valid_version_id(parent_id):
        raise LabOpsError(400, "前驱版本号格式无效。")
    if len(message) > 12_000:
        raise LabOpsError(400, "提交说明最多 12000 字。")

    algo_dir = safe_workspace_path(workspace_root, "algos", algo_id)
    versions_root = algo_dir / "versions"
    versions_root.mkdir(parents=True, exist_ok=True)
    draft_dir = safe_workspace_path(workspace_root, "algos", algo_id, "drafts", draft_folder)
    if not draft_dir.is_dir():
        raise LabOpsError(409, "草稿目录已移走或变更，请刷新收件箱。")

    parent_dir: Path | None = None
    if parent_id:
        parent_dir = safe_workspace_path(workspace_root, "algos", algo_id, "versions", parent_id)
        if not parent_dir.is_dir():
            raise LabOpsError(409, "前驱版本目录不存在，请刷新收件箱。")

    existing_names = {entry.name.lower(): entry.name for entry in versions_root.iterdir() if entry.is_dir()}
    if version_id.lower() in existing_names:
        raise LabOpsError(409, "此算法已经有该版本号，请填写新版本号。")

    draft_tree = scan_code_tree(draft_dir)
    if not draft_tree["files"]:
        raise LabOpsError(409, "草稿目录中没有可归档的代码文件。")
    if expected_draft_rev and draft_tree["revision"] != expected_draft_rev:
        raise LabOpsError(409, "草稿目录已更新，请核对最新 Diff 后提交。")
    if parent_dir is not None and expected_parent_rev:
        parent_tree = scan_code_tree(parent_dir)
        if parent_tree["revision"] != expected_parent_rev:
            raise LabOpsError(409, "前驱版本已发生变动，请刷新后重试。")

    target_dir = versions_root / version_id
    stage_dir = versions_root / f".archive-{uuid.uuid4().hex[:10]}"
    stage_dir.mkdir(parents=True, exist_ok=False)
    try:
        for folder in draft_tree["folders"]:
            stage_dir.joinpath(*folder.split("/")).mkdir(parents=True, exist_ok=True)
        for file_item in draft_tree["files"]:
            rel_parts = file_item["name"].split("/")
            src_file = draft_dir.joinpath(*rel_parts)
            dst_file = stage_dir.joinpath(*rel_parts)
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src_file, dst_file)

        if scan_code_tree(draft_dir)["revision"] != draft_tree["revision"]:
            raise LabOpsError(409, "归档期间草稿文件发生改动，请核对最新 Diff 后提交。")

        now_ms = int(time.time() * 1000)
        date_str = time.strftime("%m/%d", time.localtime(now_ms / 1000))
        note = message.strip() or f"更新 {version_id}"
        patch_text = generate_unified_patch(
            parent_dir,
            stage_dir,
            parent_id or "empty",
            version_id,
        )
        metadata = {
            "id": version_id,
            "parent_id": parent_id,
            "date": date_str,
            "auto": bool(is_auto),
            "source": {"folder": draft_folder, "revision": draft_tree["revision"]},
            "created_at": now_ms,
        }
        write_text_lf(stage_dir / "version.json", json.dumps(metadata, ensure_ascii=False, indent=2) + "\n")
        write_text_lf(stage_dir / "commit.md", note + "\n")
        write_text_lf(stage_dir / "diff.patch", patch_text)

        readonly_targets = [
            *[stage_dir.joinpath(*f["name"].split("/")) for f in draft_tree["files"]],
            stage_dir / "version.json",
            stage_dir / "commit.md",
            stage_dir / "diff.patch",
        ]
        for file_target in readonly_targets:
            set_readonly(file_target)

        if target_dir.exists():
            raise LabOpsError(409, "此算法已经有该版本号，请填写新版本号。")
        stage_dir.rename(target_dir)

        archived_tree = scan_code_tree(target_dir)
        return {
            "algo": algo_id,
            "id": version_id,
            "parent": parent_id,
            "date": date_str,
            "auto": bool(is_auto),
            "note": note.splitlines()[0],
            "message": note,
            "source_folder": draft_folder,
            "source_revision": draft_tree["revision"],
            "tree_revision": archived_tree["revision"],
            "diff_patch_rel": f"algos/{algo_id}/versions/{version_id}/diff.patch",
            "path": f"algos/{algo_id}/versions/{version_id}/",
            "created_at": now_ms,
        }
    finally:
        if stage_dir.exists():
            safe_rmtree(stage_dir)
