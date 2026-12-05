<script setup lang="ts">
import { computed } from 'vue';
import type { AlgorithmVersion } from '@/types/labops';

interface PlacedNode extends AlgorithmVersion {
  depth: number;
  x: number;
  y: number;
  above: PlacedNode | null;
}

const props = defineProps<{
  versions: AlgorithmVersion[];
  active?: string;
  wide?: boolean;
}>();

const emit = defineEmits<{
  choose: [versionId: string];
}>();

const nodes = computed<PlacedNode[]>(() => {
  const layout = new Map<string, PlacedNode>();
  const lanes = new Map<number, number>();
  const visiting = new Set<string>();
  const byId = new Map(props.versions.map((v) => [v.id, v]));

  function place(v: AlgorithmVersion): PlacedNode | null {
    if (layout.has(v.id)) return layout.get(v.id)!;
    if (visiting.has(v.id)) return null;
    visiting.add(v.id);
    const parent = v.parent && byId.has(v.parent) ? place(byId.get(v.parent)!) : null;
    const depth = parent ? parent.depth + 1 : 0;
    const lane = lanes.get(depth) || 0;
    lanes.set(depth, lane + 1);
    const placed: PlacedNode = {
      ...v,
      depth,
      x: 24 + depth * (props.wide ? 182 : 144),
      y: 20 + lane * (props.wide ? 78 : 64),
      above: parent,
    };
    layout.set(v.id, placed);
    visiting.delete(v.id);
    return placed;
  }

  return props.versions.map(place).filter((n): n is PlacedNode => Boolean(n));
});

const width = computed(() => Math.max(500, ...nodes.value.map((n) => n.x + 136)));
const height = computed(() => Math.max(props.wide ? 315 : 138, ...nodes.value.map((n) => n.y + 68)));
</script>

<template>
  <div class="dag-scroll">
    <div class="dag" :style="{ width: `${width}px`, height: `${height}px` }">
      <svg :width="width" :height="height" aria-hidden="true">
        <path
          v-for="n in nodes.filter((item) => item.above)"
          :key="n.id"
          :d="`M ${n.above!.x + 118} ${n.above!.y + 23} C ${n.above!.x + 131} ${n.above!.y + 23}, ${n.x - 13} ${n.y + 23}, ${n.x} ${n.y + 23}`"
          fill="none"
          stroke="currentColor"
          stroke-width="1.6"
        />
      </svg>
      <button
        v-for="n in nodes"
        :key="n.id"
        type="button"
        class="dag-node"
        :class="{ 'node-selected': active === n.id, 'node-auto': n.auto }"
        :style="{ left: `${n.x}px`, top: `${n.y}px` }"
        :aria-pressed="active === n.id"
        :title="n.note"
        @click="emit('choose', n.id)"
      >
        <strong><i />{{ n.id }}</strong>
        <small>{{ n.auto ? 'auto · ' : '' }}{{ n.date }}</small>
      </button>
    </div>
  </div>
</template>
