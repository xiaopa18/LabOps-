<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue';
import { Button as TButton } from 'tdesign-vue-next';
import { apiRequest } from '@/api/client';
import LabIcon from './LabIcon.vue';
import ModalFrame from './ModalFrame.vue';
import SmoothFold from './SmoothFold.vue';
import TaskJsonEditor from './TaskJsonEditor.vue';
import { useLabOpsStore } from '@/stores/labops';
import type {
  AlgorithmItem,
  AlgorithmVersion,
  DatasetItem,
  InboxItem,
  ModeState,
  RunRecord,
  ServerItem,
  WorkspaceGroup,
} from '@/types/labops';

export type ModalState =
  | { kind: 'mode' }
  | { kind: 'task'; item?: InboxItem }
  | { kind: 'reject'; item: InboxItem }
  | { kind: 'cancelRun'; item: RunRecord }
  | { kind: 'serverConfig' }
  | { kind: 'probeConfig' }
  | { kind: 'workspace'; item?: WorkspaceGroup }
  | { kind: 'program'; item: AlgorithmItem }
  | { kind: 'prepare'; item: { algorithm: AlgorithmItem; parent: AlgorithmVersion } }
  | { kind: 'datasetEdit'; item?: DatasetItem }
  | { kind: 'protocol' }
  | null;

const props = defineProps<{
  modal: ModalState;
}>();

const emit = defineEmits<{
  close: [];
  navigate: [hash: string];
  serverCreated: [server: ServerItem];
}>();

const store = useLabOpsStore();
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

// 3. 服务器 / 频率表单
const serverAlias = ref('');
const probeIntervalInput = ref(30);

// 4. 研究组表单
const wsForm = reactive({
  name: '',
  tags: [] as string[],
  customTag: '',
});

// 5. 程序配置表单
const programForm = reactive({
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

const PROTOCOL_ENTRIES: Array<[string, string]> = [
  ['algos/<算法ID>/drafts/<草稿目录>/', '自动发现，含新版代码和可选的 commit.md'],
  ['algos/<算法ID>/versions/<版本ID>/', '提交后由系统只读归档代码、前驱、说明与 diff.patch'],
  ['datasets/', 'README.md、目录树、meta.json 与服务器实际路径'],
  ['tasks/drafts/', '待人工核对确认的任务 JSON'],
  ['tasks/auto_inbox/', '自主探索模式下的自动任务入口与回执'],
  ['runs/<运行ID>/output/', 'output_path 下的 metrics.json 和 result.csv'],
  ['reports/', '外部 AI 写入的实验分析报告与图表'],
];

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
    algorithm_id: algo?.id || '',
    version_id: ver?.id || '',
    dataset_name: ds?.name || '',
    resources: {
      server: host?.id || '',
      gpu_count: 0,
      numa_count: Math.min(2, host?.numa.length || 0),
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
    } else if (m.kind === 'probeConfig') {
      probeIntervalInput.value = store.probeInterval;
    } else if (m.kind === 'workspace') {
      wsForm.name = m.item?.name || '';
      wsForm.tags = [...(m.item?.tags || [])];
      wsForm.customTag = '';
    } else if (m.kind === 'program') {
      programForm.lang = m.item.lang;
      programForm.tags = m.item.tags.join('，');
      programForm.build = m.item.build;
      programForm.launch = m.item.launch;
    } else if (m.kind === 'datasetEdit') {
      dsForm.name = m.item?.name || '';
      dsForm.type = m.item?.type || '';
      dsForm.size = m.item?.size || '';
      dsForm.tags = (m.item?.tags || store.groupRequiredTags).join('，');
      dsForm.desc = m.item?.desc || '';
      dsForm.tree = m.item?.tree || '';
      dsForm.loading = m.item?.loading || '';
      dsForm.pathsText = JSON.stringify(m.item?.paths || {}, null, 2);
    }
  },
  { immediate: true },
);

