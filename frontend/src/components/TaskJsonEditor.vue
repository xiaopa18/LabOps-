<script setup lang="ts">
import { computed, ref } from 'vue';
import { tr } from '@/i18n';

const props = defineProps<{
  modelValue: string;
}>();

const emit = defineEmits<{
  'update:modelValue': [val: string];
}>();

const gutterRef = ref<HTMLElement | null>(null);
const textareaRef = ref<HTMLTextAreaElement | null>(null);

const lineCount = computed(() => Math.max(1, (props.modelValue || '').split('\n').length));

function onScroll() {
  if (gutterRef.value && textareaRef.value) {
    gutterRef.value.scrollTop = textareaRef.value.scrollTop;
  }
}

function onKeydown(event: KeyboardEvent) {
  if (event.key !== 'Tab' || !textareaRef.value) return;
  event.preventDefault();
  const el = textareaRef.value;
  const start = el.selectionStart;
  const end = el.selectionEnd;
  const next = props.modelValue.slice(0, start) + '  ' + props.modelValue.slice(end);
  emit('update:modelValue', next);
  requestAnimationFrame(() => {
    el.selectionStart = el.selectionEnd = start + 2;
  });
}
</script>

<template>
  <div class="code-editor-wrap">
    <div ref="gutterRef" class="code-gutter" aria-hidden="true">
      <div v-for="n in lineCount" :key="n">{{ n }}</div>
    </div>
    <textarea
      ref="textareaRef"
      class="task-json-editor"
      :value="modelValue"
      rows="15"
      spellcheck="false"
      autocapitalize="off"
      autocomplete="off"
      :aria-label="tr('任务 JSON', 'Task JSON')"
      @input="emit('update:modelValue', ($event.target as HTMLTextAreaElement).value)"
      @scroll="onScroll"
      @keydown="onKeydown"
    />
  </div>
</template>
