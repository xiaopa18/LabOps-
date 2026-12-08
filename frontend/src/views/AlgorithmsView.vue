<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue';
import { Button as TButton } from 'tdesign-vue-next';
import { apiRequest } from '@/api/client';
import FileDiffPanel from '@/components/FileDiffPanel.vue';
import LabIcon from '@/components/LabIcon.vue';
import VersionDag from '@/components/VersionDag.vue';
import { tr, useI18n } from '@/i18n';
import { useLabOpsStore } from '@/stores/labops';
import type { AlgorithmItem, AlgorithmVersion, DiffFileEntry } from '@/types/labops';
import type { ParsedRoute } from '@/utils/route';

const props = defineProps<{
  route: ParsedRoute;
}>();

const emit = defineEmits<{
  navigate: [hash: string];
  openCreateAlgo: [];
  openProgram: [algo: AlgorithmItem];
  openDeleteAlgo: [algo: AlgorithmItem];
  openPrepare: [payload: { algorithm: AlgorithmItem; parent?: AlgorithmVersion }];
}>();

const store = useLabOpsStore();
const { isEn } = useI18n();

const search = ref('');
const selectedAlgoId = ref('');
const selectedVersionId = ref('');
const compareLayout = ref<'unified' | 'split'>('unified');
const compareLoading = ref(false);
const compareError = ref('');
const compareFiles = ref<DiffFileEntry[]>([]);
const compareTotals = ref({ added: 0, removed: 0, partial: false });

const visibleAlgorithms = computed(() => {
  const q = search.value.trim().toLowerCase();
  return store.algorithms.filter(
    (a) =>
      store.matchesGroupTags(a.tags) &&
      `${a.name} ${a.lang} ${a.tags.join(' ')}`.toLowerCase().includes(q),
  );
});

const currentAlgo = computed<AlgorithmItem | undefined>(() => {
  if (props.route.view === 'versions' || props.route.view === 'version-diff') {
    return store.algorithms.find((a) => a.id === props.route.id);
  }
  return (
    visibleAlgorithms.value.find((a) => a.id === selectedAlgoId.value) ||
    visibleAlgorithms.value[0]
  );
});

watch(
  visibleAlgorithms,
  (list) => {
    if (list.length && !list.some((a) => a.id === selectedAlgoId.value)) {
      selectedAlgoId.value = list[0].id;
    }
  },
  { immediate: true },
);

watch(
  currentAlgo,
  (algo) => {
    if (!algo) return;
    if (!algo.versions.some((v) => v.id === selectedVersionId.value)) {
      const latestManual = [...algo.versions].reverse().find((v) => !v.auto);
      selectedVersionId.value =
        latestManual?.id || algo.versions[algo.versions.length - 1]?.id || '';
    }
  },
  { immediate: true },
);

const currentVersion = computed<AlgorithmVersion | undefined>(
  () =>
    currentAlgo.value?.versions.find((v) => v.id === selectedVersionId.value) ||
    currentAlgo.value?.versions[currentAlgo.value.versions.length - 1],
);

const compareBase = computed(() =>
  props.route.view === 'version-diff'
    ? currentAlgo.value?.versions.find((v) => v.id === props.route.from)
    : undefined,
);
const compareHead = computed(() =>
  props.route.view === 'version-diff'
    ? currentAlgo.value?.versions.find((v) => v.id === props.route.to)
    : undefined,
);

async function loadVersionDiff() {
  if (props.route.view !== 'version-diff' || !currentAlgo.value || !compareHead.value) {
    compareFiles.value = [];
    compareTotals.value = { added: 0, removed: 0, partial: false };
    return;
  }
  if (props.route.from && !compareBase.value) {
    compareError.value = tr('找不到所选基准版本。', 'Selected base version not found.');
    compareFiles.value = [];
    return;
  }
  if (compareBase.value?.id === compareHead.value.id) {
    compareError.value = '';
    compareFiles.value = [];
    return;
  }
  compareLoading.value = true;
  compareError.value = '';
  try {
    const res = await apiRequest<{
      files: DiffFileEntry[];
      totals: { added: number; removed: number; partial: boolean };
    }>('/diff/versions', {
      query: {
        algo: currentAlgo.value.id,
        base: compareBase.value?.id || '',
        head: compareHead.value.id,
      },
    });
    compareFiles.value = res.files;
    compareTotals.value = res.totals;
  } catch (err) {
    compareError.value =
      err instanceof Error
        ? err.message
        : tr('读取版本差异失败。', 'Failed to load version diff.');
    compareFiles.value = [];
  } finally {
    compareLoading.value = false;
  }
}

