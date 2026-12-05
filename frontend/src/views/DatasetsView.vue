<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { Button as TButton } from 'tdesign-vue-next';
import DatasetTree from '@/components/DatasetTree.vue';
import LabIcon from '@/components/LabIcon.vue';
import { useLabOpsStore } from '@/stores/labops';
import type { DatasetItem } from '@/types/labops';
import type { ParsedRoute } from '@/utils/route';

const props = defineProps<{
  route: ParsedRoute;
}>();

const emit = defineEmits<{
  navigate: [hash: string];
  openDatasetEdit: [item?: DatasetItem];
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
  <section v-if="route.view === 'datasets'" aria-label="数据集">
    <div class="section-heading">
      <label class="search-box">
        <LabIcon name="search" />
        <input v-model="search" placeholder="搜索数据集或标签" aria-label="搜索数据集" />
      </label>
      <TButton variant="outline" theme="primary" @click="emit('openDatasetEdit')">
        <template #icon><LabIcon name="plus" /></template>
        登记数据集
      </TButton>
    </div>

    <div v-if="visibleDatasets.length" class="panel table-wrap">
      <table aria-label="数据集列表">
        <thead>
          <tr>
            <th>数据集</th>
            <th>类型</th>
            <th>大小</th>
            <th>标签</th>
            <th>已配置服务器</th>
            <th>操作</th>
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
              <a
                class="text-button"
                :href="`#datasets/${encodeURIComponent(item.id)}`"
                @click.prevent="emit('navigate', `datasets/${encodeURIComponent(item.id)}`)"
              >查看详情</a>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <div v-else class="panel empty">
      <LabIcon name="database" />
      <p>没有符合条件的数据集。</p>
    </div>
  </section>

  <section v-else aria-label="数据集详情">
    <div class="section-heading">
      <a class="text-button" href="#datasets" @click.prevent="emit('navigate', 'datasets')">
        返回数据集
      </a>
      <TButton v-if="currentDataset" variant="outline" @click="emit('openDatasetEdit', currentDataset)">
        编辑数据集
      </TButton>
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
        <h3 class="dialog-subhead">目录结构</h3>
        <DatasetTree
          v-if="currentDataset.treeNodes?.length"
          :key="currentDataset.id"
          :nodes="currentDataset.treeNodes"
        />
        <pre v-else class="json-preview">{{ currentDataset.tree }}</pre>
        <h3 class="dialog-subhead">读取流程</h3>
        <p class="report-content">{{ currentDataset.loading }}</p>
      </div>

      <div v-else class="detail-body panel">
        <div class="detail-pairs">
          <div v-for="(path, host) in currentDataset.paths" :key="host">
            <span>{{ host }}</span>
            <code>{{ path }}</code>
          </div>
        </div>
        <pre class="json-preview">{{ JSON.stringify({ tags: currentDataset.tags, paths: currentDataset.paths }, null, 2) }}</pre>
      </div>
    </template>
    <div v-else class="panel empty">
      <p>找不到此数据集。</p>
    </div>
  </section>
</template>
