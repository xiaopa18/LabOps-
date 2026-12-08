# LabOps Functional & Interaction Specification

**English** | [简体中文](./LabOps-原型功能与交互规格.md)

LabOps manages AI and database systems research experiments. Each experiment run binds one archived algorithm version, one registered dataset, and one target compute server. The platform processes drafts, hardware resources, queues, and outputs deterministically: external AI agents exchange files inside the local workspace, while researchers review and operate through the web console.

---

## 1. Scope & Dual-Environment Runtime

| Domain | Production Behavior (`exp_workspace/`) | Demo Sandbox Behavior (`demo_workspace/`) |
| --- | --- | --- |
| **Workspace Initialization** | Starts 100% clean with only `AGENT_PROTOCOL.md` and `AGENT_PROTOCOL.en.md`; zero mock seed data. | Mounted on demand via **Demo & Tour**; pre-populated with sample algorithms, drafts, datasets, servers, runs, and reports; supports one-click reset. |
| **Code Versions** | Scans `algos/<id>/drafts/`, verifies optimistic concurrency snapshots, and atomically archives read-only versions + `diff.patch`, indexed in SQLite by `version_id` and `parent_id`. | Identical real filesystem & SQLite archiving isolated inside `demo_workspace/`. |
| **Compute & Scheduling** | Reads `~/.ssh/config`, probes Linux NUMA/GPU/disk telemetry over stateless SSH, schedules jobs by live utilization thresholds, runs inside namespaced `tmux` + `numactl` + `CUDA_VISIBLE_DEVICES`, and stream-pulls outputs under size/count quotas. | Hard-blocks all real `ssh` subprocesses at the transport layer (`allow_real_ssh=False`); simulates probing, benchmarks, and queue advancement safely in memory/sandbox DB. |
| **Drafts, Auto Inbox & Reports** | Watches and indexes `tasks/drafts/`, `tasks/auto_inbox/`, and `reports/` in real time. | Identical file indexing plus interactive autonomous circuit-breaker simulation drills. |

---

## 2. Global Navigation & Top Bar Controls

| Control | Interaction Behavior |
| --- | --- |
| **LabOps Brand** | Navigates back to the **Review Inbox**. |
| **Primary Sidebar Links** | Switches among **Review Inbox**, **Workspaces**, **Servers**, **Algorithms**, **Datasets**, **Experiment Runs**, and **Reports**. |
| **Demo & Tour** | Opens the Spotlight Product Tour & Demo Sandbox launcher modal (supports full 9-step sandbox tour, 4-step blank-slate onboarding guide, sandbox-only entry, reset, and exit). |
| **Current Research Group** | Selects **All Groups** or a specific research group, filtering Inbox, Algorithms, Datasets, Runs, and Reports simultaneously. |
| **Review Mode / Autonomous Mode** | Displays current execution mode and opens the **Execution Mode Control** dialog. |
| **EN / 中文** | Toggles the entire interface, TDesign locale, Spotlight Tour scenarios, dynamic status/binding labels, and protocol links between English and Simplified Chinese (persisted in `localStorage`). |
| **Theme Toggle** | Switches between Light IDE theme and Dark theme (with `-40` optical font-weight compensation). |
| **Workspace Protocol** | Opens the directory convention quick-reference modal with a link to `AGENT_PROTOCOL.en.md` / `AGENT_PROTOCOL.md`. |

All modals close via the close button, backdrop click, or `Esc` with full keyboard focus trapping. Full lineage DAGs, multi-file Diffs, cross-device benchmark matrices, run details/comparisons, and report readers open as dedicated hash-routed views.

---

## 3. Execution Modes & Three Circuit Breakers

**Review Mode** is the default. **Autonomous Exploration Mode** must be explicitly enabled with three mandatory safeguards:

| Control | Behavior |
| --- | --- |
| **Max Auto-Submissions** | Positive integer quota. Reaching this count automatically trips back to Review Mode. |
| **Per-Task Timeout Limit (min)** | Positive integer timeout. Exceeding this duration terminates the remote process group, marks the run `Failed (124)`, and trips back to Review Mode. |
| **Server & NUMA/GPU Whitelist** | Check online servers to expand per-device NUMA and GPU checkboxes (with **All NUMA** / **All GPU** bulk toggles and indeterminate states). Every allowed server must whitelist at least one device. |
| **Enable Autonomous Mode** | Validates all three safeguards, resets the session submission counter to `0`, and begins consuming `tasks/auto_inbox/*.json`. |
| **Switch to Review Mode** | Manually disables autonomous intake, records an audit log entry, and displays the status banner in the Inbox. |

When processing `tasks/auto_inbox/*.json`, LabOps validates whitelists and remaining quota first, performs a side-effect-free batch preflight (draft archivability + dataset server paths + resource schema), freezes `auto` versions, and enqueues runs atomically (rolling back any newly archived version if enqueueing fails). Zero-NUMA requests under an active NUMA whitelist remain strictly pinned to whitelisted NUMA nodes via `numactl`.

---

## 4. Review Inbox & Multi-File Diff

