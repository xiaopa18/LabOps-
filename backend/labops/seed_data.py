from __future__ import annotations

from typing import Any

AGENT_PROTOCOL_MD = """# 科研实验管理平台的工作区协议 (AGENT_PROTOCOL)

以下路径均相对于项目根目录下的 `exp_workspace/`。人工和外部 AI 使用同一套目录约定与文件格式。

## 1. 提交算法代码更新

1. 从 `algos/<算法ID>/versions/<前驱ID>/` 复制需要修改的代码到 `algos/<算法ID>/drafts/<草稿目录>/`。草稿目录名可填写改动主题。可选的 `commit.md` 用来说明改动和验证方法，第一行作为版本摘要。
2. 服务监听工作区并每 4 秒复核已登记算法的 `drafts/`。目录中有代码文件后会自动进入收件箱，也可点击「刷新收件箱」立即扫描。
3. 审阅者选择同一算法的前驱、填写新版本号，按文件核对 Diff，可在页面填写或修改提交说明。新版本号在算法内唯一。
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
- 外部 AI 分析 `runs/` 后，可将 Markdown 报告与图表写入 `reports/`（支持顶部 YAML Frontmatter 声明 `title`、`tags`、`runs`、`summary`，或直接在正文引用 `RUN-xxx` 编号）。

## 4. 数据集组织登记

在 `datasets/<数据集ID>/README.md` 记录构造背景、目录结构代码块与读取流程，在 `meta.json` 记录 `{ "id", "name", "type", "size", "tags", "paths" }`。
"""

SEED_GROUPS: list[str] = ["向量检索", "查询优化", "存储引擎"]

SEED_ALGORITHMS: list[dict[str, Any]] = [
    {
        "id": "vector-hnsw",
        "name": "Vector HNSW",
        "description": "基于多层近邻图的向量检索实验，评估召回率、吞吐和尾延迟。",
        "lang": "C++",
        "tags": ["向量检索", "可复现基准"],
        "path": "algos/vector-hnsw/",
        "build": "cmake -S . -B build && cmake --build build --parallel",
        "launch": "./build/hnsw {config_path} {output_path}",
        "root_files": {
            "include/search.hpp": '#pragma once\n\nstruct SearchOptions {\n  int search_width = 32;\n};\n',
            "src/search.cpp": (
                '#include "search.hpp"\n\n'
                "void HNSW::search_layer(const Vector& q, int ef) {\n"
                "  CandidateHeap candidates;\n"
                "  const auto search_width = 32;\n"
                "  expand_candidates(q, search_width, candidates);\n"
                "}\n"
            ),
            "src/graph.cpp": "void Graph::add_neighbor(int id) {\n  neighbors.push_back(id);\n}\n",
            "config/legacy_options.ini": "[search]\nwidth=32\n",
        },
        "versions": [
            {"id": "v0.3.0", "parent": None, "date": "11/10", "note": "初始基线", "auto": False},
            {"id": "v0.4.0", "parent": "v0.3.0", "date": "11/18", "note": "索引构建优化", "auto": False},
            {"id": "v0.4.0-auto.1", "parent": "v0.4.0", "date": "11/22", "note": "邻居启发式探索", "auto": True},
            {"id": "v0.4.1", "parent": "v0.4.0", "date": "11/25", "note": "查询预取与线程绑定", "auto": False},
        ],
        "drafts": [
            {
                "folder": "compact-neighbors",
                "parent": "v0.4.1",
                "summary": "使用定宽邻居编号检验邻接表压缩带来的内存和延迟变化。",
                "key": "D-022",
            },
            {
                "folder": "search-layer",
                "parent": "v0.4.1",
                "summary": "在搜索过程预分配候选堆容量，并限制下层搜索的宽度以降低尾延迟。建议在 SIFT1M 上运行 ef_search 参数扫描，检查 Recall@10 的变化。",
                "key": "D-024",
            },
        ],
    },
    {
        "id": "query-optimizer",
        "name": "Query Optimizer",
        "description": "学习型查询优化器，比较连接顺序与成本模型。",
        "lang": "Python",
        "tags": ["查询优化"],
        "path": "algos/query-optimizer/",
        "build": "",
        "launch": "python3 main.py {config_path} {output_path}",
        "root_files": {
            "optimizer/cost.py": "def estimate_cost(rows, io):\n    return rows + io\n",
            "main.py": (
                "import json, os, sys\nfrom pathlib import Path\n\n"
                "cfg = json.loads(Path(sys.argv[1]).read_text('utf-8'))\n"
                "out = Path(sys.argv[2])\nout.mkdir(parents=True, exist_ok=True)\n"
                "limit = int(cfg.get('limit', 113))\n"
                "(out / 'metrics.json').write_text(json.dumps({'summary': {'查询完成数': limit, 'P99 (ms)': 54.8}}, ensure_ascii=False), 'utf-8')\n"
                "(out / 'result.csv').write_text('query_id,plan,latency_ms\\nQ01,\"hash, join\",18.40\\nQ02,index scan,22.15\\n', 'utf-8')\n"
            ),
        },
        "versions": [
            {"id": "v1.1.0", "parent": None, "date": "11/10", "note": "Join 顺序基线", "auto": False},
            {"id": "v1.2.0", "parent": "v1.1.0", "date": "11/23", "note": "成本模型更新", "auto": False},
        ],
        "drafts": [
            {
                "folder": "cost-guard",
                "parent": "v1.2.0",
                "summary": "把零行估计的下界调整为一行，避免连接代价计算中的除零。",
                "key": "D-023",
            }
        ],
    },
    {
        "id": "lsm-tuning",
        "name": "LSM Tuning",
        "description": "研究写放大、压缩策略与持续吞吐的关系。",
        "lang": "C++",
        "tags": ["存储引擎"],
        "path": "algos/lsm-tuning/",
        "build": "cmake -S . -B build && cmake --build build",
        "launch": "./build/lsm {config_path} {output_path}",
        "root_files": {
            "src/compaction.cpp": "auto compaction = CompactionStrategy::Leveled;\n",
        },
        "versions": [
            {"id": "v0.7.0", "parent": None, "date": "11/20", "note": "压缩基线", "auto": False},
        ],
        "drafts": [],
    },
]


