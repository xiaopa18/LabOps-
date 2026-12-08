import { computed, ref, watch } from 'vue';
import type { GlobalConfigProvider } from 'tdesign-vue-next';
import enUS from 'tdesign-vue-next/es/locale/en_US';
import zhCN from 'tdesign-vue-next/es/locale/zh_CN';

export type Locale = 'zh-CN' | 'en';

const STORAGE_KEY = 'labops-locale';

function detectInitialLocale(): Locale {
  try {
    const saved = window.localStorage.getItem(STORAGE_KEY);
    if (saved === 'en' || saved === 'zh-CN') {
      return saved;
    }
  } catch {
    /* ignore storage restrictions */
  }
  const nav = typeof navigator !== 'undefined' ? (navigator.language || '').toLowerCase() : 'zh-cn';
  return nav.startsWith('zh') ? 'zh-CN' : 'en';
}

const locale = ref<Locale>(detectInitialLocale());
const isEn = computed(() => locale.value === 'en');
const tdesignLocale = computed<GlobalConfigProvider>(
  () => (locale.value === 'en' ? enUS : zhCN) as unknown as GlobalConfigProvider,
);

function applyDocumentLocale(current: Locale) {
  if (typeof document === 'undefined') return;
  document.documentElement.lang = current;
  document.title =
    current === 'en'
      ? 'LabOps · Research Experiment Platform'
      : 'LabOps · 科研实验管理';
}

applyDocumentLocale(locale.value);

watch(locale, (next) => {
  try {
    window.localStorage.setItem(STORAGE_KEY, next);
  } catch {
    /* ignore */
  }
  applyDocumentLocale(next);
});

export function setLocale(next: Locale) {
  locale.value = next;
}

export function toggleLocale() {
  locale.value = locale.value === 'en' ? 'zh-CN' : 'en';
}

/**
 * 零遗漏响应式双语文案选择器：在 Vue 模板与 computed 中均自动追踪 locale 依赖。
 */
export function tr(zh: string, en: string): string {
  return locale.value === 'en' ? en : zh;
}

const RUN_STATE_EN: Record<string, string> = {
  运行中: 'Running',
  排队中: 'Queued',
  已完成: 'Completed',
  失败: 'Failed',
  已取消: 'Cancelled',
};

export function formatRunState(state: string): string {
  if (locale.value !== 'en') return state;
  return RUN_STATE_EN[state] || state;
}

export function formatProbeTime(raw: string): string {
  if (!raw || locale.value !== 'en') return raw;
  if (raw === '等待首次探测') return 'Awaiting first probe';
  if (raw === '等待探测') return 'Awaiting probe';
  if (raw.startsWith('最近探测 ')) {
    return `Last probed ${raw.slice('最近探测 '.length)}`;
  }
  return raw;
}

export function formatBindingText(raw?: string | null): string {
  if (!raw || locale.value !== 'en') return raw || '';
  if (raw === '共享 CPU') return 'Shared CPU';
  if (raw === '等待调度') return 'Waiting to schedule';
  if (raw === '等待实时负载空闲') return 'Waiting for idle load';
  if (raw === '正在终止远端进程…') return 'Stopping remote process…';
  if (raw === '超时终止远端进程中…') return 'Terminating timed-out remote process…';
  if (raw === '等待目标服务器恢复在线') return 'Waiting for target server to come online';

  let out = raw;
  out = out.replace(/^共享 CPU\s*\/\s*/, 'Shared CPU / ');
  if (out.startsWith('等待 ')) {
    out = 'Waiting for ' + out.slice(3);
  }
  out = out
    .replace(/\s*和\s*/g, ' & ')
    .replace(/白名单内空闲 NUMA 节点/g, 'whitelisted idle NUMA nodes')
    .replace(/空闲 CPU（整机实时负载高于阈值）/g, 'idle CPU (host load above threshold)')
    .replace(/GPU 亲和 (NUMA [0-9,\s]+) 实时负载繁忙/g, 'GPU-affine $1 busy')
    .replace(/(\d+)\s*个空闲 NUMA 节点/g, '$1 idle NUMA node(s)')
    .replace(/(\d+)\s*个 NUMA 节点/g, '$1 NUMA node(s)')
    .replace(/(\d+)\s*块 GPU/g, '$1 GPU(s)')
    .replace(/（驱动异常暂不可调度）/g, ' (driver error, scheduling paused)')
    .replace(/（实时空闲\s*(\d+)）/g, ' ($1 idle now)')
    .replace(/（可用\s*(\d+)）/g, ' ($1 free)');
  return out;
}

