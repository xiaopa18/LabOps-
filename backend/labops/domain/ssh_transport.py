from __future__ import annotations

import asyncio
import io
import os
import re
import shlex
import stat
import sys
import tarfile
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from ..errors import LabOpsError
from .schemas import SSH_ALIAS_RE
from .workspace_fs import IGNORED_DIRECTORIES, is_safe_leaf

DEFAULT_MAX_COMPRESSED_BYTES = 128 * 1024 * 1024
DEFAULT_MAX_EXTRACTED_BYTES = 256 * 1024 * 1024
DEFAULT_MAX_SINGLE_FILE_BYTES = 64 * 1024 * 1024
DEFAULT_MAX_EXTRACT_FILES = 500
STREAM_CHUNK_SIZE = 64 * 1024


@dataclass(slots=True)
class CommandResult:
    returncode: int
    stdout: bytes
    stderr: bytes

    @property
    def stdout_text(self) -> str:
        return self.stdout.decode("utf-8", errors="replace")

    @property
    def stderr_text(self) -> str:
        return self.stderr.decode("utf-8", errors="replace")


def list_ssh_config_hosts(ssh_config_path: Path | None = None) -> set[str]:
    """解析 ~/.ssh/config 中显式配置的非通配 Host 别名集合。"""
    cfg = ssh_config_path or (Path.home() / ".ssh" / "config")
    if not cfg.is_file():
        return set()
    aliases: set[str] = set()
    try:
        content = cfg.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return set()
    for raw_line in content.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        match = re.match(r"^Host\s+(.+)$", line, flags=re.IGNORECASE)
        if not match:
            continue
        for token in match.group(1).split():
            token = token.strip("\"'")
            if token and "*" not in token and "?" not in token and not token.startswith("!"):
                aliases.add(token)
    return aliases


