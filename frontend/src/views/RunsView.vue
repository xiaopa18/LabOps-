<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { Button as TButton } from 'tdesign-vue-next';
import { apiRequest } from '@/api/client';
import LabIcon from '@/components/LabIcon.vue';
import { useLabOpsStore } from '@/stores/labops';
import type { CsvPageResponse, RunRecord, ServerItem } from '@/types/labops';
import type { ParsedRoute } from '@/utils/route';

const props = defineProps<{
  route: ParsedRoute;
}>();

const emit = defineEmits<{
  navigate: [hash: string];
  openNewTask: [];
  openCancelRun: [run: RunRecord];
  openDeleteRun: [run: RunRecord];
}>();

const store = useLabOpsStore();

const runHost = ref('');
const runStatus = ref('');
const selectedForCompare = ref<string[]>([]);
const advancing = ref(false);

const detailTab = ref('overview');
const detailRun = ref<RunRecord | null>(null);
const csvPageData = ref<CsvPageResponse>({
  headers: [],
  rows: [],
  totalRows: 0,
  page: 1,
  totalPages: 1,
  truncated: false,
});
const csvError = ref('');
const refreshingOutput = ref(false);
const outputFeedback = ref('');

const chartMetric = ref('');
const CHART_COLORS = ['#0052d9', '#41878d', '#6b7684', '#ac6e37'];

watch(
  () => store.activeGroup,
  () => {
    runHost.value = '';
  },
);
watch([() => store.activeGroup, runHost, runStatus], () => {
  selectedForCompare.value = [];
});

function statusColor(state: string): string {
  return (
    {
      已完成: 'green',
      运行中: 'green',
      排队中: 'amber',
      失败: 'red',
      已取消: 'neutral',
    }[state] || 'neutral'
  );
}

function canCancel(run: RunRecord): boolean {
  return run.state === '排队中' || run.state === '运行中';
}

function isComparable(run: RunRecord): boolean {
  return Object.keys(run.metrics || {}).length > 0;
}

function displayHost(run: RunRecord): string | null {
  if (run.executedOn) return run.executedOn;
  if (run.state === '排队中') return run.server;
  return null;
}

const filteredRuns = computed(() => store.runs.filter((r) => store.jobMatchesGroup(r)));
const runHosts = computed(() =>
  [...new Set(filteredRuns.value.map(displayHost).filter((x): x is string => Boolean(x)))].sort(),
);
const visibleRuns = computed(() =>
  filteredRuns.value.filter(
    (r) =>
      (!runStatus.value || r.state === runStatus.value) &&
      (!runHost.value || displayHost(r) === runHost.value),
  ),
);

const comparableRuns = computed(() => visibleRuns.value.filter(isComparable));
const allComparableSelected = computed(
  () =>
    comparableRuns.value.length > 0 &&
    comparableRuns.value.every((r) => selectedForCompare.value.includes(r.id)),
);

function toggleSelectAll(checked: boolean) {
  const ids = comparableRuns.value.map((r) => r.id);
  if (checked) {
    selectedForCompare.value = [...new Set([...selectedForCompare.value, ...ids])];
  } else {
    selectedForCompare.value = selectedForCompare.value.filter((id) => !ids.includes(id));
  }
}

function openComparison(ids = selectedForCompare.value) {
  emit('navigate', `runs/compare/${encodeURIComponent(ids.join(','))}`);
}

async function advanceQueue() {
  if (advancing.value) return;
  advancing.value = true;
  try {
    const res = await apiRequest<{
      message: string;
      runs: RunRecord[];
      servers: ServerItem[];
      mode: typeof store.mode;
    }>('/runs/advance', { method: 'POST', body: {} });
    store.runs = res.runs;
    store.servers = res.servers;
    Object.assign(store.mode, res.mode);
    store.notify(res.message);
  } catch (err) {
    store.notify(err instanceof Error ? err.message : '调度推进失败');
  } finally {
    advancing.value = false;
  }
}

// 运行详情加载
const activeRun = computed<RunRecord | undefined>(() => {
  if (detailRun.value && detailRun.value.id === props.route.id) {
    const fromStore = store.runs.find((r) => r.id === props.route.id);
    return fromStore ? { ...detailRun.value, ...fromStore } : detailRun.value;
  }
  return store.runs.find((r) => r.id === props.route.id);
});

