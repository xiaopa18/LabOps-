<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { Button as TButton } from 'tdesign-vue-next';
import DatasetTree from '@/components/DatasetTree.vue';
import LabIcon from '@/components/LabIcon.vue';
import { tr } from '@/i18n';
import { useLabOpsStore } from '@/stores/labops';
import type { DatasetItem } from '@/types/labops';
import type { ParsedRoute } from '@/utils/route';

const props = defineProps<{
  route: ParsedRoute;
}>();

const emit = defineEmits<{
  navigate: [hash: string];
  openDatasetEdit: [item?: DatasetItem];
  openDeleteDataset: [item: DatasetItem];
}>();

const store = useLabOpsStore();
const search = ref('');
const detailTab = ref<'readme' | 'meta'>('readme');

watch(
  () => props.route.id,
  () => {
    detailTab.value = 'readme';
  },
);

const visibleDatasets = computed(() => {
  const q = search.value.trim().toLowerCase();
  return store.datasets.filter(
    (d) =>
      store.matchesGroupTags(d.tags) &&
      `${d.name} ${d.type} ${d.tags.join(' ')}`.toLowerCase().includes(q),
  );
});

const currentDataset = computed<DatasetItem | undefined>(() =>
  store.datasets.find((d) => d.id === props.route.id),
);
</script>

<template>
  <section v-if="route.view === 'datasets'" :aria-label="tr('数据集', 'Datasets')">
    <div class="section-heading">
      <label class="search-box">
        <LabIcon name="search" />
        <input
          v-model="search"
          :placeholder="tr('搜索数据集或标签', 'Search datasets or tags')"
          :aria-label="tr('搜索数据集', 'Search datasets')"
        />
      </label>
      <TButton variant="outline" theme="primary" @click="emit('openDatasetEdit')">
        <template #icon><LabIcon name="plus" /></template>
        {{ tr('登记数据集', 'Register Dataset') }}
      </TButton>
    </div>

    <div v-if="visibleDatasets.length" data-tour="datasets-table" class="panel table-wrap">
      <table :aria-label="tr('数据集列表', 'Dataset list')">
        <thead>
          <tr>
            <th>{{ tr('数据集', 'Dataset') }}</th>
            <th>{{ tr('类型', 'Type') }}</th>
            <th>{{ tr('大小', 'Size') }}</th>
            <th>{{ tr('标签', 'Tags') }}</th>
            <th>{{ tr('已配置服务器', 'Configured Hosts') }}</th>
            <th>{{ tr('操作', 'Actions') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in visibleDatasets" :key="item.id">
            <td><strong>{{ item.name }}</strong></td>
            <td>{{ item.type }}</td>
            <td>{{ item.size }}</td>
            <td>
              <span class="tag-list">
                <span v-for="tag in item.tags" :key="tag" class="mini-tag">{{ tag }}</span>
              </span>
            </td>
            <td>{{ Object.keys(item.paths).length }}</td>
            <td>
              <div class="button-row">
                <a
                  class="text-button"
                  :href="`#datasets/${encodeURIComponent(item.id)}`"
                  @click.prevent="emit('navigate', `datasets/${encodeURIComponent(item.id)}`)"
                >{{ tr('查看详情', 'Details') }}</a>
                <button
                  type="button"
                  class="text-button danger-text"
                  @click="emit('openDeleteDataset', item)"
                >{{ tr('删除', 'Delete') }}</button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <div v-else data-tour="datasets-table" class="panel empty">
      <LabIcon name="database" />
      <h2>{{ tr('尚未登记数据集', 'No Datasets Registered') }}</h2>
      <p>
        {{
          tr(
            '登记数据集的构造背景、目录结构以及在各台实验服务器上的挂载路径。',
            'Register dataset background, directory structure, and physical mount paths across compute servers.',
          )
        }}
      </p>
      <TButton theme="primary" @click="emit('openDatasetEdit')">
        <template #icon><LabIcon name="plus" /></template>
        {{ tr('登记第一个数据集', 'Register First Dataset') }}
      </TButton>
    </div>
  </section>

  <section v-else :aria-label="tr('数据集详情', 'Dataset Details')">
    <div class="section-heading">
      <a class="text-button" href="#datasets" @click.prevent="emit('navigate', 'datasets')">
        {{ tr('返回数据集', 'Back to Datasets') }}
      </a>
      <div v-if="currentDataset" class="button-row">
        <TButton variant="outline" @click="emit('openDatasetEdit', currentDataset)">
          {{ tr('编辑数据集', 'Edit Dataset') }}
        </TButton>
        <TButton
          theme="danger"
          variant="outline"
          @click="emit('openDeleteDataset', currentDataset)"
        >{{ tr('删除', 'Delete') }}</TButton>
      </div>
    </div>

    <template v-if="currentDataset">
      <div class="section-heading">
        <div>
          <h2>{{ currentDataset.name }}</h2>
          <p>{{ currentDataset.type }} · {{ currentDataset.size }}</p>
        </div>
        <span class="tag-list">
          <span v-for="tag in currentDataset.tags" :key="tag" class="mini-tag">{{ tag }}</span>
        </span>
      </div>

      <div class="segmented task-editor-tabs">
        <button
          type="button"
          :class="{ chosen: detailTab === 'readme' }"
          @click="detailTab = 'readme'"
        >README.md</button>
        <button
          type="button"
          :class="{ chosen: detailTab === 'meta' }"
          @click="detailTab = 'meta'"
        >meta.json</button>
      </div>

      <div v-if="detailTab === 'readme'" class="detail-body panel">
        <p class="report-content">{{ currentDataset.desc }}</p>
        <h3 class="dialog-subhead">{{ tr('目录结构', 'Directory Structure') }}</h3>
        <DatasetTree
          v-if="currentDataset.treeNodes?.length"
          :key="currentDataset.id"
          :nodes="currentDataset.treeNodes"
        />
        <pre v-else class="json-preview">{{ currentDataset.tree }}</pre>
        <h3 class="dialog-subhead">{{ tr('读取流程', 'Loading Guide') }}</h3>
        <p class="report-content">{{ currentDataset.loading }}</p>
      </div>

      <div v-else class="detail-body panel">
        <div v-if="Object.keys(currentDataset.paths).length" class="detail-pairs">
          <div v-for="(path, host) in currentDataset.paths" :key="host">
            <span>{{ host }}</span>
            <code>{{ path }}</code>
          </div>
        </div>
        <p v-else class="subtle" style="margin-bottom: 8px">
          {{ tr('暂未配置服务器路径映射。', 'No server mount paths configured yet.') }}
        </p>
        <pre class="json-preview">{{ JSON.stringify({ tags: currentDataset.tags, paths: currentDataset.paths }, null, 2) }}</pre>
      </div>
    </template>
    <div v-else class="panel empty">
      <p>{{ tr('找不到此数据集。', 'Dataset not found.') }}</p>
    </div>
  </section>
</template>
