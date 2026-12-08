<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { Button as TButton } from 'tdesign-vue-next';
import { apiRequest } from '@/api/client';
import DeviceBenchmarkCard from '@/components/DeviceBenchmarkCard.vue';
import LabIcon from '@/components/LabIcon.vue';
import LabMeter from '@/components/LabMeter.vue';
import SmoothFold from '@/components/SmoothFold.vue';
import StreamingText from '@/components/StreamingText.vue';
import { formatProbeTime, tr, translateBackendMessage, useI18n } from '@/i18n';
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
const { isEn } = useI18n();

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
    { id: 'all' as const, label: tr('全部资源', 'All Resources') },
    { id: 'numa' as const, label: `NUMA ${host.numa.length}` },
    { id: 'gpu' as const, label: `GPU ${host.gpu.length}` },
    { id: 'disk' as const, label: tr(`磁盘 ${host.drives.length}`, `Disks ${host.drives.length}`) },
  ];
});

function gpusOnNuma(host: ServerItem, numaId: number): number[] {
  return (host.gpuNuma || []).flatMap((n, gpuIdx) => (n === numaId ? [gpuIdx] : []));
}

function gpuMemPct(mem?: { used: number; capacity: number }): number | undefined {
  return mem && mem.capacity > 0 ? Math.round((mem.used / mem.capacity) * 100) : undefined;
}