watch(
  () => [props.route.view, currentAlgo.value?.id, props.route.from, props.route.to] as const,
  () => {
    void loadVersionDiff();
  },
  { immediate: true },
);

function comparisonHash(algo: AlgorithmItem, base?: string | null, head?: string | null): string {
  const qs = new URLSearchParams({ base: base || '', head: head || '' }).toString();
  return `algorithms/${encodeURIComponent(algo.id)}/diff?${qs}`;
}

function openVersionCompare(ver = currentVersion.value) {
  if (!currentAlgo.value || !ver) return;
  emit('navigate', comparisonHash(currentAlgo.value, ver.parent, ver.id));
}

function changeCompareSide(side: 'base' | 'head', verId: string) {
  if (!currentAlgo.value) return;
  const nextBase = side === 'base' ? verId : props.route.from || '';
  const nextHead = side === 'head' ? verId : props.route.to || '';
  emit('navigate', comparisonHash(currentAlgo.value, nextBase, nextHead));
}

async function locateInGraph(verId: string) {
  selectedVersionId.value = verId;
  await nextTick();
  document.querySelector('.dag-node.node-selected')?.scrollIntoView({
    block: 'nearest',
    inline: 'nearest',
    behavior: 'smooth',
  });
}

function selectAlgo(algo: AlgorithmItem) {
  selectedAlgoId.value = algo.id;
}

defineExpose({ selectAlgo });
</script>

