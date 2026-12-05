import { computed, reactive, ref } from 'vue';
import { defineStore } from 'pinia';
import { apiRequest } from '@/api/client';
import type {
  AlgorithmItem,
  BootstrapResponse,
  DatasetItem,
  DeviceBenchmarkResult,
  InboxItem,
  ModeState,
  PairBenchmarkResult,
  ReportItem,
  RunRecord,
  ServerItem,
  WorkspaceGroup,
} from '@/types/labops';

export interface DraftReviewSession {
  parent: string;
  version: string;
  summary: string;
  manualMessage: boolean;
}

export const useLabOpsStore = defineStore('labops', () => {
  const ready = ref(false);
  const connectionError = ref('');
  const scanningFolder = ref(false);
  const scannedAt = ref(0);

  const workspaces = ref<WorkspaceGroup[]>([]);
  const activeGroup = ref('');
  const tags = ref<string[]>([]);

  const algorithms = ref<AlgorithmItem[]>([]);
  const datasets = ref<DatasetItem[]>([]);
  const servers = ref<ServerItem[]>([]);
  const deviceBenchmarks = ref<Record<string, DeviceBenchmarkResult>>({});
  const pairBenchmarks = ref<Record<string, PairBenchmarkResult>>({});
  const probeInterval = ref(30);
  const probeTime = ref('等待探测');

  const inbox = ref<InboxItem[]>([]);
  const runs = ref<RunRecord[]>([]);
  const reports = ref<ReportItem[]>([]);
  const mode = reactive<ModeState>({
    active: false,
    limit: 3,
    submitted: 0,
    timeout: 30,
    allowed: [],
    numa: [],
    gpu: [],
    last: '',
  });

  // 跨页面保留草稿审阅表单内容 (从逐文件 Diff 返回时不丢失)
  const draftSessions = reactive<Record<string, DraftReviewSession>>({});

  const toastMessage = ref('');
  let toastTimer: ReturnType<typeof setTimeout> | undefined;
  let eventSource: EventSource | null = null;

  function notify(msg: string) {
    toastMessage.value = msg;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      toastMessage.value = '';
    }, 3200);
  }

  function syncDraftSessions(items: InboxItem[]) {
    for (const item of items) {
      if (item.type !== 'version') continue;
      const existing = draftSessions[item.id];
      if (!existing) {
        draftSessions[item.id] = {
          parent: item.parent || '',
          version: item.version || '',
          summary: item.summary || '',
          manualMessage: false,
        };
      } else if (!existing.manualMessage) {
        existing.summary = item.summary || '';
      }
    }
  }

  function applyBootstrap(data: BootstrapResponse) {
    workspaces.value = data.workspaces;
    activeGroup.value = data.activeGroup;
    tags.value = data.tags;
    algorithms.value = data.algorithms;
    datasets.value = data.datasets;
    servers.value = data.servers;
    deviceBenchmarks.value = data.deviceBenchmarks;
    pairBenchmarks.value = data.pairBenchmarks;
    probeInterval.value = data.probeInterval;
    probeTime.value = data.probeTime;
    inbox.value = data.inbox;
    syncDraftSessions(data.inbox);
    runs.value = data.runs;
    reports.value = data.reports;
    Object.assign(mode, data.mode);
    scannedAt.value = data.scannedAt;
    ready.value = true;
    connectionError.value = '';
  }

  async function bootstrap() {
    try {
      const data = await apiRequest<BootstrapResponse>('/bootstrap');
      applyBootstrap(data);
    } catch (err) {
      connectionError.value = err instanceof Error ? err.message : '无法连接本地工作区后端服务。';
    }
  }

  async function refreshInbox(manual = false) {
    if (manual) scanningFolder.value = true;
    try {
      const res = await apiRequest<{
        items: InboxItem[];
        algorithms: AlgorithmItem[];
        datasets: DatasetItem[];
        reports: ReportItem[];
        scannedAt: number;
      }>('/inbox/refresh', { method: 'POST', body: {} });
      inbox.value = res.items;
      syncDraftSessions(res.items);
      algorithms.value = res.algorithms;
      datasets.value = res.datasets;
      reports.value = res.reports;
      scannedAt.value = res.scannedAt;
      connectionError.value = '';
    } catch (err) {
      connectionError.value = err instanceof Error ? err.message : '刷新工作区失败。';
    } finally {
      if (manual) scanningFolder.value = false;
    }
  }

  function connectEvents() {
    if (eventSource) return;
    eventSource = new EventSource('/api/events');
    eventSource.addEventListener('inbox.updated', () => {
      void refreshInbox(false);
    });
    eventSource.addEventListener('server.probed', async () => {
      try {
        const s = await apiRequest<{
          servers: ServerItem[];
          deviceBenchmarks: Record<string, DeviceBenchmarkResult>;
          pairBenchmarks: Record<string, PairBenchmarkResult>;
          probeInterval: number;
          probeTime: string;
        }>('/servers');
        servers.value = s.servers;
        deviceBenchmarks.value = s.deviceBenchmarks;
        pairBenchmarks.value = s.pairBenchmarks;
        probeInterval.value = s.probeInterval;
        probeTime.value = s.probeTime;
      } catch {
        /* ignore transient */
      }
    });
    eventSource.addEventListener('benchmark.updated', async () => {
      try {
        const s = await apiRequest<{
          deviceBenchmarks: Record<string, DeviceBenchmarkResult>;
          pairBenchmarks: Record<string, PairBenchmarkResult>;
        }>('/servers');
        deviceBenchmarks.value = s.deviceBenchmarks;
        pairBenchmarks.value = s.pairBenchmarks;
      } catch {
        /* ignore */
      }
    });
    eventSource.addEventListener('run.updated', async () => {
      try {
        const r = await apiRequest<{ runs: RunRecord[] }>('/runs');
        runs.value = r.runs;
      } catch {
        /* ignore */
      }
    });
    eventSource.addEventListener('mode.changed', async () => {
      try {
        const m = await apiRequest<ModeState>('/mode');
        Object.assign(mode, m);
      } catch {
        /* ignore */
      }
    });
    eventSource.addEventListener('catalog.updated', () => {
      void bootstrap();
    });
  }

  function disconnectEvents() {
    eventSource?.close();
    eventSource = null;
  }

  async function selectGroup(groupId: string) {
    activeGroup.value = groupId;
    try {
      await apiRequest('/workspaces/active', { method: 'POST', body: { workspace_id: groupId } });
    } catch {
      /* keep UI responsive */
    }
  }

  const groupRequiredTags = computed(
    () => workspaces.value.find((w) => w.id === activeGroup.value)?.tags || [],
  );

  function matchesGroupTags(itemTags: string[], groupId = activeGroup.value): boolean {
    if (!groupId) return true;
    const req = workspaces.value.find((w) => w.id === groupId)?.tags || [];
    return req.every((t) => itemTags.includes(t));
  }

  function jobMatchesGroup(
    job: { algo: string; dataset?: string; tags?: string[] },
    groupId = activeGroup.value,
  ): boolean {
    if (!groupId) return true;
    const algo = algorithms.value.find((a) => a.id === job.algo);
    const ds = datasets.value.find((d) => d.id === job.dataset || d.name === job.dataset);
    const algoOk = matchesGroupTags(algo?.tags || job.tags || [], groupId);
    const dsOk = !job.dataset || (ds ? matchesGroupTags(ds.tags, groupId) : false);
    return algoOk && dsOk;
  }

  function algoName(id: string): string {
    return algorithms.value.find((a) => a.id === id)?.name || id;
  }

  function datasetName(idOrName: string): string {
    return datasets.value.find((d) => d.id === idOrName || d.name === idOrName)?.name || idOrName;
  }

  const runningBindingsByHost = computed(() => {
    const map = new Map<string, { numa: Map<number, string>; gpu: Map<number, string> }>();
    for (const r of runs.value) {
      if (r.state !== '运行中') continue;
      const srv = r.executedOn || r.server;
      if (!map.has(srv)) map.set(srv, { numa: new Map(), gpu: new Map() });
      const entry = map.get(srv)!;
      for (const nid of r.numaIds || []) entry.numa.set(nid, r.id);
      for (const gid of r.gpuIds || []) entry.gpu.set(gid, r.id);
    }
    return map;
  });

  function ownerOfDevice(hostId: string, kind: 'numa' | 'gpu', id: number): string | undefined {
    return runningBindingsByHost.value.get(hostId)?.[kind].get(id);
  }

  function isNumaFree(host: ServerItem, id: number): boolean {
    return (
      host.ready &&
      Boolean(host.numa[id]) &&
      host.numa[id].cpu < host.cpuThreshold &&
      !ownerOfDevice(host.id, 'numa', id)
    );
  }

  function isGpuFree(host: ServerItem, id: number): boolean {
    return (
      host.ready &&
      (host.gpuBusy[id] ?? 0) < host.gpuThreshold &&
      !ownerOfDevice(host.id, 'gpu', id)
    );
  }

  function availableGpuCount(host: ServerItem): number {
    return host.gpu.filter((_, idx) => isGpuFree(host, idx)).length;
  }

  const folderStatusLabel = computed(() => {
    if (connectionError.value) return '';
    if (!scannedAt.value) return '正在连接 exp_workspace/';
    const t = new Date(scannedAt.value).toLocaleTimeString('zh-CN', { hour12: false });
    return `exp_workspace/ · 自动扫描 · ${t}`;
  });

  return {
    ready,
    connectionError,
    scanningFolder,
    scannedAt,
    folderStatusLabel,
    workspaces,
    activeGroup,
    groupRequiredTags,
    tags,
    algorithms,
    datasets,
    servers,
    deviceBenchmarks,
    pairBenchmarks,
    probeInterval,
    probeTime,
    inbox,
    runs,
    reports,
    mode,
    draftSessions,
    toastMessage,
    notify,
    bootstrap,
    refreshInbox,
    connectEvents,
    disconnectEvents,
    selectGroup,
    matchesGroupTags,
    jobMatchesGroup,
    algoName,
    datasetName,
    ownerOfDevice,
    isNumaFree,
    isGpuFree,
    availableGpuCount,
  };
});