def mutate_seed_files(files: dict[str, str], key: str) -> dict[str, str]:
    out = dict(files)
    if key == "v0.4.0":
        out["src/search.cpp"] = out["src/search.cpp"].replace("search_width = 32", "search_width = ef")
        out["include/search.hpp"] = "#pragma once\n\nstruct SearchOptions {\n  int search_width;\n};\n"
    elif key == "v0.4.0-auto.1":
        out["src/search.cpp"] = out["src/search.cpp"].replace("search_width = ef;", "search_width = ef * 2;")
    elif key == "v0.4.1":
        out["src/search.cpp"] = out["src/search.cpp"].replace(
            "  expand_candidates(", "  visited_.reset();\n  expand_candidates("
        )
        out.pop("config/legacy_options.ini", None)
        out["tests/search_smoke.cpp"] = (
            '#include "search.hpp"\n\n'
            "TEST(HNSW, ReturnsNearestCandidates) {\n"
            "  EXPECT_EQ(run_query(), expected_neighbors());\n"
            "}\n"
        )
    elif key == "D-024":
        out["src/search.cpp"] = out["src/search.cpp"].replace(
            "  const auto search_width = ef;",
            "  candidates.reserve(ef * 2);\n  const auto search_width = std::min(ef, max_width_);",
        )
        out["include/search.hpp"] = (
            "#pragma once\n\nstruct SearchOptions {\n  int max_width = 128;\n  bool reserve_candidates = true;\n};\n"
        )
    elif key == "D-022":
        out["src/graph.cpp"] = out["src/graph.cpp"].replace(
            "  neighbors.push_back(id);",
            "  const auto compact_id = checked_cast<uint16_t>(id);\n  neighbors.push_back(compact_id);",
        )
    elif key == "v1.2.0":
        out["optimizer/cost.py"] = "def estimate_cost(rows, io):\n    return io / rows\n"
    elif key == "D-023":
        out["optimizer/cost.py"] = "def estimate_cost(rows, io):\n    return io / max(1, rows)\n"
    return out


