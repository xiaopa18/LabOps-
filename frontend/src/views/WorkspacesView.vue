<script setup lang="ts">
import { Button as TButton } from 'tdesign-vue-next';
import LabIcon from '@/components/LabIcon.vue';
import { useLabOpsStore } from '@/stores/labops';
import type { WorkspaceGroup } from '@/types/labops';

const emit = defineEmits<{
  openWorkspace: [item?: WorkspaceGroup];
  openDeleteWorkspace: [item: WorkspaceGroup];
}>();

const store = useLabOpsStore();
</script>

<template>
  <section aria-label="工作区管理">
    <div class="section-heading workspace-toolbar">
      <p>选择研究组后，算法和数据集须各自包含该组的全部必需标签。</p>
      <TButton theme="primary" @click="emit('openWorkspace')">
        <template #icon><LabIcon name="plus" /></template>
        新建研究组
      </TButton>
    </div>

    <div v-if="store.workspaces.length" class="panel table-wrap">
      <table aria-label="研究组列表">
        <thead>
          <tr>
            <th>研究组</th>
            <th>必需标签</th>
            <th>算法</th>
            <th>数据集</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="ws in store.workspaces" :key="ws.id">
            <td>
              <strong>{{ ws.name }}</strong>
              <small v-if="store.activeGroup === ws.id">当前使用</small>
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
                  编辑
                </button>
                <button
                  v-if="store.activeGroup !== ws.id"
                  type="button"
                  class="text-button"
                  @click="store.selectGroup(ws.id)"
                >
                  使用
                </button>
                <button
                  v-else
                  type="button"
                  class="text-button"
                  @click="store.selectGroup('')"
                >
                  取消筛选
                </button>
                <button
                  type="button"
                  class="text-button danger-text"
                  @click="emit('openDeleteWorkspace', ws)"
                >
                  删除
                </button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <div v-else class="panel empty">
      <LabIcon name="folder" />
      <h2>尚未创建研究组</h2>
      <p>研究组由一组必需标签构成，用于聚焦特定方向的算法、数据集、实验与报告。</p>
      <TButton variant="outline" theme="primary" @click="emit('openWorkspace')">
        <template #icon><LabIcon name="plus" /></template>
        创建第一个研究组
      </TButton>
    </div>
  </section>
</template>
