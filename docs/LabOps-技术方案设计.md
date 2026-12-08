# LabOps 科研实验管理平台技术方案设计

[English](./LabOps-Technical-Design.en.md) | **简体中文**

本文档基于 [软件功能.md](../软件功能.md)、[LabOps-原型功能与交互规格.md](./LabOps-原型功能与交互规格.md) 以及现有原型代码（`prototype/server.cjs`、`prototype/workspace.cjs`、`prototype/app.js`），给出从演示原型演进为正式可用系统的完整工程技术方案。

---

## 1. 总体架构与核心设计原则

### 1.1 系统架构全景

LabOps 采用**本地单机后端 + 文件系统 AI 协议接口 + SQLite 状态与关系索引 + 无状态 SSH 远端执行 + Vue 3 / TDesign Web 界面**的五层架构，目标服务器无需预装常驻 Agent 守护进程，仅依赖标准 Linux OpenSSH、`tmux`、`numactl` 及常规编译运行环境即可接入。

```mermaid
flowchart TB
    subgraph Local["本地控制端 (Windows / macOS / Linux)"]
        UI["Web 控制台 (Vue 3 + TypeScript + TDesign)"]
        API["FastAPI 异步核心服务 (127.0.0.1 同源隔离)"]
        DB[("SQLite (WAL 模式状态与索引)")]
        WS["exp_workspace/ (外部 AI 文件协议层)"]
        SSH["无状态 SSH 传输层 (调用系统 OpenSSH)"]
    end

    subgraph ExternalAI["外部 AI 与科研人员"]
        Agent["外部 AI Agent (读写代码草稿 / 任务 / 报告)"]
    end

    subgraph Remote["远端 Linux 实验服务器集群"]
        Cache["~/.cache/labops/ (C++ 编译缓存与微基准二进制)"]
        Tmux["tmux 会话 + numactl + CUDA_VISIBLE_DEVICES"]
        Data["数据集物理目录 (/data/... 或 /mnt/...)"]
    end

    UI <-->|"REST API + SSE 实时事件流"| API
    API <-->|"aiosqlite 异步事务"| DB
    API <-->|"watchfiles 监听 + 原子归档"| WS
    Agent <-->|"遵循 AGENT_PROTOCOL.md 交换文件"| WS
    API -->|"单次管道脚本 / Tar-over-SSH"| SSH
    SSH <-->|"读取 ~/.ssh/config 免密连接"| Cache
    SSH <-->|"探测 / 启动 / 超时监控 / 取消 / 回收"| Tmux
    Tmux -->|"按登记路径读取"| Data
```

### 1.2 核心设计原则

1. **双模存储一致性（`exp_workspace/` 事实载体 + SQLite 状态索引）**：
   - **磁盘工作区（`exp_workspace/`）是外部协议契约与可复现资产的唯一物理载体**：严格遵循 `AGENT_PROTOCOL.md` 的目录结构，确保外部 AI 直接遍历文件夹即可读取算法版本、运行元数据、性能指标与实验报告，无需耦合任何内部 API。
   - **SQLite（存放于 `exp_workspace/.labops/labops.db`）负责高频检索、DAG 关系索引与运行时状态机**：承载研究组、服务器拓扑缓存、性能基准记录、排队调度队列、自主探索会话计数及熔断日志。
   - **可重建与自愈**：服务启动或手动刷新时执行 `Reconciler` 校准流程，扫描 `algos/`、`datasets/`、`runs/`、`reports/` 同步至 SQLite；即便删除 `.labops/labops.db`，全部冻结版本、数据集登记、历史运行产物与报告仍可从工作区目录无损恢复索引。
2. **单进程全异步协同（Single-Process Asyncio Orchestration）**：
   - 本地单用户场景下，FastAPI 主进程内的 `asyncio` 事件循环统一编排「工作区文件监听、SSH 周期探测、按服务器队首调度、远端运行巡检、SSE 前端实时推送」，彻底规避多进程抢占 SQLite 写锁或重复触发 SSH 调度的竞态问题。
3. **真正的无状态 SSH 与跨平台兼容**：
   - 本地控制端同时兼容 **Windows 原生环境**与 **Linux / WSL2 / macOS**；远端每次交互均为自包含的幂等命令，断网或本地服务重启后可通过远端 `tmux` 会话名与落盘状态文件恢复运行上下文。

> [!IMPORTANT]
> **Windows 与 POSIX 的 SSH 关键差异处理**：Linux/macOS 的 OpenSSH 支持 `ControlMaster` 连接多路复用，但 Windows 自带的 `OpenSSH_for_Windows` **不支持 `ControlMaster`**。因此后端严禁将一次业务拆成十余次零碎的 `ssh` / `scp` 调用，所有远端探测、代码上传、产物回收均设计为**单次 SSH 标准流管道执行（Single-Shot Pipelined SSH）**，在 Windows 原生环境下同样保持毫秒至百毫秒级低开销。

---

## 2. 技术栈选型与仓库工程结构

### 2.1 技术栈清单

| 层级 | 选型 | 选型理由与职责 |
| --- | --- | --- |
| **后端运行时与框架** | Python 3.11+ / FastAPI / Uvicorn | 原生 `asyncio` 协程模型天然契合多服务器并发 SSH 探测与子进程流管理；自动生成类型化 OpenAPI 契约。 |
| **数据校验** | Pydantic v2 | 严格实现任务 JSON Schema、资源约束与批量参数扫描校验，精确定位数组第 $k$ 项的中文报错信息。 |
| **本地数据库** | SQLite 3 + `aiosqlite` | 开启 `PRAGMA journal_mode=WAL;`、`busy_timeout=5000`、`foreign_keys=ON`，单文件零运维支持并发读与串行事务写。 |
| **文件监控与补丁** | `watchfiles` + 4s 定时复核 + `difflib` | 底层 Rust `notify` 跨平台监听 `exp_workspace/` 变动，配合 4 秒轻量复核防漏扫；纯 Python 生成标准 `diff.patch` 免除 Windows 缺失 `diff` 命令问题。 |
| **实时状态同步** | SSE (`EventSource` / `/api/events`) | 单向轻量推送草稿入箱、探测刷新、基准测试进度、队列状态变更与自主模式熔断通知，无需复杂 WebSocket 心跳管理。 |
| **前端框架与组件** | Vite 6 + Vue 3.5 + TypeScript + Vue Router 4 + Pinia + TDesign Vue Next | 工程化拆分七大一级模块与五个独立详情页，完整继承原型交互逻辑与浅色 IDE 视觉规范。 |
| **代码与文档增强** | CodeMirror 6 + `markdown-it` | 任务 JSON 编辑器支持括号匹配、语法诊断与一键格式化；报告页安全渲染 Markdown 正文、表格与本地图表引用。 |
| **远端微基准源码** | 内置 C++17 (POSIX/OpenMP) + CUDA C++ (`cublas`/Runtime) | 随平台仓库内置单文件微基准源码，首次测试时自动推送至远端 `~/.cache/labops/bench/` 编译并缓存二进制。 |