async function loadRunDetailAndCsv(runId: string, page = 1) {
  csvError.value = '';
  try {
    const [{ run }, csv] = await Promise.all([
      apiRequest<{ run: RunRecord }>(`/runs/${encodeURIComponent(runId)}`),
      apiRequest<CsvPageResponse>(`/runs/${encodeURIComponent(runId)}/csv`, {
        query: { page, page_size: 25 },
      }),
    ]);
    detailRun.value = run;
    csvPageData.value = csv;
  } catch (err) {
    csvError.value = err instanceof Error ? err.message : '读取运行详情失败。';
  }
}

watch(
  () => [props.route.view, props.route.id] as const,
  ([view, id]) => {
    detailTab.value = 'overview';
    outputFeedback.value = '';
    if (view === 'run' && id) {
      void loadRunDetailAndCsv(id, 1);
    }
  },
  { immediate: true },
);

async function changeCsvPage(nextPage: number) {
  if (!activeRun.value) return;
  try {
    csvPageData.value = await apiRequest<CsvPageResponse>(
      `/runs/${encodeURIComponent(activeRun.value.id)}/csv`,
      { query: { page: nextPage, page_size: 25 } },
    );
  } catch (err) {
    csvError.value = err instanceof Error ? err.message : '读取 CSV 分页失败。';
  }
}

async function refreshWorkspaceOutput() {
  const r = activeRun.value;
  if (!r || refreshingOutput.value) return;
  refreshingOutput.value = true;
  outputFeedback.value = '';
  try {
    const res = await apiRequest<{ run: RunRecord }>(
      `/runs/${encodeURIComponent(r.id)}/refresh-output`,
      { method: 'POST', body: {} },
    );
    detailRun.value = res.run;
    const idx = store.runs.findIndex((item) => item.id === r.id);
    if (idx !== -1) store.runs[idx] = res.run;
    await changeCsvPage(1);
    detailTab.value = 'csv';
  } catch (err) {
    outputFeedback.value = err instanceof Error ? err.message : '读取工作区产物失败。';
  } finally {
    refreshingOutput.value = false;
  }
}

const runReports = computed(() =>
  store.reports.filter((rep) => activeRun.value && rep.runs.includes(activeRun.value.id)),
);

const runDetailTabs = computed(() => {
  const r = activeRun.value;
  if (!r) return [];
  return [
    { id: 'overview', label: '结果概览', visible: true },
    { id: 'metrics', label: 'metrics.json', visible: isComparable(r) },
    { id: 'csv', label: 'result.csv', visible: r.state === '已完成' || csvPageData.value.headers.length > 0 },
    { id: 'config', label: 'config.json', visible: Boolean(r.config) },
    { id: 'meta', label: 'run_meta.json', visible: true },
    { id: 'error', label: '错误日志', visible: Boolean(r.error) },
    { id: 'build', label: '编译日志', visible: Boolean(r.buildLog) },
  ].filter((t) => t.visible);
});

const runDetailJsonText = computed(() => {
  const r = activeRun.value;
  if (!r) return '';
  if (detailTab.value === 'error') return r.error || '';
  if (detailTab.value === 'build') return r.buildLog || '';
  if (detailTab.value === 'config') return JSON.stringify(r.config, null, 2);
  if (detailTab.value === 'meta') {
    return JSON.stringify(
      {
        run_id: r.id,
        server: r.executedOn,
        target_server: r.server,
        dataset_id: r.dataset,
        dataset_name: r.datasetLabel,
        output_path: r.outputPath,
        requested_numa_count: r.numaCount,
        ...(r.requestedNumaIds ? { requested_numa_ids: r.requestedNumaIds } : {}),
        numa_ids: r.executedOn ? r.numaIds : [],
        gpu_ids: r.executedOn ? r.gpuIds : [],
        binding: r.executedOn ? r.binding : null,
        elapsed: r.elapsed || '—',
        exit_code: r.exitCode,
        status: r.state,
      },
      null,
      2,
    );
  }
  return JSON.stringify(
    r.metricsDocument || { summary: r.metrics || {}, artifacts: r.artifacts || {} },
    null,
    2,
  );
});

function formatMetric(val: unknown): string {
  if (val === null || val === undefined) return '—';
  if (typeof val === 'number') {
    return val.toLocaleString('en-US', { maximumFractionDigits: 4 });
  }
  return String(val);
}

