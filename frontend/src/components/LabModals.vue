<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue';
import { Button as TButton } from 'tdesign-vue-next';
import { apiRequest } from '@/api/client';
import { tr, translateBackendMessage, useI18n } from '@/i18n';
import { useLabOpsStore } from '@/stores/labops';
import { useTourStore } from '@/tour';
import type {
  AlgorithmItem,
  AlgorithmVersion,
  DatasetItem,
  InboxItem,
  ModeState,
  ReportItem,
  RunRecord,
  ServerItem,
  WorkspaceGroup,
} from '@/types/labops';
import LabIcon from './LabIcon.vue';
import ModalFrame from './ModalFrame.vue';
import SmoothFold from './SmoothFold.vue';
import TaskJsonEditor from './TaskJsonEditor.vue';

export type ConfirmDeleteTarget =
  | { target: 'workspace'; item: WorkspaceGroup }
  | { target: 'server'; item: ServerItem }
  | { target: 'algorithm'; item: AlgorithmItem }
  | { target: 'dataset'; item: DatasetItem }
  | { target: 'run'; item: RunRecord }
  | { target: 'report'; item: ReportItem };

export type ModalState =
  | { kind: 'tourLauncher' }
  | { kind: 'mode' }
  | { kind: 'task'; item?: InboxItem }
  | { kind: 'reject'; item: InboxItem }
  | { kind: 'cancelRun'; item: RunRecord }
  | { kind: 'serverConfig' }
  | { kind: 'serverEdit'; item: ServerItem }
  | { kind: 'probeConfig' }
  | { kind: 'workspace'; item?: WorkspaceGroup }
  | { kind: 'algoCreate' }
  | { kind: 'program'; item: AlgorithmItem }
  | { kind: 'prepare'; item: { algorithm: AlgorithmItem; parent?: AlgorithmVersion } }
  | { kind: 'datasetEdit'; item?: DatasetItem }
  | { kind: 'reportEdit' }
  | { kind: 'confirmDelete'; payload: ConfirmDeleteTarget }
  | { kind: 'protocol' }
  | null;

const props = defineProps<{
  modal: ModalState;
}>();

const emit = defineEmits<{
  close: [];
  navigate: [hash: string];
  serverCreated: [server: ServerItem];
  algoCreated: [algo: AlgorithmItem];
}>();

const store = useLabOpsStore();
const tour = useTourStore();
const { isEn } = useI18n();
const busy = ref(false);
const formError = ref('');

// 1. 运行模式表单
const modeForm = reactive({
  limit: 3,
  timeout: 30,
  allowed: [] as string[],
  numa: [] as string[],
  gpu: [] as string[],
});
const autoScenario = ref<'normal' | 'timeout' | 'blocked'>('normal');

// 2. 任务 JSON 表单
const taskJson = ref('');
const taskFeedback = ref('');
const taskValid = ref(false);

// 3. 服务器新增 / 编辑 / 频率表单
const serverAlias = ref('');
const serverTitle = ref('');
const serverEditForm = reactive({
  title: '',
  cpuThreshold: 25,
  gpuThreshold: 10,
});
const probeIntervalInput = ref(30);

// 4. 研究组表单
const wsForm = reactive({
  name: '',
  tags: [] as string[],
  customTag: '',
});

// 5. 新建算法 & 程序配置表单
const algoCreateForm = reactive({
  name: '',
  id: '',
  description: '',
  lang: 'Python' as 'C++' | 'Python',
  tags: '',
  build: 'cmake -S . -B build && cmake --build build --parallel',
  launch: 'python3 main.py {config_path} {output_path}',
  createStarterDraft: true,
});

watch(
  () => algoCreateForm.lang,
  (lang) => {
    if (lang === 'Python' && algoCreateForm.launch.startsWith('./build/')) {
      algoCreateForm.launch = 'python3 main.py {config_path} {output_path}';
    } else if (lang === 'C++' && algoCreateForm.launch.startsWith('python')) {
      algoCreateForm.launch = './build/main {config_path} {output_path}';
    }
  },
);

const programForm = reactive({
  name: '',
  description: '',
  lang: 'C++' as 'C++' | 'Python',
  tags: '',
  build: '',
  launch: '',
});

// 6. 数据集表单
const dsForm = reactive({
  name: '',
  type: '',
  size: '',
  tags: '',
  desc: '',
  tree: '',
  loading: '',
  pathsText: '{}',
});

// 7. 报告表单
const reportForm = reactive({
  name: '',
  filename: '',
  tags: '',
  runs: [] as string[],
  body: '',
});

const protocolEntries = computed<Array<[string, string]>>(() => [
  [
    tr('algos/<算法ID>/drafts/<草稿目录>/', 'algos/<algo_id>/drafts/<draft_folder>/'),
    tr('自动发现，含新版代码和可选的 commit.md', 'Auto-discovered code draft with optional commit.md'),
  ],
  [
    tr('algos/<算法ID>/versions/<版本ID>/', 'algos/<algo_id>/versions/<version_id>/'),
    tr('提交后由系统只读归档代码、前驱、说明与 diff.patch', 'Read-only archived code, lineage, notes, and diff.patch'),
  ],
  [
    'datasets/',
    tr('README.md、目录树、meta.json 与服务器实际路径', 'README.md, directory tree, meta.json, and server mount paths'),
  ],
  [
    'tasks/drafts/',
    tr('待人工核对确认的任务 JSON', 'Task JSON drafts awaiting human review'),
  ],
  [
    'tasks/auto_inbox/',
    tr('自主探索模式下的自动任务入口与回执', 'Automated task intake and receipts in Autonomous Mode'),
  ],
  [
    tr('runs/<运行ID>/output/', 'runs/<RUN-ID>/output/'),
    tr('output_path 下的 metrics.json 和 result.csv', 'metrics.json and result.csv written under output_path'),
  ],
  [
    'reports/',
    tr('外部 AI 或人工归档的实验分析报告与图表', 'Markdown analysis reports and figures archived by AI or researchers'),
  ],
]);

const protocolHref = computed(() => {
  const base = isEn.value ? '/AGENT_PROTOCOL.en.md' : '/AGENT_PROTOCOL.md';
  return store.isDemo ? `${base}?env=demo` : base;
});

function buildTaskExample() {
  const algo =
    store.algorithms.find((a) => a.versions.length && store.matchesGroupTags(a.tags)) ||
    store.algorithms[0];
  const dsCandidates = store.datasets.filter((d) => store.matchesGroupTags(d.tags));
  const ds =
    dsCandidates.find((d) =>
      store.servers.some((h) => h.ready && Object.prototype.hasOwnProperty.call(d.paths, h.id)),
    ) ||
    dsCandidates[0] ||
    store.datasets[0];
  const host =
    store.servers.find(
      (h) => h.ready && ds && Object.prototype.hasOwnProperty.call(ds.paths, h.id),
    ) || store.servers.find((h) => h.ready);
  const ver =
    [...(algo?.versions || [])].reverse().find((v) => !v.auto) ||
    algo?.versions[algo.versions.length - 1];

  return {
    algorithm_id: algo?.id || 'my-algo',
    version_id: ver?.id || 'v0.1.0',
    dataset_name: ds?.name || 'MyDataset',
    resources: {
      server: host?.id || 'my-ssh-server',
      gpu_count: 0,
      numa_count: host ? Math.min(1, host.numa.length) : 0,
    },
    config: {},
  };
}

