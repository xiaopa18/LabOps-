# LabOps · 本地云端科研实验管理平台

LabOps 是一个面向 **AI 与数据库系统科研实验** 的本地单机实验全流程管理平台。平台以本地文件系统（`exp_workspace/`）作为面向外部 AI Agent 与研究者的统一数据协议层，以 **SQLite** 维护版本演化 DAG、资源拓扑与队列状态机，通过 **无状态系统 OpenSSH + `tmux` + `numactl` + `CUDA_VISIBLE_DEVICES`** 调度远端 Linux GPU/NUMA 实验服务器，并提供基于 **Vue 3 + TypeScript + TDesign** 的紧凑浅色 IDE 风格 Web 控制台。

---

## 核心特性

- **双模运行与安全熔断控制**：
  - **审阅模式（默认）**：外部 AI 将代码草稿写入 `algos/<ID>/drafts/`、任务草稿写入 `tasks/drafts/`，研究者在收件箱核对多文件 Diff（统一 / 并排视图）与任务 JSON 后确认归档或入队。
  - **自主探索模式**：显式设置最大自动提交次数、单任务超时上限及允许使用的服务器与 NUMA / GPU 设备白名单（支持全选与半选联动）。系统自动消费 `tasks/auto_inbox/`，冻结 `auto` 版本并排队执行；触发**越权资源申请、达到提交次数上限、单任务运行超时**任一条件即自动熔断切回审阅模式并记录审计日志。
- **不可变代码版本归档与演化图（DAG）**：
  - 提交审阅时采用乐观并发校验（防止审阅期间文件被并发覆盖），原子归档代码至 `algos/<ID>/versions/<版本号>/`，自动设为只读并生成 `version.json`、`commit.md` 与标准 `diff.patch`。
  - 支持完整版本演化 DAG 可视化、节点定位以及任意两版本（或空目录基线）的逐文件代码对比。
- **无状态 SSH 拓扑探测与内置 C++/CUDA 微基准套件**：
  - 直接复用本机 `~/.ssh/config` 主机别名免密连接，目标 Linux 服务器**零常驻守护进程依赖**。
  - 单次管道脚本实时采集各 NUMA 节点独立 CPU 利用率与内存、GPU 利用率与显存及物理归属 NUMA、磁盘介质类型（NVMe / SATA SSD / HDD）与实时 I/O。
  - 内置 `host_bench.cpp` 与 `gpu_bench.cu` 微基准源码，按需自动推送至远端 `~/.cache/labops/bench/` 编译缓存，支持单机一键测试（GPU FP32 / FP16 Tensor Core TFLOPS、显存带宽、NUMA 本地读写带宽、磁盘顺序读写）及跨设备有向矩阵测试（跨 GPU P2P 通信带宽、跨 NUMA 远端内存读写带宽）。
- **按主机队首（FIFO）拓扑亲和调度与结果对比归档**：
  - 支持单任务或参数扫描数组原子校验入队；调度器按目标服务器检查队首，优先配对物理同源的空闲 NUMA 与挂载 GPU。
  - C++ 算法首次在目标服务器运行某版本时自动编译并按机器与版本缓存二进制产物；运行结束后自动通过 Tar-over-SSH 回收 `metrics.json`、`result.csv` 与声明产物，支持大文件分页浏览、多运行横向指标对比柱图及 `reports/` Markdown 报告归档。

---

## 目录结构

```text
LabOps/
├── backend/                     # Python 后端服务 (FastAPI + aiosqlite + watchfiles)
│   ├── pyproject.toml           # 依赖声明与 pytest 配置
│   ├── labops/
│   │   ├── api/routes.py        # RESTful 接口、原型兼容接口与 SSE 实时事件流
│   │   ├── db/connection.py     # SQLite WAL 模式连接与 Schema 定义
│   │   ├── domain/              # 工作区同步、无状态 SSH、探测、调度器、自主模式领域实现
│   │   ├── bench_src/           # 内置远端 C++17 (NUMA/Disk) 与 CUDA (TFLOPS/P2P) 微基准源码
│   │   ├── remote_scripts/      # 远端单次硬件拓扑采集脚本
│   │   ├── main.py              # 应用工厂、本机同源安全中间件与前端静态托管
│   │   └── cli.py               # 命令行启动入口
│   └── tests/                   # 自动化后端集成与验收测试套件
├── frontend/                    # 前端工程 (Vite 6 + Vue 3.5 + TypeScript + Pinia + TDesign)
│   ├── src/
│   │   ├── components/          # 通用图标、丝滑折叠、流式文字、多文件 Diff、DAG、目录树与弹窗
│   │   ├── composables/         # 1200/80 过阻尼弹簧分栏拖拽、2.5s 自熄复制反馈等组合式逻辑
│   │   ├── stores/labops.ts     # 全局状态与 SSE 实时事件订阅
│   │   ├── styles/main.css      # 浅色/暗色微明度分层与 10 条前端质感铁律样式
│   │   └── views/               # 七大工作台主页面及五个独立详情子视图
│   └── vite.config.ts           # 构建输出至 backend/labops/static/
├── scripts/                     # 跨平台一键构建与启动脚本 (start.ps1 / start.sh)
├── prototype/                   # 早期前端交互原型与演示基线
├── docs/                        # 交互规格说明与完整技术方案设计文档
│   ├── LabOps-原型功能与交互规格.md
│   └── LabOps-技术方案设计.md
└── exp_workspace/               # 运行时自动生成的工作区数据目录 (Git 忽略)
```

