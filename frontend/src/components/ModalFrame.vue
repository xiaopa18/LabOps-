<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue';
import { tr } from '@/i18n';
import LabIcon from './LabIcon.vue';

defineProps<{
  title: string;
  wide?: boolean;
}>();

const emit = defineEmits<{
  close: [];
}>();

const container = ref<HTMLElement | null>(null);
let previousActive: HTMLElement | null = null;

onMounted(() => {
  previousActive = document.activeElement as HTMLElement | null;
  container.value?.focus();
  document.body.classList.add('modal-open');
});

onUnmounted(() => {
  document.body.classList.remove('modal-open');
  if (previousActive?.isConnected) {
    previousActive.focus();
  }
});

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    emit('close');
    return;
  }
  if (event.key !== 'Tab' || !container.value) return;
  const controls = Array.from(
    container.value.querySelectorAll<HTMLElement>(
      'button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), a[href]',
    ),
  );
  const first = controls[0];
  const last = controls[controls.length - 1];
  if (event.shiftKey && (document.activeElement === first || document.activeElement === container.value)) {
    event.preventDefault();
    last?.focus();
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault();
    first?.focus();
  }
}
</script>

<template>
  <div class="modal-scrim" @mousedown.self="emit('close')">
    <section
      ref="container"
      class="modal-card"
      :class="{ wide }"
      tabindex="-1"
      role="dialog"
      aria-modal="true"
      aria-labelledby="modal-title"
      @keydown="onKeydown"
    >
      <header>
        <h2 id="modal-title">{{ title }}</h2>
        <button
          type="button"
          class="icon-button"
          :aria-label="tr('关闭弹窗', 'Close dialog')"
          @click="emit('close')"
        >
          <LabIcon name="close" />
        </button>
      </header>
      <div class="modal-body">
        <slot />
      </div>
    </section>
  </div>
</template>
