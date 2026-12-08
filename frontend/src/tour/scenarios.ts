import { tr, type Locale } from '@/i18n';
import type { TourScenario } from './types';

export function buildLabOpsTourScenarios(_locale?: Locale): TourScenario[] {
  return [
    {
      id: 'full-demo-tour',
      name: tr('全流程演示导览（独立沙箱）', 'Full Interactive Product Tour (Demo Sandbox)'),
      summary: tr(
        '自动挂载隔离的 demo_workspace/ 演示数据，9 步体验草稿审阅、硬件基准、拓扑调度与自主探索全闭环。',
        'Mounts the isolated demo_workspace/ sandbox and walks through draft review, hardware micro-benchmarks, topology scheduling, and autonomous circuit breakers in 9 steps.',
      ),
      requiresDemo: true,
      steps: [
        {
          id: 'sandbox-banner',
          badge: tr('01 · 物理隔离沙箱', '01 · Isolated Sandbox'),
          title: tr('独立演示环境，零污染正式工作区', 'Isolated Demo Sandbox, Zero Production Pollution'),
          description: tr(
            '已自动切入独立的 demo_workspace/ 沙箱并加载模拟算法、服务器与实验记录。所有体验操作均在独立数据库与目录中进行，不会修改正式环境 exp_workspace/ 的任何文件。',
            'Switched into the isolated demo_workspace/ sandbox with simulated algorithms, servers, and runs. All actions stay strictly inside the demo DB and directory without touching exp_workspace/.',
          ),
          target: '[data-tour="demo-banner"]',
          placement: 'bottom',
          allowInteraction: true,
        },
        {
          id: 'inbox-review',
          badge: tr('02 · 待审阅收件箱', '02 · Review Inbox'),
          title: tr('自动扫描代码草稿与任务草稿', 'Auto-Scan Code Drafts & Task Drafts'),
          description: tr(
            '外部 AI 或研究者将新版代码写入 drafts/、将任务 JSON 写入 tasks/drafts/ 后会自动入箱。拖拽中间分隔条可体验过阻尼弹簧分栏，右侧选定前驱即可逐文件检查 Diff 并原子只读归档。',
            'New code placed in drafts/ and task JSONs in tasks/drafts/ appear automatically. Drag the overdamped-spring splitter, pick a parent version, inspect multi-file Diffs, and archive read-only snapshots.',
          ),
          target: '[data-tour="inbox-workspace"]',
          placement: 'top',
          allowInteraction: true,
          beforeEnter: ({ navigate, closeModal }) => {
            closeModal();
            navigate('inbox');
          },
        },
        {
          id: 'research-groups',
          badge: tr('03 · 研究组筛选', '03 · Research Groups'),
          title: tr('按必需标签联动过滤全局资产', 'Filter Global Assets by Required Tags'),
          description: tr(
            '每个研究组定义一组必需标签。顶部切换当前研究组后，收件箱、算法库、数据集、实验运行与报告归档将自动联动筛选同时满足全部标签的记录。',
            'Each research group defines a set of required tags. Switching the active group in the top bar filters the Inbox, Algorithms, Datasets, Runs, and Reports simultaneously.',
          ),
          target: '[data-tour="group-filter"]',
          placement: 'bottom',
          allowInteraction: true,
          beforeEnter: ({ navigate }) => {
            navigate('workspaces');
          },
        },
        {
          id: 'server-topology',
          badge: tr('04 · 服务器与 NUMA/GPU 拓扑', '04 · Server & NUMA/GPU Topology'),
          title: tr('无状态 SSH 探测与单机一键基准', 'Stateless SSH Probing & One-Click Benchmarks'),
          description: tr(
            '登记 ~/.ssh/config 别名即可实时采集各 NUMA 节点独立 CPU 利用率、GPU 显存与物理归属 NUMA 及磁盘 I/O。点击 NUMA 编号可双向高亮关联 GPU，点击「一键测试」可运行内置 C++/CUDA 微基准。',
            'Register ~/.ssh/config aliases to probe per-NUMA CPU load, GPU utilization/VRAM, NUMA-GPU affinity, and disk I/O. Click a NUMA node to highlight affine GPUs, or run built-in C++/CUDA micro-benchmarks.',
          ),
          target: '[data-tour="server-detail"]',
          placement: 'left',
          allowInteraction: true,
          beforeEnter: ({ navigate }) => {
            navigate('servers');
          },
        },
        {
          id: 'cross-benchmarks',
          badge: tr('05 · 跨设备有向基准矩阵', '05 · Directed Cross-Device Matrix'),
          title: tr('实测跨 GPU 通信与跨 NUMA 内存带宽', 'Cross-GPU P2P & Cross-NUMA Memory Bandwidth'),
          description: tr(
            '矩阵以行为源、列为目标保存有向测试数据，清晰刻画 NVLink / PCIe P2P 传输速率与跨 Socket 内存访问代价，辅助高吞吐科研实验选定最优绑定策略。',
            'Rows represent sources and columns represent targets, capturing asymmetric NVLink / PCIe P2P bandwidth and cross-socket memory latency to guide optimal NUMA-GPU binding.',
          ),
          target: '[data-tour="cross-matrix"]',
          placement: 'right',
          allowInteraction: true,
          beforeEnter: ({ navigate }) => {
            navigate('benchmarks');
          },
        },
        {
          id: 'algorithm-dag',
          badge: tr('06 · 算法库与演化图', '06 · Algorithm Lineage DAG'),
          title: tr('不可变版本目录与演化 DAG', 'Immutable Version Snapshots & Lineage DAG'),
          description: tr(
            '每次归档自动根据 parent_id 构建版本演化有向无环图，生成标准 diff.patch 并将历史源码设为只读，保障任意历史实验 100% 可复现。',
            'Every archived version builds a parent_id lineage DAG, generates a deterministic diff.patch, and locks source files as read-only for 100% experiment reproducibility.',
          ),
          target: '[data-tour="algo-dag"]',
          placement: 'left',
          allowInteraction: true,
          beforeEnter: ({ navigate }) => {
            navigate('algorithms');
          },
        },
        {
          id: 'datasets-registry',
          badge: tr('07 · 数据集组织与多机路径', '07 · Dataset Registry'),
          title: tr('统一管理目录结构树与服务器路径映射', 'Directory Tree Spec & Multi-Server Path Mapping'),
          description: tr(
            '数据集详情以 README.md 与 meta.json 双视图展示多层目录树及各服务器的实际物理挂载路径；提交任务时将按目标服务器自动解析注入路径。',
            'Datasets render structured README.md trees and per-server mount paths in meta.json. When a job is dispatched, the target server path is resolved and injected automatically.',
          ),
          target: '[data-tour="datasets-table"]',
          placement: 'bottom',
          allowInteraction: true,
          beforeEnter: ({ navigate }) => {
            navigate('datasets');
          },
        },
        {
          id: 'runs-and-compare',
          badge: tr('08 · 拓扑调度与结果对比', '08 · Scheduling & Comparison'),
          title: tr('实时负载感知调度、CSV 分页与多运行横向对比', 'Live-Load Scheduling, CSV Pagination & Run Comparison'),
          description: tr(
            '调度器依据实时探测的 CPU/GPU 占用率启动队首任务，由 tmux + numactl + CUDA_VISIBLE_DEVICES 隔离执行。勾选两条及以上已完成运行即可对齐指标并生成横向对比柱图。',
            'The scheduler launches head-of-line jobs based on live CPU/GPU utilization via tmux + numactl + CUDA_VISIBLE_DEVICES. Select two or more completed runs to compare metrics and bar charts.',
          ),
          target: '[data-tour="runs-toolbar"]',
          placement: 'bottom',
          allowInteraction: true,
          beforeEnter: ({ navigate }) => {
            navigate('runs');
          },
        },
        {
          id: 'autonomous-mode',
          badge: tr('09 · 自主探索与安全熔断', '09 · Autonomous Mode & Circuit Breakers'),
          title: tr('三道熔断防线守护无人值守实验', 'Three Circuit Breakers for Unattended Exploration'),
          description: tr(
            '点击顶部模式开关可配置提交上限、单任务超时与 NUMA/GPU 设备白名单（支持全选与半选）。一旦越权请求资源、达到次数上限或运行超时，系统立即自动熔断切回审阅模式。',
            'Configure max auto-submissions, per-task timeout, and NUMA/GPU whitelists. Out-of-whitelist requests, quota exhaustion, or task timeouts immediately trip back to Review Mode.',
          ),
          target: '[data-tour="mode-switch"]',
          placement: 'bottom',
          allowInteraction: true,
        },
      ],
    },
    {
      id: 'blank-slate-guide',
      name: tr('正式环境从零起步指南', 'Production Blank-Slate Onboarding Guide'),
      summary: tr(
        '在纯净的正式工作区 exp_workspace/ 中，了解如何从空白状态依次录入服务器、算法、数据集并发起首次实验。',
        'Learn how to register your first SSH server, algorithm baseline, dataset, and experiment run starting from a clean exp_workspace/.',
      ),
      requiresDemo: false,
      steps: [
        {
          id: 'step-protocol',
          badge: tr('起步 01 · 工作区约定', 'Step 01 · Protocol'),
          title: tr('本地正式工作区 exp_workspace/', 'Clean Production Workspace exp_workspace/'),
          description: tr(
            '正式环境默认不包含任何模拟数据。点击左下角「工作区协议」可随时查阅人工与外部 AI 共用的目录结构规范。',
            'Production starts completely clean with zero mock data. Click "Workspace Protocol" in the bottom-left sidebar anytime to view the shared file conventions for humans and AI agents.',
          ),
          target: '[data-tour="protocol-btn"]',
          placement: 'right',
          allowInteraction: true,
          beforeEnter: async ({ exitDemoMode, closeModal }) => {
            closeModal();
            await exitDemoMode();
          },
        },
        {
          id: 'step-add-server',
          badge: tr('起步 02 · 接入计算节点', 'Step 02 · Add Server'),
          title: tr('登记 ~/.ssh/config 服务器别名', 'Register ~/.ssh/config Host Alias'),
          description: tr(
            '前往「服务器管理」点击「新增服务器」，填入本机 ~/.ssh/config 中已配置免密登录的 Linux 主机别名，平台将自动通过无状态 SSH 探测硬件拓扑。',
            'Open "Servers" and click "Add Server" with a passwordless Linux Host alias from ~/.ssh/config. LabOps will automatically probe NUMA, GPU, and disk topology over stateless SSH.',
          ),
          target: '[data-tour="nav-servers"]',
          placement: 'right',
          allowInteraction: true,
          beforeEnter: ({ navigate }) => {
            navigate('servers');
          },
        },
        {
          id: 'step-add-algo',
          badge: tr('起步 03 · 登记算法与初始基线', 'Step 03 · Register Algorithm'),
          title: tr('创建算法并归档首个无前驱基线版本', 'Create Algorithm & Archive Initial Baseline'),
          description: tr(
            '在「算法库」点击「登记算法」创建 C++ 或 Python 算法目录（可一键生成初始代码草稿），随后在「待审阅收件箱」选择「无前驱（初始基线）」即可归档 v0.1.0。',
            'In "Algorithms", click "Register Algorithm" (with optional starter draft generation), then archive v0.1.0 in the Review Inbox using "No Parent (Initial Baseline)".',
          ),
          target: '[data-tour="nav-algorithms"]',
          placement: 'right',
          allowInteraction: true,
          beforeEnter: ({ navigate }) => {
            navigate('algorithms');
          },
        },
        {
          id: 'step-add-dataset',
          badge: tr('起步 04 · 登记数据集与实验运行', 'Step 04 · Dataset & First Run'),
          title: tr('配置数据集服务器路径并提交任务 JSON', 'Map Dataset Server Paths & Submit Task JSON'),
          description: tr(
            '在「数据集」登记目录结构与目标服务器绝对路径后，即可进入「实验运行」点击「新建任务」提交单次实验或批量参数扫描。',
            'Register your dataset directory tree and server mount paths under "Datasets", then head to "Experiment Runs" -> "New Task" to launch single runs or parameter sweeps.',
          ),
          target: '[data-tour="nav-datasets"]',
          placement: 'right',
          allowInteraction: true,
          beforeEnter: ({ navigate }) => {
            navigate('datasets');
          },
        },
      ],
    },
  ];
}

export const LABOPS_TOUR_SCENARIOS: TourScenario[] = buildLabOpsTourScenarios();
