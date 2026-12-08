from __future__ import annotations

AGENT_PROTOCOL_MD = """# 科研实验管理平台的工作区协议 (AGENT_PROTOCOL)

[English](./AGENT_PROTOCOL.en.md) | **简体中文**

以下路径均相对于工作区根目录（正式环境为 `exp_workspace/`）。人工和外部 AI 使用同一套目录约定与文件格式。

## 1. 提交算法代码更新

1. 若为首次建立算法基线，直接将代码放入 `algos/<算法ID>/drafts/<草稿目录>/`；若基于已有版本迭代，从 `algos/<算法ID>/versions/<前驱ID>/` 复制代码到 `algos/<算法ID>/drafts/<草稿目录>/` 修改。可选的 `commit.md` 用来说明改动和验证方法，第一行作为版本摘要。
2. 服务监听工作区并每 4 秒复核已登记算法的 `drafts/`。目录中有代码文件后会自动进入收件箱，也可点击「刷新收件箱」立即扫描。
3. 审阅者选择前驱版本（首次提交可选「无前驱 · 初始基线」）、填写新版本号，按文件核对 Diff，可在页面填写或修改提交说明。新版本号在算法内唯一。
4. 提交后，系统校验草稿与前驱快照无并发改动，把代码复制归档到 `algos/<算法ID>/versions/<新版本号>/`（设为只读），并生成 `version.json`、`commit.md` 与 `diff.patch`。版本演化图以 `version.json` 的 `parent_id` 为准。

## 2. 提交实验运行任务

- `tasks/drafts/*.json`：待人工审阅的任务草稿（进入收件箱，核对后入队）。
- `tasks/auto_inbox/*.json`：自主探索模式下的自动任务入口。

单个 JSON 对象对应一次运行，对象数组可批量提交参数扫描。每项指定唯一数据集：

```json
{
  "algorithm_id": "vector-hnsw",
  "version_id": "v0.4.1",
  "dataset_name": "SIFT1M",
  "resources": {
    "server": "gpu-h100-04",
    "numa_count": 2,
    "numa_ids": [1, 6],
    "gpu_count": 0
  },
  "config": {
    "ef_search": 96,
    "top_k": 10
  }
}
```

- `numa_count` 为独占节点数，`0` 表示共享 CPU；省略 `numa_ids` 时由调度器依据目标服务器实时探测负载与拓扑亲和性自动挑选空闲节点（请求 NUMA 绑定或受自主模式白名单约束时，目标服务器须安装 `numactl`）。
- 远端运行时的 `config.json` 保留 `config` 参数，若未显式包含 `"dataset_path"` 则自动注入目标服务器数据集路径，同时导出环境变量 `LABOPS_DATASET_PATH`。
- 自主探索模式下，`auto_inbox/*.json` 还可附加可选 `"draft_folder"` 与 `"parent_id"`；系统在写入任何正式版本目录前会先完成整批白名单、配额、草稿可归档性与任务参数预校验，全部通过后才自动冻结草稿为带 `auto: true` 的版本并排队执行（失败不残留已归档版本）；处理回执写入 `tasks/auto_inbox/processed/`。

## 3. 读取运行结果与归档报告

- 实验程序向 `{output_path}`（本地归档为 `runs/<运行ID>/output/`）写入 UTF-8 编码的 `metrics.json`（含标量指标字典 `summary` 与可选 `artifacts`）和 `result.csv`（首行为列名）。
- `runs/<运行ID>/run_meta.json` 记录实际执行服务器、请求与实际绑定的 NUMA/GPU、耗时与退出码。
- 外部 AI 分析 `runs/` 后，可将 Markdown 报告与图表写入 `reports/`（支持顶部 YAML Frontmatter 声明 `title`、`tags`、`runs`、`date`，或直接在正文引用 `RUN-xxx` 编号）。

## 4. 数据集组织登记

在 `datasets/<数据集ID>/README.md` 记录构造背景、目录结构代码块与读取流程，在 `meta.json` 记录 `{ "id", "name", "type", "size", "tags", "paths" }`。
"""

