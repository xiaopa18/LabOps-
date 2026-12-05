<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { Button as TButton } from 'tdesign-vue-next';
import { apiRequest } from '@/api/client';
import DeviceBenchmarkCard from '@/components/DeviceBenchmarkCard.vue';
import LabIcon from '@/components/LabIcon.vue';
import LabMeter from '@/components/LabMeter.vue';
import SmoothFold from '@/components/SmoothFold.vue';
import StreamingText from '@/components/StreamingText.vue';
import { useLabOpsStore } from '@/stores/labops';
import type { DeviceBenchmarkResult, PairBenchmarkResult, ServerItem } from '@/types/labops';
import type { ParsedRoute } from '@/utils/route';

defineProps<{
  route: ParsedRoute;
}>();

const emit = defineEmits<{
  navigate: [hash: string];
  openAddServer: [];
  openEditServer: [server: ServerItem];
  openDeleteServer: [server: ServerItem];
  openProbeInterval: [];
}>();

const store = useLabOpsStore();

const selectedHostId = ref('');
const resourceView = ref<'all' | 'numa' | 'gpu' | 'disk'>('all');
const focusedNuma = ref<number | null>(null);
const showProbeDetails = ref(false);
const probing = ref(false);
const testingHost = ref(false);
const showDeviceResults = ref(true);
const benchmarkNotice = ref('');

const crossKind = ref<'gpu' | 'numa'>('gpu');
const crossSource = ref<number | null>(null);
const crossTarget = ref<number | null>(null);
const crossMessage = ref('');
const testingPairs = ref(false);

const selectedHost = computed<ServerItem | undefined>(
  () => store.servers.find((h) => h.id === selectedHostId.value) || store.servers[0],
);

watch(
  () => store.servers,
  (list) => {
    if (list.length && !list.some((s) => s.id === selectedHostId.value)) {
      selectedHostId.value = list[0].id;
    }
  },
  { immediate: true },
);

function selectHost(host: ServerItem) {
  selectedHostId.value = host.id;
  focusedNuma.value = null;
  resourceView.value = 'all';
  showProbeDetails.value = false;
  showDeviceResults.value = true;
  benchmarkNotice.value = '';
}

function selectHostById(id: string) {
  const found = store.servers.find((h) => h.id === id);
  if (found) selectHost(found);
}

function toggleFocusNuma(id: number) {
  focusedNuma.value = focusedNuma.value === id ? null : id;
}

const resourceTabs = computed(() => {
  const host = selectedHost.value;
  if (!host) return [];
  return [
    { id: 'all' as const, label: '全部资源' },
    { id: 'numa' as const, label: `NUMA ${host.numa.length}` },
    { id: 'gpu' as const, label: `GPU ${host.gpu.length}` },
    { id: 'disk' as const, label: `磁盘 ${host.drives.length}` },
  ];
});

function gpusOnNuma(host: ServerItem, numaId: number): number[] {
  return (host.gpuNuma || []).flatMap((n, gpuIdx) => (n === numaId ? [gpuIdx] : []));
}

function gpuMemPct(mem?: { used: number; capacity: number }): number | undefined {
  return mem && mem.capacity > 0 ? Math.round((mem.used / mem.capacity) * 100) : undefined;
}

function gpuMemLabel(mem?: { used: number; capacity: number }): string {
  return mem ? `${mem.used} / ${mem.capacity} GB` : '';
}

function deviceResult(host: ServerItem, kind: 'numa' | 'gpu' | 'disk', id: number | string): DeviceBenchmarkResult | undefined {
  return store.deviceBenchmarks[`${host.id}/${kind}/${id}`];
}

const hostHasResults = computed(() => {
  const host = selectedHost.value;
  if (!host) return false;
  return Object.keys(store.deviceBenchmarks).some((k) => k.startsWith(`${host.id}/`));
});

async function probeNow() {
  if (probing.value) return;
  probing.value = true;
  try {
    const res = await apiRequest<{
      servers: ServerItem[];
      probeInterval: number;
      probeTime: string;
    }>('/servers/probe', { method: 'POST', body: {} });
    store.servers = res.servers;
    store.probeInterval = res.probeInterval;
    store.probeTime = res.probeTime;
  } catch (err) {
    store.notify(err instanceof Error ? err.message : '探测失败');
  } finally {
    setTimeout(() => {
      probing.value = false;
    }, 450);
  }
}

