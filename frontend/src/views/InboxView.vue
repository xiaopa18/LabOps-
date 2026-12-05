<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { Button as TButton } from 'tdesign-vue-next';
import { ApiError, apiRequest } from '@/api/client';
import FileDiffPanel from '@/components/FileDiffPanel.vue';
import LabIcon from '@/components/LabIcon.vue';
import { useCopyFeedback } from '@/composables/useCopyFeedback';
import { useSpringPane } from '@/composables/useSpringPane';
import { useLabOpsStore } from '@/stores/labops';
import type { DiffFileEntry, InboxItem } from '@/types/labops';
import type { ParsedRoute } from '@/utils/route';

const ROOT_BASE_TOKEN = '__ROOT__';

const props = defineProps<{
  route: ParsedRoute;
}>();

const emit = defineEmits<{
  navigate: [hash: string];
  openTask: [draft: InboxItem];
  openReject: [draft: InboxItem];
}>();

const store = useLabOpsStore();
const reviewGridRef = ref<HTMLElement | null>(null);
const { inboxWidth, resizing, startDrag, moveDrag, finishDrag, onDividerKeydown } =
  useSpringPane(reviewGridRef);
const { copiedValue, copyText } = useCopyFeedback(2500);

const inboxFilter = ref<'all' | 'version' | 'task'>('all');
const selectedId = ref('');
const reviewLayout = ref<'unified' | 'split'>('unified');
const submittingVersion = ref(false);
const reviewNotice = ref('');
const submittedReceipt = ref<{ version: string; path: string; compare: string } | null>(null);

const diffState = ref<{
  loading: boolean;
  error: string;
  files: DiffFileEntry[];
  totals: { added: number; removed: number; partial: boolean };
  draftRevision: string;
  parentRevision: string;
}>({
  loading: false,
  error: '',
  files: [],
  totals: { added: 0, removed: 0, partial: false },
  draftRevision: '',
  parentRevision: '',
});

const VERSION_ID_PATTERN =
  /^(?!(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$))[a-z0-9][a-z0-9._+\-]{0,79}$/i;
const STATUS_LABELS: Record<string, string> = {
  added: '新增',
  modified: '修改',
  deleted: '删除',
  uncompared: '未比较',
};

const filteredInbox = computed(() => store.inbox.filter((item) => store.jobMatchesGroup(item)));
const visibleInbox = computed(() =>
  filteredInbox.value.filter(
    (item) => inboxFilter.value === 'all' || item.type === inboxFilter.value,
  ),
);

const overviewCards = computed(() => [
  { id: 'all' as const, label: '待审草稿', value: filteredInbox.value.length, icon: 'inbox' },
  {
    id: 'version' as const,
    label: '代码版本',
    value: filteredInbox.value.filter((i) => i.type === 'version').length,
    icon: 'branch',
  },
  {
    id: 'task' as const,
    label: '实验任务',
    value: filteredInbox.value.filter((i) => i.type === 'task').length,
    icon: 'play',
  },
]);

const selected = computed<InboxItem | undefined>(() => {
  if (props.route.view === 'draft-diff') {
    return store.inbox.find((item) => item.id === props.route.id && item.type === 'version');
  }
  return visibleInbox.value.find((item) => item.id === selectedId.value) || visibleInbox.value[0];
});

watch(
  visibleInbox,
  (list) => {
    if (list.length && !list.some((i) => i.id === selectedId.value)) {
      selectedId.value = list[0].id;
    }
  },
  { immediate: true },
);

const reviewAlgorithm = computed(() =>
  selected.value?.type === 'version'
    ? store.algorithms.find((a) => a.id === selected.value?.algo)
    : undefined,
);
const reviewVersions = computed(() => reviewAlgorithm.value?.versions || []);