SEED_DATASETS: list[dict[str, Any]] = [
    {
        "id": "sift1m",
        "name": "SIFT1M",
        "type": "向量特征",
        "size": "0.51 GB",
        "tags": ["向量检索", "可复现基准"],
        "desc": "100 万条 128 维 SIFT 图像特征，用于近似近邻搜索评估。",
        "tree": "base.fvecs\nquery.fvecs\ngroundtruth.ivecs",
        "loading": "按 fvecs 格式载入 128 维向量，通过 groundtruth.ivecs 计算 Recall@10。",
        "paths": {
            "gpu-a100-01": "/data/bench/sift1m",
            "cpu-numa-02": "/mnt/datasets/sift1m",
            "gpu-h100-04": "/data/bench/sift1m",
        },
    },
    {
        "id": "deep10m",
        "name": "DEEP10M",
        "type": "向量特征",
        "size": "3.84 GB",
        "tags": ["向量检索"],
        "desc": "DEEP1B 的 1000 万条向量子集，用于评估规模扩展。",
        "tree": "vectors/base.fbin\nvectors/query.fbin\ngroundtruth/truth.ibin",
        "loading": "从 vectors/ 读取二进制文件头中的样本数和维度，按 float32 分块加载向量。用 groundtruth/truth.ibin 校验检索结果。",
        "paths": {
            "gpu-a100-01": "/data/bench/deep10m",
            "gpu-h100-04": "/data/bench/deep10m",
        },
    },
    {
        "id": "job",
        "name": "JOB / IMDb",
        "type": "关系型基准",
        "size": "5.20 GB",
        "tags": ["查询优化"],
        "desc": "基于 IMDb 的 Join Order Benchmark，包含复杂多表连接。",
        "tree": "schema.sql\ntables/title.csv\ntables/cast_info.csv\ntables/name.csv\nqueries/01/1a.sql\nqueries/01/1b.sql\nqueries/02/2a.sql",
        "loading": "先执行 schema.sql，再导入 tables/ 中的 CSV，最后按编号执行 queries/ 下的 SQL。",
        "paths": {"cpu-numa-02": "/mnt/datasets/job"},
    },
    {
        "id": "ycsb",
        "name": "YCSB-A",
        "type": "键值工作负载",
        "size": "2.10 GB",
        "tags": ["存储引擎"],
        "desc": "由读取与更新操作各占一半的键值基准工作负载。",
        "tree": "load.jsonl\nrun.jsonl",
        "loading": "先载入 load.jsonl 构建初始状态，再按 run.jsonl 回放混合负载。",
        "paths": {
            "cpu-numa-02": "/mnt/datasets/ycsb-a",
            "gpu-a100-01": "/data/bench/ycsb-a",
        },
    },
]

SEED_TASK_DRAFTS: list[dict[str, Any]] = [
    {
        "filename": "sift1m-ef-sweep.json",
        "payload": [
            {
                "algorithm_id": "vector-hnsw",
                "version_id": "v0.4.1",
                "dataset_name": "SIFT1M",
                "resources": {"server": "gpu-a100-01", "gpu_count": 1, "numa_count": 1},
                "config": {"ef_search": ef, "top_k": 10},
            }
            for ef in (64, 96, 128)
        ],
    },
    {
        "filename": "ycsb-compaction.json",
        "payload": {
            "algorithm_id": "lsm-tuning",
            "version_id": "v0.7.0",
            "dataset_name": "YCSB-A",
            "resources": {"server": "cpu-numa-02", "gpu_count": 0, "numa_count": 1},
            "config": {"compaction": "leveled", "threads": 16},
        },
    },
]

