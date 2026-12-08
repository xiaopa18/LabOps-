<script setup lang="ts">
import { reactive } from 'vue';
import { tr } from '@/i18n';
import type { DatasetTreeNode } from '@/types/labops';
import LabIcon from './LabIcon.vue';
import SmoothFold from './SmoothFold.vue';

defineOptions({ name: 'DatasetTree' });

const props = withDefaults(
  defineProps<{
    nodes: DatasetTreeNode[];
    level?: number;
  }>(),
  { level: 0 },
);

const toggled = reactive(new Set<string>());

function isExpanded(node: DatasetTreeNode): boolean {
  const defaultOpen = props.level === 0 && node.children.length > 0;
  return defaultOpen !== toggled.has(node.name);
}

function toggle(name: string) {
  if (toggled.has(name)) toggled.delete(name);
  else toggled.add(name);
}
</script>

<template>
  <ul class="dataset-tree" :class="{ 'tree-root': level === 0 }">
    <li v-for="node in nodes" :key="node.name">
      <template v-if="node.folder">
        <button
          type="button"
          class="tree-row tree-folder"
          :aria-expanded="isExpanded(node)"
          @click="toggle(node.name)"
        >
          <LabIcon name="chevron-right" class="tree-chevron" />
          <LabIcon name="folder" />
          <code>{{ node.name }}/</code>
        </button>
        <SmoothFold :open="isExpanded(node)" class="tree-fold">
          <DatasetTree v-if="node.children.length" :nodes="node.children" :level="level + 1" />
          <p v-else class="tree-empty">{{ tr('空文件夹', 'Empty folder') }}</p>
        </SmoothFold>
      </template>
      <div v-else class="tree-row tree-file">
        <LabIcon name="file" />
        <code>{{ node.name }}</code>
      </div>
    </li>
  </ul>
</template>