const EXACT_BACKEND_EN: Record<string, string> = {
  '本地工作区后端服务未连接。': 'Local workspace backend service is disconnected.',
  '请求本地工作区接口失败。': 'Request to local workspace API failed.',
  '无法连接本地工作区后端服务。': 'Unable to connect to local workspace backend service.',
  '刷新工作区失败。': 'Failed to refresh workspace.',
  '已手动切回审阅模式。': 'Manually switched back to Review Mode.',
  '已达到最大自动提交次数，系统切回审阅模式。':
    'Reached maximum auto-submission limit; switched back to Review Mode.',
  '单任务已达到超时上限，系统切回审阅模式。':
    'Single-task timeout reached; switched back to Review Mode.',
  '任务请求白名单之外的资源，已切回审阅模式。':
    'Task requested resources outside whitelist; switched back to Review Mode.',
  '任务请求白名单之外的服务器，已切回审阅模式。':
    'Task requested a server outside whitelist; switched back to Review Mode.',
  '任务未申请任何白名单允许的 NUMA 或 GPU 资源，已切回审阅模式。':
    'Task requested no whitelisted NUMA or GPU resources; switched back to Review Mode.',
  '批量自动任务数量超出本轮剩余自动提交上限，系统切回审阅模式。':
    'Batch size exceeded remaining auto-submission quota; switched back to Review Mode.',
  '暂无满足空闲阈值的排队任务': 'No queued tasks currently meet idle thresholds',
  '当前没有可测的设备组合。': 'No testable device pairs currently available.',
  '空文件。': 'Empty file.',
  '二进制或非 UTF-8 文本文件，不展示逐行差异。':
    'Binary or non-UTF-8 file; line-by-line diff is omitted.',
  '文件较大，仅校验快照指纹，不展开逐行差异。':
    'Large file; snapshot hash verified without line-by-line diff.',
};

export function translateBackendMessage(raw?: string | null): string {
  if (!raw || locale.value !== 'en') return raw || '';
  const trimmed = raw.trim();
  if (EXACT_BACKEND_EN[trimmed]) return EXACT_BACKEND_EN[trimmed];

  let m: RegExpMatchArray | null;
  m = trimmed.match(/^校验通过，可以提交\s*(\d+)\s*个任务。$/);
  if (m) return `Validation passed: ${m[1]} task(s) ready to submit.`;

  m = trimmed.match(/^已归档\s*(\d+)\s*项，已启动\s*(\d+)\s*项$/);
  if (m) return `Archived ${m[1]} run(s), launched ${m[2]} run(s)`;

  m = trimmed.match(/^(.+?)\s*已自动冻结并进入队列$/);
  if (m) return `${m[1]} frozen as auto version and enqueued`;

  m = trimmed.match(/^已保存\s*(\d+)\s*个有向组合的(模拟结果|实测结果)。$/);
  if (m) {
    const kind = m[2] === '模拟结果' ? 'simulated result(s)' : 'measured result(s)';
    return `Saved ${m[1]} directed pair ${kind}.`;
  }

  m = trimmed.match(
    /^(模拟测试完成|基准测试完成)：(\d+)\s*个 NUMA、(\d+)\s*块 GPU、(\d+)\s*块磁盘。(?:已跳过占用中的\s*(.+)。)?$/,
  );
  if (m) {
    const prefix = m[1] === '模拟测试完成' ? 'Simulated benchmark finished' : 'Benchmark finished';
    const skip = m[5] ? ` Skipped busy ${m[5].replace(/、/g, ', ')}.` : '';
    return `${prefix}: ${m[2]} NUMA, ${m[3]} GPU, ${m[4]} disk(s).${skip}`;
  }

  return raw;
}

export function useI18n() {
  return {
    locale,
    isEn,
    tdesignLocale,
    setLocale,
    toggleLocale,
    tr,
    formatRunState,
    formatProbeTime,
    formatBindingText,
    translateBackendMessage,
  };
}