watch(
  () => props.modal,
  (m) => {
    formError.value = '';
    busy.value = false;
    if (!m) return;

    const tagSep = isEn.value ? ', ' : '，';
    if (m.kind === 'mode') {
      modeForm.limit = store.mode.limit;
      modeForm.timeout = store.mode.timeout;
      modeForm.allowed = [...store.mode.allowed];
      modeForm.numa = [...store.mode.numa];
      modeForm.gpu = [...store.mode.gpu];
      autoScenario.value = 'normal';
    } else if (m.kind === 'task') {
      taskFeedback.value = '';
      taskValid.value = false;
      if (m.item) {
        taskJson.value =
          m.item.payload !== undefined && m.item.payload !== null
            ? JSON.stringify(m.item.payload, null, 2)
            : m.item.rawText || '{}';
      } else {
        taskJson.value = JSON.stringify(buildTaskExample(), null, 2);
      }
    } else if (m.kind === 'serverConfig') {
      serverAlias.value = '';
      serverTitle.value = '';
    } else if (m.kind === 'serverEdit') {
      serverEditForm.title = m.item.title;
      serverEditForm.cpuThreshold = m.item.cpuThreshold;
      serverEditForm.gpuThreshold = m.item.gpuThreshold;
    } else if (m.kind === 'probeConfig') {
      probeIntervalInput.value = store.probeInterval;
    } else if (m.kind === 'workspace') {
      wsForm.name = m.item?.name || '';
      wsForm.tags = [...(m.item?.tags || [])];
      wsForm.customTag = '';
    } else if (m.kind === 'algoCreate') {
      algoCreateForm.name = '';
      algoCreateForm.id = '';
      algoCreateForm.description = '';
      algoCreateForm.lang = 'Python';
      algoCreateForm.tags = store.groupRequiredTags.join(tagSep);
      algoCreateForm.build = 'cmake -S . -B build && cmake --build build --parallel';
      algoCreateForm.launch = 'python3 main.py {config_path} {output_path}';
      algoCreateForm.createStarterDraft = true;
    } else if (m.kind === 'program') {
      programForm.name = m.item.name;
      programForm.description = m.item.description;
      programForm.lang = m.item.lang;
      programForm.tags = m.item.tags.join(tagSep);
      programForm.build = m.item.build;
      programForm.launch = m.item.launch;
    } else if (m.kind === 'datasetEdit') {
      dsForm.name = m.item?.name || '';
      dsForm.type = m.item?.type || '';
      dsForm.size = m.item?.size || '';
      dsForm.tags = (m.item?.tags || store.groupRequiredTags).join(tagSep);
      dsForm.desc = m.item?.desc || '';
      dsForm.tree = m.item?.tree || '';
      dsForm.loading = m.item?.loading || '';
      const defaultPaths: Record<string, string> = {};
      if (!m.item && store.servers[0]) {
        defaultPaths[store.servers[0].id] = '/data/datasets/example';
      }
      dsForm.pathsText = JSON.stringify(m.item?.paths || defaultPaths, null, 2);
    } else if (m.kind === 'reportEdit') {
      reportForm.name = '';
      reportForm.filename = '';
      reportForm.tags = store.groupRequiredTags.join(tagSep);
      reportForm.runs = [];
      reportForm.body = tr(
        '## 实验结论摘要\n\n在此记录实验指标对比与分析发现。\n',
        '## Executive Summary\n\nDocument metric comparisons and experimental findings here.\n',
      );
    }
  },
  { immediate: true },
);

const dialogTitle = computed(() => {
  const m = props.modal;
  if (!m) return '';
  switch (m.kind) {
    case 'tourLauncher':
      return tr('演示沙箱与聚光灯产品导览', 'Demo Sandbox & Spotlight Product Tour');
    case 'reject':
      return tr('退回草稿', 'Return Draft');
    case 'mode':
      return tr('运行模式控制', 'Execution Mode Control');
    case 'task':
      return m.item
        ? tr('核对并提交任务 JSON', 'Verify & Submit Task JSON')
        : tr('新建任务 · JSON', 'New Task · JSON');
    case 'serverConfig':
      return tr('新增服务器', 'Add Server');
    case 'serverEdit':
      return tr(`服务器设置 · ${m.item.id}`, `Server Settings · ${m.item.id}`);
    case 'probeConfig':
      return tr('探测频率', 'Probe Interval');
    case 'cancelRun':
      return m.item.state === '运行中'
        ? tr('确认取消运行', 'Confirm Cancel Running Job')
        : tr('确认取消排队', 'Confirm Cancel Queued Job');
    case 'workspace':
      return m.item
        ? tr('编辑研究组', 'Edit Research Group')
        : tr('新建研究组', 'New Research Group');
    case 'algoCreate':
      return tr('登记新算法', 'Register New Algorithm');
    case 'program':
      return tr('程序与算法配置', 'Program & Build Configuration');
    case 'prepare':
      return m.item.parent
        ? tr('准备版本文件夹', 'Prepare Draft Folder')
        : tr('放入初始基线草稿', 'Prepare Initial Baseline Draft');
    case 'datasetEdit':
      return m.item ? tr('编辑数据集', 'Edit Dataset') : tr('登记数据集', 'Register Dataset');
    case 'reportEdit':
      return tr('撰写并归档实验报告', 'Write & Archive Experiment Report');
    case 'confirmDelete':
      return tr('确认删除', 'Confirm Deletion');
    case 'protocol':
      return tr('工作区协议', 'Workspace Protocol');
  }
});

const modeServers = computed(() =>
  store.servers
    .filter((s) => s.ready)
    .map((server) => {
      const allowed = modeForm.allowed.includes(server.id);
      const resources = (
        [
          { kind: 'numa', label: 'NUMA', prefix: 'n' },
          { kind: 'gpu', label: 'GPU', prefix: 'g' },
        ] as const
      ).map(({ kind, label, prefix }) => {
        const list = kind === 'numa' ? server.numa : server.gpu;
        const keys = list.map((_, idx) => `${server.id}/${prefix}${idx}`);
        const selectedCount = allowed
          ? keys.filter((k) => modeForm[kind].includes(k)).length
          : 0;
        return {
          kind,
          label,
          keys,
          all: keys.length > 0 && selectedCount === keys.length,
          partial: selectedCount > 0 && selectedCount < keys.length,
        };
      });
      return { id: server.id, allowed, resources };
    }),
);

function toggleBulkModeResource(
  serverId: string,
  resource: { kind: 'numa' | 'gpu'; keys: string[] },
  checked: boolean,
) {
  if (store.mode.active || !resource.keys.length) return;
  if (checked && !modeForm.allowed.includes(serverId)) {
    modeForm.allowed.push(serverId);
  }
  const others = modeForm[resource.kind].filter((k) => !k.startsWith(`${serverId}/`));
  modeForm[resource.kind] = checked ? [...others, ...resource.keys] : others;
}

async function launchScenario(scenarioId: string) {
  emit('close');
  await tour.start(scenarioId);
}

async function enterDemoOnly() {
  busy.value = true;
  try {
    await store.enterDemoSandbox();
    emit('close');
  } finally {
    busy.value = false;
  }
}

async function exitDemoOnly() {
  busy.value = true;
  try {
    await store.exitDemoSandbox();
    emit('close');
  } finally {
    busy.value = false;
  }
}

async function submitEnableMode() {
  busy.value = true;
  formError.value = '';
  try {
    const state = await apiRequest<ModeState>('/mode/enable', {
      method: 'POST',
      body: {
        limit: modeForm.limit,
        timeout: modeForm.timeout,
        allowed: modeForm.allowed,
        numa: modeForm.numa,
        gpu: modeForm.gpu,
      },
    });
    Object.assign(store.mode, state);
    emit('close');
    store.notify(tr('自主探索模式已开启', 'Autonomous Exploration Mode enabled'));
  } catch (err) {
    formError.value =
      err instanceof Error
        ? err.message
        : tr('开启自主探索模式失败。', 'Failed to enable Autonomous Mode.');
  } finally {
    busy.value = false;
  }
}

async function switchToReviewMode() {
  busy.value = true;
  try {
    const state = await apiRequest<ModeState>('/mode/disable', {
      method: 'POST',
      body: { reason: '已手动切回审阅模式。' },
    });
    Object.assign(store.mode, state);
    emit('close');
    emit('navigate', 'inbox');
    store.notifyTranslated(state.last);
  } catch (err) {
    formError.value =
      err instanceof Error ? err.message : tr('切换模式失败。', 'Failed to switch mode.');
  } finally {
    busy.value = false;
  }
}

