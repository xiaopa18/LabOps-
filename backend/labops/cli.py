from __future__ import annotations

import argparse
from pathlib import Path

import uvicorn

from .config import LabOpsSettings
from .main import create_app


def main() -> None:
    parser = argparse.ArgumentParser(description="启动 LabOps 本地科研实验管理平台")
    parser.add_argument("--host", default=None, help="监听地址 (默认 127.0.0.1)")
    parser.add_argument("--port", type=int, default=None, help="监听端口 (默认 4185)")
    parser.add_argument("--workspace", default=None, help="正式工作区 exp_workspace 目录路径")
    parser.add_argument("--demo-workspace", default=None, help="独立演示沙箱 demo_workspace 目录路径")
    args = parser.parse_args()

    settings = LabOpsSettings.from_env()
    if args.host:
        settings.host = args.host
    if args.port:
        settings.port = args.port
    if args.workspace:
        settings.workspace_root = Path(args.workspace).resolve()
    if args.demo_workspace:
        settings.demo_workspace_root = Path(args.demo_workspace).resolve()

    print(
        f"LabOps starting at http://{settings.host}:{settings.port}/ "
        f"(workspace: {settings.workspace_root}, demo_sandbox: {settings.demo_workspace_root})"
    )
    uvicorn.run(
        create_app(settings),
        host=settings.host,
        port=settings.port,
        log_level="info",
    )


if __name__ == "__main__":
    main()