const currentSession = computed(() => {
  if (!selected.value || selected.value.type !== 'version') return null;
  if (!store.draftSessions[selected.value.id]) {
    const hasVers = reviewVersions.value.length > 0;
    store.draftSessions[selected.value.id] = {
      parent: selected.value.parent || (hasVers ? '' : ROOT_BASE_TOKEN),
      version: selected.value.version || (hasVers ? '' : 'v0.1.0'),
      summary: selected.value.summary || '',
      manualMessage: false,
    };
  }
  return store.draftSessions[selected.value.id];
});

const isRootBaselineSelected = computed(
  () => currentSession.value?.parent === ROOT_BASE_TOKEN,
);

const reviewParent = computed(() =>
  reviewVersions.value.find((v) => v.id === currentSession.value?.parent),
);

const hasValidBaseChoice = computed(() =>
  Boolean(isRootBaselineSelected.value || reviewParent.value),
);

watch(
  () => [props.route.view, props.route.from, selected.value?.id] as const,
  ([view, fromVer]) => {
    if (view !== 'draft-diff' || !currentSession.value) return;
    if (fromVer === ROOT_BASE_TOKEN) {
      currentSession.value.parent = ROOT_BASE_TOKEN;
    } else if (fromVer && reviewVersions.value.some((v) => v.id === fromVer)) {
      currentSession.value.parent = fromVer;
    }
  },
  { immediate: true },
);

async function loadDraftDiff() {
  const draft = selected.value;
  if (!draft || draft.type !== 'version' || !draft.folder || !hasValidBaseChoice.value) {
    diffState.value = {
      loading: false,
      error: '',
      files: [],
      totals: { added: 0, removed: 0, partial: false },
      draftRevision: '',
      parentRevision: '',
    };
    return;
  }
  const parentParam = isRootBaselineSelected.value ? '' : reviewParent.value?.id || '';
  diffState.value.loading = true;
  diffState.value.error = '';
  try {
    const res = await apiRequest<{
      files: DiffFileEntry[];
      totals: { added: number; removed: number; partial: boolean };
      draftRevision: string;
      parentRevision: string;
    }>('/diff/draft', {
      query: { algo: draft.algo, folder: draft.folder, parent: parentParam },
    });
    diffState.value = {
      loading: false,
      error: '',
      files: res.files,
      totals: res.totals,
      draftRevision: res.draftRevision,
      parentRevision: res.parentRevision,
    };
  } catch (err) {
    diffState.value = {
      loading: false,
      error: err instanceof Error ? err.message : '无法读取代码差异。',
      files: [],
      totals: { added: 0, removed: 0, partial: false },
      draftRevision: '',
      parentRevision: '',
    };
  }
}

watch(
  () =>
    [
      selected.value?.id,
      selected.value?.revision,
      currentSession.value?.parent,
    ] as const,
  () => {
    reviewNotice.value = '';
    void loadDraftDiff();
  },
  { immediate: true },
);

const versionNumberError = computed(() => {
  const id = currentSession.value?.version?.trim() || '';
  if (!id) return '';
  if (!VERSION_ID_PATTERN.test(id) || id.endsWith('.')) return '请输入有效版本号，例如 v0.4.2。';
  if (reviewVersions.value.some((v) => v.id.toLowerCase() === id.toLowerCase()))
    return '该版本号已存在。';
  return '';
});

const readyToSubmit = computed(() =>
  Boolean(
    hasValidBaseChoice.value &&
      diffState.value.files.length > 0 &&
      currentSession.value?.version?.trim() &&
      !versionNumberError.value &&
      !submittingVersion.value &&
      !diffState.value.loading,
  ),
);

const diffEmptyMessage = computed(() => {
  if (diffState.value.error) return diffState.value.error;
  if (!hasValidBaseChoice.value) return '选择前驱版本（或初始基线）后查看代码变更。';
  if (diffState.value.loading) return '正在读取代码…';
  return '与所选基线相比没有文件变更。';
});

function draftDiffHash(draft: InboxItem, file?: string): string {
  const params = new URLSearchParams();
  const parent = store.draftSessions[draft.id]?.parent;
  if (parent) params.set('base', parent);
  if (file) params.set('file', file);
  const qs = params.toString();
  return `inbox/${encodeURIComponent(draft.id)}/diff${qs ? `?${qs}` : ''}`;
}

