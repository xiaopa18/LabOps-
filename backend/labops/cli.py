from __future__ import annotations

import argparse

import uvicorn

from .config import LabOpsSettings
from .main import create_app


def main() -> None:
    parser = argparse.ArgumentParser(description="启动 LabOps 本地科研实验管理平台")
    parser.add_argument("--host", default=None, help="监听地址 (默认 127.0.0.1)")
    parser.add_argument("--port", type=int, default=None, help="监听端口 (默认 4185)")
    parser.add_argument("--workspace", default=None, help="exp_workspace 目录路径")
    parser.add_argument("--no-seed", action="store_true", help="新建空工作区时不填充演示数据")
    args = parser.parse_args()

    settings = LabOpsSettings.from_env()
    if args.host:
        settings.host = args.host
    if args.port:
        settings.port = args.port
    if args.workspace:
        from pathlib import Path

        settings.workspace_root = Path(args.workspace).resolve()
    if args.no_seed:
        settings.seed_sample_data = False

    print(f"LabOps starting at http://{settings.host}:{settings.port}/ (workspace: {settings.workspace_root})")
    uvicorn.run(
        create_app(settings),
        host=settings.host,
        port=settings.port,
        log_level="info",
    )


if __name__ == "__main__":
    main()