### 2.2 推荐项目目录结构

```text
LabOps/
├── backend/
│   ├── pyproject.toml                 # Python 依赖与启动入口定义 (labops serve)
│   └── labops/
│       ├── main.py                    # FastAPI 生命周期、同源安全中间件、静态资源挂载
│       ├── config.py                  # 端口 (默认 4185)、工作区路径、阈值常量配置
│       ├── db/
│       │   ├── connection.py          # SQLite WAL 连接管理与 Schema 迁移
│       │   └── repositories/          # 各领域 CRUD 与事务封装
│       ├── domain/
│       │   ├── schemas.py             # Pydantic API 模型与任务 JSON Schema 校验器
│       │   ├── workspace_fs.py        # 跨平台路径沙箱、代码树快照、只读归档、diff.patch 生成
│       │   ├── reconciler.py          # exp_workspace/ 与 SQLite 双向同步与草稿扫描器
│       │   ├── ssh_transport.py       # 跨平台 OpenSSH 包装、~/.ssh/config 解析、Tar 流管道
│       │   ├── server_probe.py        # 远端 Linux NUMA / GPU / 磁盘拓扑与实时负载探测
│       │   ├── benchmark_runner.py    # 单设备与跨设备有向矩阵编译与基准执行器
│       │   ├── scheduler.py           # 按主机队首 (FIFO) 拓扑感知资源分配与运行监控器
│       │   ├── auto_mode.py           # 自主探索模式状态机、auto_inbox 消费与三道熔断器
│       │   └── output_reader.py       # metrics.json 校验、RFC-4180 CSV 流式分页、报告解析
│       ├── bench_src/
│       │   ├── host_bench.cpp         # CPU/NUMA 本地与跨节点内存带宽 + 磁盘顺序读写基准
│       │   └── gpu_bench.cu           # GPU FP32/FP16 Tensor Core TFLOPS + 显存带宽 + P2P 通信基准
│       ├── remote_scripts/
│       │   ├── probe_host.py          # 注入远端 python3/sh 执行的无状态单次硬件探测脚本
│       │   └── runner_wrapper.sh.j2   # 远端 tmux + numactl + CUDA_VISIBLE_DEVICES 启动包装模板
│       ├── demo/                      # 物理隔离的模拟演示种子与沙箱初始化模块
│       │   ├── seed_data.py
│       │   └── seeder.py
│       └── api/                       # 按模块拆分的 FastAPI Router (含双环境切换)
├── frontend/
│   ├── package.json
│   ├── vite.config.ts                 # 开发期代理 127.0.0.1:4185，生产构建输出至 backend/labops/static/
│   └── src/
│       ├── styles/main.css            # 微明度色板、双环阴影、暗色字重补偿与聚光灯导览样式
│       ├── i18n/                      # 响应式简体中文 / English 双语引擎与动态状态翻译器
│       ├── tour/                      # 可复用、可扩展的聚光灯产品导览引擎 (Spotlight Product Tour)
│       ├── composables/               # useSpringPane, useCopyFeedback
│       ├── components/                # SmoothFold, FileDiffPanel, VersionDag, DatasetTree, LabModals 等
│       ├── stores/labops.ts           # Pinia 状态仓库与正式/演示双环境切换
│       ├── views/                     # 7 个一级视图 + 5 个独立子视图 (Diff/DAG/Benchmarks/RunDetail/Report)
│       └── utils/route.ts             # 完整兼容原型 Hash 深链路由规则
├── exp_workspace/                     # 正式实验工作区根目录 (默认纯净空白起步，含 AGENT_PROTOCOL.md)
├── demo_workspace/                    # 按需挂载的物理隔离演示沙箱目录 (不污染正式环境)
├── prototype/                         # 现有交互原型 (保留作为交互与视觉验收基线)
└── docs/                              # 规格说明与技术方案文档
```

生产构建后，前端产物直接由 FastAPI 托管于根路径 `/`，用户只需一条命令（如 `uv run labops` 或 `python -m labops`）即可在 `http://127.0.0.1:4185/` 启动完整单机平台。

---

## 3. 跨平台本地端与无状态 SSH 传输层设计

### 3.1 跨平台系统 OpenSSH 调用策略

后端不采用纯 Python SSH 协议栈（如 `paramiko` 或 `asyncssh`），而是直接通过 `asyncio.create_subprocess_exec` 驱动操作系统自带的 `ssh` 可执行文件，核心原因如下：
- **100% 兼容 `~/.ssh/config` 生态**：原生支持 `ProxyJump`、`ProxyCommand`、`Match` 条件块、Ed25519/RSA/FIDO2 硬件密钥、OpenSSH 证书以及 Windows OpenSSH Authentication Agent / macOS Keychain / Linux `ssh-agent`。
- **主机别名解析与校验**：登记服务器时执行 `ssh -G <alias>`，可在不发起网络连接的前提下验证 `~/.ssh/config`（Windows 下自动定位 `Path.home() / ".ssh" / "config"`）中是否定义了该 Host 或可解析目标，并提取展示用的连接摘要（`user@hostname:port`）。
- **无状态非交互安全参数**：每次远程调用固定携带 `-o BatchMode=yes -o ConnectTimeout=8 -o ServerAliveInterval=15 -o ServerAliveCountMax=2`；在非 Windows 平台（`sys.platform != "win32"`）自动追加 `-o ControlMaster=auto -o ControlPath=~/.ssh/labops-%C -o ControlPersist=60s` 加速复用；在 Windows 平台则通过**每台主机并发信号量 `Semaphore(2)` + 单次脚本合并执行**消除握手瓶颈。

### 3.2 零 `rsync` 依赖的流式文件交换（Tar-over-SSH Pipe）

为保证 Windows 原生主机无需安装 WSL 或 MSYS2 `rsync` 即可高速收发目录：
- **本地推送至远端（上传算法源码或微基准代码）**：
  - Python 端在内存中使用标准库 `tarfile` 按 POSIX `pax` 格式打包目录，统一将文本/源码文件权限规范化为 `0644`（脚本 `0755`），过滤 `.git`、`.venv`、`__pycache__`、`build`、`node_modules` 及符号链接。
  - 通过管道直接写入 `ssh <alias> "mkdir -p '<remote_dir>' && tar -xzf - -C '<remote_dir>'"` 的 `stdin`。
- **远端回收至本地（流式限额拉取运行产物与日志）**：
  - 远端执行 `tar -czf -` 将存在的 `output`、`error.tail`、`stdout.log`、`stderr.log` 流式输出至 `stdout`。
  - 本地绝不将整个归档缓冲在内存中，而是按 `64 KiB` 分块流式写入临时文件并以 `tarfile.open(..., mode="r|gz")` 纯流式逐项解包：一方面拦截绝对路径、`..` 跳转及软硬链接/设备文件（防 Zip-Slip 路径穿越）；另一方面按**真实读写字节数**强制执行四重配额保护（压缩流上限 `128 MiB`、解包总字节上限 `256 MiB`、单文件上限 `64 MiB`、条目数上限 `500`），超限时立即终止子进程并清理半成品文件，防止大输出耗尽本地内存或磁盘。

