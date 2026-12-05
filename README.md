# LabOps · 本地云端科研实验管理平台

LabOps 用于管理 AI 与数据库科研实验的全流程，采用本地单机后端（FastAPI + SQLite）、文件系统作为外部 AI 协议层（`exp_workspace/` + `AGENT_PROTOCOL.md`）、无状态 SSH 作为远端 Linux 服务器执行方式，以及基于 Vue 3 + TypeScript + TDesign 的浅色 IDE 风格 Web 界面。

> 详细架构与模块设计参见 [docs/LabOps-技术方案设计.md](docs/LabOps-技术方案设计.md)，交互规格参见 [docs/LabOps-原型功能与交互规格.md](docs/LabOps-原型功能与交互规格.md)。
