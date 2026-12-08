import { onUnmounted, ref } from 'vue';
import { tr } from '@/i18n';

/**
 * 铁律 10：反馈自熄，复制对勾 2.5s 后自动淡出恢复。
 */
export function useCopyFeedback(durationMs = 2500) {
  const copiedValue = ref('');
  let timer: ReturnType<typeof setTimeout> | undefined;

  async function copyText(value: string) {
    try {
      await navigator.clipboard.writeText(value);
      copiedValue.value = value;
      clearTimeout(timer);
      timer = setTimeout(() => {
        copiedValue.value = '';
      }, durationMs);
    } catch {
      window.prompt(tr('复制路径', 'Copy path'), value);
    }
  }

  onUnmounted(() => {
    clearTimeout(timer);
  });

  return {
    copiedValue,
    copyText,
  };
}
