<script setup lang="ts">
import { computed } from 'vue';

const props = defineProps<{
  name: string;
  value?: number;
  caption?: string;
}>();

const isFiniteVal = computed(
  () => typeof props.value === 'number' && Number.isFinite(props.value) && props.value >= 0,
);
const clamped = computed(() => Math.min(100, Math.max(0, props.value ?? 0)));
</script>

<template>
  <div
    v-if="isFiniteVal"
    class="meter"
    :class="{ 'meter-high': clamped >= 75, 'meter-capacity': Boolean(caption) }"
  >
    <div
      role="meter"
      :aria-label="name"
      :aria-valuenow="clamped"
      aria-valuemin="0"
      aria-valuemax="100"
      :aria-valuetext="caption || `${clamped}%`"
    >
      <i :style="{ width: `${clamped}%` }" />
    </div>
    <span>{{ caption || `${clamped}%` }}</span>
  </div>
  <span v-else class="subtle">—</span>
</template>
