from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(slots=True)
class LabOpsSettings:
    workspace_root: Path
    demo_workspace_root: Path
    host: str = "127.0.0.1"
    port: int = 4185
    is_demo: bool = False
    scan_interval_sec: float = 4.0
    run_poll_interval_sec: float = 2.5
    remote_cache_root: str = "~/.cache/labops"
    max_pull_compressed_bytes: int = 128 * 1024 * 1024
    max_pull_extracted_bytes: int = 256 * 1024 * 1024
    max_pull_single_file_bytes: int = 64 * 1024 * 1024
    max_pull_files: int = 500
    static_dir: Path | None = None

    @property
    def db_dir(self) -> Path:
        return self.workspace_root / ".labops"

    @property
    def db_path(self) -> Path:
        return self.db_dir / "labops.db"

    def for_demo_sandbox(self) -> "LabOpsSettings":
        return LabOpsSettings(
            workspace_root=self.demo_workspace_root,
            demo_workspace_root=self.demo_workspace_root,
            host=self.host,
            port=self.port,
            is_demo=True,
            scan_interval_sec=self.scan_interval_sec,
            run_poll_interval_sec=self.run_poll_interval_sec,
            remote_cache_root=self.remote_cache_root,
            max_pull_compressed_bytes=self.max_pull_compressed_bytes,
            max_pull_extracted_bytes=self.max_pull_extracted_bytes,
            max_pull_single_file_bytes=self.max_pull_single_file_bytes,
            max_pull_files=self.max_pull_files,
            static_dir=self.static_dir,
        )

    @classmethod
    def from_env(cls, repo_root: Path | None = None) -> "LabOpsSettings":
        base = repo_root or Path(__file__).resolve().parents[2]
        ws_env = os.environ.get("LABOPS_WORKSPACE")
        demo_env = os.environ.get("LABOPS_DEMO_WORKSPACE")
        workspace_root = Path(ws_env).resolve() if ws_env else (base / "exp_workspace").resolve()
        demo_root = Path(demo_env).resolve() if demo_env else (base / "demo_workspace").resolve()
        host = os.environ.get("LABOPS_HOST", "127.0.0.1")
        port = int(os.environ.get("LABOPS_PORT", "4185"))
        default_static = Path(__file__).resolve().parent / "static"
        static_env = os.environ.get("LABOPS_STATIC_DIR")
        static_dir = Path(static_env).resolve() if static_env else default_static
        return cls(
            workspace_root=workspace_root,
            demo_workspace_root=demo_root,
            host=host,
            port=port,
            is_demo=False,
            static_dir=static_dir,
        )
