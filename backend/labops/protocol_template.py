from __future__ import annotations

AGENT_PROTOCOL_MD = """# 科研实验管理平台的工作区协议 (AGENT_PROTOCOL)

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

- `numa_count` 为独占节点数，`0` 表示共享 CPU；省略 `numa_ids` 时由调度器按拓扑亲和性自动挑选空闲节点。
- 远端运行时的 `config.json` 保留 `config` 参数，若未显式包含 `"dataset_path"` 则自动注入目标服务器数据集路径，同时导出环境变量 `LABOPS_DATASET_PATH`。
- 自主探索模式下，`auto_inbox/*.json` 还可附加可选 `"draft_folder"` 与 `"parent_id"`，由系统校验设备白名单后自动冻结草稿为带 `auto: true` 的版本再排队执行；处理回执写入 `tasks/auto_inbox/processed/`。

## 3. 读取运行结果与归档报告

- 实验程序向 `{output_path}`（本地归档为 `runs/<运行ID>/output/`）写入 UTF-8 编码的 `metrics.json`（含标量指标字典 `summary` 与可选 `artifacts`）和 `result.csv`（首行为列名）。
- `runs/<运行ID>/run_meta.json` 记录实际执行服务器、请求与实际绑定的 NUMA/GPU、耗时与退出码。
- 外部 AI 分析 `runs/` 后，可将 Markdown 报告与图表写入 `reports/`（支持顶部 YAML Frontmatter 声明 `title`、`tags`、`runs`、`date`，或直接在正文引用 `RUN-xxx` 编号）。

## 4. 数据集组织登记

在 `datasets/<数据集ID>/README.md` 记录构造背景、目录结构代码块与读取流程，在 `meta.json` 记录 `{ "id", "name", "type", "size", "tags", "paths" }`。
"""
