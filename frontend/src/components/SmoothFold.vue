<script setup lang="ts">
defineProps<{
  open: boolean;
}>();
</script>

<template>
  <div class="fold" :class="{ 'fold-open': open }" :inert="!open">
    <div>
      <slot />
    </div>
  </div>
</template>