function openDraftDiff(draft: InboxItem, file?: string) {
  selectedId.value = draft.id;
  emit('navigate', draftDiffHash(draft, file));
}

function changeDraftDiffParent(parentChoice: string) {
  if (!selected.value || !currentSession.value) return;
  currentSession.value.parent = parentChoice;
  emit('navigate', draftDiffHash(selected.value, props.route.file));
}

function returnToDraft() {
  if (selected.value) {
    if (!store.jobMatchesGroup(selected.value)) {
      void store.selectGroup('');
    }
    if (inboxFilter.value === 'task') inboxFilter.value = 'version';
    selectedId.value = selected.value.id;
  }
  emit('navigate', 'inbox');
}

async function submitVersion() {
  const draft = selected.value;
  const sess = currentSession.value;
  if (!draft || !sess || !draft.folder || !readyToSubmit.value) return;

  const newVer = sess.version.trim();
  const actualParent = isRootBaselineSelected.value ? null : reviewParent.value?.id || null;
  submittingVersion.value = true;
  reviewNotice.value = '';
  try {
    const res = await apiRequest<{
      result: { path: string; id: string };
      algorithms: typeof store.algorithms;
    }>('/workspace/archive', {
      method: 'POST',
      body: {
        algo: draft.algo,
        folder: draft.folder,
        parent: actualParent,
        version: newVer,
        revision: diffState.value.draftRevision || draft.revision,
        parentRevision: diffState.value.parentRevision || '',
        message: sess.summary || '',
      },
    });
    store.algorithms = res.algorithms;
    await store.refreshInbox(false);
    const compareQuery = new URLSearchParams({
      base: actualParent || '',
      head: newVer,
    }).toString();
    submittedReceipt.value = {
      version: newVer,
      path: res.result.path,
      compare: `algorithms/${encodeURIComponent(draft.algo)}/diff?${compareQuery}`,
    };
  } catch (err) {
    if (err instanceof ApiError && err.status === 409) {
      await store.refreshInbox(true);
      await loadDraftDiff();
    }
    reviewNotice.value = err instanceof Error ? err.message : '归档版本失败。';
  } finally {
    submittingVersion.value = false;
  }
}

function formatTaskPreview(item: InboxItem): string {
  if (item.payload !== undefined && item.payload !== null) {
    return JSON.stringify(item.payload, null, 2);
  }
  return item.rawText || '{}';
}

async function clearModeNotice() {
  store.mode.last = '';
  try {
    await apiRequest('/mode/clear-notice', { method: 'POST', body: {} });
  } catch {
    /* ignore */
  }
}
</script>

