import type { TourScenario } from './types';

export const LABOPS_TOUR_SCENARIOS: TourScenario[] = [
  {
    id: 'full-demo-tour',
    name: '全流程演示导览（独立沙箱）',
    summary: '自动挂载隔离的 demo_workspace/ 演示数据，9 步体验草稿审阅、硬件基准、拓扑调度与自主探索全闭环。',
    requiresDemo: true,
    steps: [
      {
        id: 'sandbox-banner',
        badge: '01 · 物理隔离沙箱',
        title: '独立演示环境，零污染正式工作区',
        description:
          '已自动切入独立的 demo_workspace/ 沙箱并加载模拟算法、服务器与实验记录。所有体验操作均在独立数据库与目录中进行，不会修改正式环境 exp_workspace/ 的任何文件。',
        target: '[data-tour="demo-banner"]',
        placement: 'bottom',
        allowInteraction: true,
      },
      {
        id: 'inbox-review',
        badge: '02 · 待审阅收件箱',
        title: '自动扫描代码草稿与任务草稿',
        description:
          '外部 AI 或研究者将新版代码写入 drafts/、将任务 JSON 写入 tasks/drafts/ 后会自动入箱。拖拽中间分隔条可体验过阻尼弹簧分栏，右侧选定前驱即可逐文件检查 Diff 并原子只读归档。',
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
        badge: '03 · 研究组筛选',
        title: '按必需标签联动过滤全局资产',
        description:
          '每个研究组定义一组必需标签。顶部切换当前研究组后，收件箱、算法库、数据集、实验运行与报告归档将自动联动筛选同时满足全部标签的记录。',
        target: '[data-tour="group-filter"]',
        placement: 'bottom',
        allowInteraction: true,
        beforeEnter: ({ navigate }) => {
          navigate('workspaces');
        },
      },
      {
        id: 'server-topology',
        badge: '04 · 服务器与 NUMA/GPU 拓扑',
        title: '无状态 SSH 探测与单机一键基准',
        description:
          '登记 ~/.ssh/config 别名即可实时采集各 NUMA 节点独立 CPU 利用率、GPU 显存与物理归属 NUMA 及磁盘 I/O。点击 NUMA 编号可双向高亮关联 GPU，点击「一键测试」可运行内置 C++/CUDA 微基准。',
        target: '[data-tour="server-detail"]',
        placement: 'left',
        allowInteraction: true,
        beforeEnter: ({ navigate }) => {
          navigate('servers');
        },
      },
      {
        id: 'cross-benchmarks',
        badge: '05 · 跨设备有向基准矩阵',
        title: '实测跨 GPU 通信与跨 NUMA 内存带宽',
        description:
          '矩阵以行为源、列为目标保存有向测试数据，清晰刻画 NVLink / PCIe P2P 传输速率与跨 Socket 内存访问代价，辅助高吞吐科研实验选定最优绑定策略。',
        target: '[data-tour="cross-matrix"]',
        placement: 'right',
        allowInteraction: true,
        beforeEnter: ({ navigate }) => {
          navigate('benchmarks');
        },
      },
      {
        id: 'algorithm-dag',
        badge: '06 · 算法库与演化图',
        title: '不可变版本目录与演化 DAG',
        description:
          '每次归档自动根据 parent_id 构建版本演化有向无环图，生成标准 diff.patch 并将历史源码设为只读，保障任意历史实验 100% 可复现。',
        target: '[data-tour="algo-dag"]',
        placement: 'left',
        allowInteraction: true,
        beforeEnter: ({ navigate }) => {
          navigate('algorithms');
        },
      },
      {
        id: 'datasets-registry',
        badge: '07 · 数据集组织与多机路径',
        title: '统一管理目录结构树与服务器路径映射',
        description:
          '数据集详情以 README.md 与 meta.json 双视图展示多层目录树及各服务器的实际物理挂载路径；提交任务时将按目标服务器自动解析注入路径。',
        target: '[data-tour="datasets-table"]',
        placement: 'bottom',
        allowInteraction: true,
        beforeEnter: ({ navigate }) => {
          navigate('datasets');
        },
      },
      {
        id: 'runs-and-compare',
        badge: '08 · 拓扑调度与结果对比',
        title: '按主机队首调度、CSV 分页与多运行横向对比',
        description:
          '队列按目标服务器检查队首，由 tmux + numactl + CUDA_VISIBLE_DEVICES 承接执行并缓存 C++ 二进制。勾选两条及以上已完成运行即可对齐指标并生成横向对比柱图。',
        target: '[data-tour="runs-toolbar"]',
        placement: 'bottom',
        allowInteraction: true,
        beforeEnter: ({ navigate }) => {
          navigate('runs');
        },
      },
      {
        id: 'autonomous-mode',
        badge: '09 · 自主探索与安全熔断',
        title: '三道熔断防线守护无人值守实验',
        description:
          '点击顶部模式开关可配置提交上限、单任务超时与 NUMA/GPU 设备白名单（支持全选与半选）。一旦越权请求资源、达到次数上限或运行超时，系统立即自动熔断切回审阅模式。',
        target: '[data-tour="mode-switch"]',
        placement: 'bottom',
        allowInteraction: true,
      },
    ],
  },
  {
    id: 'blank-slate-guide',
    name: '正式环境从零起步指南',
    summary: '在纯净的正式工作区 exp_workspace/ 中，了解如何从空白状态依次录入服务器、算法、数据集并发起首次实验。',
    requiresDemo: false,
    steps: [
      {
        id: 'step-protocol',
        badge: '起步 01 · 工作区约定',
        title: '本地正式工作区 exp_workspace/',
        description:
          '正式环境默认不包含任何模拟数据。点击左下角「工作区协议」可随时查阅人工与外部 AI 共用的目录结构规范。',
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
        badge: '起步 02 · 接入计算节点',
        title: '登记 ~/.ssh/config 服务器别名',
        description:
          '前往「服务器管理」点击「新增服务器」，填入本机 ~/.ssh/config 中已配置免密登录的 Linux 主机别名，平台将自动通过无状态 SSH 探测硬件拓扑。',
        target: '[data-tour="nav-servers"]',
        placement: 'right',
        allowInteraction: true,
        beforeEnter: ({ navigate }) => {
          navigate('servers');
        },
      },
      {
        id: 'step-add-algo',
        badge: '起步 03 · 登记算法与初始基线',
        title: '创建算法并归档首个无前驱基线版本',
        description:
          '在「算法库」点击「登记算法」创建 C++ 或 Python 算法目录（可一键生成初始代码草稿），随后在「待审阅收件箱」选择「无前驱（初始基线）」即可归档 v0.1.0。',
        target: '[data-tour="nav-algorithms"]',
        placement: 'right',
        allowInteraction: true,
        beforeEnter: ({ navigate }) => {
          navigate('algorithms');
        },
      },
      {
        id: 'step-add-dataset',
        badge: '起步 04 · 登记数据集与实验运行',
        title: '配置数据集服务器路径并提交任务 JSON',
        description:
          '在「数据集」登记目录结构与目标服务器绝对路径后，即可进入「实验运行」点击「新建任务」提交单次实验或批量参数扫描。',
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
