<script setup lang="ts">
import { tr } from '@/i18n';
import type { DeviceBenchmarkResult } from '@/types/labops';

defineProps<{
  kind: 'gpu' | 'numa' | 'disk';
  result: DeviceBenchmarkResult;
}>();

function fmt(value?: number, digits = 1): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—';
  return value.toLocaleString('en-US', { maximumFractionDigits: digits });
}
</script>

<template>
  <dl class="benchmark-stack">
    <template v-if="kind === 'gpu'">
      <div v-if="result.fp32 !== undefined">
        <dt>{{ tr('FP32 算力', 'FP32 Throughput') }}</dt>
        <dd>{{ fmt(result.fp32) }} TFLOPS</dd>
      </div>
      <div v-if="result.fp16 !== undefined">
        <dt>{{ tr('FP16 Tensor Core 算力', 'FP16 Tensor Core') }}</dt>
        <dd>{{ fmt(result.fp16) }} TFLOPS</dd>
      </div>
      <div>
        <dt>{{ tr('显存带宽', 'VRAM Bandwidth') }}</dt>
        <dd>{{ fmt(result.bw) }} GB/s</dd>
      </div>
    </template>
    <template v-else>
      <div>
        <dt>{{ kind === 'disk' ? tr('顺序读', 'Sequential Read') : tr('本地内存读', 'Local Memory Read') }}</dt>
        <dd>{{ fmt(result.read, kind === 'disk' ? 0 : 1) }} {{ kind === 'disk' ? 'MB/s' : 'GB/s' }}</dd>
      </div>
      <div>
        <dt>{{ kind === 'disk' ? tr('顺序写', 'Sequential Write') : tr('本地内存写', 'Local Memory Write') }}</dt>
        <dd>{{ fmt(result.write, kind === 'disk' ? 0 : 1) }} {{ kind === 'disk' ? 'MB/s' : 'GB/s' }}</dd>
      </div>
    </template>
    <div>
      <dt>{{ tr('最近测试', 'Tested At') }}</dt>
      <dd>{{ result.time }}</dd>
    </div>
  </dl>
</template>