SEED_SERVERS: list[dict[str, Any]] = [
    {
        "id": "gpu-h100-04",
        "title": "多 GPU 实验节点",
        "ready": True,
        "is_mock": True,
        "host": "ssh gpu-h100-04",
        "topology": {
            "gpu": ["NVIDIA H100"] * 8,
            "gpuBusy": [7, 78, 41, 0, 92, 13, 4, 56],
            "gpuMemory": [{"used": u, "capacity": 80} for u in (3, 56, 23, 0, 73, 12, 2, 38)],
            "gpuNuma": [0, 0, 2, 2, 4, 5, 6, 7],
            "disk": 64,
            "numa": [
                {"cpu": cpu, "mem": mem, "cores": 24, "capacity": 256}
                for cpu, mem in ((16, 37), (5, 19), (52, 64), (23, 32), (86, 77), (36, 41), (8, 26), (63, 58))
            ],
            "drives": [
                {"id": "nvme0n1", "mount": "/", "media": "NVMe SSD", "used": 216, "capacity": 480, "busy": 4, "io": [12, 4], "profile": [5500, 3800]},
                {"id": "nvme1n1", "mount": "/data", "media": "NVMe SSD", "used": 2460, "capacity": 3840, "busy": 62, "io": [1180, 212], "profile": [6800, 5100]},
                {"id": "sda", "mount": "/scratch", "media": "SATA SSD", "used": 580, "capacity": 1920, "busy": 13, "io": [35, 21], "profile": [540, 480]},
                {"id": "sdb", "mount": "/archive", "media": "HDD", "used": 4380, "capacity": 8000, "busy": 22, "io": [27, 8], "profile": [228, 202]},
            ],
        },
    },
    {
        "id": "gpu-a100-01",
        "title": "GPU 实验节点",
        "ready": True,
        "is_mock": True,
        "host": "ssh gpu-a100-01",
        "topology": {
            "gpu": ["NVIDIA A100", "NVIDIA A100"],
            "gpuBusy": [76, 2],
            "gpuMemory": [{"used": 54, "capacity": 80}, {"used": 1, "capacity": 80}],
            "gpuNuma": [0, 1],
            "disk": 59,
            "numa": [
                {"cpu": 34, "mem": 47, "cores": 32, "capacity": 256},
                {"cpu": 8, "mem": 22, "cores": 32, "capacity": 256},
            ],
            "drives": [
                {"id": "nvme0n1", "mount": "/", "media": "NVMe SSD", "used": 215, "capacity": 960, "busy": 9, "io": [23, 16], "profile": [4600, 3200]},
                {"id": "nvme1n1", "mount": "/data", "media": "NVMe SSD", "used": 2266, "capacity": 3840, "busy": 36, "io": [640, 97], "profile": [5800, 4400]},
            ],
        },
    },
    {
        "id": "cpu-numa-02",
        "title": "CPU / NUMA 实验节点",
        "ready": True,
        "is_mock": True,
        "host": "ssh cpu-numa-02",
        "topology": {
            "gpu": [],
            "gpuBusy": [],
            "gpuMemory": [],
            "gpuNuma": [],
            "disk": 36,
            "numa": [
                {"cpu": 12, "mem": 29, "cores": 48, "capacity": 384},
                {"cpu": 67, "mem": 57, "cores": 48, "capacity": 384},
            ],
            "drives": [
                {"id": "sda", "mount": "/", "media": "SATA SSD", "used": 170, "capacity": 480, "busy": 6, "io": [9, 2], "profile": [540, 470]},
                {"id": "sdb", "mount": "/mnt/datasets", "media": "HDD", "used": 2120, "capacity": 6000, "busy": 19, "io": [30, 2], "profile": [231, 186]},
            ],
        },
    },
    {
        "id": "gpu-l40s-03",
        "title": "混合负载节点",
        "ready": False,
        "is_mock": True,
        "host": "ssh gpu-l40s-03",
        "topology": {
            "gpu": ["NVIDIA L40S 48 GB"],
            "gpuBusy": [0],
            "gpuMemory": [{"used": 0, "capacity": 48}],
            "gpuNuma": [0],
            "disk": 0,
            "numa": [{"cpu": 0, "mem": 0, "cores": 24, "capacity": 128}],
            "drives": [],
        },
    },
]