async function triggerSimulateAuto() {
  busy.value = true;
  formError.value = '';
  try {
    const res = await apiRequest<{
      tripped: boolean;
      message: string;
      mode: ModeState;
      algorithms?: AlgorithmItem[];
      runs?: RunRecord[];
    }>('/mode/simulate', {
      method: 'POST',
      body: { scenario: autoScenario.value },
    });
    Object.assign(store.mode, res.mode);
    if (res.algorithms) store.algorithms = res.algorithms;
    if (res.runs) store.runs = res.runs;
    if (res.tripped) {
      emit('close');
      emit('navigate', 'inbox');
    }
    store.notifyTranslated(res.message);
  } catch (err) {
    formError.value =
      err instanceof Error ? err.message : tr('模拟执行失败。', 'Simulation failed.');
  } finally {
    busy.value = false;
  }
}

function formatTaskJson() {
  try {
    taskJson.value = JSON.stringify(JSON.parse(taskJson.value), null, 2);
    taskFeedback.value = '';
  } catch {
    taskValid.value = false;
    taskFeedback.value = tr(
      'JSON 语法无效，请检查引号、括号和逗号。',
      'Invalid JSON syntax. Check quotes, brackets, and commas.',
    );
  }
}

async function validateTaskJson(): Promise<unknown | null> {
  let parsed: unknown;
  try {
    parsed = JSON.parse(taskJson.value);
  } catch {
    taskValid.value = false;
    taskFeedback.value = tr(
      'JSON 语法无效，请检查引号、括号和逗号。',
      'Invalid JSON syntax. Check quotes, brackets, and commas.',
    );
    return null;
  }
  try {
    const res = await apiRequest<{ valid: boolean; count: number; message: string }>(
      '/runs/validate',
      {
        method: 'POST',
        body: { payload: parsed },
      },
    );
    taskValid.value = true;
    taskFeedback.value = translateBackendMessage(res.message);
    return parsed;
  } catch (err) {
    taskValid.value = false;
    taskFeedback.value =
      err instanceof Error ? err.message : tr('任务校验未通过。', 'Task validation failed.');
    return null;
  }
}

async function submitTaskToQueue() {
  if (props.modal?.kind !== 'task') return;
  busy.value = true;
  try {
    const parsed = await validateTaskJson();
    if (!parsed) return;
    const draftId = props.modal.item?.id;
    const res = await apiRequest<{
      created: RunRecord[];
      runs: RunRecord[];
      inbox: InboxItem[];
    }>('/runs', {
      method: 'POST',
      body: { payload: parsed, draft_id: draftId },
    });
    store.runs = res.runs;
    store.inbox = res.inbox;
    if (res.created.some((job) => !store.jobMatchesGroup(job))) {
      await store.selectGroup('');
    }
    emit('close');
    emit('navigate', 'runs');
    store.notify(
      tr(
        `已提交 ${res.created.length} 个任务到队列`,
        `Submitted ${res.created.length} task(s) to queue`,
      ),
    );
  } catch (err) {
    taskValid.value = false;
    taskFeedback.value =
      err instanceof Error ? err.message : tr('提交任务失败。', 'Failed to submit tasks.');
  } finally {
    busy.value = false;
  }
}

async function confirmRejectDraft() {
  if (props.modal?.kind !== 'reject') return;
  busy.value = true;
  try {
    const res = await apiRequest<{ items: InboxItem[] }>('/inbox/reject', {
      method: 'POST',
      body: { id: props.modal.item.id, revision: props.modal.item.revision },
    });
    store.inbox = res.items;
    emit('close');
    store.notify(tr('草稿已退回', 'Draft returned'));
  } catch (err) {
    formError.value =
      err instanceof Error ? err.message : tr('退回草稿失败。', 'Failed to return draft.');
  } finally {
    busy.value = false;
  }
}

async function confirmCancelRun() {
  if (props.modal?.kind !== 'cancelRun') return;
  busy.value = true;
  try {
    const runId = props.modal.item.id;
    const res = await apiRequest<{
      runs: RunRecord[];
      servers: ServerItem[];
    }>(`/runs/${encodeURIComponent(runId)}/cancel`, { method: 'POST', body: {} });
    store.runs = res.runs;
    store.servers = res.servers;
    emit('close');
    store.notify(tr(`${runId} 已取消`, `${runId} cancelled`));
  } catch (err) {
    formError.value =
      err instanceof Error ? err.message : tr('取消运行失败。', 'Failed to cancel run.');
  } finally {
    busy.value = false;
  }
}

async function submitAddServer() {
  busy.value = true;
  formError.value = '';
  try {
    const res = await apiRequest<{
      server: ServerItem;
      servers: ServerItem[];
      probeTime: string;
    }>('/servers', {
      method: 'POST',
      body: { alias: serverAlias.value.trim(), title: serverTitle.value.trim() },
    });
    store.servers = res.servers;
    store.probeTime = res.probeTime;
    emit('serverCreated', res.server);
    emit('close');
    store.notify(tr('服务器已添加并触发探测', 'Server added and probed'));
  } catch (err) {
    formError.value =
      err instanceof Error ? err.message : tr('添加服务器失败。', 'Failed to add server.');
  } finally {
    busy.value = false;
  }
}

async function submitEditServer() {
  if (props.modal?.kind !== 'serverEdit') return;
  busy.value = true;
  formError.value = '';
  try {
    const alias = props.modal.item.id;
    const res = await apiRequest<{ servers: ServerItem[] }>(
      `/servers/${encodeURIComponent(alias)}`,
      {
        method: 'PUT',
        body: {
          title: serverEditForm.title,
          cpuThreshold: serverEditForm.cpuThreshold,
          gpuThreshold: serverEditForm.gpuThreshold,
        },
      },
    );
    store.servers = res.servers;
    emit('close');
    store.notify(tr('服务器配置已更新', 'Server configuration updated'));
  } catch (err) {
    formError.value =
      err instanceof Error
        ? err.message
        : tr('更新服务器配置失败。', 'Failed to update server settings.');
  } finally {
    busy.value = false;
  }
}

async function submitProbeInterval() {
  busy.value = true;
  formError.value = '';
  try {
    const res = await apiRequest<{ probeInterval: number }>('/servers/probe-interval', {
      method: 'PUT',
      body: { interval: probeIntervalInput.value },
    });
    store.probeInterval = res.probeInterval;
    emit('close');
    store.notify(tr('探测频率已保存', 'Probe interval saved'));
  } catch (err) {
    formError.value =
      err instanceof Error
        ? err.message
        : tr('保存探测频率失败。', 'Failed to save probe interval.');
  } finally {
    busy.value = false;
  }
}

function addCustomTagToWorkspace() {
  const clean = wsForm.customTag.trim();
  if (!clean) return;
  if (!store.tags.includes(clean)) store.tags.push(clean);
  if (!wsForm.tags.includes(clean)) wsForm.tags.push(clean);
  wsForm.customTag = '';
}

async function submitWorkspace() {
  if (props.modal?.kind !== 'workspace') return;
  if (wsForm.customTag.trim()) {
    addCustomTagToWorkspace();
  }
  busy.value = true;
  formError.value = '';
  try {
    const existing = props.modal.item;
    const res = await apiRequest<{
      workspaces: WorkspaceGroup[];
      tags: string[];
    }>(existing ? `/workspaces/${encodeURIComponent(existing.id)}` : '/workspaces', {
      method: existing ? 'PUT' : 'POST',
      body: { name: wsForm.name.trim(), tags: wsForm.tags },
    });
    store.workspaces = res.workspaces;
    store.tags = res.tags;
    emit('close');
    store.notify(
      existing
        ? tr('研究组已更新', 'Research group updated')
        : tr('研究组已创建，可在顶部选择', 'Research group created and ready in top filter'),
    );
  } catch (err) {
    formError.value =
      err instanceof Error
        ? err.message
        : tr('保存研究组失败。', 'Failed to save research group.');
  } finally {
    busy.value = false;
  }
}