async function runSingleHostBench() {
  const host = selectedHost.value;
  if (!host || !host.ready || testingHost.value) return;
  testingHost.value = true;
  benchmarkNotice.value = '';
  try {
    const res = await apiRequest<{
      notice: string;
      deviceBenchmarks: Record<string, DeviceBenchmarkResult>;
    }>(`/servers/${encodeURIComponent(host.id)}/benchmarks/single`, { method: 'POST', body: {} });
    store.deviceBenchmarks = res.deviceBenchmarks;
    showDeviceResults.value = true;
    benchmarkNotice.value = res.notice;
  } catch (err) {
    benchmarkNotice.value = err instanceof Error ? err.message : '设备基准测试失败。';
  } finally {
    testingHost.value = false;
  }
}

// 跨设备有向基准矩阵逻辑
const crossIds = computed<number[]>(() => {
  const host = selectedHost.value;
  if (!host || !host.ready) return [];
  const list = crossKind.value === 'gpu' ? host.gpu : host.numa;
  return list.map((_, idx) => idx);
});

const crossAvailable = computed<number[]>(() => {
  const host = selectedHost.value;
  if (!host || !host.ready) return [];
  return crossIds.value.filter((id) =>
    crossKind.value === 'gpu' ? store.isGpuFree(host, id) : !store.ownerOfDevice(host.id, 'numa', id),
  );
});

watch(
  [crossKind, selectedHost],
  () => {
    const choices = crossAvailable.value.length >= 2 ? crossAvailable.value : crossIds.value;
    crossSource.value = choices[0] ?? null;
    crossTarget.value = choices[1] ?? null;
    crossMessage.value = '';
  },
  { immediate: true },
);

function deviceLabel(kind: 'gpu' | 'numa' | 'disk', id: number | string): string {
  if (kind === 'gpu') return `GPU ${id}`;
  if (kind === 'numa') return `NUMA ${id}`;
  return `/dev/${id}`;
}

function pairResult(source: number | null, target: number | null): PairBenchmarkResult | undefined {
  const host = selectedHost.value;
  if (!host || source === null || target === null) return undefined;
  return store.pairBenchmarks[`${host.id}/${crossKind.value}/${source}/${target}`];
}

const selectedPair = computed(() => pairResult(crossSource.value, crossTarget.value));
const pairValid = computed(
  () =>
    crossSource.value !== null &&
    crossTarget.value !== null &&
    crossSource.value !== crossTarget.value &&
    crossIds.value.includes(crossSource.value) &&
    crossIds.value.includes(crossTarget.value),
);

function benchFmt(val?: number): string {
  if (typeof val !== 'number' || !Number.isFinite(val)) return '—';
  return val.toLocaleString('en-US', { maximumFractionDigits: 1 });
}

async function runPairBench(batch: boolean) {
  const host = selectedHost.value;
  if (!host || testingPairs.value) return;
  if (!batch && !pairValid.value) return;
  testingPairs.value = true;
  crossMessage.value = '';
  try {
    const res = await apiRequest<{
      message: string;
      pairBenchmarks: Record<string, PairBenchmarkResult>;
    }>(`/servers/${encodeURIComponent(host.id)}/benchmarks/pair`, {
      method: 'POST',
      body: {
        kind: crossKind.value,
        batch,
        source: crossSource.value,
        target: crossTarget.value,
      },
    });
    store.pairBenchmarks = res.pairBenchmarks;
    crossMessage.value = res.message;
  } catch (err) {
    crossMessage.value = err instanceof Error ? err.message : '跨设备基准测试失败。';
  } finally {
    testingPairs.value = false;
  }
}

defineExpose({ selectHost });
</script>

