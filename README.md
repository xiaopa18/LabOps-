<div align="center">

# LabOps

**Local-First Cloud Experiment Management Platform for AI & Database Systems Research**

[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](./LICENSE)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](https://www.python.org/)
[![Vue](https://img.shields.io/badge/Vue-3.5_%2B_TypeScript-4FC08D.svg)](https://vuejs.org/)
[![SQLite](https://img.shields.io/badge/Storage-SQLite_WAL_%2B_FS-003B57.svg)](https://www.sqlite.org/)
[![SSH](https://img.shields.io/badge/Remote-Stateless_OpenSSH-24292F.svg)](https://www.openssh.com/)

**English** | [简体中文](./README.zh-CN.md)

</div>

---

**LabOps** is a local-first, zero-remote-daemon experiment management platform engineered for **AI and database systems researchers**. It treats a clean local directory (`exp_workspace/`) as a deterministic file-protocol interface for external AI coding agents and researchers, maintains lineage DAGs and topology state in **SQLite (WAL)**, dispatches remote Linux GPU/NUMA workloads over **stateless system OpenSSH + `tmux` + `numactl` + `CUDA_VISIBLE_DEVICES`**, and delivers a compact IDE-grade **Vue 3 + TypeScript + TDesign** web console with instant **English / 简体中文** switching.

---

## Key Features

- **Clean Production Default & Dual-Isolated Demo Sandbox**:
  - **Production Workspace (`exp_workspace/`)**: Starts **100% clean** with zero mock data (generating only `AGENT_PROTOCOL.md` & `AGENT_PROTOCOL.en.md`), providing full `0 -> 1` lifecycle management for algorithms (including parentless initial `v0.1.0` baseline archiving), SSH servers, research groups, datasets, runs, and Markdown reports.
  - **Isolated Demo Sandbox (`demo_workspace/`) & Spotlight Product Tour**: Click **Demo & Tour** in the top bar to mount `demo_workspace/` on demand—isolated both physically (separate directory and SQLite DB) and at the transport layer (hard-blocking all real SSH subprocesses, even if mock host aliases collide with `~/.ssh/config`). Includes a reusable SVG-masked, `1200/80` overdamped-spring **Spotlight Product Tour**.
- **Bilingual Web UI (`English` / `简体中文`) & Light/Dark IDE Themes**:
  - One-click language switching in the top bar (persisted in `localStorage`, synced with TDesign `ConfigProvider`, dynamic status/binding translation, Spotlight Tour scenarios, and bilingual `AGENT_PROTOCOL`).
- **Dual Execution Modes with Three Circuit Breakers**:
  - **Review Mode (Default)**: AI agents drop code drafts into `algos/<id>/drafts/` and task JSONs into `tasks/drafts/`. Researchers inspect unified/split multi-file Diffs and validate JSON payloads before archiving or enqueueing.
  - **Autonomous Exploration Mode**: Configure max auto-submissions, per-task timeout, and per-server NUMA/GPU whitelists. LabOps dry-run validates full batches in `tasks/auto_inbox/` before freezing `auto` versions (rolling back on error), enforces NUMA whitelist pinning even for zero-NUMA requests, and immediately trips back to Review Mode on **out-of-whitelist requests, quota exhaustion, or task timeouts**.
- **Immutable Code Lineage DAG**:
  - Optimistic concurrency snapshot verification, atomic read-only archiving under `algos/<id>/versions/<ver>/`, automatic `version.json`, `commit.md`, and deterministic `diff.patch` generation, plus interactive SVG lineage DAGs.
- **Stateless SSH Topology Probing & Built-in C++/CUDA Micro-Benchmarks**:
  - Connects directly via `~/.ssh/config` aliases with **zero remote agent daemons**. Probes per-NUMA CPU load & memory, GPU utilization/VRAM & NUMA affinity, and NVMe/SATA/HDD live I/O.
  - Ships built-in `host_bench.cpp` (exclusive `mkostemp` disk I/O & exact byte accounting + `SYS_mbind` NUMA bandwidth) and `gpu_bench.cu` (FP32 / FP16 Tensor Core TFLOPS, VRAM bandwidth, and directed P2P bandwidth matrix).
- **Live-Load Affinity Scheduling, Verified Cancellation & Streaming Quota Pull**:
  - Never pre-reserves hosts during upload/compilation; checks live CPU/GPU utilization right before `tmux` launch and preflight-verifies `numactl` binding capability.
  - Coordinates cancellation/timeouts with startup locks, confirming remote `tmux` and process-group exit before releasing resources, and streams output tarballs under 4-dimensional size/count quotas.

---

## Architecture Overview

```mermaid
flowchart TB
    subgraph Local["Local Controller (Windows / macOS / Linux)"]
        UI["Web Console (Vue 3 + TypeScript + TDesign · EN / 中文)"]
        API["FastAPI Async Core (127.0.0.1 Same-Origin Guard)"]
        DB[("SQLite (WAL State & Lineage Index)")]
        WS["exp_workspace/ (AI Agent File Protocol)"]
        DEMO["demo_workspace/ (Isolated Sandbox · Real SSH Blocked)"]
        SSH["Stateless SSH Transport (System OpenSSH + Streaming Tar)"]
    end

    subgraph ExternalAI["External AI Agents & Researchers"]
        Agent["AI Coding Agent (Drafts / Tasks / Reports)"]
    end

    subgraph Remote["Remote Linux Compute Servers"]
        Cache["~/.cache/labops/ (C++ Build Cache & Micro-Benchmarks)"]
        Tmux["Namespaced tmux + numactl + CUDA_VISIBLE_DEVICES"]
        Data["Dataset Mounts (/data/... or /mnt/...)"]
    end

    UI <-->|"REST API + SSE Event Stream"| API
    API <-->|"aiosqlite Transactions"| DB
    API <-->|"watchfiles + Atomic Read-Only Archive"| WS
    API -.->|"X-LabOps-Env: demo"| DEMO
    Agent <-->|"AGENT_PROTOCOL(.en).md"| WS
    API -->|"Single-Shot Pipelined SSH"| SSH
    SSH <-->|"~/.ssh/config"| Cache
    SSH <-->|"Probe / Launch / Verified Stop / Stream Pull"| Tmux
    Tmux -->|"Resolved Server Path"| Data
```

---

## Repository Structure

```text
LabOps/
├── LICENSE                      # Apache License 2.0
├── README.md                    # English documentation (default)
├── README.zh-CN.md              # Simplified Chinese documentation
├── backend/                     # Python backend (FastAPI + aiosqlite + watchfiles)
│   ├── pyproject.toml           # Package metadata, dependencies & pytest config
│   ├── labops/
│   │   ├── api/routes.py        # REST endpoints, sandbox switcher & SSE stream
│   │   ├── db/connection.py     # SQLite WAL connection & idempotent migrations
│   │   ├── demo/                # Isolated demo seed data & sandbox initializer
│   │   ├── domain/              # Reconciler, SSH transport, prober, scheduler, auto mode
│   │   ├── bench_src/           # Built-in C++17 (NUMA/Disk) & CUDA (TFLOPS/P2P) benchmarks
│   │   ├── remote_scripts/      # Stateless remote hardware topology probe script
│   │   ├── protocol_template.py # Bilingual AGENT_PROTOCOL (.md & .en.md) templates
│   │   ├── main.py              # RuntimePool, same-origin security middleware & SPA host
│   │   └── cli.py               # CLI entry point (labops)
│   └── tests/                   # End-to-end & security regression test suite
├── frontend/                    # Frontend SPA (Vite 6 + Vue 3.5 + TypeScript + Pinia + TDesign)
│   ├── src/
│   │   ├── i18n/                # Reactive EN / zh-CN i18n engine & dynamic message translator
│   │   ├── tour/                # Reusable Spotlight Product Tour engine & scenarios
│   │   ├── components/          # Icons, SmoothFold, StreamingText, Diff, DAG, Tree & Modals
│   │   ├── composables/         # 1200/80 overdamped spring splitter & 2.5s copy feedback
│   │   ├── stores/labops.ts     # Global state, dual-env switching & SSE subscriptions
│   │   ├── styles/main.css      # Micro-luminance tokens & 10 UI craftsmanship rules
│   │   └── views/               # 7 primary workbench views + 5 standalone detail views
│   └── vite.config.ts           # Builds production bundle into backend/labops/static/
├── scripts/                     # One-command build & launch scripts (start.ps1 / start.sh)
├── docs/                        # Bilingual specifications & technical design documents
├── exp_workspace/               # Clean production workspace (created on first run, git-ignored)
└── demo_workspace/              # Isolated demo sandbox (created on demand, git-ignored)
```

---

## Prerequisites

- **Local Machine** (Windows 10/11 native, WSL2, macOS, or Linux):
  - Python `>= 3.11` ([`uv`](https://docs.astral.sh/uv/) recommended)
  - Node.js `>= 20` and `npm`
  - System `ssh` client (Windows `OpenSSH_for_Windows` or POSIX `OpenSSH`)
- **Remote Compute Servers** (when connecting real Linux nodes):
  - Linux host configured with passwordless login in `~/.ssh/config`
  - Standard utilities: `python3`, `tmux`, `tar`, `timeout` (`numactl` required when using NUMA binding or autonomous NUMA whitelists; `g++`, `nvcc`, `nvidia-smi` for C++/CUDA workloads and benchmarks)

---

## Quick Start

### Option 1: One-Command Launch (Recommended)

**Windows (PowerShell)**:

```powershell
.\scripts\start.ps1
```

**Linux / macOS / WSL2**:

```bash
chmod +x scripts/start.sh
./scripts/start.sh
```

Open `http://127.0.0.1:4185/` in your browser:
- Starts in the clean **Production Workspace (`exp_workspace/`)** ready for real servers, algorithms, and datasets;
- Click **EN / 中文** in the top bar anytime to switch the interface language;
- Click **Demo & Tour** in the top bar to launch the interactive **Spotlight Product Tour** inside the isolated `demo_workspace/` sandbox.

### Option 2: Manual Build & Development

1. **Build Frontend**:

```bash
cd frontend
npm install
npm run build
```

2. **Install & Run Backend**:

```bash
cd backend
uv sync
uv run labops --port 4185
```

3. **Hot-Reload Development (Optional)**:
   - Terminal 1: `uv run --directory backend labops --port 4185`
   - Terminal 2: `npm --prefix frontend run dev` (opens `http://127.0.0.1:5173/`, proxying `/api` to `4185`)

### CLI Arguments & Environment Variables

| Flag / Env Var | Default | Description |
| --- | --- | --- |
| `--host` / `LABOPS_HOST` | `127.0.0.1` | Bind address (restricted to localhost same-origin requests by default for SSH safety) |
| `--port` / `LABOPS_PORT` | `4185` | HTTP server port |
| `--workspace` / `LABOPS_WORKSPACE` | `./exp_workspace` | Production workspace root directory |
| `--demo-workspace` / `LABOPS_DEMO_WORKSPACE` | `./demo_workspace` | Isolated demo sandbox root directory |

---

## Workspace File Protocol (For External AI Agents)

All production artifacts live inside `exp_workspace/` (see `AGENT_PROTOCOL.en.md` / `AGENT_PROTOCOL.md` or click **Workspace Protocol** in the bottom-left sidebar):

| Relative Path | Purpose & Convention |
| --- | --- |
| `algos/<algo_id>/algo.json` | Language (`C++`/`Python`), tags, build command, and launch template (`{config_path}` `{output_path}`) |
| `algos/<algo_id>/drafts/<folder>/` | Code drafts & optional `commit.md` written by AI agents or humans; auto-discovered into Inbox |
| `algos/<algo_id>/versions/<ver>/` | Immutable read-only source snapshot, `version.json`, `commit.md`, and `diff.patch` |
| `datasets/<dataset_id>/` | `README.md` (background, directory tree, loading guide) & `meta.json` (tags and per-server paths) |
| `tasks/drafts/*.json` | Task JSON drafts (single object or batch sweep array) awaiting human review |
| `tasks/auto_inbox/*.json` | Autonomous Exploration intake (supports `draft_folder` + `parent_id` auto-freezing); receipts in `processed/` |
| `runs/<RUN-ID>/output/` | UTF-8 `metrics.json` (scalar `summary`) and `result.csv`, alongside `runs/<RUN-ID>/run_meta.json` |
| `reports/*.md` | Markdown analysis reports & figures (YAML Frontmatter `runs` / `tags` or inline `RUN-xxx` links) |

---

## Testing & Verification

Run the backend unit, integration, and security regression suite:

```bash
cd backend
uv run pytest -v
```

Run strict frontend TypeScript type-checking and production bundling:

```bash
cd frontend
npm run build
```

---

## Documentation

| Document | English | 简体中文 |
| --- | --- | --- |
| **README** | [README.md](./README.md) | [README.zh-CN.md](./README.zh-CN.md) |
| **Feature Overview** | [docs/LabOps-Features.en.md](./docs/LabOps-Features.en.md) | [软件功能.md](./软件功能.md) |
| **Functional & Interaction Spec** | [docs/LabOps-Functional-Specification.en.md](./docs/LabOps-Functional-Specification.en.md) | [docs/LabOps-原型功能与交互规格.md](./docs/LabOps-原型功能与交互规格.md) |
| **Technical Architecture Design** | [docs/LabOps-Technical-Design.en.md](./docs/LabOps-Technical-Design.en.md) | [docs/LabOps-技术方案设计.md](./docs/LabOps-技术方案设计.md) |

---

## License

LabOps is released under the [Apache License 2.0](./LICENSE).