async function submitCreateAlgorithm() {
  busy.value = true;
  formError.value = '';
  try {
    const res = await apiRequest<{
      algorithm: AlgorithmItem;
      algorithms: AlgorithmItem[];
      inbox: InboxItem[];
      workspaces: WorkspaceGroup[];
      tags: string[];
    }>('/algorithms', {
      method: 'POST',
      body: {
        id: algoCreateForm.id.trim(),
        name: algoCreateForm.name.trim(),
        description: algoCreateForm.description.trim(),
        lang: algoCreateForm.lang,
        tags: algoCreateForm.tags,
        build: algoCreateForm.lang === 'Python' ? '' : algoCreateForm.build,
        launch: algoCreateForm.launch,
        createStarterDraft: algoCreateForm.createStarterDraft,
      },
    });
    store.algorithms = res.algorithms;
    store.inbox = res.inbox;
    store.workspaces = res.workspaces;
    store.tags = res.tags;
    emit('algoCreated', res.algorithm);
    emit('close');
    store.notify(
      algoCreateForm.createStarterDraft
        ? tr(
            `已登记 ${res.algorithm.name} 并生成初始代码草稿，可前往收件箱归档`,
            `Registered ${res.algorithm.name} with starter draft; head to Review Inbox to archive`,
          )
        : tr(`算法 ${res.algorithm.name} 已登记`, `Algorithm ${res.algorithm.name} registered`),
    );
  } catch (err) {
    formError.value =
      err instanceof Error ? err.message : tr('登记算法失败。', 'Failed to register algorithm.');
  } finally {
    busy.value = false;
  }
}

async function submitProgramConfig() {
  if (props.modal?.kind !== 'program') return;
  busy.value = true;
  formError.value = '';
  try {
    const algoId = props.modal.item.id;
    const res = await apiRequest<{
      algorithm: AlgorithmItem;
      workspaces: WorkspaceGroup[];
      tags: string[];
    }>(`/algorithms/${encodeURIComponent(algoId)}/program`, {
      method: 'PUT',
      body: {
        name: programForm.name,
        description: programForm.description,
        lang: programForm.lang,
        tags: programForm.tags,
        build: programForm.lang === 'Python' ? '' : programForm.build,
        launch: programForm.launch,
      },
    });
    const idx = store.algorithms.findIndex((a) => a.id === algoId);
    if (idx !== -1) store.algorithms[idx] = res.algorithm;
    store.workspaces = res.workspaces;
    store.tags = res.tags;
    emit('close');
    store.notify(tr('程序配置已保存', 'Program configuration saved'));
  } catch (err) {
    formError.value =
      err instanceof Error
        ? err.message
        : tr('保存程序配置失败。', 'Failed to save program configuration.');
  } finally {
    busy.value = false;
  }
}

function insertServerTemplateIntoDataset(alias: string) {
  try {
    const obj = JSON.parse(dsForm.pathsText || '{}');
    if (obj && typeof obj === 'object' && !Array.isArray(obj)) {
      if (!obj[alias]) obj[alias] = `/data/datasets/${dsForm.name.trim().toLowerCase() || 'data'}`;
      dsForm.pathsText = JSON.stringify(obj, null, 2);
    }
  } catch {
    dsForm.pathsText = JSON.stringify({ [alias]: '/data/datasets/data' }, null, 2);
  }
}

async function submitDataset() {
  if (props.modal?.kind !== 'datasetEdit') return;
  busy.value = true;
  formError.value = '';
  let parsedPaths: Record<string, string>;
  try {
    parsedPaths = JSON.parse(dsForm.pathsText || '{}');
  } catch {
    formError.value = tr('服务器路径的 JSON 语法无效。', 'Invalid JSON syntax in server paths.');
    busy.value = false;
    return;
  }

  try {
    const existing = props.modal.item;
    const res = await apiRequest<{
      datasets: DatasetItem[];
      workspaces: WorkspaceGroup[];
      tags: string[];
    }>(existing ? `/datasets/${encodeURIComponent(existing.id)}` : '/datasets', {
      method: existing ? 'PUT' : 'POST',
      body: {
        name: dsForm.name,
        type: dsForm.type,
        size: dsForm.size,
        tags: dsForm.tags,
        desc: dsForm.desc,
        tree: dsForm.tree,
        loading: dsForm.loading,
        paths: parsedPaths,
      },
    });
    store.datasets = res.datasets;
    store.workspaces = res.workspaces;
    store.tags = res.tags;
    emit('close');
    store.notify(
      existing ? tr('数据集已更新', 'Dataset updated') : tr('数据集已登记', 'Dataset registered'),
    );
  } catch (err) {
    formError.value =
      err instanceof Error ? err.message : tr('保存数据集失败。', 'Failed to save dataset.');
  } finally {
    busy.value = false;
  }
}

async function submitReport() {
  busy.value = true;
  formError.value = '';
  try {
    const res = await apiRequest<{
      report: ReportItem;
      reports: ReportItem[];
      workspaces: WorkspaceGroup[];
      tags: string[];
    }>('/reports', {
      method: 'POST',
      body: {
        name: reportForm.name,
        filename: reportForm.filename,
        tags: reportForm.tags,
        runs: reportForm.runs,
        body: reportForm.body,
      },
    });
    store.reports = res.reports;
    store.workspaces = res.workspaces;
    store.tags = res.tags;
    emit('close');
    emit('navigate', `reports/${encodeURIComponent(res.report.path)}`);
    store.notify(tr('实验报告已归档', 'Experiment report archived'));
  } catch (err) {
    formError.value =
      err instanceof Error ? err.message : tr('保存报告失败。', 'Failed to save report.');
  } finally {
    busy.value = false;
  }
}

const deleteDescription = computed(() => {
  if (props.modal?.kind !== 'confirmDelete') return '';
  const p = props.modal.payload;
  switch (p.target) {
    case 'workspace':
      return tr(
        `确定删除研究组「${p.item.name}」？这不会删除算法或数据集物理文件。`,
        `Delete research group "${p.item.name}"? Physical algorithm and dataset files will not be deleted.`,
      );
    case 'server':
      return tr(
        `确定移除服务器「${p.item.id}」及其保存的基准测试数据？`,
        `Remove server "${p.item.id}" and its saved benchmark records?`,
      );
    case 'algorithm':
      return tr(
        `确定删除算法「${p.item.name}」及其在工作区 algos/${p.item.id}/ 下的全部草稿与历史版本？`,
        `Delete algorithm "${p.item.name}" along with all drafts and archived versions under algos/${p.item.id}/?`,
      );
    case 'dataset':
      return tr(
        `确定删除数据集「${p.item.name}」及其在工作区 datasets/${p.item.id}/ 下的登记文件？`,
        `Delete dataset "${p.item.name}" and its registry files under datasets/${p.item.id}/?`,
      );
    case 'run':
      return tr(
        `确定删除运行记录「${p.item.id}」及其在 runs/${p.item.id}/ 下的本地归档产物？`,
        `Delete run record "${p.item.id}" and its local output archive under runs/${p.item.id}/?`,
      );
    case 'report':
      return tr(
        `确定删除实验报告「${p.item.name}」(${p.item.path})？`,
        `Delete experiment report "${p.item.name}" (${p.item.path})?`,
      );
  }
});