<template>
  <template v-if="route.view === 'servers'">
    <div v-if="selectedHost" class="compute-workspace">
      <section class="host-master" aria-labelledby="inventory-title">
        <div class="section-heading secondary">
          <div>
            <h2 id="inventory-title">服务器列表</h2>
            <p class="probe-status">
              每 {{ store.probeInterval }} 秒探测
              <span aria-hidden="true">·</span>
              <StreamingText v-if="probing" text="正在探测服务器" />
              <span v-else>{{ store.probeTime }}</span>
            </p>
          </div>
          <div class="button-row">
            <TButton size="small" variant="outline" :disabled="probing" @click="probeNow">
              <template #icon><LabIcon name="refresh" /></template>
              立即探测
            </TButton>
            <TButton size="small" variant="outline" @click="emit('openAddServer')">
              <template #icon><LabIcon name="plus" /></template>
              新增服务器
            </TButton>
          </div>
        </div>

        <div class="table-wrap host-inventory">
          <table aria-label="服务器列表">
            <thead>
              <tr>
                <th scope="col">SSH 主机</th>
                <th scope="col">状态</th>
                <th scope="col">NUMA 节点</th>
                <th scope="col">可调度 GPU</th>
                <th scope="col">磁盘使用率</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="host in store.servers"
                :key="host.id"
                :class="{ 'host-selected': host.id === selectedHost.id }"
                @click="selectHost(host)"
              >
                <th scope="row">
                  <button
                    type="button"
                    class="host-name"
                    :aria-pressed="host.id === selectedHost.id"
                    @click.stop="selectHost(host)"
                  >
                    <LabIcon name="server" />
                    <code>{{ host.id }}</code>
                  </button>
                  <span class="host-caption">{{ host.title }}</span>
                </th>
                <td>
                  <span class="status-chip" :class="host.ready ? 'green' : 'neutral'">
                    <i />{{ host.ready ? '在线' : '离线' }}
                  </span>
                </td>
                <td>{{ host.numa.length || '—' }}</td>
                <td>{{ host.ready ? `${store.availableGpuCount(host)} / ${host.gpu.length}` : '—' }}</td>
                <td><LabMeter name="磁盘使用率" :value="host.ready ? host.disk : undefined" /></td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section data-tour="server-detail" class="host-detail" :aria-label="`${selectedHost.id} 资源详情`">
        <div class="section-heading host-heading">
          <div>
            <h2 class="mono">{{ selectedHost.id }}</h2>
            <p v-if="selectedHost.ready">
              {{ selectedHost.numa.length }} 个 NUMA 节点 · {{ selectedHost.gpu.length }} 块 GPU ·
              {{ selectedHost.drives.length }} 块盘
            </p>
            <p v-else>{{ selectedHost.lastError || 'SSH 探测未返回' }}</p>
          </div>
          <div class="button-row wrap">
            <TButton
              variant="text"
              :aria-expanded="showProbeDetails"
              aria-controls="probe-details"
              @click="showProbeDetails = !showProbeDetails"
            >
              探测详情<LabIcon class="fold-chevron" name="chevron-down" />
            </TButton>
            <a class="text-button" href="#benchmarks" @click.prevent="emit('navigate', 'benchmarks')">
              跨设备基准
            </a>
            <TButton
              theme="primary"
              :loading="testingHost"
              :disabled="!selectedHost.ready"
              @click="runSingleHostBench"
            >
              <template #icon><LabIcon v-if="!testingHost" name="zap" /></template>
              一键测试
            </TButton>
          </div>
        </div>

        <SmoothFold id="probe-details" :open="showProbeDetails">
          <dl class="probe-detail-layout">
            <div>
              <dt>SSH 命令</dt>
              <dd><code>{{ selectedHost.host }}</code></dd>
            </div>
            <div>
              <dt>探测周期</dt>
              <dd>
                {{ store.probeInterval }} 秒
                <button type="button" class="text-button" @click="emit('openProbeInterval')">
                  修改频率
                </button>
              </dd>
            </div>
            <div>
              <dt>可调度阈值</dt>
              <dd>
                NUMA CPU &lt; {{ selectedHost.cpuThreshold }}% · GPU 利用率 &lt;
                {{ selectedHost.gpuThreshold }}%
                <button type="button" class="text-button" @click="emit('openEditServer', selectedHost)">
                  设置
                </button>
              </dd>
            </div>
            <div>
              <dt>管理操作</dt>
              <dd>
                <button
                  type="button"
                  class="text-button danger-text"
                  @click="emit('openDeleteServer', selectedHost)"
                >
                  移除服务器
                </button>
              </dd>
            </div>
          </dl>
        </SmoothFold>

        <p v-if="benchmarkNotice" class="benchmark-notice" role="status">
          <StreamingText :text="benchmarkNotice" />
        </p>

        <template v-if="selectedHost.ready">
          <div class="resource-controls">
            <div class="segmented" role="tablist" aria-label="硬件资源显示">
              <button
                v-for="tab in resourceTabs"
                :key="tab.id"
                type="button"
                role="tab"
                :aria-selected="resourceView === tab.id"
                :class="{ chosen: resourceView === tab.id }"
                @click="resourceView = tab.id"
              >{{ tab.label }}</button>
            </div>
            <div class="button-row wrap">
              <button
                v-if="focusedNuma !== null"
                type="button"
                class="text-button topology-clear"
                @click="focusedNuma = null"
              >
                NUMA {{ focusedNuma }} 已定位<LabIcon name="close" />
                <span class="sr-only">清除定位</span>
              </button>
              <button
                v-if="hostHasResults"
                type="button"
                class="text-button"
                :aria-expanded="showDeviceResults"
                @click="showDeviceResults = !showDeviceResults"
              >
                {{ showDeviceResults ? '收起测试结果' : '展开测试结果' }}
              </button>
            </div>
          </div>

          <div class="resource-grid" :class="{ 'single-resource': resourceView !== 'all' }">
            <section v-if="['all', 'numa'].includes(resourceView)" class="resource-panel">
              <div class="resource-heading">
                <h3>NUMA 节点</h3>
                <span>
                  {{ selectedHost.numa.filter((_, id) => store.isNumaFree(selectedHost!, id)).length }} /
                  {{ selectedHost.numa.length }} 可调度
                </span>
              </div>
              <div v-if="selectedHost.numa.length" class="table-wrap">
                <table class="resource-table" aria-label="NUMA 节点列表">
                  <thead>
                    <tr>
                      <th scope="col">节点</th>
                      <th scope="col">CPU</th>
                      <th scope="col">内存</th>
                      <th scope="col">关联 GPU</th>
                    </tr>
                  </thead>
                  <tbody>
                    <template v-for="(node, id) in selectedHost.numa" :key="id">
                      <tr class="device-telemetry" :class="{ 'topology-focused': focusedNuma === id }">
                        <th scope="row">
                          <button
                            type="button"
                            class="text-button topology-button mono"
                            :aria-pressed="focusedNuma === id"
                            @click="toggleFocusNuma(id)"
                          >NUMA {{ id }}</button>
                          <small>{{ store.ownerOfDevice(selectedHost.id, 'numa', id) || `${node.cores} 核` }}</small>
                        </th>
                        <td><LabMeter :name="`NUMA ${id} CPU`" :value="node.cpu" /></td>
                        <td>
                          <LabMeter
                            :name="`NUMA ${id} 内存`"
                            :value="node.mem"
                            :caption="`${Math.round((node.capacity * node.mem) / 100)} / ${node.capacity} GB`"
                          />
                        </td>
                        <td class="mono affinity-value">
                          {{ gpusOnNuma(selectedHost, id).length ? gpusOnNuma(selectedHost, id).join(', ') : '—' }}
                        </td>
                      </tr>
                      <tr
                        v-if="showDeviceResults && deviceResult(selectedHost, 'numa', id)"
                        class="device-result-row"
                      >
                        <td colspan="4">
                          <DeviceBenchmarkCard kind="numa" :result="deviceResult(selectedHost, 'numa', id)!" />
                        </td>
                      </tr>
                    </template>
                  </tbody>
                </table>
              </div>
              <p v-else class="resource-empty">当前没有 NUMA 采样数据</p>
            </section>

            <section v-if="['all', 'gpu'].includes(resourceView)" class="resource-panel">
              <div class="resource-heading">
                <h3>GPU</h3>
                <span>{{ store.availableGpuCount(selectedHost) }} / {{ selectedHost.gpu.length }} 可调度</span>
              </div>
              <div v-if="selectedHost.gpu.length" class="table-wrap">
                <table class="resource-table" aria-label="GPU 列表">
                  <thead>
                    <tr>
                      <th scope="col">设备</th>
                      <th scope="col">利用率</th>
                      <th scope="col">显存</th>
                      <th scope="col">归属 NUMA</th>
                    </tr>
                  </thead>
                  <tbody>
                    <template v-for="(model, id) in selectedHost.gpu" :key="id">
                      <tr
                        class="device-telemetry"
                        :class="{
                          'topology-focused': focusedNuma !== null && selectedHost.gpuNuma?.[id] === focusedNuma,
                        }"
                      >
                        <th scope="row">
                          <strong class="mono">GPU {{ id }}</strong>
                          <small>{{ store.ownerOfDevice(selectedHost.id, 'gpu', id) || model }}</small>
                        </th>
                        <td><LabMeter :name="`GPU ${id} 利用率`" :value="selectedHost.gpuBusy[id]" /></td>
                        <td>
                          <LabMeter
                            :name="`GPU ${id} 显存`"
                            :value="gpuMemPct(selectedHost.gpuMemory?.[id])"
                            :caption="gpuMemLabel(selectedHost.gpuMemory?.[id])"
                          />
                        </td>
                        <td>
                          <button
                            v-if="Number.isInteger(selectedHost.gpuNuma?.[id])"
                            type="button"
                            class="text-button topology-button mono"
                            :aria-pressed="focusedNuma === selectedHost.gpuNuma[id]"
                            @click="toggleFocusNuma(selectedHost.gpuNuma[id])"
                          >NUMA {{ selectedHost.gpuNuma[id] }}</button>
                          <span v-else>—</span>
                        </td>
                      </tr>
                      <tr
                        v-if="showDeviceResults && deviceResult(selectedHost, 'gpu', id)"
                        class="device-result-row"
                      >
                        <td colspan="4">
                          <DeviceBenchmarkCard kind="gpu" :result="deviceResult(selectedHost, 'gpu', id)!" />
                        </td>
                      </tr>
                    </template>
                  </tbody>
                </table>
              </div>
              <p v-else class="resource-empty">此服务器没有 GPU</p>
            </section>

            <section v-if="['all', 'disk'].includes(resourceView)" class="resource-panel drive-panel">
              <div class="resource-heading">
                <h3>磁盘</h3>
                <span>{{ selectedHost.drives.length }} 块</span>
              </div>
              <div v-if="selectedHost.drives.length" class="table-wrap">
                <table class="resource-table drive-table" aria-label="磁盘列表">
                  <thead>
                    <tr>
                      <th scope="col">设备 / 挂载点</th>
                      <th scope="col">容量使用</th>
                      <th scope="col">I/O 繁忙度</th>
                      <th scope="col">当前读 / 写 (MB/s)</th>
                    </tr>
                  </thead>
                  <tbody>
                    <template v-for="drive in selectedHost.drives" :key="drive.id">
                      <tr class="device-telemetry">
                        <th scope="row">
                          <strong class="mono">{{ deviceLabel('disk', drive.id) }}</strong>
                          <small>{{ drive.media }} · <code>{{ drive.mount }}</code></small>
                        </th>
                        <td>
                          <LabMeter
                            :name="`${drive.id} 容量使用`"
                            :value="Math.round((drive.used / drive.capacity) * 100)"
                            :caption="`${drive.used} / ${drive.capacity} GB`"
                          />
                        </td>
                        <td><LabMeter :name="`${drive.id} I/O 繁忙度`" :value="drive.busy" /></td>
                        <td class="mono">{{ drive.io[0] }} / {{ drive.io[1] }}</td>
                      </tr>
                      <tr
                        v-if="showDeviceResults && deviceResult(selectedHost, 'disk', drive.id)"
                        class="device-result-row"
                      >
                        <td colspan="4">
                          <DeviceBenchmarkCard kind="disk" :result="deviceResult(selectedHost, 'disk', drive.id)!" />
                        </td>
                      </tr>
                    </template>
                  </tbody>
                </table>
              </div>
              <p v-else class="resource-empty">此服务器没有磁盘采样数据</p>
            </section>
          </div>
        </template>
        <div v-else class="empty offline">
          <LabIcon name="server" />
          <p>离线期间无资源占用数据。</p>
        </div>
      </section>
    </div>
    <div v-else class="panel empty">
      <LabIcon name="server" />
      <h2>尚未登记实验服务器</h2>
      <p>添加本机 <code>~/.ssh/config</code> 中的 Linux 主机别名后，平台将通过无状态 SSH 自动探测 NUMA、GPU 与磁盘拓扑。</p>
      <TButton theme="primary" @click="emit('openAddServer')">
        <template #icon><LabIcon name="plus" /></template>
        新增服务器
      </TButton>
    </div>
  </template>

  <section v-else class="cross-bench" aria-labelledby="cross-title">
    <div class="section-heading secondary">
      <h2 id="cross-title">跨设备基准</h2>
      <a class="text-button" href="#servers" @click.prevent="emit('navigate', 'servers')">
        返回服务器管理
      </a>
    </div>

    <div v-if="selectedHost" class="cross-toolbar">
      <label>
        测试主机
        <select
          class="field-select"
          :value="selectedHost.id"
          @change="selectHostById(($event.target as HTMLSelectElement).value)"
        >
          <option v-for="host in store.servers" :key="host.id" :value="host.id">{{ host.id }}</option>
        </select>
      </label>
      <div class="segmented" role="tablist" aria-label="测试类型">
        <button
          type="button"
          role="tab"
          :aria-selected="crossKind === 'gpu'"
          :class="{ chosen: crossKind === 'gpu' }"
          @click="crossKind = 'gpu'"
        >GPU 通信</button>
        <button
          type="button"
          role="tab"
          :aria-selected="crossKind === 'numa'"
          :class="{ chosen: crossKind === 'numa' }"
          @click="crossKind = 'numa'"
        >跨 NUMA 内存</button>
      </div>
    </div>

    <div v-if="crossIds.length >= 2" class="cross-grid">
      <section data-tour="cross-matrix" class="panel cross-matrix">
        <div class="resource-heading">
          <h3>{{ crossKind === 'gpu' ? 'GPU 通信带宽' : '远端内存读 / 写带宽' }}</h3>
          <span>GB/s</span>
        </div>
        <div class="table-wrap">
          <table aria-label="跨设备有向性能矩阵">
            <thead>
              <tr>
                <th scope="col">源 → 目标</th>
                <th v-for="id in crossIds" :key="id" scope="col">{{ deviceLabel(crossKind, id) }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="source in crossIds" :key="source">
                <th scope="row">{{ deviceLabel(crossKind, source) }}</th>
                <td v-for="target in crossIds" :key="target">
                  <span v-if="source === target" class="matrix-diagonal" title="本地性能在设备旁查看">—</span>
                  <button
                    v-else
                    type="button"
                    class="matrix-cell"
                    :class="{ 'matrix-measured': Boolean(pairResult(source, target)) }"
                    :aria-label="`${deviceLabel(crossKind, source)} → ${deviceLabel(crossKind, target)}`"
                    :aria-pressed="source === crossSource && target === crossTarget"
                    @click="
                      crossSource = source;
                      crossTarget = target;
                      crossMessage = '';
                    "
                  >
                    <template v-if="pairResult(source, target)">
                      {{
                        crossKind === 'gpu'
                          ? benchFmt(pairResult(source, target)?.bandwidth)
                          : `${benchFmt(pairResult(source, target)?.read)} / ${benchFmt(pairResult(source, target)?.write)}`
                      }}
                    </template>
                    <span v-else>未测</span>
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section class="panel cross-controls">
        <h3>测试组合</h3>
        <p>{{ crossKind === 'gpu' ? '源 GPU 向目标 GPU 传输数据。' : '线程绑定源节点，缓冲区分配在目标节点。' }}</p>
        <div class="form-stack">
          <label>
            {{ crossKind === 'gpu' ? '源 GPU' : '线程所在节点' }}
            <select v-model="crossSource" @change="crossMessage = ''">
              <option v-for="id in crossIds" :key="id" :value="id">{{ deviceLabel(crossKind, id) }}</option>
            </select>
          </label>
          <label>
            {{ crossKind === 'gpu' ? '目标 GPU' : '内存所在节点' }}
            <select v-model="crossTarget" @change="crossMessage = ''">
              <option v-for="id in crossIds" :key="id" :value="id">{{ deviceLabel(crossKind, id) }}</option>
            </select>
          </label>
        </div>
        <div class="button-row wrap">
          <TButton
            theme="primary"
            :loading="testingPairs"
            :disabled="!pairValid"
            @click="runPairBench(false)"
          >测试此方向</TButton>
          <TButton
            variant="outline"
            :loading="testingPairs"
            :disabled="crossAvailable.length < 2"
            @click="runPairBench(true)"
          >测试可用组合</TButton>
        </div>
        <p v-if="!pairValid">请选择不同的源设备和目标设备。</p>
        <p v-if="crossMessage" role="status">{{ crossMessage }}</p>
        <div v-if="selectedPair" class="cross-result">
          <strong>
            {{
              crossKind === 'gpu'
                ? `${benchFmt(selectedPair.bandwidth)} GB/s`
                : `读 ${benchFmt(selectedPair.read)} / 写 ${benchFmt(selectedPair.write)} GB/s`
            }}
          </strong>
          <span>最近测试 {{ selectedPair.time }}</span>
        </div>
      </section>
    </div>
    <div v-else class="panel empty">
      <LabIcon name="server" />
      <p>{{ selectedHost?.ready ? '当前主机没有至少两个可选设备。' : '当前主机离线，请选择在线主机。' }}</p>
    </div>
  </section>
</template>