// 对比页逻辑
const comparedRuns = computed(() => {
  const ids =
    props.route.view === 'comparison'
      ? (props.route.id || '').split(',').filter(Boolean)
      : selectedForCompare.value;
  return ids
    .map((id) => store.runs.find((r) => r.id === id))
    .filter((r): r is RunRecord => Boolean(r && isComparable(r)));
});

const unionMetrics = computed(() => [
  ...new Set(comparedRuns.value.flatMap((r) => Object.keys(r.metrics || {}))),
]);

const numericMetrics = computed(() =>
  unionMetrics.value.filter((k) => comparedRuns.value.some((r) => typeof r.metrics[k] === 'number')),
);

watch(
  numericMetrics,
  (list) => {
    if (!list.includes(chartMetric.value)) {
      chartMetric.value = list[0] || '';
    }
  },
  { immediate: true },
);

function chartBarWidth(run: RunRecord): number {
  const key = chartMetric.value;
  const val = typeof run.metrics[key] === 'number' ? (run.metrics[key] as number) : 0;
  const max = Math.max(
    0,
    ...comparedRuns.value.map((r) => (typeof r.metrics[key] === 'number' ? (r.metrics[key] as number) : 0)),
  );
  return max > 0 ? Math.max(0, (val / max) * 100) : 0;
}
</script>