function gpuMemLabel(mem?: { used: number; capacity: number }): string {
  return mem && mem.capacity > 0 ? `${mem.used} / ${mem.capacity} GB` : '';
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
    store.notify(err instanceof Error ? err.message : tr('探测失败', 'Probe failed'));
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
    benchmarkNotice.value =
      err instanceof Error
        ? err.message
        : tr('设备基准测试失败。', 'Device benchmark failed.');
  } finally {
    testingHost.value = false;
  }
}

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
    crossKind.value === 'gpu' ? store.isGpuFree(host, id) : store.isNumaFree(host, id),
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
    crossMessage.value =
      err instanceof Error
        ? err.message
        : tr('跨设备基准测试失败。', 'Cross-device benchmark failed.');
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
            <h2 id="inventory-title">{{ tr('服务器列表', 'Server Inventory') }}</h2>
            <p class="probe-status">
              {{ tr(`每 ${store.probeInterval} 秒探测`, `Probed every ${store.probeInterval}s`) }}
              <span aria-hidden="true">·</span>
              <StreamingText v-if="probing" :text="tr('正在探测服务器', 'Probing servers')" />
              <span v-else>{{ formatProbeTime(store.probeTime) }}</span>
            </p>
          </div>
          <div class="button-row">
            <TButton size="small" variant="outline" :disabled="probing" @click="probeNow">
              <template #icon><LabIcon name="refresh" /></template>
              {{ tr('立即探测', 'Probe Now') }}
            </TButton>
            <TButton size="small" variant="outline" @click="emit('openAddServer')">
              <template #icon><LabIcon name="plus" /></template>
              {{ tr('新增服务器', 'Add Server') }}
            </TButton>
          </div>
        </div>

        <div class="table-wrap host-inventory">
          <table :aria-label="tr('服务器列表', 'Server inventory')">
            <thead>
              <tr>
                <th scope="col">{{ tr('SSH 主机', 'SSH Host') }}</th>
                <th scope="col">{{ tr('状态', 'Status') }}</th>
                <th scope="col">{{ tr('NUMA 节点', 'NUMA Nodes') }}</th>
                <th scope="col">{{ tr('可调度 GPU', 'Available GPUs') }}</th>
                <th scope="col">{{ tr('磁盘使用率', 'Disk Usage') }}</th>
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
                    <i />{{ host.ready ? tr('在线', 'Online') : tr('离线', 'Offline') }}
                  </span>
                </td>
                <td>{{ host.numa.length || '—' }}</td>
                <td>
                  <template v-if="host.ready">
                    <span>{{ `${store.availableGpuCount(host)} / ${host.gpu.length}` }}</span>
                    <span
                      v-if="host.gpuError"
                      class="gpu-err-pill"
                      :title="host.gpuError"
                    >{{ tr('驱动异常', 'Driver Err') }}</span>
                  </template>
                  <template v-else>—</template>
                </td>
                <td><LabMeter :name="tr('磁盘使用率', 'Disk usage')" :value="host.ready ? host.disk : undefined" /></td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section
        data-tour="server-detail"
        class="host-detail"
        :aria-label="tr(`${selectedHost.id} 资源详情`, `${selectedHost.id} resource details`)"
      >
        <div class="section-heading host-heading">
          <div>
            <h2 class="mono">{{ selectedHost.id }}</h2>
            <p v-if="selectedHost.ready">
              {{
                tr(
                  `${selectedHost.numa.length} 个 NUMA 节点 · ${selectedHost.gpu.length} 块 GPU · ${selectedHost.drives.length} 块盘`,
                  `${selectedHost.numa.length} NUMA · ${selectedHost.gpu.length} GPUs · ${selectedHost.drives.length} drives`,
                )
              }}
            </p>
            <p v-else>{{ selectedHost.lastError || tr('SSH 探测未返回', 'No SSH probe response') }}</p>
          </div>
          <div class="button-row wrap">
            <TButton
              variant="text"
              :aria-expanded="showProbeDetails"
              aria-controls="probe-details"
              @click="showProbeDetails = !showProbeDetails"
            >
              {{ tr('探测详情', 'Probe Info') }}<LabIcon class="fold-chevron" name="chevron-down" />
            </TButton>
            <a class="text-button" href="#benchmarks" @click.prevent="emit('navigate', 'benchmarks')">
              {{ tr('跨设备基准', 'Cross-Device Matrix') }}
            </a>
            <TButton
              theme="primary"
              :loading="testingHost"
              :disabled="!selectedHost.ready"
              @click="runSingleHostBench"
            >
              <template #icon><LabIcon v-if="!testingHost" name="zap" /></template>
              {{ tr('一键测试', 'Benchmark All') }}
            </TButton>
          </div>
        </div>

        <SmoothFold id="probe-details" :open="showProbeDetails">
          <dl class="probe-detail-layout">
            <div>
              <dt>{{ tr('SSH 命令', 'SSH Command') }}</dt>
              <dd><code>{{ selectedHost.host }}</code></dd>
            </div>
            <div>
              <dt>{{ tr('探测周期', 'Probe Interval') }}</dt>
              <dd>
                {{ tr(`${store.probeInterval} 秒`, `${store.probeInterval}s`) }}
                <button type="button" class="text-button" @click="emit('openProbeInterval')">
                  {{ tr('修改频率', 'Change') }}
                </button>
              </dd>
            </div>
            <div>
              <dt>{{ tr('可调度阈值', 'Idle Thresholds') }}</dt>
              <dd>
                NUMA CPU &lt; {{ selectedHost.cpuThreshold }}% · {{ tr('GPU 利用率', 'GPU Util') }} &lt;
                {{ selectedHost.gpuThreshold }}%
                <button type="button" class="text-button" @click="emit('openEditServer', selectedHost)">
                  {{ tr('设置', 'Configure') }}
                </button>
              </dd>
            </div>
            <div>
              <dt>{{ tr('管理操作', 'Management') }}</dt>
              <dd>
                <button
                  type="button"
                  class="text-button danger-text"
                  @click="emit('openDeleteServer', selectedHost)"
                >
                  {{ tr('移除服务器', 'Remove Server') }}
                </button>
              </dd>
            </div>
          </dl>
        </SmoothFold>

        <p v-if="benchmarkNotice" class="benchmark-notice" role="status">
          <StreamingText :text="translateBackendMessage(benchmarkNotice)" />
        </p>

        <template v-if="selectedHost.ready">
          <div class="resource-controls">
            <div class="segmented" role="tablist" :aria-label="tr('硬件资源显示', 'Resource category')">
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
                {{ tr(`NUMA ${focusedNuma} 已定位`, `NUMA ${focusedNuma} focused`) }}<LabIcon name="close" />
                <span class="sr-only">{{ tr('清除定位', 'Clear focus') }}</span>
              </button>
              <button
                v-if="hostHasResults"
                type="button"
                class="text-button"
                :aria-expanded="showDeviceResults"
                @click="showDeviceResults = !showDeviceResults"
              >
                {{
                  showDeviceResults
                    ? tr('收起测试结果', 'Hide Benchmarks')
                    : tr('展开测试结果', 'Show Benchmarks')
                }}
              </button>
            </div>
          </div>

          <div class="resource-grid" :class="{ 'single-resource': resourceView !== 'all' }">
            <section v-if="['all', 'numa'].includes(resourceView)" class="resource-panel">
              <div class="resource-heading">
                <h3>{{ tr('NUMA 节点', 'NUMA Nodes') }}</h3>
                <span>
                  {{ selectedHost.numa.filter((_, id) => store.isNumaFree(selectedHost!, id)).length }} /
                  {{ selectedHost.numa.length }} {{ tr('可调度', 'idle') }}
                </span>
              </div>
              <div v-if="selectedHost.numa.length" class="table-wrap">
                <table class="resource-table" :aria-label="tr('NUMA 节点列表', 'NUMA nodes')">
                  <thead>
                    <tr>
                      <th scope="col">{{ tr('节点', 'Node') }}</th>
                      <th scope="col">CPU</th>
                      <th scope="col">{{ tr('内存', 'Memory') }}</th>
                      <th scope="col">{{ tr('关联 GPU', 'Affine GPUs') }}</th>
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
                          <small>
                            {{
                              store.ownerOfDevice(selectedHost.id, 'numa', id) ||
                              tr(`${node.cores} 核`, `${node.cores} cores`)
                            }}
                          </small>
                        </th>
                        <td><LabMeter :name="`NUMA ${id} CPU`" :value="node.cpu" /></td>
                        <td>
                          <LabMeter
                            :name="tr(`NUMA ${id} 内存`, `NUMA ${id} memory`)"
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
              <p v-else class="resource-empty">{{ tr('当前没有 NUMA 采样数据', 'No NUMA telemetry available') }}</p>
            </section>

            <section v-if="['all', 'gpu'].includes(resourceView)" class="resource-panel">
              <div class="resource-heading">
                <h3>GPU</h3>
                <span>{{ store.availableGpuCount(selectedHost) }} / {{ selectedHost.gpu.length }} {{ tr('可调度', 'idle') }}</span>
              </div>
              <div v-if="selectedHost.gpuError" class="gpu-driver-alert" role="alert">
                <strong>{{ tr('GPU 驱动 / NVML 异常：', 'GPU Driver / NVML Error: ') }}</strong>
                <code>{{ selectedHost.gpuError }}</code>
                <span v-if="selectedHost.gpu.length">
                  {{
                    tr(
                      '（已从内核设备兜底识别物理显卡与 NUMA 拓扑，驱动恢复前暂停 GPU 调度）',
                      '(Physical GPUs & NUMA topology detected via kernel fallback; GPU scheduling paused until driver recovers)',
                    )
                  }}
                </span>
              </div>
              <div v-if="selectedHost.gpu.length" class="table-wrap">
                <table class="resource-table" :aria-label="tr('GPU 列表', 'GPU list')">
                  <thead>
                    <tr>
                      <th scope="col">{{ tr('设备', 'Device') }}</th>
                      <th scope="col">{{ tr('利用率', 'Utilization') }}</th>
                      <th scope="col">{{ tr('显存', 'VRAM') }}</th>
                      <th scope="col">{{ tr('归属 NUMA', 'Affine NUMA') }}</th>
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
                        <td><LabMeter :name="tr(`GPU ${id} 利用率`, `GPU ${id} utilization`)" :value="selectedHost.gpuBusy[id]" /></td>
                        <td>
                          <LabMeter
                            :name="tr(`GPU ${id} 显存`, `GPU ${id} VRAM`)"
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
              <p v-else class="resource-empty">{{ tr('此服务器没有 GPU', 'No GPUs on this server') }}</p>
            </section>

            <section v-if="['all', 'disk'].includes(resourceView)" class="resource-panel drive-panel">
              <div class="resource-heading">
                <h3>{{ tr('磁盘', 'Drives') }}</h3>
                <span>{{ tr(`${selectedHost.drives.length} 块`, `${selectedHost.drives.length} total`) }}</span>
              </div>
              <div v-if="selectedHost.drives.length" class="table-wrap">
                <table class="resource-table drive-table" :aria-label="tr('磁盘列表', 'Drive list')">
                  <thead>
                    <tr>
                      <th scope="col">{{ tr('设备 / 挂载点', 'Device / Mount') }}</th>
                      <th scope="col">{{ tr('容量使用', 'Capacity') }}</th>
                      <th scope="col">{{ tr('I/O 繁忙度', 'I/O Busy') }}</th>
                      <th scope="col">{{ tr('当前读 / 写 (MB/s)', 'Live R / W (MB/s)') }}</th>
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
                            :name="tr(`${drive.id} 容量使用`, `${drive.id} capacity`)"
                            :value="Math.round((drive.used / drive.capacity) * 100)"
                            :caption="`${drive.used} / ${drive.capacity} GB`"
                          />
                        </td>
                        <td><LabMeter :name="tr(`${drive.id} I/O 繁忙度`, `${drive.id} I/O busy`)" :value="drive.busy" /></td>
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
              <p v-else class="resource-empty">{{ tr('此服务器没有磁盘采样数据', 'No disk telemetry available') }}</p>
            </section>
          </div>
        </template>
        <div v-else class="empty offline">
          <LabIcon name="server" />
          <p>{{ tr('离线期间无资源占用数据。', 'No live telemetry available while host is offline.') }}</p>
        </div>
      </section>
    </div>
    <div v-else class="panel empty">
      <LabIcon name="server" />
      <h2>{{ tr('尚未登记实验服务器', 'No Compute Servers Registered') }}</h2>
      <p v-if="!isEn">
        添加本机 <code>~/.ssh/config</code> 中的 Linux 主机别名后，平台将通过无状态 SSH 自动探测 NUMA、GPU 与磁盘拓扑。
      </p>
      <p v-else>
        Register a Linux Host alias from <code>~/.ssh/config</code> to probe NUMA, GPU, and disk topology automatically over stateless SSH.
      </p>
      <TButton theme="primary" @click="emit('openAddServer')">
        <template #icon><LabIcon name="plus" /></template>
        {{ tr('新增服务器', 'Add Server') }}
      </TButton>
    </div>
  </template>

  <section v-else class="cross-bench" aria-labelledby="cross-title">
    <div class="section-heading secondary">
      <h2 id="cross-title">{{ tr('跨设备基准', 'Cross-Device Benchmarks') }}</h2>
      <a class="text-button" href="#servers" @click.prevent="emit('navigate', 'servers')">
        {{ tr('返回服务器管理', 'Back to Servers') }}
      </a>
    </div>

    <div v-if="selectedHost" class="cross-toolbar">
      <label>
        {{ tr('测试主机', 'Target Host') }}
        <select
          class="field-select"
          :value="selectedHost.id"
          @change="selectHostById(($event.target as HTMLSelectElement).value)"
        >
          <option v-for="host in store.servers" :key="host.id" :value="host.id">{{ host.id }}</option>
        </select>
      </label>
      <div class="segmented" role="tablist" :aria-label="tr('测试类型', 'Matrix type')">
        <button
          type="button"
          role="tab"
          :aria-selected="crossKind === 'gpu'"
          :class="{ chosen: crossKind === 'gpu' }"
          @click="crossKind = 'gpu'"
        >{{ tr('GPU 通信', 'GPU Interconnect') }}</button>
        <button
          type="button"
          role="tab"
          :aria-selected="crossKind === 'numa'"
          :class="{ chosen: crossKind === 'numa' }"
          @click="crossKind = 'numa'"
        >{{ tr('跨 NUMA 内存', 'Cross-NUMA Memory') }}</button>
      </div>
    </div>

    <div v-if="crossIds.length >= 2" class="cross-grid">
      <section data-tour="cross-matrix" class="panel cross-matrix">
        <div class="resource-heading">
          <h3>
            {{
              crossKind === 'gpu'
                ? tr('GPU 通信带宽', 'GPU Peer-to-Peer Bandwidth')
                : tr('远端内存读 / 写带宽', 'Remote Memory Read / Write Bandwidth')
            }}
          </h3>
          <span>GB/s</span>
        </div>
        <div class="table-wrap">
          <table :aria-label="tr('跨设备有向性能矩阵', 'Directed cross-device performance matrix')">
            <thead>
              <tr>
                <th scope="col">{{ tr('源 → 目标', 'Src → Dst') }}</th>
                <th v-for="id in crossIds" :key="id" scope="col">{{ deviceLabel(crossKind, id) }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="source in crossIds" :key="source">
                <th scope="row">{{ deviceLabel(crossKind, source) }}</th>
                <td v-for="target in crossIds" :key="target">
                  <span
                    v-if="source === target"
                    class="matrix-diagonal"
                    :title="tr('本地性能在设备旁查看', 'See single-device benchmark on the host page')"
                  >—</span>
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
                    <span v-else>{{ tr('未测', 'Untested') }}</span>
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section class="panel cross-controls">
        <h3>{{ tr('测试组合', 'Test Pair') }}</h3>
        <p>
          {{
            crossKind === 'gpu'
              ? tr('源 GPU 向目标 GPU 传输数据。', 'Transfers buffer from source GPU to target GPU.')
              : tr('线程绑定源节点，缓冲区分配在目标节点。', 'Threads pinned on source NUMA, memory bound on target NUMA.')
          }}
        </p>
        <div class="form-stack">
          <label>
            {{ crossKind === 'gpu' ? tr('源 GPU', 'Source GPU') : tr('线程所在节点', 'Thread NUMA Node') }}
            <select v-model="crossSource" @change="crossMessage = ''">
              <option v-for="id in crossIds" :key="id" :value="id">{{ deviceLabel(crossKind, id) }}</option>
            </select>
          </label>
          <label>
            {{ crossKind === 'gpu' ? tr('目标 GPU', 'Target GPU') : tr('内存所在节点', 'Memory NUMA Node') }}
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
          >{{ tr('测试此方向', 'Test Direction') }}</TButton>
          <TButton
            variant="outline"
            :loading="testingPairs"
            :disabled="crossAvailable.length < 2"
            @click="runPairBench(true)"
          >{{ tr('测试可用组合', 'Test All Idle Pairs') }}</TButton>
        </div>
        <p v-if="!pairValid">
          {{ tr('请选择不同的源设备和目标设备。', 'Select different source and target devices.') }}
        </p>
        <p v-if="crossMessage" role="status">{{ translateBackendMessage(crossMessage) }}</p>
        <div v-if="selectedPair" class="cross-result">
          <strong>
            {{
              crossKind === 'gpu'
                ? `${benchFmt(selectedPair.bandwidth)} GB/s`
                : tr(
                    `读 ${benchFmt(selectedPair.read)} / 写 ${benchFmt(selectedPair.write)} GB/s`,
                    `R ${benchFmt(selectedPair.read)} / W ${benchFmt(selectedPair.write)} GB/s`,
                  )
            }}
          </strong>
          <span>{{ tr(`最近测试 ${selectedPair.time}`, `Tested at ${selectedPair.time}`) }}</span>
        </div>
      </section>
    </div>
    <div v-else class="panel empty">
      <LabIcon name="server" />
      <p>
        {{
          selectedHost?.ready
            ? tr('当前主机没有至少两个可选设备。', 'This host does not have at least two devices of this type.')
            : tr('当前主机离线，请选择在线主机。', 'Host is offline. Select an online server.')
        }}
      </p>
    </div>
  </section>
</template>