### 3.3 本地跨平台文件系统细节（Windows vs POSIX）

| 场景 | Windows 原生处理 | Linux / macOS / WSL2 处理 |
| --- | --- | --- |
| **协议路径表达** | 入库与 API 统一转换为 `PurePosixPath`（如 `algos/vector-hnsw/drafts/v0.4.2/`），物理 I/O 时由 `Path(workspace_root, *posix_parts)` 解析。 | 原生一致。 |
| **文件名合法性** | 延续 `prototype/workspace.cjs` 规则，拦截 `\ / : * ? " < > \|`、控制字符、末尾空格/点号以及 `CON`/`PRN`/`AUX`/`NUL`/`COM1-9`/`LPT1-9` 保留名。 | 同步开启同一套严格校验，保证工作区目录跨系统可迁移。 |
| **归档版本只读锁** | 对归档文件调用 `os.chmod(path, stat.S_IREAD)` 设置 NTFS 只读属性；清理只读目录时 `safe_rmtree` 按 `sys.version_info >= (3, 12)` 自适应分发 `onexc` 或 Python 3.11 的 `onerror` 回调先补写权限再删除。 | 对归档代码文件调用 `os.chmod(path, 0o444)`，同一套 Python 3.11/3.12+ 兼容删除逻辑。 |
| **`diff.patch` 生成** | 使用 Python `difflib.unified_diff` 按排序后的相对路径逐文件生成兼容 `diff -ruN` 语法的 UTF-8 补丁（二进制文件输出 SHA-256 指纹行，换行符归一对比但保留只换行变更提示）。 | 同一套纯 Python 确定性逻辑，确保两端字节级一致。 |

---

## 4. 数据库模型（SQLite Schema）与工作区映射

SQLite 库文件位于 `exp_workspace/.labops/labops.db`（扫描代码快照时自动忽略 `.labops/` 目录）。核心表结构设计如下：

