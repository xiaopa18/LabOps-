<div align="center">

# LabOps · 本地云端科研实验管理平台

**面向 AI 与数据库系统科研的本地优先（Local-First）全流程实验管理平台**

[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](./LICENSE)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](https://www.python.org/)
[![Vue](https://img.shields.io/badge/Vue-3.5_%2B_TypeScript-4FC08D.svg)](https://vuejs.org/)
[![SQLite](https://img.shields.io/badge/Storage-SQLite_WAL_%2B_FS-003B57.svg)](https://www.sqlite.org/)
[![SSH](https://img.shields.io/badge/Remote-Stateless_OpenSSH-24292F.svg)](https://www.openssh.com/)

[English](./README.md) | **简体中文**

</div>

---

**LabOps** 是一个面向 **AI 与数据库系统科研实验** 的本地单机实验全流程管理平台。平台以本地文件系统（`exp_workspace/`）作为面向外部 AI Agent 与研究者的统一数据协议层，以 **SQLite (WAL)** 维护版本演化 DAG、资源拓扑与队列状态机，通过 **无状态系统 OpenSSH + `tmux` + `numactl` + `CUDA_VISIBLE_DEVICES`** 调度远端 Linux GPU/NUMA 实验服务器，并提供基于 **Vue 3 + TypeScript + TDesign** 的紧凑 IDE 风格 Web 控制台（支持 **中 / EN 双语实时无缝切换** 与浅色/暗色主题）。

<p align="center">
  <img src="./docs/assets/screenshot-zh-CN.png" alt="LabOps Web 控制台 — 实时 NUMA、GPU 与磁盘硬件拓扑视图" width="100%" />
</p>

---

## 核心特性

- **纯净正式环境起步 & 物理/传输双隔离演示沙箱**：
  - **正式工作区（`exp_workspace/`）**：首次启动默认 **100% 纯净空白**（仅生成中英双语协议说明 `AGENT_PROTOCOL.md` 与 `AGENT_PROTOCOL.en.md`），不注入任何模拟数据，提供从零登记算法（含无前驱初始基线 `v0.1.0` 归档）、配置服务器、管理研究组、登记数据集与撰写报告的完整增删改查能力。
  - **独立演示沙箱（`demo_workspace/`）与聚光灯产品导览（Spotlight Product Tour）**：点击顶栏「**演示与导览**」即可按需挂载物理与传输层双重隔离的 `demo_workspace/` 沙箱（拥有独立的目录与 SQLite 库，且传输层强制阻断任何真实 SSH 连接，即便模拟主机别名与本机 `~/.ssh/config` 重名也绝不触碰真实服务器；支持一键重置与随时退出），并通过基于 SVG 动态遮罩与 `1200/80` 过阻尼弹簧跟随的聚光灯交互导览分步体验全部核心流程。
- **前端中英文无缝切换（`简体中文` / `English`）**：
  - 顶栏一键切换界面语言（自动记忆至 `localStorage`，实时联动 TDesign `ConfigProvider`、运行状态与资源绑定描述、聚光灯导览剧本及对应语种的 `AGENT_PROTOCOL` 文档）。
- **双模运行与安全熔断控制**：
  - **审阅模式（默认）**：外部 AI 将代码草稿写入 `algos/<ID>/drafts/`、任务草稿写入 `tasks/drafts/`，研究者在收件箱核对多文件 Diff（统一 / 并排视图）与任务 JSON 后确认归档或入队。
  - **自主探索模式**：显式设置最大自动提交次数、单任务超时上限及允许使用的服务器与 NUMA / GPU 设备白名单（支持全选与半选联动）。系统消费 `tasks/auto_inbox/` 时先完成整批无副作用预校验（含草稿可归档性与任务参数完整性），通过后再原子冻结 `auto` 版本并排队（异常自动回滚已归档版本），且在零 NUMA 请求下仍强制绑定白名单允许的 NUMA 范围；触发**越权资源申请、达到提交次数上限、单任务运行超时**任一条件即自动熔断切回审阅模式并记录审计日志。
- **不可变代码版本归档与演化图（DAG）**：
  - 支持首次无前驱基线归档及基于已有版本的迭代归档；采用乐观并发校验，原子归档代码至 `algos/<ID>/versions/<版本号>/`，自动设为只读并生成 `version.json`、`commit.md` 与标准 `diff.patch`，支持完整版本演化 DAG 可视化与任意版本对比。
- **无状态 SSH 拓扑探测与内置 C++/CUDA 微基准套件**：
  - 直接复用本机 `~/.ssh/config` 主机别名免密连接，目标 Linux 服务器**零常驻守护进程依赖**，支持自定义各节点 CPU / GPU 可调度空闲阈值。
  - 单次管道脚本实时采集各 NUMA 节点独立 CPU 利用率与内存、GPU 利用率与显存及物理归属 NUMA、磁盘介质类型（NVMe / SATA SSD / HDD）与实时 I/O。
  - 内置 `host_bench.cpp` 与 `gpu_bench.cu` 微基准源码，按需自动推送至远端 `~/.cache/labops/bench/` 编译缓存（磁盘基准使用 `mkostemp` 原子独占随机临时文件与完整读写字节核验），支持单机一键测试与跨设备有向矩阵测试（跨 GPU P2P 带宽、跨 NUMA 远端内存读写带宽）。
- **实时负载驱动的拓扑亲和调度、可靠取消协调与流式限额归档**：
  - 代码上传与远端编译期间不提前占机，启动 `tmux` 前实时探测目标机 CPU / GPU 利用率并预检 `numactl` 绑定能力（缺失绑定能力直接报错失败，不静默降级）。
  - 取消与超时操作与启动临界区互斥协调，显式确认远端 `tmux` 会话及进程组退出后才释放资源并 CAS 写入终态，杜绝残留进程与新任务冲突或并发覆盖终态。
  - 运行结束后通过流式限额 Tar-over-SSH（限制压缩包、解包总量、单文件大小与文件数）安全回收 `metrics.json`、`result.csv` 与声明产物，支持大文件分页浏览、多运行横向指标对比柱图及 `reports/` Markdown 报告归档。

---

## 系统总体架构

<p align="center">
  <img src="./docs/assets/architecture.zh-CN.drawio.png" alt="LabOps 系统总体架构图" width="100%" />
</p>

> 可编辑的 draw.io 架构源文件：[`docs/assets/architecture.zh-CN.drawio`](./docs/assets/architecture.zh-CN.drawio)（同时已内嵌于 `architecture.zh-CN.drawio.png` 元数据中）。

---

## 目录结构

```text
LabOps/
├── LICENSE                      # Apache-2.0 开源许可证
├── README.md                    # 英文主说明文档 (GitHub 默认展示)
├── README.zh-CN.md              # 简体中文说明文档
├── backend/                     # Python 后端服务 (FastAPI + aiosqlite + watchfiles)
│   ├── pyproject.toml           # 依赖声明、许可证标识与 pytest 配置
│   ├── labops/
│   │   ├── api/routes.py        # RESTful 接口、演示沙箱切换接口与 SSE 实时事件流
│   │   ├── db/connection.py     # SQLite WAL 模式连接与幂等 Schema 迁移
│   │   ├── demo/                # 物理隔离的模拟演示种子与沙箱初始化模块
│   │   ├── domain/              # 工作区同步、无状态 SSH、探测、调度器、自主模式领域实现
│   │   ├── bench_src/           # 内置远端 C++17 (NUMA/Disk) 与 CUDA (TFLOPS/P2P) 微基准源码
│   │   ├── remote_scripts/      # 远端单次硬件拓扑采集脚本
│   │   ├── protocol_template.py # 中英双语 AGENT_PROTOCOL 模板
│   │   ├── main.py              # RuntimePool 双环境实例池、本机同源安全中间件与静态托管
│   │   └── cli.py               # 命令行启动入口
│   └── tests/                   # 自动化后端集成、安全隔离与回归测试套件
├── frontend/                    # 前端工程 (Vite 6 + Vue 3.5 + TypeScript + Pinia + TDesign)
│   ├── src/
│   │   ├── i18n/                # 响应式双语国际化引擎与动态消息翻译器
│   │   ├── tour/                # 可复用、可扩展的聚光灯产品导览引擎 (Spotlight Product Tour)
│   │   ├── components/          # 通用图标、丝滑折叠、流式文字、多文件 Diff、DAG、目录树与弹窗
│   │   ├── composables/         # 1200/80 过阻尼弹簧分栏拖拽、2.5s 自熄复制反馈等组合式逻辑
│   │   ├── stores/labops.ts     # 全局状态、双环境切换与 SSE 实时事件订阅
│   │   ├── styles/main.css      # 浅色/暗色微明度分层与 10 条前端质感铁律样式
│   │   └── views/               # 七大工作台主页面及五个独立详情子视图
│   └── vite.config.ts           # 构建输出至 backend/labops/static/
├── scripts/                     # 跨平台一键构建与启动脚本 (start.ps1 / start.sh)
├── docs/                        # 中英双语规格说明、技术方案文档与 draw.io 架构图资源
├── exp_workspace/               # 正式工作区目录 (首次运行自动创建空白结构，Git 忽略)
└── demo_workspace/              # 点击「演示与导览」时按需生成的隔离沙箱目录 (Git 忽略)
```

---

## 环境要求

- **本地控制端**（支持 Windows 10/11 原生、WSL2、macOS、Linux）：
  - Python `>= 3.11`（推荐使用 [`uv`](https://docs.astral.sh/uv/) 管理虚拟环境）
  - Node.js `>= 20` 与 `npm`
  - 系统自带 `ssh` 客户端（Windows `OpenSSH_for_Windows` 或 Linux/macOS `OpenSSH`）
- **远端实验服务器**（接入真实计算节点时）：
  - Linux 操作系统，已在本机 `~/.ssh/config` 配置免密登录别名
  - 基础工具：`python3`、`tmux`、`tar`、`timeout`（使用 NUMA 绑定或自主探索白名单约束时须安装 `numactl`；编译 C++/CUDA 微基准与实验程序时需对应 `g++`、`nvcc`、`nvidia-smi`）

---

## 快速启动

### 方式一：使用一键启动脚本（推荐）

**Windows (PowerShell)**：

```powershell
.\scripts\start.ps1
```

**Linux / macOS / WSL2**：

```bash
chmod +x scripts/start.sh
./scripts/start.sh
```

启动后访问 `http://127.0.0.1:4185/`：
- 默认进入纯净的**正式工作区（`exp_workspace/`）**，可直接从零录入你的服务器、算法与数据集；
- 点击右上角 **「EN / 中文」** 可随时切换全站中英文界面；
- 如需交互式了解平台全部功能，点击右上角 **「演示与导览」** 按钮，即可启动**聚光灯式产品导览**或在隔离的 `demo_workspace/` 沙箱中体验完整模拟流程。

### 方式二：分步构建与开发调试

1. **安装并构建前端**：

```bash
cd frontend
npm install
npm run build
```

2. **安装并启动后端**：

```bash
cd backend
uv sync
uv run labops --port 4185
```

3. **前后端热更新联调（可选）**：
   - 终端 1 启动后端：`uv run --directory backend labops --port 4185`
   - 终端 2 启动 Vite 开发服务器：`npm --prefix frontend run dev`（访问 `http://127.0.0.1:5173/`，API 自动代理至 `4185`）

### 常用命令行参数与环境变量

| 参数 / 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `--host` / `LABOPS_HOST` | `127.0.0.1` | 绑定监听地址（出于本地 SSH 安全隔离，默认仅限本机同源访问） |
| `--port` / `LABOPS_PORT` | `4185` | HTTP 服务监听端口 |
| `--workspace` / `LABOPS_WORKSPACE` | `./exp_workspace` | 正式实验工作区根目录路径 |
| `--demo-workspace` / `LABOPS_DEMO_WORKSPACE` | `./demo_workspace` | 独立模拟演示沙箱根目录路径 |

---

## 工作区文件协议（面向外部 AI Agent）

所有正式实验协议文件均位于 `exp_workspace/` 下，详细规范见 `AGENT_PROTOCOL.md` / `AGENT_PROTOCOL.en.md`（也可点击界面左下角「工作区协议」查看）：

| 相对路径 | 用途与约定 |
| --- | --- |
| `algos/<算法ID>/algo.json` | 算法语言（`C++`/`Python`）、研究组标签、编译命令与启动模板（含 `{config_path}` `{output_path}`） |
| `algos/<算法ID>/drafts/<草稿目录>/` | 外部 AI 或人工放入待审新版代码及可选 `commit.md`，平台自动扫描进入收件箱 |
| `algos/<算法ID>/versions/<版本号>/` | 平台归档的只读代码快照、`version.json`、`commit.md` 与 `diff.patch` |
| `datasets/<数据集ID>/` | `README.md`（构造背景、目录树、读取流程）与 `meta.json`（标签及各服务器绝对路径） |
| `tasks/drafts/*.json` | 待人工审阅的任务草稿（支持单个任务对象或批量参数扫描数组） |
| `tasks/auto_inbox/*.json` | 自主探索模式入口，支持附带 `draft_folder` + `parent_id` 自动冻结草稿并排队，回执输出至 `processed/` |
| `runs/<运行ID>/output/` | 实验输出 UTF-8 的 `metrics.json`（含标量 `summary`）和 `result.csv`，同级目录保存 `run_meta.json` |
| `reports/*.md` | 外部 AI 或人工归档的 Markdown 分析报告与图表（支持 YAML Frontmatter 关联 `runs` 与 `tags`） |

---

## 测试与质量验证

运行后端完整单元与集成回归测试套件：

```bash
cd backend
uv run pytest -v
```

运行前端严格 TypeScript 类型检查与生产打包校验：

```bash
cd frontend
npm run build
```

---

## 双语文档索引

| 文档 | 简体中文 | English |
| --- | --- | --- |
| **项目主页说明** | [README.zh-CN.md](./README.zh-CN.md) | [README.md](./README.md) |
| **软件功能概述** | [软件功能.md](./软件功能.md) | [docs/LabOps-Features.en.md](./docs/LabOps-Features.en.md) |
| **功能与交互规格说明** | [docs/LabOps-原型功能与交互规格.md](./docs/LabOps-原型功能与交互规格.md) | [docs/LabOps-Functional-Specification.en.md](./docs/LabOps-Functional-Specification.en.md) |
| **系统技术方案设计** | [docs/LabOps-技术方案设计.md](./docs/LabOps-技术方案设计.md) | [docs/LabOps-Technical-Design.en.md](./docs/LabOps-Technical-Design.en.md) |

---

## 开源许可证

本项目基于 [Apache License 2.0](./LICENSE) 协议开源。