---

## 环境要求

- **本地控制端**（支持 Windows 10/11 原生、WSL2、macOS、Linux）：
  - Python `>= 3.11`（推荐使用 [`uv`](https://docs.astral.sh/uv/) 管理虚拟环境）
  - Node.js `>= 20` 与 `npm`
  - 系统自带 `ssh` 客户端（Windows `OpenSSH_for_Windows` 或 Linux/macOS `OpenSSH`）
- **远端实验服务器**（接入真实计算节点时）：
  - Linux 操作系统，已在本机 `~/.ssh/config` 配置免密登录别名
  - 基础工具：`python3`、`tmux`、`tar`（可选 `numactl`、`g++`、`nvcc`、`nvidia-smi`）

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

脚本会在首次运行时自动构建前端静态资源、同步 Python 虚拟环境，并在 `http://127.0.0.1:4185/` 启动服务。首次针对空工作区启动时会自动在 `exp_workspace/` 下生成 `AGENT_PROTOCOL.md` 及完整演示算法、草稿、数据集与报告。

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
| `--workspace` / `LABOPS_WORKSPACE` | `./exp_workspace` | 实验工作区根目录路径 |
| `--no-seed` / `LABOPS_SEED_SAMPLE=0` | 开启演示种子 | 新建空工作区时不注入示例算法、草稿与演示节点 |

---

## 工作区文件协议（面向外部 AI Agent）

所有协议文件均位于 `exp_workspace/` 下，详细规范见启动后自动生成的 `exp_workspace/AGENT_PROTOCOL.md`（也可点击界面左下角「工作区协议」查看）：

| 相对路径 | 用途与约定 |
| --- | --- |
| `algos/<算法ID>/algo.json` | 算法语言（`C++`/`Python`）、研究组标签、编译命令与启动模板（含 `{config_path}` `{output_path}`） |
| `algos/<算法ID>/drafts/<草稿目录>/` | 外部 AI 或人工放入待审新版代码及可选 `commit.md`，平台自动扫描进入收件箱 |
| `algos/<算法ID>/versions/<版本号>/` | 平台归档的只读代码快照、`version.json`、`commit.md` 与 `diff.patch` |
| `datasets/<数据集ID>/` | `README.md`（构造背景、目录树、读取流程）与 `meta.json`（标签及各服务器绝对路径） |
| `tasks/drafts/*.json` | 待人工审阅的任务草稿（支持单个任务对象或批量参数扫描数组） |
| `tasks/auto_inbox/*.json` | 自主探索模式入口，支持附带 `draft_folder` + `parent_id` 自动冻结草稿并排队，回执输出至 `processed/` |
| `runs/<运行ID>/output/` | 实验输出 UTF-8 的 `metrics.json`（含标量 `summary`）和 `result.csv`，同级目录保存 `run_meta.json` |
| `reports/*.md` | 外部 AI 生成的 Markdown 分析报告与图表（支持 YAML Frontmatter 关联 `runs` 与 `tags`） |

---

## 测试与质量验证

运行后端完整单元与集成验收测试套件（覆盖草稿多文件 Diff 归档、SQLite 重建恢复、自主模式白名单与熔断、研究组与数据集校验、批量任务调度取消、CSV 分页解析及模拟 SSH 远端编译执行全链路）：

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

## 相关文档

- [软件功能概述](软件功能.md)
- [原型功能与交互规格说明](docs/LabOps-原型功能与交互规格.md)
- [系统技术方案设计](docs/LabOps-技术方案设计.md)
