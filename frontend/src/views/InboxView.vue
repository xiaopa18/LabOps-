<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { Button as TButton } from 'tdesign-vue-next';
import { ApiError, apiRequest } from '@/api/client';
import FileDiffPanel from '@/components/FileDiffPanel.vue';
import LabIcon from '@/components/LabIcon.vue';
import { useCopyFeedback } from '@/composables/useCopyFeedback';
import { useSpringPane } from '@/composables/useSpringPane';
import { tr, translateBackendMessage, useI18n } from '@/i18n';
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
const { isEn } = useI18n();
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

function statusLabel(status: string): string {
  switch (status) {
    case 'added':
      return tr('新增', 'Added');
    case 'modified':
      return tr('修改', 'Modified');
    case 'deleted':
      return tr('删除', 'Deleted');
    case 'uncompared':
    default:
      return tr('未比较', 'Uncompared');
  }
}

const filteredInbox = computed(() => store.inbox.filter((item) => store.jobMatchesGroup(item)));
const visibleInbox = computed(() =>
  filteredInbox.value.filter(
    (item) => inboxFilter.value === 'all' || item.type === inboxFilter.value,
  ),
);

const overviewCards = computed(() => [
  {
    id: 'all' as const,
    label: tr('待审草稿', 'All Drafts'),
    value: filteredInbox.value.length,
    icon: 'inbox',
  },
  {
    id: 'version' as const,
    label: tr('代码版本', 'Code Versions'),
    value: filteredInbox.value.filter((i) => i.type === 'version').length,
    icon: 'branch',
  },
  {
    id: 'task' as const,
    label: tr('实验任务', 'Task Drafts'),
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
      error:
        err instanceof Error
          ? err.message
          : tr('无法读取代码差异。', 'Unable to load code differences.'),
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
  if (!VERSION_ID_PATTERN.test(id) || id.endsWith('.'))
    return tr('请输入有效版本号，例如 v0.4.2。', 'Enter a valid version ID, e.g. v0.4.2.');
  if (reviewVersions.value.some((v) => v.id.toLowerCase() === id.toLowerCase()))
    return tr('该版本号已存在。', 'This version ID already exists.');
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
  if (!hasValidBaseChoice.value)
    return tr(
      '选择前驱版本（或初始基线）后查看代码变更。',
      'Select a parent version (or initial baseline) to inspect code changes.',
    );
  if (diffState.value.loading) return tr('正在读取代码…', 'Loading source files…');
  return tr('与所选基线相比没有文件变更。', 'No file changes compared to the selected baseline.');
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
    reviewNotice.value =
      err instanceof Error ? err.message : tr('归档版本失败。', 'Failed to archive version.');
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
      <span>{{ translateBackendMessage(store.mode.last) }}</span>
      <button
        type="button"
        class="icon-button"
        :aria-label="tr('关闭提示', 'Dismiss notice')"
        @click="clearModeNotice"
      >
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
          {{ tr('刷新收件箱', 'Refresh Inbox') }}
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
        <strong>{{ tr(`${submittedReceipt.version} 已归档`, `${submittedReceipt.version} archived`) }}</strong>
        <code>{{ submittedReceipt.path }}</code>
      </div>
      <a
        class="text-button"
        :href="`#${submittedReceipt.compare}`"
        @click.prevent="emit('navigate', submittedReceipt.compare)"
      >{{ tr('查看版本 Diff', 'View Version Diff') }}</a>
      <button
        type="button"
        class="icon-button"
        :aria-label="tr('关闭归档提示', 'Dismiss archive receipt')"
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
      <section id="inbox-pane" class="panel inbox-panel" :aria-label="tr('收件箱草稿列表', 'Inbox draft list')">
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
                {{ item.type === 'version' ? tr('代码草稿', 'Code Draft') : tr('任务草稿', 'Task Draft') }}
              </small>
              <span class="item-meta">
                <span v-if="item.tags[0]" class="mini-tag">{{ item.tags[0] }}</span>
                <span v-else class="subtle">{{ tr('未分组', 'Ungrouped') }}</span>
                <time>{{ item.when }}</time>
              </span>
            </span>
          </button>
        </div>
        <div v-else class="empty compact">
          <LabIcon name="inbox" />
          <p>{{ tr('没有待审草稿', 'No pending drafts') }}</p>
        </div>
        <div v-if="!store.activeGroup && store.inbox.length === 0" class="inbox-footer">
          <LabIcon name="check" />
          {{ tr('收件箱已清空', 'Inbox Zero') }}
        </div>
      </section>

      <div
        class="pane-divider"
        role="separator"
        :aria-label="tr('调整草稿列表宽度', 'Resize draft list width')"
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

      <section v-if="selected" class="panel review-panel" :aria-label="tr('草稿审阅详情', 'Draft review details')">
        <div class="review-top">
          <span class="status-chip amber"><i />{{ tr('待审阅', 'Pending Review') }}</span>
          <span class="mono review-id">
            {{ selected.type === 'version' ? tr('代码草稿', 'Code Draft') : tr('任务草稿', 'Task Draft') }}
          </span>
          <button
            type="button"
            class="icon-button copy-path"
            :class="{ 'is-copied': copiedValue === selected.file }"
            :title="
              copiedValue === selected.file
                ? tr('已复制草稿路径', 'Draft path copied')
                : tr('复制草稿路径', 'Copy draft path')
            "
            :aria-label="tr('复制草稿路径', 'Copy draft path')"
            @click="copyText(selected.file)"
          >
            <LabIcon class="copy-symbol" name="copy" />
            <LabIcon class="copy-confirm" name="check" />
            <span class="sr-only" aria-live="polite">
              {{ copiedValue === selected.file ? tr('已复制草稿路径', 'Draft path copied') : '' }}
            </span>
          </button>
        </div>

        <div class="review-intro">
          <h2>{{ selected.title }}</h2>
          <div class="review-meta">
            <span><LabIcon name="box" />{{ store.algoName(selected.algo) || tr('未指定算法', 'Unspecified Algorithm') }}</span>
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
              <span>{{ tr('草稿目录', 'Draft Folder') }}</span>
              <code>{{ selected.file }}</code>
            </p>
            <div class="form-grid">
              <label>
                {{ tr('前驱版本', 'Parent Version') }}
                <select
                  :value="currentSession.parent"
                  :disabled="submittingVersion"
                  @change="currentSession.parent = ($event.target as HTMLSelectElement).value"
                >
                  <option value="" disabled>{{ tr('选择前驱或初始基线', 'Select parent or initial baseline') }}</option>
                  <option :value="ROOT_BASE_TOKEN">
                    {{
                      reviewVersions.length
                        ? tr('无前驱（新建独立基线）', 'No Parent (New Root Baseline)')
                        : tr('无前驱（作为初始基线版本）', 'No Parent (Initial Baseline)')
                    }}
                  </option>
                  <option v-for="v in reviewVersions" :key="v.id" :value="v.id">{{ v.id }}</option>
                </select>
              </label>
              <label>
                {{ tr('新版本号', 'New Version ID') }}
                <input
                  :value="currentSession.version"
                  :disabled="submittingVersion"
                  :aria-invalid="Boolean(versionNumberError)"
                  :placeholder="tr('例如 v0.1.0', 'e.g. v0.1.0')"
                  maxlength="80"
                  autocomplete="off"
                  spellcheck="false"
                  @input="currentSession.version = ($event.target as HTMLInputElement).value"
                />
              </label>
            </div>
            <p v-if="versionNumberError" class="error-message" role="status">{{ versionNumberError }}</p>

            <label class="commit-label">
              <span>{{ tr('提交说明', 'Commit Message') }} <small class="subtle">{{ tr('选填', 'optional') }}</small></span>
              <textarea
                rows="3"
                :value="currentSession.summary"
                :disabled="submittingVersion"
                maxlength="12000"
                :placeholder="tr('写下修改内容、原因或验证结果。', 'Summarize changes, rationale, or verification notes.')"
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
                <h3>{{ tr('代码变更', 'Code Changes') }}</h3>
                <span v-if="diffState.files.length" class="subtle">
                  {{ tr(`${diffState.files.length} 个文件`, `${diffState.files.length} file(s)`) }}
                </span>
              </div>
              <a
                class="text-button"
                :href="`#${draftDiffHash(selected)}`"
                @click.prevent="openDraftDiff(selected)"
              >
                <LabIcon name="external" />{{ tr('查看 Diff', 'View Diff') }}
              </a>
            </div>
            <ul v-if="diffState.files.length" class="review-file-list" :aria-label="tr('草稿变更文件', 'Changed files in draft')">
              <li v-for="file in diffState.files" :key="file.path">
                <a
                  class="compare-file-button review-file-link"
                  :href="`#${draftDiffHash(selected, file.path)}`"
                  @click.prevent="openDraftDiff(selected, file.path)"
                >
                  <span :class="`file-state state-${file.status}`">{{ statusLabel(file.status) }}</span>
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
              <span>{{ tr('目标服务器', 'Target Server') }}</span>
              <strong class="mono">{{ selected.server || '—' }}</strong>
            </div>
            <div>
              <span>{{ tr('资源需求', 'Resources') }}</span>
              <strong>
                {{
                  selected.numaCount
                    ? tr(`独占 ${selected.numaCount} 个 NUMA 节点`, `${selected.numaCount} exclusive NUMA`)
                    : tr('共享 CPU', 'Shared CPU')
                }}
                · {{ selected.gpu ?? 0 }} GPU
              </strong>
            </div>
            <div>
              <span>{{ tr('参数组合', 'Batch Sweep') }}</span>
              <strong>{{ tr(`${selected.batchCount ?? 1} 组`, `${selected.batchCount ?? 1} item(s)`) }}</strong>
            </div>
          </div>
          <div class="diff-section">
            <div class="diff-heading">
              <div><h3>{{ tr('任务参数', 'Task Payload') }}</h3></div>
              <button type="button" class="text-button" @click="emit('openTask', selected)">
                <LabIcon name="edit" />{{ tr('编辑 JSON', 'Edit JSON') }}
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
                ? tr(
                    '提交后只读归档到算法版本目录并生成 diff.patch',
                    'Archives read-only under versions/ and generates diff.patch',
                  )
                : tr(
                    '核对校验后按顺序进入目标服务器队列',
                    'Validated jobs enter the target server queue in FIFO order',
                  )
            }}
          </span>
          <div>
            <TButton
              variant="outline"
              :disabled="submittingVersion"
              @click="emit('openReject', selected)"
            >{{ tr('退回草稿', 'Return Draft') }}</TButton>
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
              {{
                selected.type === 'version'
                  ? tr('提交版本', 'Archive Version')
                  : tr('核对并提交', 'Verify & Submit')
              }}
            </TButton>
          </div>
        </footer>
      </section>

      <section v-else class="panel empty review-empty">
        <LabIcon name="inbox" />
        <h2>{{ tr('当前没有待审阅草稿', 'No Drafts Pending Review') }}</h2>
        <p v-if="!isEn">
          前往「算法库」登记算法并将代码写入 <code>algos/&lt;ID&gt;/drafts/</code>，或点击顶部「演示与导览」体验模拟沙箱。
        </p>
        <p v-else>
          Register an algorithm under "Algorithms" and place code in <code>algos/&lt;ID&gt;/drafts/</code>, or click "Demo &amp; Tour" in the top bar.
        </p>
        <div class="button-row" style="margin-top: 4px">
          <TButton variant="outline" @click="emit('navigate', 'algorithms')">
            {{ tr('前往算法库', 'Go to Algorithms') }}
          </TButton>
        </div>
      </section>
    </div>
  </template>

  <section v-else :aria-label="tr('草稿代码变更', 'Draft Code Changes')">
    <div class="section-heading draft-diff-heading">
      <div>
        <h2>{{ tr('草稿代码变更', 'Draft Code Changes') }}</h2>
        <p v-if="selected">
          {{ store.algoName(selected.algo) }} · <code>{{ selected.file }}</code>
        </p>
      </div>
      <a class="text-button" href="#inbox" @click.prevent="returnToDraft">
        {{ selected ? tr('返回草稿审阅', 'Back to Draft Review') : tr('返回收件箱', 'Back to Inbox') }}
      </a>
    </div>

    <template v-if="selected && currentSession">
      <div class="version-compare-toolbar">
        <label>
          {{ tr('前驱版本', 'Parent Version') }}
          <select
            class="field-select"
            :value="currentSession.parent"
            @change="changeDraftDiffParent(($event.target as HTMLSelectElement).value)"
          >
            <option value="" disabled>{{ tr('选择前驱或初始基线', 'Select parent or initial baseline') }}</option>
            <option :value="ROOT_BASE_TOKEN">
              {{
                reviewVersions.length
                  ? tr('无前驱（新建独立基线）', 'No Parent (New Root Baseline)')
                  : tr('无前驱（作为初始基线版本）', 'No Parent (Initial Baseline)')
              }}
            </option>
            <option v-for="v in reviewVersions" :key="v.id" :value="v.id">{{ v.id }}</option>
          </select>
        </label>
        <div v-if="diffState.files.length" class="version-total">
          <strong>{{ tr(`${diffState.files.length} 个文件`, `${diffState.files.length} file(s)`) }}</strong>
          <span class="diff-count plus">+{{ diffState.totals.added }}</span>
          <span class="diff-count minus">−{{ diffState.totals.removed }}</span>
          <span v-if="diffState.totals.partial" class="subtle">
            {{ tr('部分文件无逐行统计', 'Line stats omitted for binary/large files') }}
          </span>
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
    <p v-else class="info-box">
      {{ tr('此草稿已离开待审阅收件箱。', 'This draft is no longer in the Review Inbox.') }}
    </p>
  </section>
</template>
