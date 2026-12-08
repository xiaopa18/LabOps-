# LabOps Technical Architecture & Engineering Design

**English** | [简体中文](./LabOps-技术方案设计.md)

This document specifies the complete production architecture of **LabOps**, based on [LabOps-Features.en.md](./LabOps-Features.en.md) ([软件功能.md](../软件功能.md)) and [LabOps-Functional-Specification.en.md](./LabOps-Functional-Specification.en.md) ([LabOps-原型功能与交互规格.md](./LabOps-原型功能与交互规格.md)).

---

## 1. System Architecture & Core Principles

### 1.1 Five-Layer Architecture

LabOps adopts a **Local Single-Process Async Backend + Filesystem AI Agent Protocol + SQLite WAL State & Lineage Index + Stateless OpenSSH Remote Execution + Vue 3 / TDesign Bilingual Web Console** architecture. Remote Linux compute nodes require **zero persistent agent daemons**—only standard OpenSSH, `python3`, `tmux`, `tar`, `timeout`, and `numactl` (when NUMA pinning is requested).

```mermaid
flowchart TB
    subgraph Local["Local Controller (Windows / macOS / Linux)"]
        UI["Web Console (Vue 3 + TypeScript + TDesign · EN / 中文)"]
        API["FastAPI Async Core (127.0.0.1 Same-Origin Guard)"]
        DB[("SQLite (WAL State & Lineage Index)")]
        WS["exp_workspace/ (Production AI File Protocol)"]
        DEMO["demo_workspace/ (Isolated Sandbox · Real SSH Blocked)"]
        SSH["Stateless SSH Transport (System OpenSSH + Streaming Tar)"]
    end

    subgraph ExternalAI["External AI Agents & Researchers"]
        Agent["External AI Agent (Code Drafts / Tasks / Reports)"]
    end

    subgraph Remote["Remote Linux Compute Cluster"]
        Cache["~/.cache/labops/ (C++ Build Cache & Micro-Benchmarks)"]
        Tmux["Namespaced tmux + numactl + CUDA_VISIBLE_DEVICES"]
        Data["Dataset Physical Directories (/data/... or /mnt/...)"]
    end

    UI <-->|"REST API + SSE Real-Time Stream"| API
    API <-->|"aiosqlite Serial-Write Transactions"| DB
    API <-->|"watchfiles + Optimistic Read-Only Archive"| WS
    API -.->|"X-LabOps-Env: demo"| DEMO
    Agent <-->|"AGENT_PROTOCOL(.en).md"| WS
    API -->|"Single-Shot Pipelined SSH / Tar-over-SSH"| SSH
    SSH <-->|"~/.ssh/config"| Cache
    SSH <-->|"Probe / Launch / Verified Stop / Stream Pull"| Tmux
    Tmux -->|"Resolved Mount Path"| Data
```

### 1.2 Core Engineering Principles

1. **Dual-Storage Consistency (`exp_workspace/` Source of Truth + SQLite State Index)**:
   - **`exp_workspace/` is the immutable physical carrier** for reproducible code versions, dataset specs, run metadata/metrics, and Markdown reports, readable directly by external AI agents without coupling to internal HTTP APIs.
   - **SQLite (`exp_workspace/.labops/labops.db` in WAL mode)** indexes lineage DAGs, research groups, server telemetry, micro-benchmark matrices, FIFO run queues, and autonomous circuit-breaker audit logs.
   - **Self-Healing Reconciliation**: On startup or manual refresh, `WorkspaceManager` reconciles `algos/`, `datasets/`, `runs/`, and `reports/` with SQLite so assets remain recoverable from disk.
2. **Single-Process `asyncio` Orchestration**:
   - File watching, periodic SSH probing, live-load queue scheduling, active run polling, and SSE broadcasting run inside one coordinated event loop—eliminating multi-process SQLite lock contention and duplicate SSH dispatch races.
3. **True Cross-Platform Stateless SSH**:
   - Supports **Windows 10/11 native (`OpenSSH_for_Windows`)**, **WSL2**, **macOS**, and **Linux**. Because Windows OpenSSH does not support `ControlMaster` multiplexing, all remote operations (topology probing, directory upload, build caching, verified termination, and streaming output pull) are designed as **single-shot pipelined SSH invocations** guarded by per-host semaphores (`Semaphore(2)`).

---

## 2. Technology Stack

