from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(slots=True)
class LabOpsSettings:
    workspace_root: Path
    host: str = "127.0.0.1"
    port: int = 4185
    seed_sample_data: bool = True
    scan_interval_sec: float = 4.0
    run_poll_interval_sec: float = 2.5
    remote_cache_root: str = "~/.cache/labops"
    static_dir: Path | None = None

    @property
    def db_dir(self) -> Path:
        return self.workspace_root / ".labops"

    @property
    def db_path(self) -> Path:
        return self.db_dir / "labops.db"

    @classmethod
    def from_env(cls, repo_root: Path | None = None) -> "LabOpsSettings":
        base = repo_root or Path(__file__).resolve().parents[2]
        ws_env = os.environ.get("LABOPS_WORKSPACE")
        workspace_root = Path(ws_env).resolve() if ws_env else (base / "exp_workspace").resolve()
        host = os.environ.get("LABOPS_HOST", "127.0.0.1")
        port = int(os.environ.get("LABOPS_PORT", "4185"))
        seed = os.environ.get("LABOPS_SEED_SAMPLE", "1").lower() not in {"0", "false", "no"}
        default_static = Path(__file__).resolve().parent / "static"
        static_env = os.environ.get("LABOPS_STATIC_DIR")
        static_dir = Path(static_env).resolve() if static_env else default_static
        return cls(
            workspace_root=workspace_root,
            host=host,
            port=port,
            seed_sample_data=seed,
            static_dir=static_dir,
        )