<template>
  <section v-if="route.view === 'algorithms' || route.view === 'versions'" :aria-label="tr('算法库', 'Algorithms')">
    <div class="section-heading">
      <template v-if="route.view === 'algorithms'">
        <label class="search-box">
          <LabIcon name="search" />
          <input
            v-model="search"
            :placeholder="tr('搜索算法或标签', 'Search algorithms or tags')"
            :aria-label="tr('搜索算法', 'Search algorithms')"
          />
        </label>
        <TButton variant="outline" theme="primary" @click="emit('openCreateAlgo')">
          <template #icon><LabIcon name="plus" /></template>
          {{ tr('登记算法', 'Register Algorithm') }}
        </TButton>
      </template>
      <a v-else class="text-button" href="#algorithms" @click.prevent="emit('navigate', 'algorithms')">
        {{ tr('返回算法库', 'Back to Algorithms') }}
      </a>
    </div>

    <div v-if="currentAlgo" :class="{ 'library-layout': route.view === 'algorithms' }">
      <section v-if="route.view === 'algorithms'" class="panel asset-list" :aria-label="tr('算法列表', 'Algorithm list')">
        <button
          v-for="item in visibleAlgorithms"
          :key="item.id"
          type="button"
          class="asset-item"
          :class="{ 'item-selected': currentAlgo.id === item.id }"
          :aria-pressed="currentAlgo.id === item.id"
          @click="selectedAlgoId = item.id"
        >
          <LabIcon name="box" />
          <span>
            <strong>{{ item.name }}</strong>
            <small>{{ item.lang }} · {{ tr(`${item.versions.length} 个版本`, `${item.versions.length} version(s)`) }}</small>
          </span>
        </button>
      </section>

      <section data-tour="algo-dag" class="panel graph-panel">
        <div class="graph-head">
          <div>
            <h2>{{ currentAlgo.name }}</h2>
            <p>{{ currentAlgo.description || tr('尚未填写算法说明。', 'No description provided yet.') }}</p>
            <code>{{ currentAlgo.path }}</code>
            <div class="tag-list">
              <span v-for="tag in currentAlgo.tags" :key="tag" class="mini-tag">{{ tag }}</span>
            </div>
          </div>
          <div class="button-row wrap">
            <TButton
              variant="outline"
              @click="emit('openPrepare', { algorithm: currentAlgo, parent: currentVersion })"
            >{{ currentVersion ? tr('准备更新', 'Prepare Update') : tr('放入初始草稿', 'Prepare Initial Draft') }}</TButton>
            <TButton variant="outline" @click="emit('openProgram', currentAlgo)">
              {{ tr('程序配置', 'Program Config') }}
            </TButton>
            <button
              type="button"
              class="text-button danger-text"
              @click="emit('openDeleteAlgo', currentAlgo)"
            >{{ tr('删除', 'Delete') }}</button>
            <a
              v-if="route.view === 'algorithms' && currentAlgo.versions.length"
              class="text-button"
              :href="`#algorithms/${encodeURIComponent(currentAlgo.id)}/versions`"
              @click.prevent="
                emit('navigate', `algorithms/${encodeURIComponent(currentAlgo.id)}/versions`)
              "
            >
              <LabIcon name="external" />{{ tr('查看完整版本图', 'Full Lineage Graph') }}
            </a>
          </div>
        </div>

        <div class="graph-section">
          <div class="diff-heading">
            <div>
              <h3>{{ tr('版本演化', 'Version Lineage') }}</h3>
              <span class="legend">
                <i />{{ tr('已归档', 'Archived') }} <i class="auto" />{{ tr('自主冻结', 'Auto-Frozen') }}
              </span>
            </div>
            <button
              v-if="currentAlgo.versions.length > 1"
              type="button"
              class="text-button"
              @click="openVersionCompare()"
            >{{ tr('版本对比', 'Compare Versions') }}</button>
          </div>
          <VersionDag
            v-if="currentAlgo.versions.length"
            :versions="currentAlgo.versions"
            :active="selectedVersionId"
            :wide="route.view === 'versions'"
            @choose="selectedVersionId = $event"
          />
          <p v-else class="info-box">
            <template v-if="!isEn">
              此算法尚无已归档版本。请将初始代码放入
              <code>{{ store.workspaceLabel }}{{ currentAlgo.path }}drafts/&lt;目录名&gt;/</code>，前往收件箱归档首个基线版本。
            </template>
            <template v-else>
              No archived versions yet. Place initial source files in
              <code>{{ store.workspaceLabel }}{{ currentAlgo.path }}drafts/&lt;folder&gt;/</code> and archive the first baseline in the Inbox.
            </template>
          </p>
        </div>

        <div v-if="currentVersion" class="graph-footer">
          <div>
            <span class="status-chip" :class="currentVersion.auto ? 'violet' : 'green'">
              <i />{{ currentVersion.auto ? 'auto' : tr('已归档', 'Archived') }}
            </span>
            <code>{{ currentVersion.id }}</code>
            <span>{{ currentVersion.note }}</span>
          </div>
          <TButton variant="outline" @click="openVersionCompare(currentVersion)">
            {{ tr('查看 Diff', 'View Diff') }}
          </TButton>
        </div>
      </section>

      <section v-if="route.view === 'versions'" class="panel table-wrap page-section">
        <table :aria-label="tr('版本列表', 'Version list')">
          <thead>
            <tr>
              <th>{{ tr('版本', 'Version') }}</th>
              <th>{{ tr('父版本', 'Parent') }}</th>
              <th>{{ tr('更新日期', 'Date') }}</th>
              <th>{{ tr('说明', 'Summary') }}</th>
              <th>{{ tr('操作', 'Actions') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="ver in [...currentAlgo.versions].reverse()" :key="ver.id">
              <td><code>{{ ver.id }}</code></td>
              <td><code>{{ ver.parent || '—' }}</code></td>
              <td>{{ ver.date }}</td>
              <td>{{ ver.note }}</td>
              <td>
                <div class="button-row">
                  <button type="button" class="text-button" @click="locateInGraph(ver.id)">
                    {{ tr('在图中定位', 'Locate in Graph') }}
                  </button>
                  <button type="button" class="text-button" @click="openVersionCompare(ver)">
                    {{ tr('查看 Diff', 'View Diff') }}
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </section>
    </div>

    <div v-else class="panel empty">
      <LabIcon name="box" />
      <h2>
        {{
          route.view === 'versions'
            ? tr('找不到此算法', 'Algorithm Not Found')
            : tr('尚未登记任何算法', 'No Algorithms Registered')
        }}
      </h2>
      <p v-if="route.view === 'algorithms'">
        <template v-if="!isEn">
          点击「登记算法」创建 C++ 或 Python 实验程序目录，或直接在
          <code>{{ store.workspaceLabel }}algos/</code> 下新建算法目录。
        </template>
        <template v-else>
          Click "Register Algorithm" to create a C++ or Python program folder, or add a directory directly under
          <code>{{ store.workspaceLabel }}algos/</code>.
        </template>
      </p>
      <TButton
        v-if="route.view === 'algorithms'"
        theme="primary"
        @click="emit('openCreateAlgo')"
      >
        <template #icon><LabIcon name="plus" /></template>
        {{ tr('登记第一个算法', 'Register First Algorithm') }}
      </TButton>
    </div>
  </section>

  <section v-else :aria-label="tr('版本文件对比', 'Version File Comparison')">
    <div class="section-heading">
      <h2>{{ currentAlgo?.name || tr('算法', 'Algorithm') }} · {{ tr('版本对比', 'Version Diff') }}</h2>
      <a
        v-if="currentAlgo"
        class="text-button"
        :href="`#algorithms/${encodeURIComponent(currentAlgo.id)}/versions`"
        @click.prevent="emit('navigate', `algorithms/${encodeURIComponent(currentAlgo.id)}/versions`)"
      >{{ tr('返回版本图', 'Back to Lineage Graph') }}</a>
      <a v-else class="text-button" href="#algorithms" @click.prevent="emit('navigate', 'algorithms')">
        {{ tr('返回算法库', 'Back to Algorithms') }}
      </a>
    </div>

    <template v-if="currentAlgo">
      <div class="version-compare-toolbar">
        <label>
          {{ tr('基准版本', 'Base Version') }}
          <select
            class="field-select"
            :value="compareBase?.id || ''"
            @change="changeCompareSide('base', ($event.target as HTMLSelectElement).value)"
          >
            <option value="">{{ tr('空目录', 'Empty Directory') }}</option>
            <option v-for="v in currentAlgo.versions" :key="v.id" :value="v.id">{{ v.id }}</option>
          </select>
        </label>
        <LabIcon name="chevron-right" />
        <label>
          {{ tr('目标版本', 'Target Version') }}
          <select
            class="field-select"
            :value="compareHead?.id || ''"
            @change="changeCompareSide('head', ($event.target as HTMLSelectElement).value)"
          >
            <option value="" disabled>{{ tr('选择目标版本', 'Select target version') }}</option>
            <option v-for="v in currentAlgo.versions" :key="v.id" :value="v.id">{{ v.id }}</option>
          </select>
        </label>
        <div class="version-total">
          <strong>{{ tr(`${compareFiles.length} 个文件`, `${compareFiles.length} file(s)`) }}</strong>
          <span class="diff-count plus">+{{ compareTotals.added }}</span>
          <span class="diff-count minus">−{{ compareTotals.removed }}</span>
          <span v-if="compareTotals.partial" class="subtle">
            {{ tr('部分文件无逐行统计', 'Line stats omitted for binary/large files') }}
          </span>
        </div>
      </div>

      <details v-if="compareHead" class="compare-message">
        <summary>{{ tr('目标版本的提交说明', 'Target Version Commit Message') }}</summary>
        <p class="commit-body">{{ compareHead.message || compareHead.note }}</p>
      </details>

      <FileDiffPanel
        v-if="compareFiles.length"
        :key="`${currentAlgo.id}/${compareBase?.id || ''}/${compareHead?.id || ''}`"
        v-model:layout="compareLayout"
        :files="compareFiles"
      />
      <p v-else class="info-box">
        {{
          compareError ||
          (!compareHead
            ? tr('请选择有效的目标版本。', 'Select a valid target version.')
            : compareBase?.id === compareHead.id
              ? tr('请选择两个不同的版本。', 'Select two different versions.')
              : compareLoading
                ? tr('正在读取版本文件…', 'Loading version files…')
                : tr('当前版本之间没有文件差异。', 'No file differences between these versions.'))
        }}
      </p>
    </template>
    <p v-else class="info-box">{{ tr('找不到算法。', 'Algorithm not found.') }}</p>
  </section>
</template>