| Layer | Technology | Rationale & Responsibility |
| --- | --- | --- |
| **Backend Runtime** | Python 3.11+ / FastAPI / Uvicorn | Native `asyncio` subprocess & stream management; typed OpenAPI contracts. |
| **Validation** | Pydantic v2 | Strict task JSON schema, topology bounds, and item-indexed batch sweep diagnostics. |
| **Local Database** | SQLite 3 + `aiosqlite` | `WAL` mode, `busy_timeout=5000`, `foreign_keys=ON`, and idempotent column migrations. |
| **Filesystem & Diff** | `watchfiles` + 4s reconciliation + `difflib` | Rust `notify`-backed file watching, deterministic UTF-8 `diff.patch` generation, and Python 3.11/3.12+ compatible read-only tree cleanup (`onexc` / `onerror`). |
| **Live Events** | Server-Sent Events (`/api/events`) | Low-overhead push notifications for `inbox.updated`, `server.probed`, `benchmark.updated`, `run.updated`, `mode.changed`, and `catalog.updated`. |
| **Frontend SPA** | Vite 6 + Vue 3.5 + TypeScript + Pinia + TDesign Vue Next | Seven workbench modules, five standalone detail views, reactive `EN / zh-CN` i18n, and reusable Spotlight Product Tour. |
| **Micro-Benchmarks** | C++17 (`host_bench.cpp`) + CUDA C++ (`gpu_bench.cu`) | Zero external header dependencies (`SYS_mbind` syscall + `mkostemp` exclusive I/O + `cublasGemmEx` + CUDA Peer-to-Peer). |

---

## 3. Stateless SSH Transport, Sandbox Isolation & Streaming Quotas

### 3.1 System OpenSSH Driver & Hard Demo Transport Block

- Invokes the OS `ssh` binary via `asyncio.create_subprocess_exec` (`-o BatchMode=yes -o ConnectTimeout=8 -o ServerAliveInterval=15 -o ServerAliveCountMax=2`, plus `ControlMaster=auto` on POSIX), preserving 100% compatibility with `~/.ssh/config` (`ProxyJump`, hardware keys, `ssh-agent`).
- **Defense-in-Depth Demo Isolation**: `RuntimePool` injects `SSHTransport(allow_real_ssh=False)` into the demo container. Any attempt to inspect or connect to an SSH host inside `demo_workspace/` is hard-blocked with `403` at the transport layer, while `ServerManager` and `RunScheduler` execute purely simulated logic—even if a demo server alias matches an entry in the user's real `~/.ssh/config`.
- **Subprocess Hygiene**: Timeout and `asyncio.CancelledError` handlers immediately kill local `ssh` child processes so cancelled builds never leave orphan processes.

### 3.2 Zero-`rsync` Streaming Tar-over-SSH with Four-Dimensional Quotas

- **Push (`push_directory`)**: Packs source trees in POSIX `pax` format (normalizing permissions, excluding `.git`, `.venv`, `build`, `node_modules`, `.labops`, and symlinks) and pipes into `tar -xzf -`.
- **Quota-Guarded Streaming Pull (`pull_directory_items`)**:
  - Streams remote `tar -czf -` stdout in `64 KiB` chunks directly to a local temporary file instead of RAM, aborting and killing `ssh` immediately if compressed bytes exceed **`128 MiB`**.
  - Unpacks via pure streaming `tarfile.open(..., mode="r|gz")`, rejecting absolute paths, `..` traversal, symlinks, hardlinks, and device nodes (Zip-Slip protection), while counting **actual decompressed bytes** against **`256 MiB` total extracted bytes**, **`64 MiB` single-file bytes**, and **`500` maximum entries**.

---

## 4. Core Subsystems & Safety Hardening

### 4.1 Built-in Hardware Micro-Benchmark Suite

| Benchmark | Implementation Mechanism | Metrics |
| --- | --- | --- |
| **Single / Cross-NUMA Memory** | `host_bench.cpp`: Verifies `sched_setaffinity` and Linux `syscall(SYS_mbind, ..., MPOL_BIND)` return codes to lock OpenMP threads on source node $i$ and physical pages on target node $j$. | `read` (GB/s), `write` (GB/s) |
| **Sequential Disk I/O** | `host_bench.cpp`: Atomically creates an exclusive `0600` random file via `mkostemp(..., O_CLOEXEC)` (never following symlinks or opening existing paths with `O_TRUNC`), enables `O_DIRECT` on the open `fd` via `fcntl(F_SETFL)` (Eliminating TOCTOU races), verifies full block writes, `fdatasync`, `lseek`, and full block reads, and computes throughput from **actual transferred bytes** (failing non-zero on any short or failed I/O). | `read` (MB/s), `write` (MB/s) |
| **Single / Cross-GPU Compute & P2P** | `gpu_bench.cu`: Checks all CUDA Runtime and `cublasGemmEx` status codes to measure FP32, FP16 Tensor Core TFLOPS, D2D VRAM bandwidth, and directed `cudaMemcpyPeerAsync` P2P bandwidth. | `fp32` / `fp16` (TFLOPS), `bw` / `bandwidth` (GB/s) |

### 4.2 Live-Load Scheduling, Launch/Cancel Coordination & Strict `numactl` Binding

