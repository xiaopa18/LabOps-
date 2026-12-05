import { onUnmounted, ref, type Ref } from 'vue';

/**
 * 铁律 9：收件箱左右分隔拖拽采用过阻尼弹簧 (stiffness = 1200, damping = 80, mass = 1)
 * 特征根 -20 与 -60，零回弹紧致跟手。
 */
export function useSpringPane(gridRef: Ref<HTMLElement | null>) {
  const inboxWidth = ref<number | null>(null);
  const resizing = ref(false);

  let frameId = 0;
  let targetWidth = 0;
  let velocity = 0;
  let lastTime = 0;
  let dragStart: { x: number; width: number } | null = null;

  function maxPaneWidth(): number {
    if (!gridRef.value) return 480;
    return Math.max(236, Math.min(480, gridRef.value.clientWidth - 440));
  }

  function currentPaneWidth(): number {
    const pane = gridRef.value?.querySelector('.inbox-panel');
    return pane ? pane.getBoundingClientRect().width : 290;
  }

  function stepSpring(now: number) {
    const dt = Math.min(0.05, (now - lastTime) / 1000);
    lastTime = now;
    const current = inboxWidth.value ?? targetWidth;
    const offset = current - targetWidth;

    const slow = ((velocity + 60 * offset) / 40) * Math.exp(-20 * dt);
    const fast = (offset - (velocity + 60 * offset) / 40) * Math.exp(-60 * dt);
    const nextOffset = slow + fast;

    if (offset * nextOffset <= 0 || Math.abs(nextOffset) < 0.25 || !gridRef.value) {
      inboxWidth.value = targetWidth;
      velocity = 0;
      frameId = 0;
      return;
    }

    inboxWidth.value = targetWidth + nextOffset;
    velocity = -20 * slow - 60 * fast;
    frameId = requestAnimationFrame(stepSpring);
  }

  function setTarget(width: number) {
    targetWidth = Math.min(maxPaneWidth(), Math.max(236, width));
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      inboxWidth.value = targetWidth;
      return;
    }
    if (!frameId) {
      lastTime = performance.now();
      frameId = requestAnimationFrame(stepSpring);
    }
  }

  function startDrag(event: PointerEvent) {
    if (event.button !== 0) return;
    inboxWidth.value = currentPaneWidth();
    dragStart = { x: event.clientX, width: inboxWidth.value };
    resizing.value = true;
    (event.currentTarget as HTMLElement)?.setPointerCapture(event.pointerId);
  }

  function moveDrag(event: PointerEvent) {
    if (!dragStart) return;
    setTarget(dragStart.width + event.clientX - dragStart.x);
  }

  function finishDrag() {
    dragStart = null;
    resizing.value = false;
  }

  function onDividerKeydown(event: KeyboardEvent) {
    const steps: Record<string, number> = {
      ArrowLeft: -24,
      ArrowRight: 24,
      Home: -Infinity,
      End: Infinity,
    };
    if (!(event.key in steps)) return;
    event.preventDefault();
    inboxWidth.value = currentPaneWidth();
    setTarget(inboxWidth.value + steps[event.key]);
  }

  onUnmounted(() => {
    if (frameId) cancelAnimationFrame(frameId);
  });

  return {
    inboxWidth,
    resizing,
    startDrag,
    moveDrag,
    finishDrag,
    onDividerKeydown,
  };
}