class SSHTransport:
    """跨平台无状态系统 OpenSSH 传输封装（支持沙箱传输阻断与流式限额解包）。"""

    def __init__(
        self,
        ssh_binary: str = "ssh",
        max_concurrency_per_host: int = 2,
        *,
        allow_real_ssh: bool = True,
    ) -> None:
        self.ssh_binary = ssh_binary
        self._max_concurrency = max_concurrency_per_host
        self.allow_real_ssh = allow_real_ssh
        self._semaphores: dict[str, asyncio.Semaphore] = {}

    def _ensure_real_ssh_allowed(self) -> None:
        if not self.allow_real_ssh:
            raise LabOpsError(403, "演示沙箱已启用传输层隔离，禁止连接或操作真实 SSH 主机。")

    def _sem(self, alias: str) -> asyncio.Semaphore:
        key = alias.lower()
        if key not in self._semaphores:
            self._semaphores[key] = asyncio.Semaphore(self._max_concurrency)
        return self._semaphores[key]

    def validate_alias(self, alias: str) -> str:
        cleaned = (alias or "").strip()
        if not cleaned or not SSH_ALIAS_RE.match(cleaned) or cleaned.startswith("-"):
            raise LabOpsError(400, "请输入有效的 SSH Host 别名（仅允许字母、数字、点、下划线和连字符）。")
        return cleaned

    def _base_ssh_args(self, alias: str, connect_timeout: int = 8) -> list[str]:
        args = [
            self.ssh_binary,
            "-o",
            "BatchMode=yes",
            "-o",
            f"ConnectTimeout={connect_timeout}",
            "-o",
            "ServerAliveInterval=15",
            "-o",
            "ServerAliveCountMax=2",
            "-o",
            "StrictHostKeyChecking=accept-new",
        ]
        if sys.platform != "win32":
            ctrl_dir = Path.home() / ".ssh"
            if ctrl_dir.is_dir():
                args.extend(
                    [
                        "-o",
                        "ControlMaster=auto",
                        "-o",
                        f"ControlPath={ctrl_dir / 'labops-%C'}",
                        "-o",
                        "ControlPersist=60s",
                    ]
                )
        args.append(alias)
        return args

    async def inspect_host_config(self, alias: str) -> dict[str, str]:
        self._ensure_real_ssh_allowed()
        alias = self.validate_alias(alias)
        proc = await asyncio.create_subprocess_exec(
            self.ssh_binary,
            "-G",
            alias,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=5.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            proc.kill()
            await proc.wait()
            raise
        if proc.returncode != 0:
            return {"alias": alias, "hostname": alias, "port": "22", "user": ""}
        info: dict[str, str] = {"alias": alias}
        for line in stdout.decode("utf-8", errors="replace").splitlines():
            parts = line.strip().split(" ", 1)
            if len(parts) == 2 and parts[0] in {"hostname", "user", "port"}:
                info[parts[0]] = parts[1]
        return info

    async def exec_command(
        self,
        alias: str,
        remote_command: str,
        *,
        stdin_bytes: bytes | None = None,
        timeout: float = 30.0,
        connect_timeout: int = 8,
    ) -> CommandResult:
        self._ensure_real_ssh_allowed()
        alias = self.validate_alias(alias)
        cmd = [*self._base_ssh_args(alias, connect_timeout=connect_timeout), remote_command]
        async with self._sem(alias):
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE if stdin_bytes is not None else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                stdout, stderr = await asyncio.wait_for(proc.communicate(stdin_bytes), timeout=timeout)
            except asyncio.TimeoutError as exc:
                proc.kill()
                await proc.wait()
                raise LabOpsError(504, f"SSH 命令在主机 {alias} 上执行超时。") from exc
            except asyncio.CancelledError:
                proc.kill()
                await proc.wait()
                raise
            return CommandResult(returncode=proc.returncode or 0, stdout=stdout, stderr=stderr)

    async def run_script(
        self,
        alias: str,
        script_text: str,
        *,
        interpreter: str = "sh -s",
        timeout: float = 30.0,
    ) -> CommandResult:
        payload = script_text.replace("\r\n", "\n").encode("utf-8")
        return await self.exec_command(alias, interpreter, stdin_bytes=payload, timeout=timeout)

    def pack_directory_to_tar_gz(self, source_dir: Path, extra_files: dict[str, bytes] | None = None) -> bytes:
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz", format=tarfile.PAX_FORMAT) as tar:
            if source_dir.is_dir():
                for root_str, dirnames, filenames in os.walk(source_dir, followlinks=False):
                    dirnames[:] = [
                        d
                        for d in sorted(dirnames)
                        if d not in IGNORED_DIRECTORIES and not d.startswith(".archive-") and is_safe_leaf(d)
                    ]
                    rel_root = Path(root_str).relative_to(source_dir)
                    for fname in sorted(filenames):
                        if not is_safe_leaf(fname):
                            continue
                        fpath = Path(root_str) / fname
                        try:
                            st = fpath.lstat()
                        except OSError:
                            continue
                        if not stat.S_ISREG(st.st_mode):
                            continue
                        arcname = (rel_root / fname).as_posix() if rel_root != Path(".") else fname
                        data = fpath.read_bytes()
                        info = tarfile.TarInfo(name=arcname)
                        info.size = len(data)
                        info.mtime = int(st.st_mtime)
                        info.mode = 0o755 if fname.endswith(".sh") else 0o644
                        tar.addfile(info, io.BytesIO(data))
            if extra_files:
                for arcname, raw_bytes in extra_files.items():
                    info = tarfile.TarInfo(name=arcname)
                    info.size = len(raw_bytes)
                    info.mode = 0o755 if arcname.endswith(".sh") else 0o644
                    tar.addfile(info, io.BytesIO(raw_bytes))
        return buf.getvalue()

    async def push_directory(
        self,
        alias: str,
        source_dir: Path,
        remote_dir: str,
        *,
        extra_files: dict[str, bytes] | None = None,
        timeout: float = 90.0,
    ) -> None:
        self._ensure_real_ssh_allowed()
        archive_bytes = await asyncio.to_thread(self.pack_directory_to_tar_gz, source_dir, extra_files)
        quoted_dir = self._quote_remote_dir(remote_dir)
        remote_cmd = f"mkdir -p {quoted_dir} && tar -xzf - -C {quoted_dir}"
        res = await self.exec_command(alias, remote_cmd, stdin_bytes=archive_bytes, timeout=timeout)
        if res.returncode != 0:
            raise LabOpsError(502, f"推送文件到 {alias} 失败：{res.stderr_text.strip() or 'SSH 传输异常'}")

    async def pull_directory_items(
        self,
        alias: str,
        remote_dir: str,
        items: list[str],
        local_dest: Path,
        *,
        timeout: float = 90.0,
        connect_timeout: int = 8,
        max_compressed_bytes: int = DEFAULT_MAX_COMPRESSED_BYTES,
        max_extracted_bytes: int = DEFAULT_MAX_EXTRACTED_BYTES,
        max_single_file_bytes: int = DEFAULT_MAX_SINGLE_FILE_BYTES,
        max_files: int = DEFAULT_MAX_EXTRACT_FILES,
    ) -> list[str]:
        """流式拉取远端目录项并落地解包，严格限制压缩流总量、解包总字节数、单文件字节数与文件总数。"""
        self._ensure_real_ssh_allowed()
        alias = self.validate_alias(alias)
        quoted_dir = self._quote_remote_dir(remote_dir)
        safe_items = " ".join(shlex.quote(item) for item in items)
        remote_cmd = (
            f"cd {quoted_dir} && existing=''; "
            f"for f in {safe_items}; do [ -e \"$f\" ] && existing=\"$existing $f\"; done; "
            f"if [ -n \"$existing\" ]; then tar -czf - $existing; fi"
        )
        cmd = [*self._base_ssh_args(alias, connect_timeout=connect_timeout), remote_cmd]

        fd, tmp_archive_str = tempfile.mkstemp(prefix="labops-pull-", suffix=".tar.gz")
        os.close(fd)
        tmp_archive = Path(tmp_archive_str)
        compressed_bytes = 0

        try:
            async with self._sem(alias):
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                assert proc.stdout is not None
                assert proc.stderr is not None
                deadline = time.monotonic() + timeout

                async def _drain_stderr() -> bytes:
                    assert proc.stderr is not None
                    chunks: list[bytes] = []
                    collected = 0
                    while True:
                        part = await proc.stderr.read(8192)
                        if not part:
                            break
                        if collected < 32768:
                            keep = part[: 32768 - collected]
                            chunks.append(keep)
                            collected += len(keep)
                    return b"".join(chunks)

                stderr_task = asyncio.create_task(_drain_stderr())
                try:
                    with open(tmp_archive, "wb") as out_fh:
                        while True:
                            rem = deadline - time.monotonic()
                            if rem <= 0:
                                raise asyncio.TimeoutError
                            chunk = await asyncio.wait_for(proc.stdout.read(STREAM_CHUNK_SIZE), timeout=rem)
                            if not chunk:
                                break
                            compressed_bytes += len(chunk)
                            if compressed_bytes > max_compressed_bytes:
                                proc.kill()
                                await proc.wait()
                                raise LabOpsError(
                                    413,
                                    f"远端回传压缩包超过安全上限 ({max_compressed_bytes // (1024 * 1024)} MiB)，已中止产物回收。",
                                )
                            out_fh.write(chunk)
                    rem_wait = max(0.5, deadline - time.monotonic())
                    await asyncio.wait_for(proc.wait(), timeout=rem_wait)
                    stderr_bytes = await asyncio.wait_for(stderr_task, timeout=2.0)
                except asyncio.TimeoutError as exc:
                    proc.kill()
                    await proc.wait()
                    stderr_task.cancel()
                    await asyncio.gather(stderr_task, return_exceptions=True)
                    raise LabOpsError(504, f"从主机 {alias} 回收运行产物超时。") from exc
                except asyncio.CancelledError:
                    proc.kill()
                    await proc.wait()
                    stderr_task.cancel()
                    await asyncio.gather(stderr_task, return_exceptions=True)
                    raise
                except Exception:
                    stderr_task.cancel()
                    await asyncio.gather(stderr_task, return_exceptions=True)
                    raise

            if (proc.returncode or 0) != 0:
                err_msg = stderr_bytes.decode("utf-8", errors="replace").strip()
                raise LabOpsError(502, f"回收 {alias} 运行产物失败：{err_msg or f'退出码 {proc.returncode}'}")
            if compressed_bytes == 0:
                return []

            return await asyncio.to_thread(
                self._safe_stream_extract_tar_gz,
                tmp_archive,
                local_dest,
                max_extracted_bytes=max_extracted_bytes,
                max_single_file_bytes=max_single_file_bytes,
                max_files=max_files,
            )
        finally:
            try:
                tmp_archive.unlink(missing_ok=True)
            except OSError:
                pass

    @staticmethod
    def _quote_remote_dir(remote_dir: str) -> str:
        if remote_dir == "~":
            return '"$HOME"'
        if remote_dir.startswith("~/"):
            rest = remote_dir[2:].replace('"', '\\"')
            return f'"$HOME/{rest}"'
        return shlex.quote(remote_dir)

    @staticmethod
    def _safe_stream_extract_tar_gz(
        archive_path: Path,
        dest_dir: Path,
        *,
        max_extracted_bytes: int = DEFAULT_MAX_EXTRACTED_BYTES,
        max_single_file_bytes: int = DEFAULT_MAX_SINGLE_FILE_BYTES,
        max_files: int = DEFAULT_MAX_EXTRACT_FILES,
    ) -> list[str]:
        """以 r|gz 纯流式模式解包，逐块核计真实解压字节数与条目数，拦截路径穿越、软硬链接与解压炸弹。"""
        dest_resolved = dest_dir.resolve()
        dest_resolved.mkdir(parents=True, exist_ok=True)
        extracted: list[str] = []
        total_extracted = 0
        entry_count = 0

        try:
            with tarfile.open(archive_path, mode="r|gz") as tar:
                for member in tar:
                    rel = PurePosixPath(member.name)
                    if rel.is_absolute() or ".." in rel.parts or not rel.parts:
                        continue
                    if member.issym() or member.islnk() or member.isdev() or member.isfifo():
                        continue
                    target = dest_resolved.joinpath(*rel.parts).resolve()
                    if target != dest_resolved and not target.is_relative_to(dest_resolved):
                        continue

                    entry_count += 1
                    if entry_count > max_files:
                        raise LabOpsError(413, f"远端回传产物文件数超过上限 ({max_files} 项)，已中止解包。")

                    if member.isdir():
                        target.mkdir(parents=True, exist_ok=True)
                        continue
                    if not member.isfile():
                        continue

                    if member.size > max_single_file_bytes:
                        raise LabOpsError(
                            413,
                            f"产物文件 {rel.as_posix()} 超出单文件上限 ({max_single_file_bytes // (1024 * 1024)} MiB)。",
                        )
                    if total_extracted + member.size > max_extracted_bytes:
                        raise LabOpsError(
                            413,
                            f"回传产物解包总量超出上限 ({max_extracted_bytes // (1024 * 1024)} MiB)。",
                        )

                    src_f = tar.extractfile(member)
                    if src_f is None:
                        continue

                    target.parent.mkdir(parents=True, exist_ok=True)
                    file_written = 0
                    try:
                        with open(target, "wb") as dst_fh:
                            while True:
                                chunk = src_f.read(STREAM_CHUNK_SIZE)
                                if not chunk:
                                    break
                                file_written += len(chunk)
                                total_extracted += len(chunk)
                                if file_written > max_single_file_bytes:
                                    raise LabOpsError(
                                        413,
                                        f"产物文件 {rel.as_posix()} 实际解压大小超出上限 ({max_single_file_bytes // (1024 * 1024)} MiB)。",
                                    )
                                if total_extracted > max_extracted_bytes:
                                    raise LabOpsError(
                                        413,
                                        f"回传产物实际解包总量超出上限 ({max_extracted_bytes // (1024 * 1024)} MiB)。",
                                    )
                                dst_fh.write(chunk)
                    except Exception:
                        try:
                            target.unlink(missing_ok=True)
                        except OSError:
                            pass
                        raise
                    extracted.append(rel.as_posix())
        except tarfile.TarError as exc:
            raise LabOpsError(502, f"远端回传的归档流损坏或格式无效：{exc}") from exc

        return extracted

    @classmethod
    def _safe_extract_tar_gz(
        cls,
        archive_bytes: bytes,
        dest_dir: Path,
        *,
        max_extracted_bytes: int = DEFAULT_MAX_EXTRACTED_BYTES,
        max_single_file_bytes: int = DEFAULT_MAX_SINGLE_FILE_BYTES,
        max_files: int = DEFAULT_MAX_EXTRACT_FILES,
    ) -> list[str]:
        fd, tmp_str = tempfile.mkstemp(prefix="labops-mem-tar-", suffix=".tar.gz")
        os.close(fd)
        tmp_path = Path(tmp_str)
        try:
            tmp_path.write_bytes(archive_bytes)
            return cls._safe_stream_extract_tar_gz(
                tmp_path,
                dest_dir,
                max_extracted_bytes=max_extracted_bytes,
                max_single_file_bytes=max_single_file_bytes,
                max_files=max_files,
            )
        finally:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