<template>
  <template v-if="route.view === 'inbox'">
    <div v-if="store.mode.last" class="mode-notice" role="status">
      <LabIcon name="shield" />
      <span>{{ store.mode.last }}</span>
      <button type="button" class="icon-button" aria-label="关闭提示" @click="clearModeNotice">
        <LabIcon name="close" />
      </button>
    </div>

    <div class="stats-grid">
      <button
        v-for="stat in overviewCards"
        :key="stat.id"
        type="button"
        class="stat-card"
        aria-controls="inbox-pane"
        :aria-pressed="inboxFilter === stat.id"
        @click="inboxFilter = stat.id"
      >
        <LabIcon :name="stat.icon" />
        <span>{{ stat.label }}</span>
        <strong>{{ stat.value }}</strong>
      </button>
      <div class="button-row inbox-folder-actions">
        <TButton
          size="small"
          variant="outline"
          :loading="store.scanningFolder"
          @click="store.refreshInbox(true)"
        >
          <template #icon>
            <LabIcon v-if="!store.scanningFolder" name="refresh" />
          </template>
          刷新收件箱
        </TButton>
      </div>
    </div>

    <p v-if="store.folderStatusLabel && !store.connectionError" class="folder-status" role="status">
      {{ store.folderStatusLabel }}
    </p>
    <p v-if="store.connectionError" class="error-message folder-status" role="alert">
      {{ store.connectionError }}
    </p>

    <div v-if="submittedReceipt" class="archive-receipt" role="status">
      <LabIcon name="check" />
      <div>
        <strong>{{ submittedReceipt.version }} 已归档</strong>
        <code>{{ submittedReceipt.path }}</code>
      </div>
      <a
        class="text-button"
        :href="`#${submittedReceipt.compare}`"
        @click.prevent="emit('navigate', submittedReceipt.compare)"
      >查看版本 Diff</a>
      <button
        type="button"
        class="icon-button"
        aria-label="关闭归档提示"
        @click="submittedReceipt = null"
      >
        <LabIcon name="close" />
      </button>
    </div>

    <div
      ref="reviewGridRef"
      data-tour="inbox-workspace"
      class="review-layout"
      :class="{ resizing }"
      :style="inboxWidth === null ? undefined : { '--inbox-width': `${inboxWidth}px` }"
    >
      <section id="inbox-pane" class="panel inbox-panel" aria-label="收件箱草稿列表">
        <div v-if="visibleInbox.length" class="inbox-list">
          <button
            v-for="item in visibleInbox"
            :key="item.id"
            type="button"
            class="inbox-item"
            :class="{ 'item-selected': selected?.id === item.id }"
            :aria-pressed="selected?.id === item.id"
            @click="selectedId = item.id"
          >
            <span class="inbox-kind">
              <LabIcon :name="item.type === 'version' ? 'branch' : 'file'" />
            </span>
            <span class="inbox-text">
              <strong>{{ item.title }}</strong>
              <small>
                {{ store.algoName(item.algo) }}
                <span class="middle-dot">·</span>
                {{ item.type === 'version' ? '代码草稿' : '任务草稿' }}
              </small>
              <span class="item-meta">
                <span v-if="item.tags[0]" class="mini-tag">{{ item.tags[0] }}</span>
                <span v-else class="subtle">未分组</span>
                <time>{{ item.when }}</time>
              </span>
            </span>
          </button>
        </div>
        <div v-else class="empty compact">
          <LabIcon name="inbox" />
          <p>没有待审草稿</p>
        </div>
        <div v-if="!store.activeGroup && store.inbox.length === 0" class="inbox-footer">
          <LabIcon name="check" />
          收件箱已清空
        </div>
      </section>

      <div
        class="pane-divider"
        role="separator"
        aria-label="调整草稿列表宽度"
        aria-controls="inbox-pane"
        aria-orientation="vertical"
        :aria-valuenow="Math.round(inboxWidth ?? 290)"
        aria-valuemin="236"
        aria-valuemax="480"
        tabindex="0"
        @pointerdown="startDrag"
        @pointermove="moveDrag"
        @lostpointercapture="finishDrag"
        @keydown="onDividerKeydown"
      />

      <section v-if="selected" class="panel review-panel" aria-label="草稿审阅详情">
        <div class="review-top">
          <span class="status-chip amber"><i />待审阅</span>
          <span class="mono review-id">{{ selected.type === 'version' ? '代码草稿' : '任务草稿' }}</span>
          <button
            type="button"
            class="icon-button copy-path"
            :class="{ 'is-copied': copiedValue === selected.file }"
            :title="copiedValue === selected.file ? '已复制草稿路径' : '复制草稿路径'"
            aria-label="复制草稿路径"
            @click="copyText(selected.file)"
          >
            <LabIcon class="copy-symbol" name="copy" />
            <LabIcon class="copy-confirm" name="check" />
            <span class="sr-only" aria-live="polite">
              {{ copiedValue === selected.file ? '已复制草稿路径' : '' }}
            </span>
          </button>
        </div>

        <div class="review-intro">
          <h2>{{ selected.title }}</h2>
          <div class="review-meta">
            <span><LabIcon name="box" />{{ store.algoName(selected.algo) || '未指定算法' }}</span>
            <span v-if="selected.type === 'task' && selected.version">
              <LabIcon name="branch" /><code>{{ selected.version }}</code>
            </span>
            <span>
              <LabIcon :name="selected.type === 'version' ? 'clock' : 'database'" />
              {{ selected.type === 'version' ? selected.when : store.datasetName(selected.dataset || '') }}
            </span>
          </div>
        </div>

        <template v-if="selected.type === 'version' && currentSession">
          <div class="commit-note review-commit">
            <p class="review-source">
              <span>草稿目录</span>
              <code>{{ selected.file }}</code>
            </p>
            <div class="form-grid">
              <label>
                前驱版本
                <select
                  :value="currentSession.parent"
                  :disabled="submittingVersion"
                  @change="currentSession.parent = ($event.target as HTMLSelectElement).value"
                >
                  <option value="" disabled>选择前驱或初始基线</option>
                  <option :value="ROOT_BASE_TOKEN">
                    {{
                      reviewVersions.length
                        ? '无前驱（新建独立基线）'
                        : '无前驱（作为初始基线版本）'
                    }}
                  </option>
                  <option v-for="v in reviewVersions" :key="v.id" :value="v.id">{{ v.id }}</option>
                </select>
              </label>
              <label>
                新版本号
                <input
                  :value="currentSession.version"
                  :disabled="submittingVersion"
                  :aria-invalid="Boolean(versionNumberError)"
                  placeholder="例如 v0.1.0"
                  maxlength="80"
                  autocomplete="off"
                  spellcheck="false"
                  @input="currentSession.version = ($event.target as HTMLInputElement).value"
                />
              </label>
            </div>
            <p v-if="versionNumberError" class="error-message" role="status">{{ versionNumberError }}</p>

            <label class="commit-label">
              <span>提交说明 <small class="subtle">选填</small></span>
              <textarea
                rows="3"
                :value="currentSession.summary"
                :disabled="submittingVersion"
                maxlength="12000"
                placeholder="写下修改内容、原因或验证结果。"
                @input="
                  currentSession.summary = ($event.target as HTMLTextAreaElement).value;
                  currentSession.manualMessage = true;
                "
              />
            </label>
            <p v-if="reviewNotice" class="error-message" role="alert">{{ reviewNotice }}</p>
          </div>

          <div class="diff-section">
            <div class="diff-heading">
              <div>
                <h3>代码变更</h3>
                <span v-if="diffState.files.length" class="subtle">{{ diffState.files.length }} 个文件</span>
              </div>
              <a
                class="text-button"
                :href="`#${draftDiffHash(selected)}`"
                @click.prevent="openDraftDiff(selected)"
              >
                <LabIcon name="external" />查看 Diff
              </a>
            </div>
            <ul v-if="diffState.files.length" class="review-file-list" aria-label="草稿变更文件">
              <li v-for="file in diffState.files" :key="file.path">
                <a
                  class="compare-file-button review-file-link"
                  :href="`#${draftDiffHash(selected, file.path)}`"
                  @click.prevent="openDraftDiff(selected, file.path)"
                >
                  <span :class="`file-state state-${file.status}`">{{ STATUS_LABELS[file.status] }}</span>
                  <code :title="file.path">{{ file.path }}</code>
                  <template v-if="file.added !== undefined">
                    <span class="diff-count plus">+{{ file.added }}</span>
                    <span class="diff-count minus">−{{ file.removed }}</span>
                  </template>
                  <LabIcon name="chevron-right" />
                </a>
              </li>
            </ul>
            <p v-else class="diff-note">{{ diffEmptyMessage }}</p>
          </div>
        </template>

        <template v-else>
          <div class="task-summary">
            <div>
              <span>目标服务器</span>
              <strong class="mono">{{ selected.server || '—' }}</strong>
            </div>
            <div>
              <span>资源需求</span>
              <strong>
                {{ selected.numaCount ? `独占 ${selected.numaCount} 个 NUMA 节点` : '共享 CPU' }} ·
                {{ selected.gpu ?? 0 }} GPU
              </strong>
            </div>
            <div>
              <span>参数组合</span>
              <strong>{{ selected.batchCount ?? 1 }} 组</strong>
            </div>
          </div>
          <div class="diff-section">
            <div class="diff-heading">
              <div><h3>任务参数</h3></div>
              <button type="button" class="text-button" @click="emit('openTask', selected)">
                <LabIcon name="edit" />编辑 JSON
              </button>
            </div>
            <pre class="json-preview">{{ formatTaskPreview(selected) }}</pre>
          </div>
        </template>

        <footer class="review-footer">
          <span>
            <LabIcon :name="selected.type === 'version' ? 'lock' : 'list'" />
            {{
              selected.type === 'version'
                ? '提交后只读归档到算法版本目录并生成 diff.patch'
                : '核对校验后按顺序进入目标服务器队列'
            }}
          </span>
          <div>
            <TButton
              variant="outline"
              :disabled="submittingVersion"
              @click="emit('openReject', selected)"
            >退回草稿</TButton>
            <TButton
              theme="primary"
              :loading="selected.type === 'version' && submittingVersion"
              :disabled="selected.type === 'version' && !readyToSubmit"
              @click="selected.type === 'version' ? submitVersion() : emit('openTask', selected)"
            >
              <template #icon>
                <LabIcon
                  v-if="!submittingVersion"
                  :name="selected.type === 'version' ? 'check' : 'play'"
                />
              </template>
              {{ selected.type === 'version' ? '提交版本' : '核对并提交' }}
            </TButton>
          </div>
        </footer>
      </section>

      <section v-else class="panel empty review-empty">
        <LabIcon name="inbox" />
        <h2>当前没有待审阅草稿</h2>
        <p>
          前往「算法库」登记算法并将代码写入 <code>algos/&lt;ID&gt;/drafts/</code>，或点击顶部「演示导览」体验模拟沙箱。
        </p>
        <div class="button-row" style="margin-top: 4px">
          <TButton variant="outline" @click="emit('navigate', 'algorithms')">前往算法库</TButton>
        </div>
      </section>
    </div>
  </template>

  <section v-else aria-label="草稿代码变更">
    <div class="section-heading draft-diff-heading">
      <div>
        <h2>草稿代码变更</h2>
        <p v-if="selected">
          {{ store.algoName(selected.algo) }} · <code>{{ selected.file }}</code>
        </p>
      </div>
      <a class="text-button" href="#inbox" @click.prevent="returnToDraft">
        {{ selected ? '返回草稿审阅' : '返回收件箱' }}
      </a>
    </div>

    <template v-if="selected && currentSession">
      <div class="version-compare-toolbar">
        <label>
          前驱版本
          <select
            class="field-select"
            :value="currentSession.parent"
            @change="changeDraftDiffParent(($event.target as HTMLSelectElement).value)"
          >
            <option value="" disabled>选择前驱或初始基线</option>
            <option :value="ROOT_BASE_TOKEN">
              {{
                reviewVersions.length
                  ? '无前驱（新建独立基线）'
                  : '无前驱（作为初始基线版本）'
              }}
            </option>
            <option v-for="v in reviewVersions" :key="v.id" :value="v.id">{{ v.id }}</option>
          </select>
        </label>
        <div v-if="diffState.files.length" class="version-total">
          <strong>{{ diffState.files.length }} 个文件</strong>
          <span class="diff-count plus">+{{ diffState.totals.added }}</span>
          <span class="diff-count minus">−{{ diffState.totals.removed }}</span>
          <span v-if="diffState.totals.partial" class="subtle">部分文件无逐行统计</span>
        </div>
      </div>

      <FileDiffPanel
        v-if="diffState.files.length"
        v-model:layout="reviewLayout"
        :files="diffState.files"
        :initial-file="route.file"
      />
      <p v-else class="info-box">{{ diffEmptyMessage }}</p>
    </template>
    <p v-else class="info-box">此草稿已离开待审阅收件箱。</p>
  </section>
</template>
