(function () {
  const groups = ['向量检索', '查询优化', '存储引擎'];
  const algorithms = [
    { id: 'vector-hnsw', name: 'Vector HNSW', description: '基于多层近邻图的向量检索实验，评估召回率、吞吐和尾延迟。', lang: 'C++', tags: ['向量检索', '可复现基准'], path: 'algos/vector-hnsw/', build: 'cmake -S . -B build && cmake --build build --parallel', launch: './build/hnsw {config_path} {output_path}', versions: [
      { id: 'v0.3.0', parent: null, date: '11/10', note: '初始基线' }, { id: 'v0.4.0', parent: 'v0.3.0', date: '11/18', note: '索引构建优化' }, { id: 'v0.4.1', parent: 'v0.4.0', date: '11/25', note: '查询预取与线程绑定' }, { id: 'v0.4.0-auto.1', parent: 'v0.4.0', date: '11/22', note: '邻居启发式探索', auto: true }
    ] },
    { id: 'query-optimizer', name: 'Query Optimizer', description: '学习型查询优化器，比较连接顺序与成本模型。', lang: 'Python', tags: ['查询优化'], path: 'algos/query-optimizer/', build: '', launch: 'python main.py {config_path} {output_path}', versions: [{ id: 'v1.1.0', parent: null, date: '11/10', note: 'Join 顺序基线' }, { id: 'v1.2.0', parent: 'v1.1.0', date: '11/23', note: '成本模型更新' }] },
    { id: 'lsm-tuning', name: 'LSM Tuning', description: '研究写放大、压缩策略与持续吞吐的关系。', lang: 'C++', tags: ['存储引擎'], path: 'algos/lsm-tuning/', build: 'cmake -S . -B build && cmake --build build', launch: './build/lsm {config_path} {output_path}', versions: [{ id: 'v0.7.0', parent: null, date: '11/20', note: '压缩基线' }] }
  ];
  const datasets = [
    { id: 'sift1m', name: 'SIFT1M', type: '向量特征', size: '0.51 GB', tags: ['向量检索', '可复现基准'], desc: '100 万条 128 维 SIFT 图像特征，用于近似近邻搜索评估。', tree: 'base.fvecs\nquery.fvecs\ngroundtruth.ivecs', loading: '按 fvecs 格式载入 128 维向量，通过 groundtruth.ivecs 计算 Recall@10。', paths: { 'gpu-a100-01': '/data/bench/sift1m', 'cpu-numa-02': '/mnt/datasets/sift1m', 'gpu-h100-04': '/data/bench/sift1m' } },
    { id: 'deep10m', name: 'DEEP10M', type: '向量特征', size: '3.84 GB', tags: ['向量检索'], desc: 'DEEP1B 的 1000 万条向量子集，用于评估规模扩展。', tree: 'vectors/base.fbin\nvectors/query.fbin\ngroundtruth/truth.ibin', loading: '从 vectors/ 读取二进制文件头中的样本数和维度，按 float32 分块加载向量。用 groundtruth/truth.ibin 校验检索结果。', paths: { 'gpu-a100-01': '/data/bench/deep10m', 'gpu-h100-04': '/data/bench/deep10m' } },
    { id: 'job', name: 'JOB / IMDb', type: '关系型基准', size: '5.20 GB', tags: ['查询优化'], desc: '基于 IMDb 的 Join Order Benchmark，包含复杂多表连接。', tree: 'schema.sql\ntables/title.csv\ntables/cast_info.csv\ntables/name.csv\nqueries/01/1a.sql\nqueries/01/1b.sql\nqueries/02/2a.sql', loading: '先执行 schema.sql，再导入 tables/ 中的 CSV，最后按编号执行 queries/ 下的 SQL。', paths: { 'cpu-numa-02': '/mnt/datasets/job' } },
    { id: 'ycsb', name: 'YCSB-A', type: '键值工作负载', size: '2.10 GB', tags: ['存储引擎'], desc: '由读取与更新操作各占一半的键值基准工作负载。', tree: 'load.jsonl\nrun.jsonl', loading: '先载入 load.jsonl 构建初始状态，再按 run.jsonl 回放混合负载。', paths: { 'cpu-numa-02': '/mnt/datasets/ycsb-a', 'gpu-a100-01': '/data/bench/ycsb-a' } }
  ];
  const servers = [
    { id: 'gpu-h100-04', title: '多 GPU 实验节点', ready: true, host: 'ssh gpu-h100-04',
      gpu: Array(8).fill('NVIDIA H100'), gpuBusy: [7, 78, 41, 0, 92, 13, 4, 56],
      gpuMemory: [3, 56, 23, 0, 73, 12, 2, 38].map(used => ({ used, capacity: 80 })),
      gpuNuma: [0, 0, 2, 2, 4, 5, 6, 7], disk: 64,
      numa: [[16, 37], [5, 19], [52, 64], [23, 32], [86, 77], [36, 41], [8, 26], [63, 58]].map(([cpu, mem]) => ({ cpu, mem, cores: 24, capacity: 256 })) },
    { id: 'gpu-a100-01', title: 'GPU 实验节点', ready: true, host: 'ssh gpu-a100-01', gpu: ['NVIDIA A100', 'NVIDIA A100'], gpuBusy: [76, 2], gpuMemory: [{ used: 54, capacity: 80 }, { used: 1, capacity: 80 }], gpuNuma: [0, 1], disk: 59, numa: [{ cpu: 34, mem: 47, cores: 32, capacity: 256 }, { cpu: 8, mem: 22, cores: 32, capacity: 256 }] },
    { id: 'cpu-numa-02', title: 'CPU / NUMA 实验节点', ready: true, host: 'ssh cpu-numa-02', gpu: [], gpuBusy: [], disk: 36, numa: [{ cpu: 12, mem: 29, cores: 48, capacity: 384 }, { cpu: 67, mem: 57, cores: 48, capacity: 384 }] },
    { id: 'gpu-l40s-03', title: '混合负载节点', ready: false, host: 'ssh gpu-l40s-03', gpu: ['NVIDIA L40S 48 GB'], gpuBusy: [0], disk: 0, numa: [{ cpu: 0, mem: 0, cores: 24, capacity: 128 }] }
  ];
  servers[0].drives = [
    { id: 'nvme0n1', mount: '/', media: 'NVMe SSD', used: 216, capacity: 480, busy: 4, io: [12, 4], profile: [5500, 3800] },
    { id: 'nvme1n1', mount: '/data', media: 'NVMe SSD', used: 2460, capacity: 3840, busy: 62, io: [1180, 212], profile: [6800, 5100] },
    { id: 'sda', mount: '/scratch', media: 'SATA SSD', used: 580, capacity: 1920, busy: 13, io: [35, 21], profile: [540, 480] },
    { id: 'sdb', mount: '/archive', media: 'HDD', used: 4380, capacity: 8000, busy: 22, io: [27, 8], profile: [228, 202] }
  ];
  servers[1].drives = [
    { id: 'nvme0n1', mount: '/', media: 'NVMe SSD', used: 215, capacity: 960, busy: 9, io: [23, 16], profile: [4600, 3200] },
    { id: 'nvme1n1', mount: '/data', media: 'NVMe SSD', used: 2266, capacity: 3840, busy: 36, io: [640, 97], profile: [5800, 4400] }
  ];
  servers[2].drives = [
    { id: 'sda', mount: '/', media: 'SATA SSD', used: 170, capacity: 480, busy: 6, io: [9, 2], profile: [540, 470] },
    { id: 'sdb', mount: '/mnt/datasets', media: 'HDD', used: 2120, capacity: 6000, busy: 19, io: [30, 2], profile: [231, 186] }
  ];
  const inbox = [
    { id: 'D-024', type: 'version', algo: 'vector-hnsw', version: 'v0.4.2', parent: 'v0.4.1', title: '优化 HNSW 分层搜索', file: 'algos/vector-hnsw/drafts/v0.4.2/', when: '今天 14:32', tags: ['向量检索'], changes: [4, 2], summary: '在搜索过程预分配候选堆容量，并限制下层搜索的宽度以降低尾延迟。建议在 SIFT1M 上运行 ef_search 参数扫描，检查 Recall@10 的变化。', files: ['src/search.cpp', 'include/search.hpp'] },
    { id: 'T-042', type: 'task', algo: 'vector-hnsw', version: 'v0.4.1', dataset: 'sift1m', title: 'SIFT1M 参数扫描', file: 'tasks/drafts/sift1m-ef-sweep.json', when: '今天 13:18', tags: ['向量检索'], server: 'gpu-a100-01', gpu: 1, numa: true, config: [{ ef_search: 64, top_k: 10 }, { ef_search: 96, top_k: 10 }, { ef_search: 128, top_k: 10 }] },
    { id: 'D-023', type: 'version', algo: 'query-optimizer', version: 'v1.2.1', parent: 'v1.2.0', title: '调整查询代价估计', file: 'algos/query-optimizer/drafts/v1.2.1/', when: '今天 11:46', tags: ['查询优化'], changes: [1, 1], summary: '把零行估计的下界调整为一行，避免连接代价计算中的除零。', files: ['optimizer/cost.py'] },
    { id: 'T-041', type: 'task', algo: 'lsm-tuning', version: 'v0.7.0', dataset: 'ycsb', title: 'LSM 压缩策略对照', file: 'tasks/drafts/ycsb-compaction.json', when: '昨天 17:26', tags: ['存储引擎'], server: 'cpu-numa-02', gpu: 0, numa: true, config: [{ compaction: 'leveled', threads: 16 }] },
    { id: 'D-022', type: 'version', algo: 'vector-hnsw', version: 'v0.4.3', parent: 'v0.4.1', title: '评估邻接表压缩', file: 'algos/vector-hnsw/drafts/v0.4.3/', when: '昨天 15:09', tags: ['向量检索'], changes: [2, 1], summary: '使用定宽邻居编号检验邻接表压缩带来的内存和延迟变化。', files: ['src/graph.cpp'] }
  ];
  const queues = [
    { id: 'RUN-108', algo: 'vector-hnsw', version: 'v0.4.1', dataset: 'deep10m', server: 'gpu-a100-01', executedOn: 'gpu-a100-01', gpu: 1, gpuIds: [0], numa: true, numaId: 0, elapsed: '02m 16s', state: '运行中', binding: 'NUMA 0 / GPU 0', config: { ef_search: 96, top_k: 10 } },
    { id: 'RUN-109', algo: 'query-optimizer', version: 'v1.2.0', dataset: 'job', server: 'cpu-numa-02', gpu: 0, numa: true, state: '排队中', binding: '等待空闲 NUMA', config: { limit: 113 } },
    { id: 'RUN-110', algo: 'vector-hnsw', version: 'v0.4.1', dataset: 'sift1m', server: 'gpu-a100-01', gpu: 2, numa: false, state: '排队中', binding: '等待 2 张 GPU', config: { ef_search: 128, top_k: 10 } }
  ];
  const runs = [
    { id: 'RUN-107', algo: 'vector-hnsw', version: 'v0.4.1', dataset: 'sift1m', server: 'gpu-a100-01', state: '已完成', elapsed: '04m 12s', date: '11-30 12:48', binding: 'NUMA 1 / GPU 1', metrics: { 'Recall@10': 0.981, 'QPS': 18420, 'P99 (ms)': 3.72 }, artifacts: { latency: 'latency.csv' } },
    { id: 'RUN-106', algo: 'vector-hnsw', version: 'v0.4.0', dataset: 'sift1m', server: 'gpu-a100-01', state: '已完成', elapsed: '04m 56s', date: '11-29 16:30', binding: 'NUMA 1 / GPU 1', metrics: { 'Recall@10': 0.973, 'QPS': 16280, 'P99 (ms)': 4.31 }, artifacts: { latency: 'latency.csv' } },
    { id: 'RUN-105', algo: 'query-optimizer', version: 'v1.2.0', dataset: 'job', server: 'cpu-numa-02', state: '已完成', elapsed: '08m 32s', date: '11-29 14:21', binding: 'NUMA 0 / CPU', metrics: { '查询完成数': 113, 'P99 (ms)': 55.23 } },
    { id: 'RUN-104', algo: 'lsm-tuning', version: 'v0.7.0', dataset: 'ycsb', server: 'cpu-numa-02', state: '失败', elapsed: '00m 18s', date: '11-28 19:08', binding: 'NUMA 1 / CPU', metrics: {}, error: '[error] dataset file run.jsonl was not found\n[runner] process exited with code 2' }
  ];
  const reports = [{ name: 'SIFT1M 基线对比', tags: ['向量检索'], path: 'reports/sift1m-baseline.md', date: '11-30 13:10', runs: ['RUN-107', 'RUN-106'], desc: '比较 v0.4.0 与 v0.4.1 在同一 SIFT1M 数据集的表现。v0.4.1 的吞吐从 16,280 提升至 18,420 QPS，P99 延迟从 4.31 ms 降到 3.72 ms。' }, { name: 'JOB 查询优化回顾', tags: ['查询优化'], path: 'reports/job-review.md', date: '11-29 18:00', runs: ['RUN-105'], desc: 'v1.2.0 完成 JOB 全部 113 条查询，记录各查询的时延以供后续复核。' }];
  const data = { groups, algorithms, datasets, servers, inbox, queues, runs, reports };
  if (typeof module === 'object' && module.exports) module.exports = data;
  else window.LAB_DATA = data;
}());