```sql
-- 1. 研究组 (工作区标签过滤视图)
CREATE TABLE workspaces (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE COLLATE NOCASE,
    tags_json   TEXT NOT NULL,            -- JSON string array, 非空
    is_active   INTEGER NOT NULL DEFAULT 0,
    updated_at  INTEGER NOT NULL
);

-- 2. 算法资产与程序配置 (与 algos/<id>/algo.json 双向同步)
CREATE TABLE algorithms (
    id              TEXT PRIMARY KEY,     -- 目录名，如 vector-hnsw
    name            TEXT NOT NULL,
    description     TEXT NOT NULL DEFAULT '',
    lang            TEXT NOT NULL CHECK (lang IN ('C++', 'Python')),
    tags_json       TEXT NOT NULL DEFAULT '[]',
    rel_path        TEXT NOT NULL,        -- 如 algos/vector-hnsw/
    build_cmd       TEXT NOT NULL DEFAULT '',
    launch_template TEXT NOT NULL,        -- 必含 {config_path} 与 {output_path}
    updated_at      INTEGER NOT NULL
);

-- 3. 算法版本与演化 DAG 索引 (与 algos/<id>/versions/<ver>/version.json & commit.md 映射)
CREATE TABLE algorithm_versions (
    algo_id         TEXT NOT NULL REFERENCES algorithms(id) ON DELETE CASCADE,
    version_id      TEXT NOT NULL COLLATE NOCASE,
    parent_id       TEXT,                 -- 指向同算法父版本 ID，初始基线为 NULL
    is_auto         INTEGER NOT NULL DEFAULT 0,
    commit_summary  TEXT NOT NULL,        -- commit.md 首行
    commit_body     TEXT NOT NULL,        -- commit.md 全文
    source_folder   TEXT,                 -- 来源草稿目录名
    source_revision TEXT,                 -- 来源草稿快照哈希 (用于去重已归档草稿)
    tree_revision   TEXT NOT NULL,        -- 归档目录当前快照哈希
    diff_patch_rel  TEXT,                 -- algos/<id>/versions/<ver>/diff.patch
    created_at      INTEGER NOT NULL,
    PRIMARY KEY (algo_id, version_id)
);
CREATE INDEX idx_versions_parent ON algorithm_versions(algo_id, parent_id);

-- 4. 已退回草稿快照登记 (文件再次修改使 revision 变化后自动重新入箱)
CREATE TABLE dismissed_drafts (
    draft_key       TEXT PRIMARY KEY,     -- code:<algo>/<folder> 或 task:<filename>
    revision        TEXT NOT NULL,
    dismissed_at    INTEGER NOT NULL
);

-- 5. 数据集登记 (与 datasets/<id>/README.md & meta.json 双向同步)
CREATE TABLE datasets (
    id                TEXT PRIMARY KEY,
    name              TEXT NOT NULL UNIQUE COLLATE NOCASE,
    data_type         TEXT NOT NULL,
    size_label        TEXT NOT NULL,
    description       TEXT NOT NULL,
    tree_spec         TEXT NOT NULL,      -- 每行一个相对路径，空目录以 / 结尾
    loading_guide     TEXT NOT NULL,
    tags_json         TEXT NOT NULL DEFAULT '[]',
    server_paths_json TEXT NOT NULL DEFAULT '{}', -- {"gpu-h100-04": "/data/bench/sift1m"}
    updated_at        INTEGER NOT NULL
);

-- 6. 服务器清单与最新实时探测快照
CREATE TABLE servers (
    alias               TEXT PRIMARY KEY COLLATE NOCASE, -- ~/.ssh/config Host 别名
    title               TEXT NOT NULL DEFAULT '',
    online              INTEGER NOT NULL DEFAULT 0,
    probe_interval_sec  INTEGER NOT NULL DEFAULT 30 CHECK (probe_interval_sec >= 5),
    cpu_threshold_pct   REAL NOT NULL DEFAULT 25.0,
    gpu_threshold_pct   REAL NOT NULL DEFAULT 10.0,
    topology_json       TEXT NOT NULL DEFAULT '{}',      -- NUMA / GPU / Disk 完整探测结构
    last_probe_at       INTEGER,
    last_error          TEXT,
    created_at          INTEGER NOT NULL
);

-- 7. 单设备基准测试结果 & 8. 跨设备有向基准矩阵
CREATE TABLE device_benchmarks (
    server_alias TEXT NOT NULL REFERENCES servers(alias) ON DELETE CASCADE,
    device_kind  TEXT NOT NULL CHECK (device_kind IN ('numa', 'gpu', 'disk')),
    device_id    TEXT NOT NULL,           -- NUMA 编号 / GPU 编号 / 磁盘名如 nvme0n1
    metrics_json TEXT NOT NULL,           -- {fp32, fp16, bw} 或 {read, write}
    tested_at    INTEGER NOT NULL,
    PRIMARY KEY (server_alias, device_kind, device_id)
);

CREATE TABLE pair_benchmarks (
    server_alias TEXT NOT NULL REFERENCES servers(alias) ON DELETE CASCADE,
    matrix_kind  TEXT NOT NULL CHECK (matrix_kind IN ('gpu', 'numa')),
    source_id    INTEGER NOT NULL,
    target_id    INTEGER NOT NULL,
    metrics_json TEXT NOT NULL,           -- {bandwidth, transport} 或 {read, write}
    tested_at    INTEGER NOT NULL,
    PRIMARY KEY (server_alias, matrix_kind, source_id, target_id)
);

-- 9. 实验任务队列、运行状态与归档记录 (与 runs/<id>/ 映射)
CREATE TABLE runs (
    seq                 INTEGER PRIMARY KEY AUTOINCREMENT,
    id                  TEXT NOT NULL UNIQUE,            -- 如 RUN-108
    algo_id             TEXT NOT NULL REFERENCES algorithms(id),
    version_id          TEXT NOT NULL,
    dataset_id          TEXT NOT NULL REFERENCES datasets(id),
    dataset_name        TEXT NOT NULL,
    dataset_server_path TEXT NOT NULL,
    target_server       TEXT NOT NULL REFERENCES servers(alias),
    executed_server     TEXT,                            -- 启动后写入实际执行主机
    state               TEXT NOT NULL CHECK (state IN ('排队中', '运行中', '已完成', '失败', '已取消')),
    is_auto             INTEGER NOT NULL DEFAULT 0,
    timeout_min         INTEGER,                         -- 自主模式任务超时上限
    req_gpu_count       INTEGER NOT NULL DEFAULT 0,
    req_numa_count      INTEGER NOT NULL DEFAULT 0,
    req_numa_ids_json   TEXT,                            -- 显式指定的 NUMA 数组，可为 NULL
    allow_numa_ids_json TEXT,                            -- 自主模式白名单约束快照
    allow_gpu_ids_json  TEXT,                            -- 自主模式白名单约束快照
    bound_numa_ids_json TEXT NOT NULL DEFAULT '[]',      -- 实际分配的 NUMA 节点
    bound_gpu_ids_json  TEXT NOT NULL DEFAULT '[]',      -- 实际分配的 GPU 编号
    binding_label       TEXT NOT NULL DEFAULT '',        -- 等待提示或实际绑定描述
    config_json         TEXT NOT NULL,
    tmux_session        TEXT,
    remote_run_dir      TEXT,
    output_path         TEXT NOT NULL,                   -- runs/<id>/output/
    metrics_json        TEXT,                            -- summary 标量对象缓存
    artifacts_json      TEXT,
    exit_code           INTEGER,
    elapsed_sec         REAL,
    error_tail          TEXT,
    build_log_summary   TEXT,
    cancel_requested    INTEGER NOT NULL DEFAULT 0,      -- 持久化取消/超时停止意图，协调编译与远端强杀
    stop_reason         TEXT,                            -- 'cancel' 或 'timeout'
    created_at          INTEGER NOT NULL,
    started_at          INTEGER,
    finished_at         INTEGER
);
CREATE INDEX idx_runs_queue ON runs(target_server, state, seq);

-- 10. 运行模式配置与熔断审计日志
CREATE TABLE mode_config (
    singleton_id         INTEGER PRIMARY KEY CHECK (singleton_id = 1),
    active               INTEGER NOT NULL DEFAULT 0,
    max_submissions      INTEGER NOT NULL DEFAULT 3,
    submitted_count      INTEGER NOT NULL DEFAULT 0,
    timeout_min          INTEGER NOT NULL DEFAULT 30,
    allowed_servers_json TEXT NOT NULL DEFAULT '[]',
    allowed_numa_json    TEXT NOT NULL DEFAULT '[]',     -- ["gpu-h100-04/n0", ...]
    allowed_gpu_json     TEXT NOT NULL DEFAULT '[]',     -- ["gpu-h100-04/g0", ...]
    last_notice          TEXT NOT NULL DEFAULT '',
    updated_at           INTEGER NOT NULL
);

CREATE TABLE mode_audit_logs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type  TEXT NOT NULL,                           -- ENABLED / AUTO_SUBMITTED / TRIPPED_RESOURCE / TRIPPED_LIMIT / TRIPPED_TIMEOUT / MANUAL_OFF
    detail      TEXT NOT NULL,
    related_run TEXT,
    created_at  INTEGER NOT NULL
);

-- 11. 报告归档索引 (扫描 reports/ 生成)
CREATE TABLE reports (
    rel_path     TEXT PRIMARY KEY,                       -- reports/sift1m-baseline.md
    name         TEXT NOT NULL,
    tags_json    TEXT NOT NULL DEFAULT '[]',
    summary      TEXT NOT NULL DEFAULT '',
    run_ids_json TEXT NOT NULL DEFAULT '[]',
    mtime_ms     INTEGER NOT NULL,
    updated_at   INTEGER NOT NULL
);
```