- **Auto-Discovery**: Scans `algos/<id>/drafts/<folder>/` (debounced `watchfiles` + 4s reconciliation) and `tasks/drafts/*.json`.
- **Resizable Split Pane**: Dragging the divider (or pressing Left/Right/`Home`/`End` when focused) resizes the draft list using a `1200/80` overdamped physical spring.
- **Code Draft Review**:
  - Choose a **Parent Version** (or **No Parent · Initial Baseline** when bootstrapping an algorithm's first `v0.1.0` release), enter a case-insensitively unique **New Version ID**, and edit the **Commit Message** (pre-filled from optional `commit.md`).
  - Click **View Diff** or any changed filename to open `#inbox/:id/diff`, filter changed paths, toggle **Unified** vs **Split** layout, and switch parent baselines while preserving unsaved form inputs in session state.
  - **Archive Version** re-verifies both draft and parent snapshots (`409 Conflict` auto-refreshes if files changed mid-review), copies source files read-only into `algos/<id>/versions/<ver>/`, and writes `version.json`, `commit.md`, and `diff.patch`.
- **Return Draft**: Dismisses the current snapshot revision from the Inbox; modifying files in that draft folder automatically brings it back.

---

## 5. Workspaces & Research Groups

A research group is a named set of required tags:
- **Algorithms** and **Datasets** match a group only when they contain **all** of the group's required tags.
- **Tasks** and **Experiment Runs** match when both their algorithm and dataset match.
- **Code Drafts** match by algorithm tags; **Reports** match by report tags.
- Supports creating, editing (including adding custom tags), activating/clearing, and deleting groups without affecting physical files.

---

## 6. Server Management & Hardware Micro-Benchmarks

### 6.1 Server Inventory & Topology Detail

- Register hosts via `~/.ssh/config` aliases, edit node descriptions and idle thresholds (`NUMA CPU < X%`, `GPU Util < Y%`), configure probe intervals (`>= 5s`, default `30s`), or trigger **Probe Now**.
- Displays per-NUMA CPU load, memory usage, core counts, and affine GPUs; per-GPU utilization, VRAM usage, and affine NUMA node; and per-drive media type (`NVMe SSD` / `SATA SSD` / `HDD`), mount point, capacity, I/O busy %, and live R/W MB/s.
- Clicking any **NUMA ID** bidirectionally highlights that NUMA node and all GPUs attached to its PCIe root complex.
- **Benchmark All** compiles and caches built-in `host_bench.cpp` and `gpu_bench.cu` under `~/.cache/labops/bench/`, skips busy devices, and expands inline cards showing GPU FP32/FP16 TFLOPS & VRAM bandwidth, local NUMA R/W GB/s, and `mkostemp`-safe sequential disk R/W MB/s.

### 6.2 Directed Cross-Device Benchmark Matrix (`#benchmarks`)

- Renders an asymmetric `Source -> Target` matrix for **GPU Interconnect** (NVLink / PCIe P2P GB/s) and **Cross-NUMA Memory** (threads pinned on source node, physical pages bound via `SYS_mbind` on target node).
- Supports testing a single directed pair or all currently idle device pairs.

---

## 7. Algorithm Library & Lineage DAG

- Register new Python or C++ algorithms (with optional starter draft generation in `drafts/initial/`), edit `algo.json` build commands and `{config_path}` / `{output_path}` launch templates, or delete unused algorithms.
- Renders an interactive SVG lineage DAG (`<VersionDag />`) distinguishing manual releases and violet `auto`-frozen nodes, with full-page view (`#algorithms/:id/versions`), smooth **Locate in Graph**, and arbitrary base-vs-target **Version Diff** (`#algorithms/:id/diff`, including comparison against an empty directory).

---

## 8. Dataset Registry

- Register, edit, search, and delete datasets backed by `datasets/<id>/README.md` and `meta.json`.
- Validates relative directory tree specifications (detecting file/folder path collisions and rendering collapsible `<DatasetTree />` views with empty-folder support) and per-server absolute mount paths.

---

## 9. Experiment Runs, Live-Load Scheduling & Comparison

- **Task JSON Editor**: Validates and formats single task objects or batch parameter-sweep arrays (`algorithm_id`, `version_id`, `dataset_name`, `resources: { server, gpu_count, numa_count, numa_ids }`, `config`).
- **Live-Load Head-of-Line Execution**:
  - Upload and C++ build caching run while the job remains `Queued` (never pre-reserving devices).
  - Right before `tmux` startup, the scheduler re-verifies cancellation, probes live CPU/GPU utilization, selects NUMA-GPU affine idle devices, and preflight-tests `numactl` binding.
  - Cancellation and auto-mode timeouts coordinate with startup locks and verify remote `tmux` + process-group termination (`LABOPS_STOP_CONFIRMED`) before releasing resources or writing CAS-protected terminal states.
- **Run Details (`#runs/:id`) & Comparison (`#runs/compare/:ids`)**:
  - Inspect summary metrics, paginated RFC-4180 `result.csv` (25 rows/page), `config.json`, `run_meta.json`, build logs, error tails, and linked reports, or reload outputs from disk.
  - Align metrics across 2+ runs in a comparison table with interactive metric bar charts.

---

## 10. Report Archive

- Automatically indexes `reports/*.md` (parsing YAML Frontmatter `title`, `tags`, `runs`, `date`, and inline `RUN-xxx` references), safely serves local report figures from `/api/reports-assets/...`, and supports authoring or deleting reports directly in the UI.