async function executeConfirmDelete() {
  if (props.modal?.kind !== 'confirmDelete') return;
  const p = props.modal.payload;
  busy.value = true;
  formError.value = '';
  try {
    if (p.target === 'workspace') {
      const res = await apiRequest<{
        workspaces: WorkspaceGroup[];
        activeGroup: string;
        tags: string[];
      }>(`/workspaces/${encodeURIComponent(p.item.id)}`, { method: 'DELETE' });
      store.workspaces = res.workspaces;
      store.activeGroup = res.activeGroup;
      store.tags = res.tags;
      emit('close');
      store.notify(tr('研究组已删除', 'Research group deleted'));
    } else if (p.target === 'server') {
      const res = await apiRequest<{
        servers: ServerItem[];
        datasets: DatasetItem[];
      }>(`/servers/${encodeURIComponent(p.item.id)}`, { method: 'DELETE' });
      store.servers = res.servers;
      store.datasets = res.datasets;
      emit('close');
      store.notify(tr(`服务器 ${p.item.id} 已移除`, `Server ${p.item.id} removed`));
    } else if (p.target === 'algorithm') {
      const res = await apiRequest<{
        algorithms: AlgorithmItem[];
        inbox: InboxItem[];
        workspaces: WorkspaceGroup[];
        tags: string[];
      }>(`/algorithms/${encodeURIComponent(p.item.id)}`, { method: 'DELETE' });
      store.algorithms = res.algorithms;
      store.inbox = res.inbox;
      store.workspaces = res.workspaces;
      store.tags = res.tags;
      emit('close');
      emit('navigate', 'algorithms');
      store.notify(tr(`算法 ${p.item.name} 已删除`, `Algorithm ${p.item.name} deleted`));
    } else if (p.target === 'dataset') {
      const res = await apiRequest<{
        datasets: DatasetItem[];
        workspaces: WorkspaceGroup[];
        tags: string[];
      }>(`/datasets/${encodeURIComponent(p.item.id)}`, { method: 'DELETE' });
      store.datasets = res.datasets;
      store.workspaces = res.workspaces;
      store.tags = res.tags;
      emit('close');
      emit('navigate', 'datasets');
      store.notify(tr(`数据集 ${p.item.name} 已删除`, `Dataset ${p.item.name} deleted`));
    } else if (p.target === 'run') {
      const res = await apiRequest<{ runs: RunRecord[] }>(
        `/runs/${encodeURIComponent(p.item.id)}`,
        { method: 'DELETE' },
      );
      store.runs = res.runs;
      emit('close');
      store.notify(tr(`运行记录 ${p.item.id} 已删除`, `Run record ${p.item.id} deleted`));
    } else if (p.target === 'report') {
      const res = await apiRequest<{
        reports: ReportItem[];
        workspaces: WorkspaceGroup[];
        tags: string[];
      }>('/reports', {
        method: 'DELETE',
        query: { path: p.item.path },
      });
      store.reports = res.reports;
      store.workspaces = res.workspaces;
      store.tags = res.tags;
      emit('close');
      emit('navigate', 'reports');
      store.notify(tr('报告已删除', 'Report deleted'));
    }
  } catch (err) {
    formError.value =
      err instanceof Error ? err.message : tr('删除操作失败。', 'Deletion failed.');
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <ModalFrame
    v-if="modal"
    :key="modal.kind"
    :title="dialogTitle"
    :wide="['task', 'prepare', 'algoCreate', 'reportEdit', 'tourLauncher'].includes(modal.kind)"
    @close="emit('close')"
  >
    <!-- 演示沙箱与聚光灯导览启动器 -->
    <template v-if="modal.kind === 'tourLauncher'">
      <p class="modal-description">
        {{ tr('当前工作区：', 'Active workspace: ') }}<code>{{ store.workspaceLabel }}</code>
        ({{
          store.isDemo
            ? tr('独立模拟沙箱，不修改正式环境', 'Isolated demo sandbox, zero impact on production')
            : tr('正式环境，无内置模拟数据', 'Production workspace, zero built-in mock data')
        }}).
        {{
          tr(
            '选择任一导览剧本即可启动聚光灯交互式指引：',
            'Select a scenario below to launch an interactive Spotlight Tour:',
          )
        }}
      </p>
      <div class="scenario-list">
        <button
          v-for="sc in tour.scenarios"
          :key="sc.id"
          type="button"
          class="scenario-card"
          @click="launchScenario(sc.id)"
        >
          <div class="scenario-card-head">
            <strong>{{ sc.name }}</strong>
            <span class="mini-tag">
              {{
                tr(
                  `${sc.steps.length} 步 · ${sc.requiresDemo ? '演示沙箱' : '正式工作区'}`,
                  `${sc.steps.length} steps · ${sc.requiresDemo ? 'Demo Sandbox' : 'Production'}`,
                )
              }}
            </span>
          </div>
          <p>{{ sc.summary }}</p>
        </button>
      </div>
      <div class="modal-actions">
        <TButton variant="outline" @click="emit('close')">{{ tr('关闭', 'Close') }}</TButton>
        <TButton
          v-if="!store.isDemo"
          variant="outline"
          theme="primary"
          :loading="busy"
          @click="enterDemoOnly"
        >{{ tr('仅切入演示数据沙箱', 'Enter Demo Sandbox Only') }}</TButton>
        <template v-else>
          <TButton
            variant="outline"
            :loading="store.switchingEnv"
            @click="store.resetDemoSandbox()"
          >{{ tr('重置演示数据', 'Reset Demo Data') }}</TButton>
          <TButton theme="primary" :loading="busy" @click="exitDemoOnly">
            {{ tr('退出沙箱回到正式环境', 'Exit Sandbox to Production') }}
          </TButton>
        </template>
      </div>
    </template>

    <!-- 通用删除确认 -->
    <template v-else-if="modal.kind === 'confirmDelete'">
      <p class="modal-description">{{ deleteDescription }}</p>
      <p v-if="formError" class="error-message" role="alert">{{ formError }}</p>
      <div class="modal-actions">
        <TButton variant="outline" @click="emit('close')">{{ tr('取消', 'Cancel') }}</TButton>
        <TButton theme="danger" :loading="busy" @click="executeConfirmDelete">
          {{ tr('确认删除', 'Delete') }}
        </TButton>
      </div>
    </template>

    <!-- 退回草稿 -->
    <template v-else-if="modal.kind === 'reject'">
      <p class="modal-description">
        {{
          tr(
            `退回「${modal.item.title}」，从待审阅列表移除（该目录快照再次发生文件修改后会自动重新入箱）。`,
            `Return "${modal.item.title}" and hide it from the Review Inbox (it will reappear automatically if files change again).`,
          )
        }}
      </p>
      <p v-if="formError" class="error-message" role="alert">{{ formError }}</p>
      <div class="modal-actions">
        <TButton variant="outline" @click="emit('close')">{{ tr('取消', 'Cancel') }}</TButton>
        <TButton theme="danger" :loading="busy" @click="confirmRejectDraft">
          {{ tr('确认退回', 'Confirm Return') }}
        </TButton>
      </div>
    </template>

    <!-- 运行模式控制 -->
    <template v-else-if="modal.kind === 'mode'">
      <p class="modal-description">
        <template v-if="!isEn">
          当前为 <strong>{{ store.mode.active ? '自主探索模式' : '审阅模式' }}</strong>。自主模式从
          <code>tasks/auto_inbox/</code> 接收任务，校验白名单后可自动冻结草稿版本并排队执行。
        </template>
        <template v-else>
          Current mode:
          <strong>{{ store.mode.active ? 'Autonomous Exploration Mode' : 'Review Mode' }}</strong>.
          Autonomous mode consumes <code>tasks/auto_inbox/</code>, validates whitelists, freezes
          auto versions, and enqueues runs automatically.
        </template>
      </p>
      <form class="form-stack" @submit.prevent="submitEnableMode">
        <div class="form-grid">
          <label>
            {{ tr('最大自动提交次数', 'Max Auto-Submissions') }}
            <input
              v-model.number="modeForm.limit"
              type="number"
              min="1"
              :disabled="store.mode.active"
              required
            />
          </label>
          <label>
            {{ tr('单任务超时上限（分钟）', 'Per-Task Timeout Limit (min)') }}
            <input
              v-model.number="modeForm.timeout"
              type="number"
              min="1"
              :disabled="store.mode.active"
              required
            />
          </label>
        </div>

        <fieldset class="whitelist">
          <legend>{{ tr('允许使用的服务器与资源', 'Allowed Servers & Hardware Whitelist') }}</legend>
          <p v-if="!modeServers.length" class="subtle">
            {{
              tr(
                '当前没有在线服务器，请先在「服务器管理」添加并探测在线节点。',
                'No online servers found. Add and probe an online host under "Servers" first.',
              )
            }}
          </p>
          <div v-for="srv in modeServers" :key="srv.id" class="whitelist-row">
            <div class="whitelist-server-line">
              <label>
                <input
                  v-model="modeForm.allowed"
                  type="checkbox"
                  :value="srv.id"
                  :disabled="store.mode.active"
                />
                <code>{{ srv.id }}</code>
              </label>
              <div class="whitelist-bulk-checks">
                <label v-for="res in srv.resources" :key="res.kind">
                  <input
                    type="checkbox"
                    :aria-label="tr(`${srv.id} 全选 ${res.label}`, `${srv.id} select all ${res.label}`)"
                    :checked="res.all"
                    :indeterminate.prop="res.partial"
                    :disabled="store.mode.active || !res.keys.length"
                    @change="
                      toggleBulkModeResource(
                        srv.id,
                        res,
                        ($event.target as HTMLInputElement).checked,
                      )
                    "
                  />
                  {{ tr(`全选 ${res.label}`, `All ${res.label}`) }}
                </label>
              </div>
            </div>

            <SmoothFold :open="srv.allowed">
              <template v-for="res in srv.resources" :key="res.kind">
                <div
                  v-if="res.keys.length"
                  class="resource-checks"
                  role="group"
                  :aria-label="tr(`${srv.id} ${res.label} 白名单`, `${srv.id} ${res.label} whitelist`)"
                >
                  <label v-for="(key, idx) in res.keys" :key="key">
                    <input
                      v-model="modeForm[res.kind]"
                      type="checkbox"
                      :value="key"
                      :disabled="store.mode.active"
                    />
                    {{ res.label }} {{ idx }}
                  </label>
                </div>
              </template>
            </SmoothFold>
          </div>
        </fieldset>

        <template v-if="store.mode.active">
          <div class="info-box">
            <LabIcon name="bolt" />
            {{
              tr(
                `已自动提交 ${store.mode.submitted} / ${store.mode.limit} 次 · 监听 `,
                `Auto-submitted ${store.mode.submitted} / ${store.mode.limit} · Watching `,
              )
            }}
            <code>{{ store.workspaceLabel }}tasks/auto_inbox/</code>
          </div>
          <label v-if="store.isDemo">
            {{ tr('演示沙箱熔断与入队演练', 'Demo Sandbox Circuit-Breaker Drill') }}
            <select v-model="autoScenario">
              <option value="normal">{{ tr('接收有效任务', 'Receive Valid Task') }}</option>
              <option value="timeout">{{ tr('单任务超时', 'Single-Task Timeout') }}</option>
              <option value="blocked">{{ tr('请求白名单外资源', 'Out-of-Whitelist Resource Request') }}</option>
            </select>
          </label>
        </template>

        <p v-if="formError" class="error-message" role="alert">{{ formError }}</p>

        <div class="modal-actions">
          <TButton variant="outline" @click="emit('close')">{{ tr('关闭', 'Close') }}</TButton>
          <template v-if="store.mode.active">
            <TButton
              v-if="store.isDemo"
              variant="outline"
              theme="primary"
              :loading="busy"
              @click="triggerSimulateAuto"
            >{{ tr('模拟接收任务', 'Simulate Task Intake') }}</TButton>
            <TButton theme="primary" :loading="busy" @click="switchToReviewMode">
              {{ tr('切回审阅模式', 'Switch to Review Mode') }}
            </TButton>
          </template>
          <TButton
            v-else
            theme="primary"
            type="submit"
            :disabled="!modeServers.length"
            :loading="busy"
          >{{ tr('开启自主探索', 'Enable Autonomous Mode') }}</TButton>
        </div>
      </form>
    </template>

    <!-- 任务 JSON 编辑器 -->
    <template v-else-if="modal.kind === 'task'">
      <form class="form-stack" @submit.prevent="submitTaskToQueue">
        <label>
          {{ tr('任务 JSON', 'Task JSON') }}
          <TaskJsonEditor
            :model-value="taskJson"
            @update:model-value="
              taskJson = $event;
              taskFeedback = '';
            "
          />
        </label>
        <p class="subtle">
          <template v-if="!isEn">
            单个对象提交一次运行，数组逐项提交。每次运行的 <code>dataset_name</code> 是单个名称。
            <code>numa_count</code> 指定独占节点数，可用 <code>numa_ids</code> 指定同样数量的节点编号。
          </template>
          <template v-else>
            A single object submits one run; an array submits a batch sweep.
            <code>dataset_name</code> specifies one dataset per run; <code>numa_count</code> sets
            exclusive NUMA nodes (0 = shared CPU), optionally pinned via <code>numa_ids</code>.
          </template>
        </p>
        <p
          v-if="taskFeedback"
          :class="taskValid ? 'success-message' : 'error-message'"
          role="status"
        >{{ taskFeedback }}</p>
        <div class="modal-actions">
          <TButton variant="outline" @click="emit('close')">{{ tr('取消', 'Cancel') }}</TButton>
          <TButton variant="outline" @click="formatTaskJson">
            {{ tr('格式化 JSON', 'Format JSON') }}
          </TButton>
          <TButton variant="outline" :loading="busy" @click="validateTaskJson">
            {{ tr('校验 JSON', 'Validate JSON') }}
          </TButton>
          <TButton theme="primary" type="submit" :loading="busy">
            {{ tr('提交到队列', 'Submit to Queue') }}
          </TButton>
        </div>
      </form>
    </template>

    <!-- 准备更新或初始草稿指引 -->
    <template v-else-if="modal.kind === 'prepare'">
      <div class="folder-instructions">
        <p class="modal-description">
          {{
            modal.item.parent
              ? tr(
                  '在 drafts/ 下新建工作目录，把基线代码复制进去修改。保存文件后，系统会自动扫描并进入待审阅收件箱。',
                  'Create a new folder under drafts/ and copy the baseline source files there to edit. Saved files are scanned into the Review Inbox automatically.',
                )
              : tr(
                  '此算法尚无归档版本。请在 drafts/ 下新建子目录放入初始代码文件，保存后到收件箱选择「无前驱（初始基线）」归档。',
                  'This algorithm has no archived versions yet. Place your initial source files in a subfolder under drafts/, then archive them in the Inbox as "No Parent (Initial Baseline)".',
                )
          }}
        </p>
        <dl>
          <div v-if="modal.item.parent">
            <dt>{{ tr('复制来源', 'Copy From') }}</dt>
            <dd>
              <code>{{ store.workspaceLabel }}{{ modal.item.algorithm.path }}versions/{{ modal.item.parent.id }}/</code>
            </dd>
          </div>
          <div>
            <dt>{{ tr('草稿目录', 'Draft Folder') }}</dt>
            <dd>
              <code>{{ store.workspaceLabel }}{{ modal.item.algorithm.path }}drafts/{{ tr('<草稿目录>', '<draft_folder>') }}/</code>
            </dd>
          </div>
        </dl>
        <p class="subtle">
          <template v-if="!isEn">
            提交说明可在页面填写，也可提前写在草稿目录下的 <code>commit.md</code>。
          </template>
          <template v-else>
            You can write commit notes in the web form or pre-populate <code>commit.md</code> inside the draft folder.
          </template>
        </p>
        <div class="modal-actions">
          <TButton variant="outline" @click="emit('close')">{{ tr('关闭', 'Close') }}</TButton>
          <TButton
            theme="primary"
            @click="
              emit('close');
              emit('navigate', 'inbox');
            "
          >{{ tr('打开收件箱', 'Open Inbox') }}</TButton>
        </div>
      </div>
    </template>

    <!-- 新增服务器 -->
    <template v-else-if="modal.kind === 'serverConfig'">
      <form class="form-stack" @submit.prevent="submitAddServer">
        <p class="modal-description">
          <template v-if="!isEn">使用本机 <code>~/.ssh/config</code> 中的 Host 别名。</template>
          <template v-else>Use a Host alias configured in your local <code>~/.ssh/config</code>.</template>
        </p>
        <label>
          {{ tr('SSH Host 别名', 'SSH Host Alias') }}
          <input
            v-model.trim="serverAlias"
            :placeholder="tr('例如 gpu-h100-05', 'e.g. gpu-h100-05')"
            required
          />
        </label>
        <label>
          {{ tr('节点说明（选填）', 'Node Description (optional)') }}
          <input
            v-model.trim="serverTitle"
            :placeholder="tr('例如 8×H100 主力训练节点', 'e.g. 8×H100 primary compute node')"
          />
        </label>
        <p v-if="formError" class="error-message" role="alert">{{ formError }}</p>
        <div class="modal-actions">
          <TButton variant="outline" @click="emit('close')">{{ tr('取消', 'Cancel') }}</TButton>
          <TButton theme="primary" type="submit" :loading="busy">
            {{ tr('添加服务器', 'Add Server') }}
          </TButton>
        </div>
      </form>
    </template>

    <!-- 编辑服务器阈值与备注 -->
    <template v-else-if="modal.kind === 'serverEdit'">
      <form class="form-stack" @submit.prevent="submitEditServer">
        <label>
          {{ tr('节点说明', 'Node Description') }}
          <input v-model.trim="serverEditForm.title" required />
        </label>
        <div class="form-grid">
          <label>
            {{ tr('NUMA 空闲 CPU 阈值 (%)', 'NUMA Idle CPU Threshold (%)') }}
            <input
              v-model.number="serverEditForm.cpuThreshold"
              type="number"
              min="1"
              max="100"
              required
            />
          </label>
          <label>
            {{ tr('GPU 空闲利用率阈值 (%)', 'GPU Idle Utilization Threshold (%)') }}
            <input
              v-model.number="serverEditForm.gpuThreshold"
              type="number"
              min="1"
              max="100"
              required
            />
          </label>
        </div>
        <p class="subtle">
          {{
            tr(
              '低于阈值的无占用设备才会被调度器视为可分配空闲资源。',
              'Only unoccupied devices below these live utilization thresholds are treated as schedulable.',
            )
          }}
        </p>
        <p v-if="formError" class="error-message" role="alert">{{ formError }}</p>
        <div class="modal-actions">
          <TButton variant="outline" @click="emit('close')">{{ tr('取消', 'Cancel') }}</TButton>
          <TButton theme="primary" type="submit" :loading="busy">
            {{ tr('保存设置', 'Save Settings') }}
          </TButton>
        </div>
      </form>
    </template>

    <!-- 修改探测频率 -->
    <template v-else-if="modal.kind === 'probeConfig'">
      <form class="form-stack" @submit.prevent="submitProbeInterval">
        <label>
          {{ tr('探测周期（秒）', 'Probe Interval (seconds)') }}
          <input v-model.number="probeIntervalInput" type="number" min="5" required />
        </label>
        <p v-if="formError" class="error-message" role="alert">{{ formError }}</p>
        <div class="modal-actions">
          <TButton variant="outline" @click="emit('close')">{{ tr('取消', 'Cancel') }}</TButton>
          <TButton theme="primary" type="submit" :loading="busy">
            {{ tr('保存频率', 'Save Interval') }}
          </TButton>
        </div>
      </form>
    </template>

    <!-- 确认取消运行/排队 -->
    <template v-else-if="modal.kind === 'cancelRun'">
      <p class="modal-description">
        <template v-if="!isEn">
          确定取消 <strong class="mono">{{ modal.item.id }}</strong> 的{{
            modal.item.state === '运行中'
              ? '运行？远端进程组确认退出后已分配资源将被释放。'
              : '排队？此任务将移出待调度列表。'
          }}
        </template>
        <template v-else>
          Cancel <strong class="mono">{{ modal.item.id }}</strong>?
          {{
            modal.item.state === '运行中'
              ? 'The remote process group will be terminated and resources released once exit is confirmed.'
              : 'This task will be removed from the pending queue.'
          }}
        </template>
      </p>
      <p v-if="formError" class="error-message" role="alert">{{ formError }}</p>
      <div class="modal-actions">
        <TButton variant="outline" @click="emit('close')">
          {{ tr('保留任务', 'Keep Task') }}
        </TButton>
        <TButton theme="danger" :loading="busy" @click="confirmCancelRun">
          {{ tr('确认取消', 'Confirm Cancel') }}
        </TButton>
      </div>
    </template>

    <!-- 新建/编辑研究组 -->
    <template v-else-if="modal.kind === 'workspace'">
      <form class="form-stack" @submit.prevent="submitWorkspace">
        <label>
          {{ tr('研究组名称', 'Research Group Name') }}
          <input
            v-model.trim="wsForm.name"
            :placeholder="tr('例如 向量近似检索', 'e.g. Vector ANN Search')"
            required
          />
        </label>
        <fieldset class="whitelist">
          <legend>{{ tr('必需标签', 'Required Tags') }}</legend>
          <div v-if="store.tags.length" class="workspace-tag-picker">
            <label v-for="tag in store.tags" :key="tag">
              <input v-model="wsForm.tags" type="checkbox" :value="tag" />
              {{ tag }}
            </label>
          </div>
          <p v-else class="subtle">
            {{
              tr(
                '当前尚无历史标签，请在下方输入并添加新标签。',
                'No existing tags yet. Type a new tag below and click Add Tag.',
              )
            }}
          </p>
          <div class="button-row" style="margin-top: 6px">
            <input
              v-model.trim="wsForm.customTag"
              :placeholder="tr('输入新标签名称后点击添加', 'Enter a new tag name')"
              style="max-width: 220px"
              @keydown.enter.prevent="addCustomTagToWorkspace"
            />
            <TButton size="small" variant="outline" @click="addCustomTagToWorkspace">
              {{ tr('添加标签', 'Add Tag') }}
            </TButton>
          </div>
        </fieldset>
        <p class="subtle">
          {{
            tr(
              '仅显示同时包含所选全部标签的算法和数据集。',
              'Only algorithms and datasets containing all selected tags will be shown.',
            )
          }}
        </p>
        <p v-if="formError" class="error-message" role="alert">{{ formError }}</p>
        <div class="modal-actions">
          <TButton variant="outline" @click="emit('close')">{{ tr('取消', 'Cancel') }}</TButton>
          <TButton theme="primary" type="submit" :loading="busy">
            {{ tr('保存研究组', 'Save Group') }}
          </TButton>
        </div>
      </form>
    </template>

    <!-- 登记新算法 -->
    <template v-else-if="modal.kind === 'algoCreate'">
      <form class="form-stack" @submit.prevent="submitCreateAlgorithm">
        <div class="form-grid">
          <label>
            {{ tr('算法名称', 'Algorithm Name') }}
            <input
              v-model.trim="algoCreateForm.name"
              :placeholder="tr('例如 Vector HNSW', 'e.g. Vector HNSW')"
              required
            />
          </label>
          <label>
            {{ tr('目录标识（选填）', 'Directory Slug (optional)') }}
            <input
              v-model.trim="algoCreateForm.id"
              :placeholder="tr('例如 vector-hnsw（留空自动生成）', 'e.g. vector-hnsw (auto-generated if empty)')"
            />
          </label>
          <label>
            {{ tr('运行语言', 'Language') }}
            <select v-model="algoCreateForm.lang">
              <option value="Python">Python</option>
              <option value="C++">C++</option>
            </select>
          </label>
          <label>
            {{ tr('研究组标签（逗号分隔）', 'Group Tags (comma-separated)') }}
            <input
              v-model="algoCreateForm.tags"
              :placeholder="tr('例如 向量检索, 可复现基准', 'e.g. vector-search, benchmark')"
            />
          </label>
        </div>
        <label>
          {{ tr('用途与实验说明', 'Description') }}
          <textarea
            v-model.trim="algoCreateForm.description"
            rows="2"
            :placeholder="tr('简述算法研究目标与观测指标。', 'Briefly describe research goals and target metrics.')"
          />
        </label>
        <label v-if="algoCreateForm.lang === 'C++'">
          {{ tr('编译命令', 'Build Command') }}
          <input v-model="algoCreateForm.build" required />
        </label>
        <label>
          {{ tr('启动模板', 'Launch Template') }}
          <input v-model="algoCreateForm.launch" required />
        </label>
        <p class="subtle">
          <template v-if="!isEn">
            模板必须包含 <code>{config_path}</code> 和 <code>{output_path}</code>。
          </template>
          <template v-else>
            Must include both <code>{config_path}</code> and <code>{output_path}</code> placeholders.
          </template>
        </p>
        <label style="display: flex; align-items: center; gap: 6px; font-weight: 450">
          <input v-model="algoCreateForm.createStarterDraft" type="checkbox" />
          <span v-if="!isEn">
            同时在 <code>drafts/initial/</code> 生成可运行的初始代码草稿骨架（推荐新项目勾选）
          </span>
          <span v-else>
            Generate a runnable starter code draft in <code>drafts/initial/</code> (recommended)
          </span>
        </label>
        <p v-if="formError" class="error-message" role="alert">{{ formError }}</p>
        <div class="modal-actions">
          <TButton variant="outline" @click="emit('close')">{{ tr('取消', 'Cancel') }}</TButton>
          <TButton theme="primary" type="submit" :loading="busy">
            {{ tr('登记算法', 'Register Algorithm') }}
          </TButton>
        </div>
      </form>
    </template>

    <!-- 算法程序配置 -->
    <template v-else-if="modal.kind === 'program'">
      <form class="form-stack" @submit.prevent="submitProgramConfig">
        <p class="modal-description"><code>{{ modal.item.path }}algo.json</code></p>
        <div class="form-grid">
          <label>
            {{ tr('算法名称', 'Algorithm Name') }}
            <input v-model.trim="programForm.name" required />
          </label>
          <label>
            {{ tr('运行语言', 'Language') }}
            <select v-model="programForm.lang">
              <option value="C++">C++</option>
              <option value="Python">Python</option>
            </select>
          </label>
        </div>
        <label>
          {{ tr('算法说明', 'Description') }}
          <textarea v-model.trim="programForm.description" rows="2" />
        </label>
        <label>
          {{ tr('研究组标签（逗号分隔）', 'Group Tags (comma-separated)') }}
          <input v-model="programForm.tags" />
        </label>
        <label v-if="programForm.lang === 'C++'">
          {{ tr('编译命令', 'Build Command') }}
          <input v-model="programForm.build" required />
        </label>
        <label>
          {{ tr('启动模板', 'Launch Template') }}
          <input v-model="programForm.launch" required />
        </label>
        <p class="subtle">
          <template v-if="!isEn">
            模板必须包含 <code>{config_path}</code> 和 <code>{output_path}</code>。
          </template>
          <template v-else>
            Must include both <code>{config_path}</code> and <code>{output_path}</code> placeholders.
          </template>
        </p>
        <p v-if="formError" class="error-message" role="alert">{{ formError }}</p>
        <div class="modal-actions">
          <TButton variant="outline" @click="emit('close')">{{ tr('取消', 'Cancel') }}</TButton>
          <TButton theme="primary" type="submit" :loading="busy">
            {{ tr('保存配置', 'Save Configuration') }}
          </TButton>
        </div>
      </form>
    </template>

    <!-- 登记/编辑数据集 -->
    <template v-else-if="modal.kind === 'datasetEdit'">
      <form class="form-stack" @submit.prevent="submitDataset">
        <div class="form-grid">
          <label>
            {{ tr('数据集名称', 'Dataset Name') }}
            <input v-model.trim="dsForm.name" required />
          </label>
          <label>
            {{ tr('数据类型', 'Data Type') }}
            <input
              v-model.trim="dsForm.type"
              :placeholder="tr('例如 向量特征', 'e.g. Dense Vectors')"
              required
            />
          </label>
          <label>
            {{ tr('数据大小', 'Dataset Size') }}
            <input
              v-model.trim="dsForm.size"
              :placeholder="tr('例如 512 MB', 'e.g. 512 MB')"
              required
            />
          </label>
          <label>
            {{ tr('研究组标签（逗号分隔）', 'Group Tags (comma-separated)') }}
            <input v-model="dsForm.tags" />
          </label>
        </div>
        <label>
          {{ tr('构造背景', 'Background & Description') }}
          <textarea v-model.trim="dsForm.desc" rows="2" required />
        </label>
        <label>
          {{ tr('目录结构', 'Directory Structure') }}
          <textarea
            v-model.trim="dsForm.tree"
            rows="4"
            spellcheck="false"
            placeholder="base.fvecs&#10;queries/q1.fvecs&#10;cache/"
            required
          />
        </label>
        <p class="subtle">
          <template v-if="!isEn">
            每行填一个相对路径，如 <code>queries/01/1a.sql</code>。空文件夹用末尾带
            <code>/</code> 的路径表示。
          </template>
          <template v-else>
            One relative path per line (e.g. <code>queries/01/1a.sql</code>). End empty folders with
            a trailing <code>/</code>.
          </template>
        </p>
        <label>
          {{ tr('读取流程', 'Loading Guide') }}
          <textarea v-model.trim="dsForm.loading" rows="2" required />
        </label>
        <label>
          <span v-if="!isEn">服务器路径映射（JSON，可先填 <code>{}</code> 后续补充）</span>
          <span v-else>Server Mount Paths (JSON; use <code>{}</code> if adding hosts later)</span>
          <textarea v-model="dsForm.pathsText" rows="3" spellcheck="false" />
        </label>
        <div v-if="store.servers.length" class="button-row wrap">
          <span class="subtle">{{ tr('快速填入已登记服务器：', 'Quick-insert registered host:') }}</span>
          <button
            v-for="srv in store.servers"
            :key="srv.id"
            type="button"
            class="text-button mono"
            @click="insertServerTemplateIntoDataset(srv.id)"
          >+ {{ srv.id }}</button>
        </div>
        <p v-if="formError" class="error-message" role="alert">{{ formError }}</p>
        <div class="modal-actions">
          <TButton variant="outline" @click="emit('close')">{{ tr('取消', 'Cancel') }}</TButton>
          <TButton theme="primary" type="submit" :loading="busy">
            {{ tr('保存数据集', 'Save Dataset') }}
          </TButton>
        </div>
      </form>
    </template>

    <!-- 撰写实验报告 -->
    <template v-else-if="modal.kind === 'reportEdit'">
      <form class="form-stack" @submit.prevent="submitReport">
        <div class="form-grid">
          <label>
            {{ tr('报告标题', 'Report Title') }}
            <input
              v-model.trim="reportForm.name"
              :placeholder="tr('例如 SIFT1M 预取优化评估', 'e.g. SIFT1M Prefetch Evaluation')"
              required
            />
          </label>
          <label>
            {{ tr('文件名标识（选填）', 'Filename Slug (optional)') }}
            <input
              v-model.trim="reportForm.filename"
              :placeholder="tr('例如 sift1m-eval（自动存至 reports/）', 'e.g. sift1m-eval (saved under reports/)')"
            />
          </label>
        </div>
        <label>
          {{ tr('研究组标签（逗号分隔）', 'Group Tags (comma-separated)') }}
          <input v-model="reportForm.tags" />
        </label>
        <fieldset v-if="store.runs.length" class="whitelist">
          <legend>{{ tr('关联实验运行记录（选填）', 'Linked Experiment Runs (optional)') }}</legend>
          <div class="workspace-tag-picker">
            <label v-for="r in store.runs.slice(0, 24)" :key="r.id">
              <input v-model="reportForm.runs" type="checkbox" :value="r.id" />
              <code>{{ r.id }}</code>
            </label>
          </div>
        </fieldset>
        <label>
          {{ tr('Markdown 正文', 'Markdown Body') }}
          <textarea v-model="reportForm.body" rows="8" required />
        </label>
        <p v-if="formError" class="error-message" role="alert">{{ formError }}</p>
        <div class="modal-actions">
          <TButton variant="outline" @click="emit('close')">{{ tr('取消', 'Cancel') }}</TButton>
          <TButton theme="primary" type="submit" :loading="busy">
            {{ tr('保存并归档报告', 'Save & Archive Report') }}
          </TButton>
        </div>
      </form>
    </template>

    <!-- 工作区协议速查 -->
    <template v-else-if="modal.kind === 'protocol'">
      <p class="modal-description">
        {{
          tr(
            '外部 AI 通过本地工作区文件交换草稿、任务、结果和报告。审阅模式下，版本归档与任务入队由用户在界面确认。',
            'External AI agents exchange drafts, tasks, outputs, and reports via local workspace files. In Review Mode, archiving and queue submission require human confirmation.',
          )
        }}
        <a
          class="text-button"
          :href="protocolHref"
          target="_blank"
          rel="noopener"
        >
          {{ isEn ? 'View AGENT_PROTOCOL.en.md' : '查看 AGENT_PROTOCOL.md' }}
        </a>
      </p>
      <div class="protocol-tree">
        <div v-for="[path, desc] in protocolEntries" :key="path">
          <LabIcon :name="path.endsWith('/') ? 'folder' : 'file-text'" />
          <code>{{ path }}</code>
          <span>{{ desc }}</span>
        </div>
      </div>
    </template>
  </ModalFrame>
</template>