**工作区实体文件持久化格式补充**：
- `algos/<算法ID>/algo.json`：保存 `{ "id", "name", "description", "lang", "tags", "build", "launch" }`。
- `datasets/<数据集ID>/README.md` 与 `meta.json`：`meta.json` 保存 `{ "id", "name", "type", "size", "tags", "paths" }`，`README.md` 按结构化章节（构造背景、` ```text ` 目录树代码块、读取流程）生成与解析，外部 AI 直接编辑 `README.md` 或 Web 表单保存均可双向无损解析。

---

## 5. 核心业务子系统详细设计

### 5.1 待审阅收件箱、多文件 Diff 与原子版本归档

1. **双源草稿自动发现**：
   - **代码草稿**：扫描 `algos/<algo_id>/drafts/<folder>/`。为避免外部 AI 正在写入文件一半时触发脏读，`watchfiles` 事件先经过 `400ms` 防抖，再结合 4 秒周期扫描器计算目录快照指纹 `revision = sha256(sorted([(rel_path, size, sha256(content))]))`。若该 `(folder, revision)` 未归档且不在 `dismissed_drafts` 中，则加入收件箱，读取可选 `commit.md` 作为预填说明。
   - **任务草稿**：扫描 `tasks/drafts/*.json`，解析单任务或批量任务摘要（算法、版本、数据集、目标服务器、参数组数）。退回任务草稿同样按文件 `revision` 记入 `dismissed_drafts`（不粗暴物理删除用户/AI 的草稿文件，也可在后续编辑保存后再次入箱；确认提交入队成功后，将草稿文件移入 `tasks/drafts/.submitted/` 归档留痕并移出收件箱）。
2. **多文件 Diff 引擎**：
   - 后端接口 `GET /api/inbox/code-diff` 与 `GET /api/algorithms/{id}/diff` 支持「草稿 vs 前驱版本」「任意两归档版本」「空目录 vs 初始版本」。
   - 单文件小于 `256 KiB` 且为合法 UTF-8 文本时，采用带公共前后缀裁剪的 Myers / LCS 行级对比，长未变区域保留上下文前后 3 行并折叠为 `gap` 节点，同时支持前端切换**统一视图（Unified）**与**并排视图（Side-by-Side）**；超大文件或二进制文件返回字节大小与 SHA-256 指纹比较结果。
3. **乐观锁原子归档与 `diff.patch`**：
   - 前端提交携带审阅时锁定的 `draft_revision` 与 `parent_revision`。
   - 后端在算法级 `asyncio.Lock` 内重新校验两端目录快照，若期间发生任何字节变更立即返回 `409 Conflict`。
   - 在 `algos/<algo>/versions/.archive-<uuid>/` 中完成代码复制、写出 `version.json`、`commit.md`、生成相对于 `parent_id` 的标准 `diff.patch`、设置文件只读权限后，调用原子重命名落位至 `algos/<algo>/versions/<version_id>/`，并在同一流程写入 SQLite `algorithm_versions`。

### 5.2 服务器无状态探测与拓扑建模

每台在线/待测服务器由独立的异步定时任务（默认 30 秒，支持 $\ge 5$ 秒动态改频与「立即探测」）通过单次 `ssh <alias> "python3 -"` 注入采集脚本（若目标机无 `python3` 自动回退纯 POSIX `awk`/`sh` 脚本），单次耗时约 `250ms~400ms`：
- **NUMA 节点**：解析 `/sys/devices/system/node/node*` 获取节点列表、物理核/逻辑核数、`meminfo` 已用与总容量；连续两次间隔 `200ms` 读取 `/proc/stat` 中归属各 NUMA 节点 CPU 列表的 `idle/total` 差值，精确算出**每个 NUMA 节点的独立 CPU 利用率**。
- **GPU 与归属 NUMA**：调用 `nvidia-smi` 查询显卡型号、PCI Bus ID、GPU 利用率、已用/总显存；读取 `/sys/bus/pci/devices/<pci_bus_id>/numa_node` 映射每张卡所属的物理 NUMA 编号（前端点击 NUMA 编号即可双向高亮该节点及其挂载的全部 GPU）。
- **磁盘状态**：结合 `lsblk -J -b`（区分 `nvme` -> NVMe SSD、`rota == 0` -> SATA SSD、`rota == 1` -> HDD）、`df -B1` 挂载点容量，以及间隔 `200ms` 的 `/proc/diskstats` 差值，得出实时顺序/随机读写速率（MB/s）与 I/O 繁忙度百分比。

### 5.3 内置硬件微基准测试套件（单设备 & 跨设备有向矩阵）

测试前先检查资源空闲状态，自动跳过已绑定实验任务的 NUMA / 不可调度的 GPU，并在远端 `~/.cache/labops/bench/<suite_hash>/` 下检查或编译内置基准程序：

| 基准维度 | 内置源码实现机制 | 输出指标与单位 |
| --- | --- | --- |
| **单 NUMA 本地内存读写** | `host_bench.cpp`：使用 `sched_setaffinity` 将 OpenMP 线程组固定在节点 $i$ 的物理核上，通过 Linux `syscall(SYS_mbind, ..., MPOL_BIND)` 将 1 GiB 数组物理页严格锁定在节点 $i$，运行矢量化 Triad/Copy/Write 内核（预热 2 轮 + 计时 5 轮）。直接使用系统调用避免依赖目标机安装 `libnuma-dev` 头文件。 | `read` (GB/s), `write` (GB/s) |
| **跨 NUMA 有向内存矩阵 ($i \to j$)** | `host_bench.cpp`：线程严格绑在源节点 $i$，目标内存页通过 `SYS_mbind` 强制分配并触页（First-Touch / Bind）在目标节点 $j$，分别实测源节点核读取目标节点内存、向目标节点内存写入的跨互连带宽。 | 有向矩阵 `[i][j]`：`read` (GB/s), `write` (GB/s) |
| **单磁盘顺序读写** | `host_bench.cpp`：通过 `mkostemp(..., O_CLOEXEC)` 在目标挂载点以 `O_RDWR \| O_CREAT \| O_EXCL` (`0600`) 原子独占创建随机临时文件（不跟随符号链接、绝不使用 `O_TRUNC` 截断任何已有文件，注册 `SIGINT/SIGTERM` 清理钩子），直接在同一文件描述符上通过 `fcntl(F_SETFL, O_DIRECT)` 开启对齐直写（不支持时平滑回退 `fdatasync` + `posix_fadvise(DONTNEED)`）；全程校验分块完整写入、`fdatasync`、`lseek` 与完整读取，按**实际完成传输的字节数**计算吞吐，任何短写、短读或 I/O 错误均返回非零退出码标为测试失败。 | `read` (MB/s), `write` (MB/s) |
| **单 GPU 算力与显存带宽** | `gpu_bench.cu`（`nvcc -O3 -lcublas`）：在目标卡上构造 $8192 \times 8192$ 矩阵，调用 `cublasGemmEx` 分别测试 FP32 与 FP16 Tensor Core 峰值吞吐；分配 1 GiB 显存运行 Device Copy Kernel 测量显存读写带宽。 | `fp32` (TFLOPS), `fp16` (TFLOPS), `bw` (GB/s) |
| **跨 GPU 有向通信 ($A \to B$)** | `gpu_bench.cu`：测试 `cudaDeviceCanAccessPeer`，可用时开启 `cudaDeviceEnablePeerAccess` 走 NVLink / PCIe P2P 直接执行单向 `cudaMemcpyPeerAsync`（256 MiB × 20 次迭代，CUDA Event 计时）；不可直连时回退锁页主机内存（Pinned Memory）中转并标注链路模式。 | 有向矩阵 `[A][B]`：`bandwidth` (GB/s) |

### 5.4 按服务器队首（Head-of-Line）调度与远端执行闭环

```mermaid
sequenceDiagram
    participant S as 调度器协程 (FastAPI)
    participant DB as SQLite
    participant R as 远端 Linux 主机 (SSH + tmux)
    participant W as 本地 exp_workspace/

    S->>R: 1. 针对存在排队任务的在线主机执行实时探测
    R-->>S: 返回最新实时 NUMA CPU / GPU 利用率快照
    alt C++ 算法且远端 ~/.cache/labops/builds/<algo>/<ver> 未命中
        S->>R: 2. 保持任务「排队中」(不提前占机)，Tar 流上传源码并 flock 互斥编译缓存
        R-->>S: 返回编译状态与 build.log (期间若取消则立即中止，绝不拉起进程)
    end
    S->>R: 3. 进入单任务互斥锁：复检未取消、复测实时占用率、预检 tmux / numactl 绑定能力
    S->>R: 4. 注入 config.json 与 runner.sh，在隔离命名空间启动 tmux 会话并原子落库「运行中」
    loop 周期巡检 (每 2.5 秒批量检查活动运行与待终止任务)
        S->>R: 5. 检查 exit_code / tmux 状态；对取消或超时任务执行进程组终止并验证彻底退出
    end
    R-->>S: 6. 捕获终态 exit_code 或确认进程已退出 (LABOPS_STOP_CONFIRMED)
    S->>R: 7. 流式限额 Tar 回收 output/ (限制压缩包、解包总量、单文件大小与文件数)
    S->>W: 8. 落盘 runs/<RUN-ID>/output/、run_meta.json、config.json
    S->>DB: 9. CAS 条件更新终态 (防并发覆盖) 并释放资源追踪，唤醒下一轮实时负载调度
```

**关键工程细节**：
1. **实时负载驱动调度（不提前占机）与工作区命名空间隔离**：
   - 代码上传与远端编译阶段绝不提前将任务标为 `运行中` 或预占 GPU/NUMA；真正启动 `tmux` 前在任务级互斥锁内重新核查实时探测的 NUMA CPU 与 GPU 利用率（`< cpuThreshold` / `< gpuThreshold`），若编译期间主机被外部负载占满则保持 `排队中` 继续等待。
   - 远端运行目录（`~/.cache/labops/runs/<ws_ns>/<RUN-ID>`）与会话名（`labops-<ws_ns>-<RUN-ID>`）均嵌入本地工作区路径哈希前缀 `<ws_ns>`，避免多工作区共用同一远端账号时产生目录或会话冲突。
2. **数据集路径向实验程序的传递约定**：
   - 为兼顾原样配置与零侵入获取数据集路径，采用**三通道兼容注入**：
     1. 若用户 `config` 中未定义 `"dataset_path"` 键，远端运行目录下的 `config.json` 自动附带 `"dataset_path": "<服务器实际路径>"`（本地归档的 `runs/<RUN-ID>/config.json` 保留原始任务参数，`run_meta.json` 完整记录解析后的服务器路径）。
     2. 远端启动环境统一导出环境变量 `LABOPS_DATASET_PATH`、`LABOPS_DATASET_NAME`、`LABOPS_RUN_ID`。
     3. `algo.json` 的 `launch` 模板强制校验包含 `{config_path}` 和 `{output_path}`，同时可选支持 `{dataset_path}` 占位符展开（均使用 `shlex.quote` 安全转义）。
3. **拓扑亲和与 `numactl` 强绑定预检（禁止静默去绑定降级）**：
   - 当任务申请了 `numa_count > 0`（或处于自主探索模式受白名单 NUMA 约束）时，启动前必须在远端预检 `numactl --cpunodebind=... --membind=... true`；若目标机未安装 `numactl` 或不支持所选节点绑定，直接将任务归档为 `失败` 并提示原因，绝不静默剥离 `numactl` 无绑定运行。
4. **启动与取消互斥协调、确认进程退出后释放资源及 CAS 防终态覆盖**：
   - `gpu_count == 0` 时显式设置 `export CUDA_VISIBLE_DEVICES=""`。
   - 用户取消或自主任务超时时，先在数据库标记 `cancel_requested = 1`（若尚在上传/编译阶段则直接打断准备协程并归档 `已取消`，绝不启动 `tmux`）。若远端会话已在运行，则按 `runner.pid` 与 `tmux pane_pid` 向进程组发送 `SIGTERM -> SIGKILL` 并显式校验会话及进程均已消失（`LABOPS_STOP_CONFIRMED`）；若 SSH 故障暂无法确认退出，保持 `运行中` 锁定资源并由后台巡检持续重试强杀，确认退出后才通过 `WHERE state IN ('排队中', '运行中')` CAS 写入终态，彻底杜绝残留进程与下一任务重叠分配资源或并发回调覆盖终态。

### 5.5 自主探索模式与三道熔断器（Circuit Breakers）

```mermaid
stateDiagram-v2
    [*] --> 审阅模式
    审阅模式 --> 自主探索模式: 校验通过并开启 (设置次数上限 / 单任务超时 / 设备白名单)
    自主探索模式 --> 自主探索模式: auto_inbox 任务合法 -> 自动冻结 auto 版本并入队 (计数 +1 < 上限)
    自主探索模式 --> 审阅模式: 熔断 1 - 请求白名单外服务器或超出允许的 NUMA / GPU
    自主探索模式 --> 审阅模式: 熔断 2 - 本轮累计自动提交数达到上限
    自主探索模式 --> 审阅模式: 熔断 3 - 任一自动任务执行达到单任务超时上限
    自主探索模式 --> 审阅模式: 人工点击「切回审阅模式」
```

**`tasks/auto_inbox/` 协议与执行规则**：
- **整批无副作用预校验与失败回滚恢复**：支持可选传入 `"draft_folder": "<草稿目录名>"` 与 `"parent_id": "<前驱版本ID>"`。在写入任何正式版本目录或数据库前，系统先完成整批任务的白名单检查、配额核验、草稿可归档性预检（`preflight_archive_version`）以及完整任务参数/数据集路径/拓扑校验；任一环节不通过直接整批拒绝，绝不残留孤立的已冻结版本。在归档与入队阶段若发生并发冲突或异常，自动回滚清理本批新建版本目录与索引。
- **白名单强约束（两级拦截 + 零 NUMA 请求强绑定）**：
  1. **入队前拦截**：检查 `resources.server` 是否在 `allowed_servers` 内；`numa_ids`、`numa_count` 与 `gpu_count` 不得超出该机白名单范围，且当未授权任何白名单 NUMA 节点时禁止提交零 GPU 的无约束任务。任一违反立即触发**熔断 1** 切回审阅模式并移至 `tasks/auto_inbox/rejected/` 写出原因回执。
  2. **调度期强绑定**：自动任务入队时携带白名单快照 `allow_numa_ids` 与 `allow_gpu_ids`；即便自动任务传入 `numa_count: 0`，只要存在白名单 NUMA（或所选白名单 GPU 具有亲和 NUMA），调度器仍强制通过 `numactl` 将其约束在白名单空闲 NUMA 节点内运行，并按实际约束记录 `numa_ids` 资源分配，禁止跨全机无绑定裸跑。
- **超时与次数熔断**：
  - 远端 `runner.sh` 对自动任务包裹 `timeout --signal=TERM --kill-after=15s <timeout_min * 60>s`，本地巡检超限立即触发**熔断 3** 切回审阅模式，并在确认远端进程彻底退出后将运行归档为 `失败`（退出码 `124`）。
  - 每次成功入队累计 `submitted_count`；达到 `max_submissions` 时触发**熔断 2** 自动切回审阅模式。处理完成的任务移入 `tasks/auto_inbox/processed/` 并输出 `<filename>.receipt.json`。

---

## 6. API 接口与实时事件契约

除完整兼容原型已有 `/api/workspace*` 接口外，正式版提供统一 RESTful 接口与 SSE 实时通道：

| 模块 | 方法与路径 | 说明 |
| --- | --- | --- |
| **实时事件** | `GET /api/events` | SSE 流，推送 `inbox.updated`、`server.probed`、`benchmark.progress`、`run.updated`、`mode.changed`、`report.updated` 事件。 |
| **运行模式** | `GET /api/mode` / `POST /api/mode/enable` / `POST /api/mode/disable` | 查询模式状态与已提交计数、开启自主探索（含三条件与白名单校验）、手动切回审阅模式。 |
| **收件箱** | `GET /api/inbox` / `POST /api/inbox/refresh` / `POST /api/inbox/reject` | 获取代码草稿与任务草稿列表、手动强制重扫工作区、按快照 `revision` 退回草稿。 |
| **版本归档与 Diff** | `GET /api/diff/draft` / `GET /api/diff/versions` / `POST /api/algorithms/{id}/archive` | 计算逐文件统一/并排 Diff 数据；二次校验快照并原子归档只读版本与 `diff.patch`。 |
| **研究组** | `GET /api/workspaces` / `POST /api/workspaces` / `PUT /api/workspaces/{id}` / `POST /api/workspaces/{id}/select` | 研究组增改、标签集合校验、切换全局当前研究组及统计匹配的算法/数据集数量。 |
| **服务器与基准** | `GET /api/servers` / `POST /api/servers` / `PUT /api/servers/probe-interval` / `POST /api/servers/{alias}/probe` / `POST /api/servers/{alias}/benchmarks/single` / `POST /api/servers/{alias}/benchmarks/pair` | 登记 SSH 别名、调整探测周期、立即探测、一键测试单机可用设备、测试跨 GPU / 跨 NUMA 单一方向或全部可用组合。 |
| **算法库** | `GET /api/algorithms` / `PUT /api/algorithms/{id}/program` / `GET /api/algorithms/{id}/versions` | 算法检索、更新 `algo.json` 构建与启动模板、读取完整版本演化 DAG 数据。 |
| **数据集** | `GET /api/datasets` / `POST /api/datasets` / `PUT /api/datasets/{id}` / `GET /api/datasets/{id}` | 数据集检索、登记与编辑（同步写出 `README.md` 与 `meta.json`、校验目录树冲突与服务器绝对路径）。 |
| **实验运行** | `GET /api/runs` / `POST /api/runs/validate` / `POST /api/runs` / `GET /api/runs/{id}` / `POST /api/runs/{id}/cancel` / `POST /api/runs/{id}/refresh-output` / `GET /api/runs/{id}/csv` | 统一队列与历史列表、任务 JSON 预检、批量原子入队、运行详情、取消排队/运行、重读本地产物、大文件 CSV 分页读取。 |
| **报告归档** | `GET /api/reports` / `GET /api/reports/{rel_path:path}` / `GET /api/reports-assets/{rel_path:path}` | 报告列表（按标签匹配研究组）、读取 Markdown 正文及关联运行 ID、安全托管 `reports/` 下的图表图片。 |

---

## 7. 前端工程化架构与「10 条质感铁律」技术落地

前端采用 `Vite + Vue 3 + TypeScript + TDesign Vue Next` 重构，完整保留原型 `prototype/style.css` 与 `prototype/components.js` 中已打磨成熟的交互细节，将 10 条前端视觉与动效铁律固化为基础样式层与公共组件：

| 铁律编号 | 规范要求 | 工程化落地方式 |
| --- | --- | --- |
| **1. 去边框微明度分层** | 靠 1%~3% 微明度分层，禁纯黑 `#000`。浅色 `#f5f5f3`/`#fcfcfb`，暗色 `#0b0b0a`/`#151515`/`#1a1a19`/`#20201e`。 | 在 `tokens.css` 定义语义表面层级 `--canvas: #fcfcfb`、`--surface: #f9f9f7`、`--chrome: #f5f5f3`、`--control: #efefec`（及 `[data-theme="dark"]` 对应四阶暗色 Token），全局重置控件与卡片 `border: 0`，覆盖 TDesign 表格与弹窗默认描边。 |
| **2. 输入框双环咬合** | 聚焦不加 `outline`，加深双环 `box-shadow` 造咬合感。 | 统一聚焦样式 `outline: none; box-shadow: 0 0 0 1px #3967ad, 0 0 0 4px #d0dceb;`，同步覆盖原生表单、TDesign 输入组件与 CodeMirror JSON 编辑器焦点态。 |
| **3. 暗色字重补偿** | 字重全降 40（如 `400 -> 360`）防白字发胖。 | 引入支持连续字重轴的 Inter / 系统可变字体栈，在暗色主题及深底反白按钮上通过 `--weight-offset: -40` 自动计算 `calc(var(--base-weight) - 40)`。 |
| **4. 流式打字晕开** | 单字 `90ms` 从 `blur(6px)` 到清晰，缓动 `cubic-bezier(.215,.61,.355,1)`，相邻字错开 `30ms`。 | 封装 `<StreamingText :text="..." />` 组件，对收件箱状态提示、基准测试反馈、熔断通知按字符（`Intl.Segmenter` 正确切分中日文与 Emoji 字素簇）注入 `--i` 延迟变量执行模糊渐显动画，并尊重 `prefers-reduced-motion`。 |
| **5. 行内图标对齐** | `vertical-align: -0.125em` 对齐中心。 | 封装统一 `<LabIcon />` SVG 组件，固定 `width: 1em; height: 1em; flex-shrink: 0; vertical-align: -0.125em`。 |
| **6. 数字等宽防抖** | 加 `tabular-nums` 锁等宽。 | `:root`、表格单元格、徽标计数、探测倒计时、GPU/NUMA 进度百分比与耗时列全局启用 `font-variant-numeric: tabular-nums`。 |
| **7. 丝滑折叠过渡** | 免 JS 算高，用 Grid `0fr -> 1fr` 过渡。 | 封装 `<SmoothFold :open="bool">` 组件：外层 `display: grid; grid-template-rows: 0fr; transition: grid-template-rows 220ms cubic-bezier(.215,.61,.355,1)`，展开时切为 `1fr` 并联动 `inert` 属性屏蔽未展开区键盘焦点。 |
| **8. 正文防孤字** | 正文加 `text-wrap: pretty`。 | 全局 `p, .prose, .report-content, .commit-message { text-wrap: pretty; }`。 |
| **9. 物理弹簧性格** | 拖拽用过阻尼弹簧 `(1200/80)` 零回弹咬死；对勾用欠阻尼 `(380/18)` 微弹。 | `useOverdampedPane` 复用精确二阶常微分方程解析解（特征根 $-20, -60$）驱动收件箱左右分栏拖拽；勾选框与 Toast 确认图标统一应用 `380/18` 欠阻尼 `linear(...)` 弹簧曲线。 |
| **10. 反馈自熄** | 复制对勾 `2.5s` 后自动淡出恢复。 | `useCopyFeedback(2500)` 管理路径复制按钮状态，点击后切换欠阻尼微弹对勾，`2500ms` 后平滑淡出恢复复制图标，剪贴板受限时回退手动复制框。 |

**核心独立视图、双环境隔离沙箱与聚光灯产品导览（Spotlight Product Tour）**：
- **正式工作区与演示沙箱双池物理与传输双重隔离（`RuntimePool`）**：后端维护常驻的正式实例（绑定 `exp_workspace/`，默认零模拟种子、禁用模拟调度与模拟接收接口）与按需创建的演示实例（绑定独立的 `demo_workspace/` 与 `demo_workspace/.labops/labops.db`，并注入 `SSHTransport(allow_real_ssh=False)` 在传输层硬阻断任何真实 `ssh` 子进程派生；沙箱内的探测、基准测试、新增服务器与推进队列 100% 走纯模拟通道，即便主机别名与本机 `~/.ssh/config` 重名也绝不触碰真实服务器）。前端通过 `X-LabOps-Env: demo` 请求头与 `?env=demo` SSE 流无缝切换，支持一键重置模拟数据与随时退回正式环境。
- **可复用聚光灯产品导览子系统（`frontend/src/tour/`）**：采用「声明式剧本注册表（`registerScenario`）+ 异步 `beforeEnter`/`afterLeave` 路由联动钩子 + SVG `<mask>` 动态圆角镂空 + 四周透明交互围栏（支持 `allowInteraction` 直接操作镂空区内控件）+ `1200/80` 过阻尼弹簧焦点平滑位移 + 视口碰撞自适应方位翻转」设计，任何新增功能模块均可零侵入注册专属导览剧本。
- **响应式双语国际化子系统（`frontend/src/i18n/`）**：支持 `简体中文 (zh-CN)` 与 `English (en)` 一键实时切换（持久化至 `localStorage`），同步驱动 `<html lang>`、TDesign `<ConfigProvider>` 语言包、运行状态与拓扑资源等待/绑定动态文本、聚光灯导览双语剧本以及工作区双语协议文件（`AGENT_PROTOCOL.md` / `AGENT_PROTOCOL.en.md`）。
- **空白起步全生命周期管理**：支持登记/删除算法（含可选生成初始代码草稿骨架与 `parent = null` 无前驱初始基线归档）、研究组增删改、服务器空闲阈值配置与移除、数据集增删改、终态运行记录清理及在线撰写/删除 Markdown 报告。
- **审阅表单会话保持与版本演化 DAG**：从「待审阅收件箱」进入「逐文件 Diff 页（`#inbox/:id/diff`）」时，前驱版本、新版本号与提交说明保存在按草稿 ID 索引的会话字典中，返回时零丢失；`<VersionDag />` 基于拓扑分层布局绘制 SVG 有向无环图，支持大图滚动与节点平滑定位。

---

## 8. 安全边界、容错与崩溃恢复机制

1. **本地服务同源隔离（防 DNS Rebinding 与跨站调用）**：
   - 由于后端具备通过本机免密 SSH 在远端服务器执行编译与运行命令的能力，HTTP 服务默认仅绑定 `127.0.0.1:4185`（禁止默认绑定 `0.0.0.0`）。
   - FastAPI 全局中间件严格校验 `Host` 头必须匹配 `^(127\.0\.0\.1|localhost)(:\d+)?$`，且所有写接口要求 `Origin` 头严格匹配 `http://<Host>`，阻断浏览器恶意第三方页面跨站触发本地接口。
2. **工作区路径沙箱与命令参数转义**：
   - 所有涉及 `exp_workspace/` 的读写均经由 `safe_workspace_path(root, *parts)` 校验 `resolved.is_relative_to(root_resolved)`，拒绝任何 `..` 越界与软链接逃逸。
   - 远端 Shell 拼接中的路径、版本号、会话名全部经过 `shlex.quote` 转义与白名单正则双重校验。
3. **服务重启后的远端运行无损接管（Crash Recovery）**：
   - 当本地电脑休眠或 LabOps 服务重启后，启动阶段自动查询 SQLite 中所有 `state = '运行中'` 的记录：
     - 连接对应 `executed_server` 检查 `remote_run_dir/exit_code` 与 `tmux has-session -t <tmux_session>`；
     - 若 `tmux` 仍在运行，直接将其重新挂入监控协程继续追踪（自主探索任务按 `started_at + timeout_min` 续算剩余超时时间）；
     - 若停机期间远端已执行完毕，立即执行产物回收与状态归档并释放设备占用，确保长周期实验不断链。

---

## 9. 分阶段实施路线图与验收计划

建议按 **5 个可独立交付验证的里程碑**推进开发，全面覆盖规格书定义的五项最小验收流程：

1. **阶段一：后端核心骨架、SQLite 与工作区协议引擎**
   - 搭建 `FastAPI + aiosqlite + watchfiles` 框架与同源安全中间件；
   - 实现研究组、算法库（`algo.json`）、数据集（`README.md` + `meta.json`）、报告（`reports/`）的双向同步与 CRUD；
   - 实现代码草稿扫描、多文件 Diff、乐观并发只读归档与 `diff.patch` 生成、运行产物 `metrics.json` 及流式 `result.csv` 分页读取；
   - **阶段验收**：通过离线与本地目录修改测试，完成规格书验收项 1、3、5 的后端闭环。
2. **阶段二：跨平台无状态 SSH 传输层、服务器探测与微基准套件**
   - 实现系统 `ssh` 封装、`~/.ssh/config` 校验与 Tar-over-SSH 流式管道；
   - 开发远端 Linux 拓扑与实时负载单次探测脚本（NUMA / GPU / 磁盘）；
   - 编写内置 `host_bench.cpp` 与 `gpu_bench.cu`，打通远端自动编译缓存、单设备一键测试与跨设备有向矩阵测试。
3. **阶段三：任务队列调度器、远端 `tmux` 执行器与自主探索模式**
   - 实现任务 JSON 严格校验与批量原子入队；
   - 实现按服务器队首拓扑感知调度、C++ 按机按版本编译缓存、`tmux + numactl + CUDA_VISIBLE_DEVICES` 启动包装、取消进程组清理与断线恢复；
   - 实现 `tasks/auto_inbox/` 自动冻结入队与三道熔断器（越权资源、次数上限、任务超时）及审计日志。
4. **阶段四：Vue 3 + TypeScript + TDesign 前端工程化重构**
   - 搭建前端工程与 10 条质感铁律基础样式/动效组件库；
   - 完整实现 7 个一级页面、5 个独立二级页面、CodeMirror 任务编辑器与 SSE 实时联动，移除原型中的模拟桩逻辑并平滑切换至真实后端 API。
5. **阶段五：端到端联调与五项最小验收测试**
   - 编写自动化单元与集成测试（包含 Mock SSH 远端沙箱测试与真实 Linux GPU/NUMA 节点联调），逐条跑通 `docs/LabOps-原型功能与交互规格.md` 中的全部 5 条最小验收流程。
