<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { tr, translateBackendMessage } from '@/i18n';
import type { DiffFileEntry, DiffRow } from '@/types/labops';
import LabIcon from './LabIcon.vue';

const props = defineProps<{
  files: DiffFileEntry[];
  initialFile?: string;
  layout: 'unified' | 'split';
}>();

const emit = defineEmits<{
  'update:layout': [val: 'unified' | 'split'];
}>();

function statusLabel(status: string): string {
  switch (status) {
    case 'added':
      return tr('新增', 'Added');
    case 'modified':
      return tr('修改', 'Modified');
    case 'deleted':
      return tr('删除', 'Deleted');
    case 'uncompared':
    default:
      return tr('未比较', 'Uncompared');
  }
}

const search = ref('');
const selectedPath = ref('');

watch(
  () => props.initialFile,
  (val) => {
    selectedPath.value = val || '';
  },
  { immediate: true },
);

const filteredFiles = computed(() => {
  const q = search.value.trim().toLowerCase();
  return q ? props.files.filter((f) => f.path.toLowerCase().includes(q)) : props.files;
});

const activeFile = computed(
  () => filteredFiles.value.find((f) => f.path === selectedPath.value) || filteredFiles.value[0],
);

const splitPairs = computed<Array<[DiffRow | undefined, DiffRow | undefined]>>(() => {
  const rows = activeFile.value?.rows || [];
  const pairs: Array<[DiffRow | undefined, DiffRow | undefined]> = [];
  let idx = 0;
  while (idx < rows.length) {
    const r = rows[idx];
    if (r[0] === 'same' || r[0] === 'gap') {
      pairs.push([r, r]);
      idx++;
      continue;
    }
    const left: DiffRow[] = [];
    const right: DiffRow[] = [];
    while (idx < rows.length && rows[idx][0] !== 'same' && rows[idx][0] !== 'gap') {
      const ch = rows[idx++];
      if (ch[0] === 'minus') left.push(ch);
      else right.push(ch);
    }
    const len = Math.max(left.length, right.length);
    for (let i = 0; i < len; i++) {
      pairs.push([left[i], right[i]]);
    }
  }
  return pairs;
});
</script>

<template>
  <div class="files-compare-layout">
    <section class="panel compare-file-panel" :aria-label="tr('变更文件', 'Changed files')">
      <label class="search-box">
        <LabIcon name="search" />
        <input
          v-model="search"
          :placeholder="tr('筛选文件路径', 'Filter file paths')"
          :aria-label="tr('筛选变更文件', 'Filter changed files')"
        />
      </label>
      <div class="compare-file-list">
        <button
          v-for="file in filteredFiles"
          :key="file.path"
          type="button"
          class="compare-file-button"
          :aria-pressed="file.path === activeFile?.path"
          @click="selectedPath = file.path"
        >
          <span :class="`file-state state-${file.status}`">{{ statusLabel(file.status) }}</span>
          <code :title="file.path">{{ file.path }}</code>
        </button>
        <p v-if="!filteredFiles.length" class="diff-note">
          {{ tr('没有符合筛选条件的文件。', 'No files match the current filter.') }}
        </p>
      </div>
    </section>

    <section
      v-if="activeFile"
      class="panel compare-diff-panel"
      :aria-label="tr('所选文件差异', 'Selected file diff')"
    >
      <div class="compare-diff-head">
        <div class="file-heading">
          <LabIcon name="code" />
          <strong class="mono">{{ activeFile.path }}</strong>
          <span :class="`file-state state-${activeFile.status}`">{{ statusLabel(activeFile.status) }}</span>
          <template v-if="activeFile.added !== undefined">
            <span class="diff-count plus">+{{ activeFile.added }}</span>
            <span class="diff-count minus">−{{ activeFile.removed }}</span>
          </template>
        </div>
        <div class="segmented small" role="group" :aria-label="tr('代码差异布局', 'Diff layout')">
          <button
            type="button"
            :class="{ chosen: layout === 'unified' }"
            :aria-pressed="layout === 'unified'"
            @click="emit('update:layout', 'unified')"
          >{{ tr('统一', 'Unified') }}</button>
          <button
            type="button"
            :class="{ chosen: layout === 'split' }"
            :aria-pressed="layout === 'split'"
            @click="emit('update:layout', 'split')"
          >{{ tr('并排', 'Split') }}</button>
        </div>
      </div>

      <div v-if="activeFile.rows?.length" class="diff-scroll">
        <table v-if="layout === 'unified'" class="diff-table" :aria-label="tr('统一代码差异', 'Unified diff')">
          <tbody>
            <tr v-for="(row, i) in activeFile.rows" :key="i" :class="`diff-${row[0]}`">
              <td v-if="row[0] === 'gap'" colspan="4">
                {{ tr(`省略 ${row[3]} 行未修改代码`, `${row[3]} unchanged lines hidden`) }}
              </td>
              <template v-else>
                <td>{{ row[1] ?? '' }}</td>
                <td>{{ row[2] ?? '' }}</td>
                <td>{{ row[0] === 'plus' ? '+' : row[0] === 'minus' ? '−' : ' ' }}</td>
                <td><code>{{ row[3] }}</code></td>
              </template>
            </tr>
          </tbody>
        </table>
        <div v-else class="split-diff" :aria-label="tr('并排代码差异', 'Side-by-side diff')">
          <template v-for="(pair, i) in splitPairs" :key="i">
            <p v-if="pair[0]?.[0] === 'gap'" class="diff-gap">
              {{ tr(`省略 ${pair[0][3]} 行未修改代码`, `${pair[0][3]} unchanged lines hidden`) }}
            </p>
            <div v-else class="split-row">
              <span :class="`diff-${pair[0]?.[0] || 'empty'}`">
                <em>{{ pair[0]?.[1] ?? '' }}</em>
                <code>{{ pair[0]?.[3] ?? '' }}</code>
              </span>
              <span :class="`diff-${pair[1]?.[0] || 'empty'}`">
                <em>{{ pair[1]?.[2] ?? '' }}</em>
                <code>{{ pair[1]?.[3] ?? '' }}</code>
              </span>
            </div>
          </template>
        </div>
      </div>
      <p v-else class="diff-note">
        {{ activeFile.reason ? translateBackendMessage(activeFile.reason) : tr('空文件。', 'Empty file.') }}
      </p>
    </section>
  </div>
</template>
