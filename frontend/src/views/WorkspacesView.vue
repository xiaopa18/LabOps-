<script setup lang="ts">
import { Button as TButton } from 'tdesign-vue-next';
import LabIcon from '@/components/LabIcon.vue';
import { tr } from '@/i18n';
import { useLabOpsStore } from '@/stores/labops';
import type { WorkspaceGroup } from '@/types/labops';

const emit = defineEmits<{
  openWorkspace: [item?: WorkspaceGroup];
  openDeleteWorkspace: [item: WorkspaceGroup];
}>();

const store = useLabOpsStore();
</script>

<template>
  <section :aria-label="tr('工作区管理', 'Workspaces')">
    <div class="section-heading workspace-toolbar">
      <p>
        {{
          tr(
            '选择研究组后，算法和数据集须各自包含该组的全部必需标签。',
            'When a research group is selected, algorithms and datasets must each include all of its required tags.',
          )
        }}
      </p>
      <TButton theme="primary" @click="emit('openWorkspace')">
        <template #icon><LabIcon name="plus" /></template>
        {{ tr('新建研究组', 'New Group') }}
      </TButton>
    </div>

    <div v-if="store.workspaces.length" class="panel table-wrap">
      <table :aria-label="tr('研究组列表', 'Research groups')">
        <thead>
          <tr>
            <th>{{ tr('研究组', 'Group') }}</th>
            <th>{{ tr('必需标签', 'Required Tags') }}</th>
            <th>{{ tr('算法', 'Algorithms') }}</th>
            <th>{{ tr('数据集', 'Datasets') }}</th>
            <th>{{ tr('操作', 'Actions') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="ws in store.workspaces" :key="ws.id">
            <td>
              <strong>{{ ws.name }}</strong>
              <small v-if="store.activeGroup === ws.id">{{ tr('当前使用', 'Active') }}</small>
            </td>
            <td>
              <span class="tag-list">
                <span v-for="tag in ws.tags" :key="tag" class="mini-tag">{{ tag }}</span>
              </span>
            </td>
            <td>{{ ws.algorithmCount }}</td>
            <td>{{ ws.datasetCount }}</td>
            <td>
              <div class="button-row">
                <button type="button" class="text-button" @click="emit('openWorkspace', ws)">
                  {{ tr('编辑', 'Edit') }}
                </button>
                <button
                  v-if="store.activeGroup !== ws.id"
                  type="button"
                  class="text-button"
                  @click="store.selectGroup(ws.id)"
                >
                  {{ tr('使用', 'Activate') }}
                </button>
                <button
                  v-else
                  type="button"
                  class="text-button"
                  @click="store.selectGroup('')"
                >
                  {{ tr('取消筛选', 'Clear Filter') }}
                </button>
                <button
                  type="button"
                  class="text-button danger-text"
                  @click="emit('openDeleteWorkspace', ws)"
                >
                  {{ tr('删除', 'Delete') }}
                </button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <div v-else class="panel empty">
      <LabIcon name="folder" />
      <h2>{{ tr('尚未创建研究组', 'No Research Groups Yet') }}</h2>
      <p>
        {{
          tr(
            '研究组由一组必需标签构成，用于聚焦特定方向的算法、数据集、实验与报告。',
            'A research group defines required tags to focus on a specific track of algorithms, datasets, runs, and reports.',
          )
        }}
      </p>
      <TButton variant="outline" theme="primary" @click="emit('openWorkspace')">
        <template #icon><LabIcon name="plus" /></template>
        {{ tr('创建第一个研究组', 'Create First Group') }}
      </TButton>
    </div>
  </section>
</template>
