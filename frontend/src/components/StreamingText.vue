<script setup lang="ts">
import { computed } from 'vue';

const props = defineProps<{
  text: string;
}>();

const characters = computed(() => Array.from(props.text || ''));
</script>

<template>
  <span class="stream-text" role="status">
    <span class="sr-only">{{ text }}</span>
    <span
      v-for="(ch, index) in characters"
      :key="`${index}-${ch}`"
      aria-hidden="true"
      :style="{ '--character-index': index }"
    >{{ ch === ' ' ? '\u00A0' : ch }}</span>
  </span>
</template>