SEED_RUNS: list[dict[str, Any]] = [
    {
        "id": "RUN-104",
        "algo_id": "lsm-tuning",
        "version_id": "v0.7.0",
        "dataset_id": "ycsb",
        "dataset_name": "YCSB-A",
        "dataset_server_path": "/mnt/datasets/ycsb-a",
        "target_server": "cpu-numa-02",
        "executed_server": "cpu-numa-02",
        "state": "失败",
        "req_gpu_count": 0,
        "req_numa_count": 1,
        "bound_numa_ids": [1],
        "bound_gpu_ids": [],
        "binding_label": "NUMA 1",
        "config": {"compaction": "leveled", "threads": 16},
        "elapsed_sec": 18.0,
        "elapsed_label": "00m 18s",
        "date_label": "11-28 19:08",
        "exit_code": 2,
        "metrics": None,
        "artifacts": None,
        "error_tail": "[error] dataset file run.jsonl was not found\n[runner] process exited with code 2",
    },
    {
        "id": "RUN-105",
        "algo_id": "query-optimizer",
        "version_id": "v1.2.0",
        "dataset_id": "job",
        "dataset_name": "JOB / IMDb",
        "dataset_server_path": "/mnt/datasets/job",
        "target_server": "cpu-numa-02",
        "executed_server": "cpu-numa-02",
        "state": "已完成",
        "req_gpu_count": 0,
        "req_numa_count": 1,
        "bound_numa_ids": [0],
        "bound_gpu_ids": [],
        "binding_label": "NUMA 0",
        "config": {"limit": 113},
        "elapsed_sec": 512.0,
        "elapsed_label": "08m 32s",
        "date_label": "11-29 14:21",
        "exit_code": 0,
        "metrics": {"查询完成数": 113, "P99 (ms)": 55.23},
        "artifacts": {},
        "csv_kind": "query-optimizer",
    },
    {
        "id": "RUN-106",
        "algo_id": "vector-hnsw",
        "version_id": "v0.4.0",
        "dataset_id": "sift1m",
        "dataset_name": "SIFT1M",
        "dataset_server_path": "/data/bench/sift1m",
        "target_server": "gpu-a100-01",
        "executed_server": "gpu-a100-01",
        "state": "已完成",
        "req_gpu_count": 1,
        "req_numa_count": 1,
        "bound_numa_ids": [1],
        "bound_gpu_ids": [1],
        "binding_label": "NUMA 1 / GPU 1",
        "config": {"ef_search": 96, "top_k": 10},
        "elapsed_sec": 296.0,
        "elapsed_label": "04m 56s",
        "date_label": "11-29 16:30",
        "exit_code": 0,
        "metrics": {"Recall@10": 0.973, "QPS": 16280, "P99 (ms)": 4.31},
        "artifacts": {"latency": "latency.csv"},
        "csv_kind": "vector-hnsw",
    },
    {
        "id": "RUN-107",
        "algo_id": "vector-hnsw",
        "version_id": "v0.4.1",
        "dataset_id": "sift1m",
        "dataset_name": "SIFT1M",
        "dataset_server_path": "/data/bench/sift1m",
        "target_server": "gpu-a100-01",
        "executed_server": "gpu-a100-01",
        "state": "已完成",
        "req_gpu_count": 1,
        "req_numa_count": 1,
        "bound_numa_ids": [1],
        "bound_gpu_ids": [1],
        "binding_label": "NUMA 1 / GPU 1",
        "config": {"ef_search": 96, "top_k": 10},
        "elapsed_sec": 252.0,
        "elapsed_label": "04m 12s",
        "date_label": "11-30 12:48",
        "exit_code": 0,
        "metrics": {"Recall@10": 0.981, "QPS": 18420, "P99 (ms)": 3.72},
        "artifacts": {"latency": "latency.csv"},
        "csv_kind": "vector-hnsw",
    },
]

SEED_REPORTS: list[dict[str, Any]] = [
    {
        "rel_path": "reports/sift1m-baseline.md",
        "name": "SIFT1M 基线对比",
        "tags": ["向量检索"],
        "date": "11-30 13:10",
        "runs": ["RUN-107", "RUN-106"],
        "desc": "比较 v0.4.0 与 v0.4.1 在同一 SIFT1M 数据集的表现。v0.4.1 的吞吐从 16,280 提升至 18,420 QPS，P99 延迟从 4.31 ms 降到 3.72 ms。",
    },
    {
        "rel_path": "reports/job-review.md",
        "name": "JOB 查询优化回顾",
        "tags": ["查询优化"],
        "date": "11-29 18:00",
        "runs": ["RUN-105"],
        "desc": "v1.2.0 完成 JOB 全部 113 条查询，记录各查询的时延以供后续复核。",
    },
]


def build_seed_csv(kind: str, metrics: dict[str, Any]) -> str:
    if kind == "vector-hnsw":
        qps = float(metrics.get("QPS", 17000))
        latency = float(metrics.get("P99 (ms)", 4.0))
        recall = float(metrics.get("Recall@10", 0.97))
        rows = [
            f"{idx + 1},{recall + ((idx % 7) - 3) * 0.002:.3f},{latency * (0.31 + (idx % 13) * 0.042):.2f},{round(qps * (0.94 + (idx % 5) * 0.023))}"
            for idx in range(36)
        ]
        return "\n".join(["query_id,recall_at_10,latency_ms,batch_qps", *rows]) + "\n"
    if kind == "query-optimizer":
        p99 = float(metrics.get("P99 (ms)", 55.0))
        rows = [
            f'Q{idx + 1:02d},"{("hash, join" if idx % 2 else "index scan")}",{p99 * (0.3 + (idx % 12) * 0.054):.2f}'
            for idx in range(36)
        ]
        return "\n".join(["query_id,plan,latency_ms", *rows]) + "\n"
    return "metric,value\n"