const dialogTitle = computed(() => {
  const m = props.modal;
  if (!m) return '';
  switch (m.kind) {
    case 'reject':
      return '退回草稿';
    case 'mode':
      return '运行模式控制';
    case 'task':
      return m.item ? '核对并提交任务 JSON' : '新建任务 · JSON';
    case 'serverConfig':
      return '新增服务器';
    case 'probeConfig':
      return '探测频率';
    case 'cancelRun':
      return m.item.state === '运行中' ? '确认取消运行' : '确认取消排队';
    case 'workspace':
      return m.item ? '编辑研究组' : '新建研究组';
    case 'program':
      return '程序配置';
    case 'prepare':
      return '准备版本文件夹';
    case 'datasetEdit':
      return m.item ? '编辑数据集' : '登记数据集';
    case 'protocol':
      return '工作区协议';
  }
});

// 自主模式服务器设备全选/半选视图计算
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
    store.notify('自主探索模式已开启');
  } catch (err) {
    formError.value = err instanceof Error ? err.message : '开启自主探索模式失败。';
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
    store.notify(state.last);
  } catch (err) {
    formError.value = err instanceof Error ? err.message : '切换模式失败。';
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
    store.notify(res.message);
  } catch (err) {
    formError.value = err instanceof Error ? err.message : '模拟执行失败。';
  } finally {
    busy.value = false;
  }
}

// 任务 JSON 格式化 / 校验 / 提交
function formatTaskJson() {
  try {
    taskJson.value = JSON.stringify(JSON.parse(taskJson.value), null, 2);
    taskFeedback.value = '';
  } catch {
    taskValid.value = false;
    taskFeedback.value = 'JSON 语法无效，请检查引号、括号和逗号。';
  }
}

async function validateTaskJson(): Promise<unknown | null> {
  let parsed: unknown;
  try {
    parsed = JSON.parse(taskJson.value);
  } catch {
    taskValid.value = false;
    taskFeedback.value = 'JSON 语法无效，请检查引号、括号和逗号。';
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
    taskFeedback.value = res.message;
    return parsed;
  } catch (err) {
    taskValid.value = false;
    taskFeedback.value = err instanceof Error ? err.message : '任务校验未通过。';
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
    store.notify(`已提交 ${res.created.length} 个任务到队列`);
  } catch (err) {
    taskValid.value = false;
    taskFeedback.value = err instanceof Error ? err.message : '提交任务失败。';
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
    store.notify('草稿已退回');
  } catch (err) {
    formError.value = err instanceof Error ? err.message : '退回草稿失败。';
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
    store.notify(`${runId} 已取消`);
  } catch (err) {
    formError.value = err instanceof Error ? err.message : '取消运行失败。';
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
      body: { alias: serverAlias.value.trim() },
    });
    store.servers = res.servers;
    store.probeTime = res.probeTime;
    emit('serverCreated', res.server);
    emit('close');
    store.notify('服务器已添加');
  } catch (err) {
    formError.value = err instanceof Error ? err.message : '添加服务器失败。';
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
    store.notify('探测频率已保存');
  } catch (err) {
    formError.value = err instanceof Error ? err.message : '保存探测频率失败。';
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
    store.notify(existing ? '研究组已更新' : '研究组已创建，可在顶部选择');
  } catch (err) {
    formError.value = err instanceof Error ? err.message : '保存研究组失败。';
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
    store.notify('程序配置已保存');
  } catch (err) {
    formError.value = err instanceof Error ? err.message : '保存程序配置失败。';
  } finally {
    busy.value = false;
  }
}