AGENT_PROTOCOL_EN_MD = """# LabOps Workspace Protocol (AGENT_PROTOCOL)

**English** | [简体中文](./AGENT_PROTOCOL.md)

All paths below are relative to the workspace root (`exp_workspace/` in production). Researchers and external AI agents share the exact same directory layout and file conventions.

## 1. Submitting Algorithm Code Updates

1. For an initial baseline, place source files directly under `algos/<algo_id>/drafts/<draft_folder>/`. For iterative changes, copy code from `algos/<algo_id>/versions/<parent_id>/` into `algos/<algo_id>/drafts/<draft_folder>/` and apply edits. An optional `commit.md` describes modifications and verification notes (its first line becomes the version summary).
2. LabOps watches the workspace continuously and re-verifies `drafts/` every 4 seconds. Non-empty code drafts automatically enter the Review Inbox, or you can trigger an immediate scan via **Refresh Inbox**.
3. The reviewer selects a parent version (or **No Parent · Initial Baseline** for the first release), enters a unique version ID, inspects the multi-file Diff, and optionally edits the commit message.
4. On submission, LabOps verifies optimistic concurrency snapshots, atomically archives the source tree as read-only under `algos/<algo_id>/versions/<version_id>/`, and generates `version.json`, `commit.md`, and `diff.patch`. Version DAG lineage is indexed via `parent_id` in `version.json`.

## 2. Submitting Experiment Run Tasks

- `tasks/drafts/*.json`: Task drafts awaiting human review in the Inbox before entering the queue.
- `tasks/auto_inbox/*.json`: Automated task intake during Autonomous Exploration Mode.

A single JSON object submits one run; a JSON array submits a batch parameter sweep atomically. Each item specifies a single dataset:

```json
{
  "algorithm_id": "vector-hnsw",
  "version_id": "v0.4.1",
  "dataset_name": "SIFT1M",
  "resources": {
    "server": "gpu-h100-04",
    "numa_count": 2,
    "numa_ids": [1, 6],
    "gpu_count": 0
  },
  "config": {
    "ef_search": 96,
    "top_k": 10
  }
}
```

- `numa_count` specifies exclusive NUMA nodes (`0` for shared CPU). When `numa_ids` is omitted, the scheduler selects idle nodes based on real-time probed CPU/GPU utilization and NUMA-GPU affinity (`numactl` is required on the remote Linux host whenever NUMA binding or autonomous NUMA whitelisting applies).
- Remote `config.json` preserves `config` verbatim and injects `"dataset_path"` if absent, while exporting `LABOPS_DATASET_PATH`, `LABOPS_DATASET_NAME`, and `LABOPS_RUN_ID`.
- In Autonomous Exploration Mode, `auto_inbox/*.json` items may include optional `"draft_folder"` and `"parent_id"`. LabOps performs full-batch dry-run validation (whitelist, quota, draft archivability, dataset paths, and topology) before freezing `auto: true` versions and enqueueing runs; receipts are written to `tasks/auto_inbox/processed/`.

## 3. Reading Run Outputs & Archiving Reports

- Workloads write UTF-8 `metrics.json` (containing scalar dictionary `summary` and optional `artifacts`) and `result.csv` (first row as column headers) into `{output_path}` (archived locally at `runs/<RUN-ID>/output/`).
- `runs/<RUN-ID>/run_meta.json` records the executed server, requested and bound NUMA/GPU IDs, elapsed time, and exit code.
- External AI agents or researchers write Markdown reports and figures into `reports/` (supporting optional YAML Frontmatter `title`, `tags`, `runs`, `date`, or inline `RUN-xxx` mentions).

## 4. Dataset Registry

Document dataset background, directory tree code block, and loading instructions in `datasets/<dataset_id>/README.md`, alongside `{ "id", "name", "type", "size", "tags", "paths" }` in `meta.json`.
"""