```mermaid
sequenceDiagram
    participant S as Scheduler (FastAPI)
    participant DB as SQLite
    participant R as Remote Linux Host (SSH + tmux)
    participant W as Local exp_workspace/

    S->>R: 1. Real-time probe on online hosts with queued head-of-line jobs
    R-->>S: Live per-NUMA CPU % and per-GPU utilization %
    alt C++ cache miss under ~/.cache/labops/builds/<algo>/<ver>-<hash>
        S->>R: 2. Keep job "Queued" (no pre-reservation); upload & flock-compile build cache
        R-->>S: Build result (if cancelled mid-build, abort immediately without starting tmux)
    end
    S->>R: 3. Per-run mutex: re-check cancel_requested, re-probe live load, preflight tmux & numactl
    S->>R: 4. Push config.json + runner.sh; launch workspace-namespaced tmux; mark "Running"
    loop Monitor Loop (every 2.5s)
        S->>R: 5. Poll exit_code / tmux; for cancelled or timed-out runs, kill process group & verify exit
    end
    R-->>S: 6. Observe exit_code or LABOPS_STOP_CONFIRMED
    S->>R: 7. Quota-guarded streaming Tar pull of output/ & logs
    S->>W: 8. Write runs/<RUN-ID>/output/, run_meta.json, config.json
    S->>DB: 9. CAS terminal update (WHERE state IN ('排队中','运行中')) & release device tracking
```

- **No Host Pre-Reservation**: Jobs remain `Queued` with empty `bound_numa_ids_json` / `bound_gpu_ids_json` throughout upload and compilation. Live CPU/GPU utilization (`< cpuThreshold` and `< gpuThreshold`) is re-probed right before `tmux` startup.
- **Workspace-Namespaced Remote Isolation**: Remote run directories (`~/.cache/labops/runs/<ws_ns>/<RUN-ID>`) and `tmux` sessions (`labops-<ws_ns>-<RUN-ID>`) embed an 8-char hash of the resolved workspace path.
- **Strict `numactl` Preflight**: Whenever NUMA binding is requested (explicitly or via autonomous whitelist), `numactl --cpunodebind=... --membind=... true` is tested before launch; missing or unsupported `numactl` fails the run cleanly rather than silently stripping `numactl`.
- **Verified Remote Termination & Idempotent CAS Finalization**: Cancellation or timeout sets `cancel_requested = 1`. Active remote sessions are finalized and their devices released **only after** `_kill_remote_tmux_verified` confirms both the `tmux` session and `runner.pid` process group have exited (`LABOPS_STOP_CONFIRMED`). Transient SSH failures return `502` while keeping the run `Running` so background polling retries termination until confirmed.

### 4.3 Autonomous Exploration Atomic Preflight & Whitelist Pinning

- **Full-Batch Dry-Run Validation & Compensation Rollback**: `AutoModeManager` validates whitelists, submission quota, draft archivability (`preflight_archive_version`), dataset server paths, and task schemas across the entire batch **before** writing any archived version directory. If an unexpected error occurs during archiving or `enqueue_jobs`, `rollback_archived_version` cleans up newly created directories and SQLite rows.
- **Zero-NUMA Whitelist Enforcement**: When an autonomous run requests `numa_count: 0` on a server with whitelisted NUMA nodes (or GPU-affine NUMA nodes), the scheduler pins execution to idle allowed NUMA nodes via `numactl` and records the actual bound `numa_ids`.

---

## 5. Frontend Architecture: 10 Craftsmanship Rules, Spotlight Tour & Bilingual Engine

- **10 UI Craftsmanship Rules** (`frontend/src/styles/main.css`): Borderless 1%–3% micro-luminance tokens, dual-ring `box-shadow` focus, dark-mode `-40` font-weight compensation, `<StreamingText>` `90ms`/`30ms` grapheme blur reveal, `-0.125em` SVG icon alignment, global `tabular-nums`, `<SmoothFold>` CSS Grid `0fr -> 1fr` + `inert`, `text-wrap: pretty`, `1200/80` overdamped & `380/18` underdamped physical springs, and `2.5s` self-extinguishing copy checkmarks.
- **Spotlight Product Tour** (`frontend/src/tour/`): Extensible scenario registry (`registerScenario`), async `beforeEnter`/`afterLeave` navigation hooks, dynamic SVG `<mask>` cutout with 4-way click-through guards (`allowInteraction: true`), `1200/80` overdamped spring spotlight morphing, and viewport-aware auto-flipping placement.
- **Reactive Bilingual i18n** (`frontend/src/i18n/`): Zero-flicker `English (en)` / `简体中文 (zh-CN)` reactivity persisted in `localStorage`, synchronized with `<html lang>`, TDesign `<ConfigProvider>`, live run states & resource binding strings, Spotlight Tour scenarios, and bilingual `AGENT_PROTOCOL.en.md` / `AGENT_PROTOCOL.md` endpoints.

---

## 6. Local Security Model & Crash Recovery

1. **Localhost Same-Origin Protection**: Binds strictly to `127.0.0.1:4185` by default; HTTP middleware validates `Host` (`127.0.0.1` / `localhost`) and rejects cross-origin `Origin` headers to prevent DNS rebinding and CSRF against local SSH capabilities.
2. **Workspace Path Sandboxing & Shell Quoting**: Every filesystem access passes `safe_workspace_path` (`Path.is_relative_to`), and every remote shell interpolation combines regex whitelisting with `shlex.quote`.
3. **Seamless Crash Recovery**: On restart, `RunScheduler` inspects all `Running` records in SQLite, re-attaching live remote `tmux` sessions (continuing remaining autonomous timeout budgets) or collecting completed outputs without losing long-running experiments.