<template>
  <section v-if="route.view === 'runs'" aria-label="实验运行">
    <div data-tour="runs-toolbar" class="section-heading run-toolbar">
      <div class="button-row wrap">
        <select v-model="runHost" class="field-select" aria-label="服务器">
          <option value="">全部机器</option>
          <option v-for="host in runHosts" :key="host" :value="host">{{ host }}</option>
        </select>
        <select v-model="runStatus" class="field-select" aria-label="运行状态">
          <option value="">全部状态</option>
          <option>运行中</option>
          <option>排队中</option>
          <option>已完成</option>
          <option>失败</option>
          <option>已取消</option>
        </select>
        <TButton
          variant="outline"
          :disabled="selectedForCompare.length < 2"
          @click="openComparison()"
        >
          对比结果<span v-if="selectedForCompare.length">（{{ selectedForCompare.length }}）</span>
        </TButton>
      </div>
      <div class="button-row wrap">
        <TButton
          v-if="store.isDemo"
          variant="outline"
          :loading="advancing"
          @click="advanceQueue"
        >
          推进模拟调度
        </TButton>
        <TButton theme="primary" @click="emit('openNewTask')">
          <template #icon><LabIcon name="plus" /></template>
          新建任务
        </TButton>
      </div>
    </div>

    <div class="panel table-wrap">
      <table aria-label="实验运行列表">
        <thead>
          <tr>
            <th>
              <input
                type="checkbox"
                :checked="allComparableSelected"
                :disabled="!comparableRuns.length"
                aria-label="选择当前可对比的运行"
                @change="toggleSelectAll(($event.target as HTMLInputElement).checked)"
              />
            </th>
            <th>运行 ID / 算法</th>
            <th>数据集</th>
            <th>执行机器</th>
            <th>状态</th>
            <th>耗时</th>
            <th>结束时间</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="run in visibleRuns" :key="run.id">
            <td>
              <input
                v-if="isComparable(run)"
                v-model="selectedForCompare"
                type="checkbox"
                :value="run.id"
                :aria-label="`选择 ${run.id}`"
              />
            </td>
            <td>
              <code>{{ run.id }}</code>
              <small>{{ store.algoName(run.algo) }} · {{ run.version }}</small>
            </td>
            <td>{{ run.datasetLabel }}</td>
            <td>
              <code v-if="run.executedOn">{{ run.executedOn }}</code>
              <small v-else-if="run.state === '排队中'">目标 {{ run.server }}</small>
              <small v-else>未执行</small>
            </td>
            <td>
              <span class="status-chip" :class="statusColor(run.state)"><i />{{ run.state }}</span>
            </td>
            <td class="mono">{{ run.elapsed || '—' }}</td>
            <td>{{ run.date || '—' }}</td>
            <td>
              <div class="button-row">
                <a
                  class="text-button"
                  :href="`#runs/${encodeURIComponent(run.id)}`"
                  @click.prevent="emit('navigate', `runs/${encodeURIComponent(run.id)}`)"
                >{{ canCancel(run) ? '查看详情' : '查看结果' }}</a>
                <button
                  v-if="canCancel(run)"
                  type="button"
                  class="text-button danger-text"
                  @click="emit('openCancelRun', run)"
                >{{ run.state === '运行中' ? '取消运行' : '取消排队' }}</button>
                <button
                  v-else
                  type="button"
                  class="text-button danger-text"
                  @click="emit('openDeleteRun', run)"
                >删除</button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
      <div v-if="!visibleRuns.length" class="empty">
        <p>当前筛选下没有运行。</p>
      </div>
    </div>
  </section>

  <section v-else-if="route.view === 'run'" aria-label="运行详情">
    <div class="section-heading">
      <a class="text-button" href="#runs" @click.prevent="emit('navigate', 'runs')">返回实验运行</a>
      <TButton
        v-if="activeRun && canCancel(activeRun)"
        theme="danger"
        variant="outline"
        @click="emit('openCancelRun', activeRun)"
      >{{ activeRun.state === '运行中' ? '取消运行' : '取消排队' }}</TButton>
      <TButton
        v-else-if="activeRun"
        variant="outline"
        :loading="refreshingOutput"
        @click="refreshWorkspaceOutput"
      >读取工作区结果</TButton>
    </div>

    <template v-if="activeRun">
      <p v-if="outputFeedback" class="error-message folder-status" role="alert">{{ outputFeedback }}</p>
      <div class="section-heading">
        <h2 class="mono">{{ activeRun.id }}</h2>
        <span class="status-chip" :class="statusColor(activeRun.state)"><i />{{ activeRun.state }}</span>
      </div>

      <dl class="run-facts">
        <div>
          <dt>算法版本</dt>
          <dd>{{ store.algoName(activeRun.algo) }} · {{ activeRun.version }}</dd>
        </div>
        <div>
          <dt>数据集</dt>
          <dd>{{ activeRun.datasetLabel }}</dd>
        </div>
        <div>
          <dt>执行机器</dt>
          <dd>
            <code>{{ activeRun.executedOn || '未执行' }}</code>
            <small v-if="!activeRun.executedOn">目标 {{ activeRun.server }}</small>
          </dd>
        </div>
        <div>
          <dt>{{ activeRun.state === '排队中' ? '资源等待' : '资源绑定' }}</dt>
          <dd>{{ activeRun.executedOn || activeRun.state === '排队中' ? activeRun.binding : '—' }}</dd>
        </div>
        <div>
          <dt>耗时 / 退出码</dt>
          <dd>{{ activeRun.elapsed || '—' }} / {{ activeRun.exitCode ?? '—' }}</dd>
        </div>
        <div>
          <dt>output_path</dt>
          <dd><code>{{ activeRun.outputPath }}</code></dd>
        </div>
      </dl>

      <div class="segmented task-editor-tabs" aria-label="运行详情内容">
        <button
          v-for="tab in runDetailTabs"
          :key="tab.id"
          type="button"
          :class="{ chosen: detailTab === tab.id }"
          :aria-pressed="detailTab === tab.id"
          @click="detailTab = tab.id"
        >{{ tab.label }}</button>
      </div>

      <template v-if="detailTab === 'overview'">
        <div v-if="isComparable(activeRun)" class="panel table-wrap">
          <table aria-label="结果指标">
            <thead>
              <tr>
                <th>指标</th>
                <th>数值</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(val, name) in activeRun.metrics" :key="name">
                <th scope="row">{{ name }}</th>
                <td class="mono">{{ formatMetric(val) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <p v-else class="info-box">
          {{ canCancel(activeRun) ? '运行结束后，这里会显示实验结果。' : '这条运行没有结果指标。' }}
        </p>

        <section
          v-if="
            isComparable(activeRun) ||
            csvPageData.headers.length ||
            Object.keys(activeRun.artifacts || {}).length ||
            runReports.length
          "
          class="detail-body panel page-section"
        >
          <h3>产物与报告</h3>
          <div class="button-row wrap output-files">
            <button
              v-if="isComparable(activeRun)"
              type="button"
              class="text-button"
              @click="detailTab = 'metrics'"
            >
              <LabIcon name="file-text" />metrics.json
            </button>
            <button
              v-if="csvPageData.headers.length"
              type="button"
              class="text-button"
              @click="detailTab = 'csv'"
            >
              <LabIcon name="list" />result.csv
            </button>
          </div>
          <dl class="artifact-list">
            <div v-for="(file, label) in activeRun.artifacts" :key="label">
              <dt>{{ label }}</dt>
              <dd><code>{{ file }}</code></dd>
            </div>
          </dl>
          <div class="button-row wrap">
            <a
              v-for="rep in runReports"
              :key="rep.path"
              class="text-button"
              :href="`#reports/${encodeURIComponent(rep.path)}`"
              @click.prevent="emit('navigate', `reports/${encodeURIComponent(rep.path)}`)"
            >{{ rep.name }}</a>
          </div>
        </section>
      </template>

      <section v-else-if="detailTab === 'csv'" aria-label="result.csv 明细">
        <p v-if="csvError" class="error-message" role="alert">{{ csvError }}</p>
        <p v-else-if="!csvPageData.headers.length" class="info-box">
          此运行的 output_path 中没有可显示的 result.csv 数据。
        </p>
        <template v-else>
          <div class="section-heading">
            <code class="csv-path">{{ activeRun.outputPath }}result.csv</code>
            <span class="subtle">
              {{ csvPageData.truncated ? '预览前 ' : '' }}{{ csvPageData.totalRows }} 行 ·
              {{ csvPageData.headers.length }} 列
            </span>
          </div>
          <div class="panel table-wrap">
            <table class="csv-table" aria-label="result.csv 结果数据">
              <thead>
                <tr>
                  <th scope="col">行</th>
                  <th v-for="(col, i) in csvPageData.headers" :key="i" scope="col">{{ col }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(row, i) in csvPageData.rows" :key="i">
                  <th scope="row" class="mono">{{ (csvPageData.page - 1) * 25 + i + 1 }}</th>
                  <td v-for="(_, colIdx) in csvPageData.headers" :key="colIdx">
                    {{ row[colIdx] ?? '' }}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <p v-if="!csvPageData.totalRows" class="diff-note">CSV 只有表头。</p>
          <div v-if="csvPageData.totalPages > 1" class="button-row csv-pagination">
            <TButton
              size="small"
              variant="outline"
              :disabled="csvPageData.page <= 1"
              @click="changeCsvPage(csvPageData.page - 1)"
            >上一页</TButton>
            <span>第 {{ csvPageData.page }} / {{ csvPageData.totalPages }} 页</span>
            <TButton
              size="small"
              variant="outline"
              :disabled="csvPageData.page >= csvPageData.totalPages"
              @click="changeCsvPage(csvPageData.page + 1)"
            >下一页</TButton>
          </div>
        </template>
      </section>

      <pre v-else class="json-preview run-json">{{ runDetailJsonText }}</pre>
    </template>
    <div v-else class="panel empty">
      <p>找不到此运行。</p>
    </div>
  </section>

  <section v-else aria-label="运行结果对比">
    <div class="section-heading">
      <h2>运行结果对比</h2>
      <a class="text-button" href="#runs" @click.prevent="emit('navigate', 'runs')">返回实验运行</a>
    </div>

    <template v-if="comparedRuns.length >= 2">
      <div class="panel table-wrap comparison-table">
        <table>
          <thead>
            <tr>
              <th>指标</th>
              <th v-for="r in comparedRuns" :key="r.id">
                <a
                  class="text-button"
                  :href="`#runs/${encodeURIComponent(r.id)}`"
                  @click.prevent="emit('navigate', `runs/${encodeURIComponent(r.id)}`)"
                >{{ r.id }}</a>
                <small>{{ r.version }} · {{ r.datasetLabel }}</small>
                <small class="mono">{{ r.executedOn || '未执行' }}</small>
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="metric in unionMetrics" :key="metric">
              <th scope="row">{{ metric }}</th>
              <td v-for="r in comparedRuns" :key="r.id">{{ formatMetric(r.metrics[metric]) }}</td>
            </tr>
          </tbody>
        </table>
      </div>

      <div v-if="numericMetrics.length" class="chart-box">
        <label>
          图表指标
          <select v-model="chartMetric">
            <option v-for="k in numericMetrics" :key="k" :value="k">{{ k }}</option>
          </select>
        </label>
        <div v-for="(r, idx) in comparedRuns" :key="r.id" class="chart-row">
          <code>{{ r.id }}</code>
          <span class="chart-track">
            <i
              :style="{
                width: `${chartBarWidth(r)}%`,
                background: CHART_COLORS[idx % CHART_COLORS.length],
              }"
            />
          </span>
          <strong>{{ formatMetric(r.metrics[chartMetric]) }}</strong>
        </div>
      </div>
    </template>
    <p v-else class="info-box">请选择至少两条有结果的运行。</p>
  </section>
</template>
