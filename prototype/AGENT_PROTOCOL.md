# 科研实验管理平台的工作区协议

以下路径均相对于项目根目录下的 `exp_workspace/`。人工和外部 AI 使用同一套目录约定。从项目根目录运行 `node prototype/server.cjs`，访问 `http://127.0.0.1:4185/`。首次启动会在新建的工作区放入演示版本和草稿。

## 提交算法更新

1. 从 `algos/<算法ID>/versions/<前驱ID>/` 复制需要修改的代码到 `algos/<算法ID>/drafts/<草稿目录>/`。草稿目录名可填写改动主题。可选的 `commit.md` 用来说明改动和验证方法，第一行作为版本摘要。
2. 本机服务每 4 秒扫描已登记算法的 `drafts/`。目录中有代码文件后会自动出现在收件箱，也可点击「刷新收件箱」立即扫描。
3. 审阅者选择同一算法的前驱、填写新版本号，按文件核对 Diff，可在页面填写或修改提交说明。新版本号在算法内唯一。
4. 提交后，系统把审阅过的代码复制归档到 `algos/<算法ID>/versions/<新版本号>/`，并生成 `version.json` 和 `commit.md`。版本图以 `version.json` 的 `parent_id` 为准。已归档的草稿内容退出收件箱，保留在原目录供后续接着修改。

提交时系统会检查草稿和前驱在审阅后是否变化。代码快照会跳过根目录的工作流文件、常见构建缓存与符号链接。

## 提交运行任务

`tasks/drafts/` 用于待审阅的任务，`tasks/auto_inbox/` 用于自主模式。Web 原型使用 JSON 编辑器提交任务并模拟调度。一个对象对应一次运行，也可以用对象数组批量提交。每个对象只指定一个数据集。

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

`numa_count` 为独占节点数，设为 `0` 时共享 CPU。省略 `numa_ids` 时由队列选择空闲节点。指定编号时应确保它们唯一、属于目标服务器，且数量等于 `numa_count`。全部资源就绪后才启动任务。算法参数来自 `config`，对应程序接收的 `config_path`。

## 读取运行结果

程序向 `output_path`（原型示例为 `runs/<运行ID>/output/`）写入 UTF-8 文件。可以在运行详情读取同一目录下的两份产物。

- `metrics.json` 的 `summary` 对象包含标量指标，可选 `artifacts` 字段指向额外产物。
- `result.csv` 的第一行为列名，后续各行为明细。原型提供分页表格和大文件的开头预览。

运行详情的 `run_meta.json` 记录数据集、执行服务器、请求和实际分配的 NUMA，以及实际分配的 GPU。报告存放在 `reports/`。

## 记录数据集组织

在 `datasets/<数据集>/README.md` 中记录组织结构和读取方式，服务器路径和分组标签写入 `meta.json`。在 Web 原型的目录结构字段中每行填写一个相对路径。`queries/01/1a.sql` 会显示为两层文件夹下的文件，`cache/` 会显示为空文件夹。根目录的文件可直接按文件名填写。