async function submitDataset() {
  if (props.modal?.kind !== 'datasetEdit') return;
  busy.value = true;
  formError.value = '';
  let parsedPaths: Record<string, string>;
  try {
    parsedPaths = JSON.parse(dsForm.pathsText);
  } catch {
    formError.value = '服务器路径的 JSON 语法无效。';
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
    store.notify(existing ? '数据集已更新' : '数据集已登记');
  } catch (err) {
    formError.value = err instanceof Error ? err.message : '保存数据集失败。';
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
    :wide="modal.kind === 'task' || modal.kind === 'prepare'"
    @close="emit('close')"
  >
    <!-- 退回草稿 -->
    <template v-if="modal.kind === 'reject'">
      <p class="modal-description">
        退回「{{ modal.item.title }}」，从待审阅列表移除（该目录快照再次发生文件修改后会自动重新入箱）。
      </p>
      <p v-if="formError" class="error-message" role="alert">{{ formError }}</p>
      <div class="modal-actions">
        <TButton variant="outline" @click="emit('close')">取消</TButton>
        <TButton theme="danger" :loading="busy" @click="confirmRejectDraft">确认退回</TButton>
      </div>
    </template>

    <!-- 运行模式控制 -->
    <template v-else-if="modal.kind === 'mode'">
      <p class="modal-description">
        当前为 <strong>{{ store.mode.active ? '自主探索模式' : '审阅模式' }}</strong>。自主模式从
        <code>tasks/auto_inbox/</code> 接收任务，校验白名单后可自动冻结草稿版本并排队执行。
      </p>
      <form class="form-stack" @submit.prevent="submitEnableMode">
        <div class="form-grid">
          <label>
            最大自动提交次数
            <input
              v-model.number="modeForm.limit"
              type="number"
              min="1"
              :disabled="store.mode.active"
              required
            />
          </label>
          <label>
            单任务超时上限（分钟）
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
          <legend>允许使用的服务器与资源</legend>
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
                    :aria-label="`${srv.id} 全选 ${res.label}`"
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
                  全选 {{ res.label }}
                </label>
              </div>
            </div>

            <SmoothFold :open="srv.allowed">
              <template v-for="res in srv.resources" :key="res.kind">
                <div
                  v-if="res.keys.length"
                  class="resource-checks"
                  role="group"
                  :aria-label="`${srv.id} ${res.label} 白名单`"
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
            已自动提交 {{ store.mode.submitted }} / {{ store.mode.limit }} 次
          </div>
          <label>
            快速熔断与入队演练
            <select v-model="autoScenario">
              <option value="normal">接收有效任务</option>
              <option value="timeout">单任务超时</option>
              <option value="blocked">请求白名单外资源</option>
            </select>
          </label>
        </template>

        <p v-if="formError" class="error-message" role="alert">{{ formError }}</p>

        <div class="modal-actions">
          <TButton variant="outline" @click="emit('close')">关闭</TButton>
          <template v-if="store.mode.active">
            <TButton
              variant="outline"
              theme="primary"
              :loading="busy"
              @click="triggerSimulateAuto"
            >模拟接收任务</TButton>
            <TButton theme="primary" :loading="busy" @click="switchToReviewMode">
              切回审阅模式
            </TButton>
          </template>
          <TButton v-else theme="primary" type="submit" :loading="busy">开启自主探索</TButton>
        </div>
      </form>
    </template>

    <!-- 任务 JSON 编辑器 -->
    <template v-else-if="modal.kind === 'task'">
      <form class="form-stack" @submit.prevent="submitTaskToQueue">
        <label>
          任务 JSON
          <TaskJsonEditor
            :model-value="taskJson"
            @update:model-value="
              taskJson = $event;
              taskFeedback = '';
            "
          />
        </label>
        <p class="subtle">
          单个对象提交一次运行，数组逐项提交。每次运行的 <code>dataset_name</code> 是单个名称。
          <code>numa_count</code> 指定独占节点数，可用 <code>numa_ids</code> 指定同样数量的节点编号。
        </p>
        <p
          v-if="taskFeedback"
          :class="taskValid ? 'success-message' : 'error-message'"
          role="status"
        >{{ taskFeedback }}</p>
        <div class="modal-actions">
          <TButton variant="outline" @click="emit('close')">取消</TButton>
          <TButton variant="outline" @click="formatTaskJson">格式化 JSON</TButton>
          <TButton variant="outline" :loading="busy" @click="validateTaskJson">校验 JSON</TButton>
          <TButton theme="primary" type="submit" :loading="busy">提交到队列</TButton>
        </div>
      </form>
    </template>

    <!-- 准备更新指引 -->
    <template v-else-if="modal.kind === 'prepare'">
      <div class="folder-instructions">
        <p class="modal-description">
          在 <code>drafts/</code> 下新建工作目录，把基线代码复制进去修改。保存文件后，系统会自动扫描把草稿显示在待审阅收件箱。
        </p>
        <dl>
          <div>
            <dt>复制来源</dt>
            <dd>
              <code>exp_workspace/{{ modal.item.algorithm.path }}versions/{{ modal.item.parent.id }}/</code>
            </dd>
          </div>
          <div>
            <dt>草稿目录</dt>
            <dd>
              <code>exp_workspace/{{ modal.item.algorithm.path }}drafts/&lt;草稿目录&gt;/</code>
            </dd>
          </div>
        </dl>
        <p class="subtle">
          到收件箱选择前驱、填写正式版本号并查看 Diff。提交说明可在页面填写，也可提前写在
          <code>commit.md</code>。
        </p>
        <div class="modal-actions">
          <TButton variant="outline" @click="emit('close')">关闭</TButton>
          <TButton
            theme="primary"
            @click="
              emit('close');
              emit('navigate', 'inbox');
            "
          >打开收件箱</TButton>
        </div>
      </div>
    </template>

    <!-- 新增服务器 -->
    <template v-else-if="modal.kind === 'serverConfig'">
      <form class="form-stack" @submit.prevent="submitAddServer">
        <p class="modal-description">使用本机 <code>~/.ssh/config</code> 中的 Host 别名。</p>
        <label>
          SSH Host 别名
          <input v-model.trim="serverAlias" placeholder="例如 gpu-h100-05" required />
        </label>
        <p v-if="formError" class="error-message" role="alert">{{ formError }}</p>
        <div class="modal-actions">
          <TButton variant="outline" @click="emit('close')">取消</TButton>
          <TButton theme="primary" type="submit" :loading="busy">添加服务器</TButton>
        </div>
      </form>
    </template>

    <!-- 修改探测频率 -->
    <template v-else-if="modal.kind === 'probeConfig'">
      <form class="form-stack" @submit.prevent="submitProbeInterval">
        <label>
          探测周期（秒）
          <input v-model.number="probeIntervalInput" type="number" min="5" required />
        </label>
        <p v-if="formError" class="error-message" role="alert">{{ formError }}</p>
        <div class="modal-actions">
          <TButton variant="outline" @click="emit('close')">取消</TButton>
          <TButton theme="primary" type="submit" :loading="busy">保存频率</TButton>
        </div>
      </form>
    </template>

    <!-- 确认取消运行/排队 -->
    <template v-else-if="modal.kind === 'cancelRun'">
      <p class="modal-description">
        确定取消 <strong class="mono">{{ modal.item.id }}</strong> 的{{
          modal.item.state === '运行中'
            ? '运行？远端进程组与已分配资源将被释放。'
            : '排队？此任务将移出待调度列表。'
        }}
      </p>
      <p v-if="formError" class="error-message" role="alert">{{ formError }}</p>
      <div class="modal-actions">
        <TButton variant="outline" @click="emit('close')">保留任务</TButton>
        <TButton theme="danger" :loading="busy" @click="confirmCancelRun">确认取消</TButton>
      </div>
    </template>

    <!-- 新建/编辑研究组 -->
    <template v-else-if="modal.kind === 'workspace'">
      <form class="form-stack" @submit.prevent="submitWorkspace">
        <label>
          研究组名称
          <input v-model.trim="wsForm.name" required />
        </label>
        <fieldset class="whitelist">
          <legend>必需标签</legend>
          <div class="workspace-tag-picker">
            <label v-for="tag in store.tags" :key="tag">
              <input v-model="wsForm.tags" type="checkbox" :value="tag" />
              {{ tag }}
            </label>
          </div>
          <div class="button-row" style="margin-top: 6px">
            <input
              v-model.trim="wsForm.customTag"
              placeholder="新增自定义标签"
              style="max-width: 180px"
              @keydown.enter.prevent="addCustomTagToWorkspace"
            />
            <TButton size="small" variant="outline" @click="addCustomTagToWorkspace">
              添加标签
            </TButton>
          </div>
        </fieldset>
        <p class="subtle">仅显示同时包含所选全部标签的算法和数据集。</p>
        <p v-if="formError" class="error-message" role="alert">{{ formError }}</p>
        <div class="modal-actions">
          <TButton variant="outline" @click="emit('close')">取消</TButton>
          <TButton theme="primary" type="submit" :loading="busy">保存研究组</TButton>
        </div>
      </form>
    </template>

    <!-- 算法程序配置 -->
    <template v-else-if="modal.kind === 'program'">
      <form class="form-stack" @submit.prevent="submitProgramConfig">
        <p class="modal-description"><code>{{ modal.item.path }}algo.json</code></p>
        <label>
          运行语言
          <select v-model="programForm.lang">
            <option value="C++">C++</option>
            <option value="Python">Python</option>
          </select>
        </label>
        <label>
          研究组标签（逗号分隔）
          <input v-model="programForm.tags" />
        </label>
        <label v-if="programForm.lang === 'C++'">
          编译命令
          <input v-model="programForm.build" required />
        </label>
        <label>
          启动模板
          <input v-model="programForm.launch" required />
        </label>
        <p class="subtle">模板必须包含 <code>{config_path}</code> 和 <code>{output_path}</code>。</p>
        <p v-if="formError" class="error-message" role="alert">{{ formError }}</p>
        <div class="modal-actions">
          <TButton variant="outline" @click="emit('close')">取消</TButton>
          <TButton theme="primary" type="submit" :loading="busy">保存配置</TButton>
        </div>
      </form>
    </template>

    <!-- 登记/编辑数据集 -->
    <template v-else-if="modal.kind === 'datasetEdit'">
      <form class="form-stack" @submit.prevent="submitDataset">
        <div class="form-grid">
          <label>
            数据集名称
            <input v-model.trim="dsForm.name" required />
          </label>
          <label>
            数据类型
            <input v-model.trim="dsForm.type" placeholder="例如 向量特征" required />
          </label>
          <label>
            数据大小
            <input v-model.trim="dsForm.size" placeholder="例如 512 MB" required />
          </label>
          <label>
            研究组标签（逗号分隔）
            <input v-model="dsForm.tags" />
          </label>
        </div>
        <label>
          构造背景
          <textarea v-model.trim="dsForm.desc" rows="2" required />
        </label>
        <label>
          目录结构
          <textarea v-model.trim="dsForm.tree" rows="5" spellcheck="false" required />
        </label>
        <p class="subtle">
          每行填一个相对路径，如 <code>queries/01/1a.sql</code>。空文件夹用末尾带
          <code>/</code> 的路径表示。
        </p>
        <label>
          读取流程
          <textarea v-model.trim="dsForm.loading" rows="2" required />
        </label>
        <label>
          服务器路径（JSON）
          <textarea v-model="dsForm.pathsText" rows="3" spellcheck="false" />
        </label>
        <p v-if="formError" class="error-message" role="alert">{{ formError }}</p>
        <div class="modal-actions">
          <TButton variant="outline" @click="emit('close')">取消</TButton>
          <TButton theme="primary" type="submit" :loading="busy">保存数据集</TButton>
        </div>
      </form>
    </template>

    <!-- 工作区协议速查 -->
    <template v-else-if="modal.kind === 'protocol'">
      <p class="modal-description">
        外部 AI 通过本地工作区文件交换草稿、任务、结果和报告。审阅模式下，版本归档与任务入队由用户在界面确认。
        <a class="text-button" href="/AGENT_PROTOCOL.md" target="_blank" rel="noopener">
          查看 AGENT_PROTOCOL.md
        </a>
      </p>
      <div class="protocol-tree">
        <div v-for="[path, desc] in PROTOCOL_ENTRIES" :key="path">
          <LabIcon :name="path.endsWith('/') ? 'folder' : 'file-text'" />
          <code>{{ path }}</code>
          <span>{{ desc }}</span>
        </div>
      </div>
    </template>
  </ModalFrame>
</template>
