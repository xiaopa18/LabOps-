**English** | [简体中文](../软件功能.md)

## Platform Overview

**LabOps** manages the end-to-end lifecycle of AI and database systems research experiments using a local-first single-node backend, a local filesystem workspace as the AI agent interface, and stateless OpenSSH for remote execution. External AI coding agents exchange code drafts, task JSON payloads, run outputs, and analysis reports through `exp_workspace/` and `AGENT_PROTOCOL(.en).md`. LabOps enforces deterministic rules for scanning, code review, immutable version archiving, and topology-aware scheduling through a compact IDE-style web console.

The console consists of seven primary pages—**Review Inbox, Workspaces, Servers, Algorithms, Datasets, Experiment Runs, and Reports**—alongside a dedicated **Demo & Tour** launcher and a one-click **EN / 中文** language switcher in the top bar. Production (`exp_workspace/`) starts completely clean with zero mock data; all simulated assets and drills live inside an isolated `demo_workspace/` sandbox (with real SSH blocked at the transport layer), paired with a reusable, extensible **Spotlight Product Tour**.

## Capabilities

Execution mode control, draft code & task review, research group tag filtering, server probing & hardware micro-benchmarks, algorithm lineage DAG & build configuration, dataset registry, live-load task scheduling, multi-run metric comparison & report archiving, isolated demo sandbox & Spotlight Product Tour, and live English/Chinese bilingual switching.

## Functional Breakdown

- **Execution Mode Control**: Supports **Review Mode** (default, requiring human verification of code Diffs or task JSONs) and **Autonomous Exploration Mode**. Enabling Autonomous Mode requires configuring max auto-submissions, per-task timeout (minutes), and per-server NUMA/GPU whitelists (with per-device and select-all/indeterminate controls). LabOps consumes `tasks/auto_inbox/`, performs full-batch dry-run validation before freezing `auto` versions and enqueueing runs (rolling back on error), enforces NUMA whitelist binding even for zero-NUMA requests, and immediately trips back to Review Mode on quota exhaustion, task timeout, or out-of-whitelist resource requests.
- **Review Inbox**: Automatically watches and scans code drafts and task drafts in the workspace, with manual refresh support. Top filter cards toggle between **All Drafts**, **Code Versions**, and **Task Drafts**. Reviewers select a parent version (or parentless initial baseline), enter a new version ID, edit commit notes, and inspect unified or side-by-side multi-file Diffs while preserving form state across navigation. Confirmed versions are snapshot-verified and archived read-only under `versions/` with `version.json`, `commit.md`, and `diff.patch`.
- **Workspaces & Research Groups**: Create, edit, activate, and delete research groups defined by required tag sets. Algorithms and datasets must contain all required tags of the active group to appear; runs require both their algorithm and dataset to match.
- **Server Management & Hardware Micro-Benchmarks**: Register `~/.ssh/config` host aliases, customize probe intervals and idle CPU/GPU thresholds, and inspect per-NUMA CPU/memory, GPU utilization/VRAM, NUMA-GPU affinity, and NVMe/SATA/HDD live I/O. Run one-click single-host benchmarks (GPU FP32/FP16 Tensor Core TFLOPS, VRAM bandwidth, local NUMA memory bandwidth, and `mkostemp`-safe sequential disk I/O) or open the standalone **Cross-Device Benchmarks** matrix for directed GPU P2P and cross-NUMA memory bandwidth.
- **Algorithm Library**: Tracks language (`C++`/`Python`), tags, build commands, and `{config_path}` / `{output_path}` launch templates. Renders interactive SVG lineage DAGs from `parent_id`, supports node location and arbitrary version-to-version file Diffs, and caches compiled C++ binaries per server and version.
- **Dataset Registry**: Search by name, type, or tags; document construction background, multi-level directory trees (supporting root files, nested subfolders, and empty folders ending with `/`), loading instructions, and per-server physical mount paths via bidirectional `README.md` and `meta.json` sync.
- **Experiment Runs & Live-Load Scheduling**: Unified queue, active, and history table with a line-numbered JSON task editor supporting single runs and batch parameter sweeps. Code upload and compilation never pre-reserve hosts; right before `tmux` launch, the scheduler probes live CPU/GPU utilization and preflight-verifies `numactl` binding. Cancellation and timeouts coordinate with startup locks and verify remote process-group exit before releasing resources. Outputs are recovered via streaming quota-guarded Tar-over-SSH.
- **Result Comparison & Report Archive**: Standalone run detail tabs inspect `summary` metrics, paginated RFC-4180 `result.csv` (25 rows/page), `config.json`, `run_meta.json`, build logs, and error tails. Select two or more runs to align metrics side by side with horizontal bar charts. Markdown reports in `reports/` are auto-indexed and cross-linked to runs, with inline authoring and deletion in the web UI.
- **Blank-Slate (`0 -> 1`) Lifecycle, Spotlight Tour & Bilingual UI**: Full CRUD from an empty `exp_workspace/`, SVG-masked `1200/80` overdamped-spring Spotlight Product Tour, and instant English / Simplified Chinese switching across UI components, tour steps, and `AGENT_PROTOCOL.en.md` / `AGENT_PROTOCOL.md`.

## Frontend Craftsmanship (10 Iron Rules)

Built with **Vue 3 + TypeScript + Pinia + TDesign** in a borderless IDE aesthetic:
1. **Borderless Micro-Luminance**: 1%–3% surface luminance steps; zero `#000` (`#f5f5f3`/`#fcfcfb` in light mode; `#0b0b0a`/`#151515`/`#1a1a19`/`#20201e` in dark mode).
2. **Double-Ring Focus**: No raw `outline`; crisp dual-ring `box-shadow` focus bite.
3. **Dark-Mode Optical Weight Compensation**: Subtract `40` from font weights in dark surfaces (`400 -> 360`) to prevent halation bloat.
4. **Blur-to-Clear Streaming Typography**: `90ms` per-grapheme `blur(6px)` reveal (`cubic-bezier(.215,.61,.355,1)`) staggered by `30ms`.
5. **Inline Icon Alignment**: `vertical-align: -0.125em` optical centering.
6. **Tabular Numerals**: Global `font-variant-numeric: tabular-nums` to eliminate layout jitter.
7. **Zero-JS Smooth Folding**: CSS Grid `0fr -> 1fr` transitions paired with `inert`.
8. **Orphan Prevention**: `text-wrap: pretty` on prose and commit notes.
9. **Physical Spring Personalities**: Overdamped `(1200/80)` zero-overshoot spring for pane dragging & spotlight morphing; underdamped `(380/18)` micro-bounce for confirmation checkmarks.
10. **Self-Extinguishing Copy Feedback**: Copy checkmarks auto-fade back after `2.5s`.
