import { computed, nextTick, reactive, ref } from 'vue';
import { defineStore } from 'pinia';
import type {
  SpotlightRect,
  TourPlacement,
  TourRuntimeHooks,
  TourScenario,
  TourStep,
} from './types';

function waitFrames(ms = 90): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

export const useTourStore = defineStore('labops-tour', () => {
  const registry = reactive(new Map<string, TourScenario>());
  const activeScenarioId = ref<string | null>(null);
  const currentStepIndex = ref(0);
  const transitioning = ref(false);
  const hasTarget = ref(false);

  // 当前平滑插值后的聚光灯镂空区域（采用铁律 9：1200/80 过阻尼弹簧）
  const spotlight = reactive<SpotlightRect>({
    x: window.innerWidth / 2,
    y: window.innerHeight / 2,
    width: 0,
    height: 0,
    radius: 6,
  });

  const resolvedPlacement = ref<Exclude<TourPlacement, 'auto'>>('bottom');

  let runtimeHooks: TourRuntimeHooks = {
    navigate: () => {},
    ensureDemoMode: async () => {},
    exitDemoMode: async () => {},
    openModal: () => {},
    closeModal: () => {},
  };

  let targetRect: SpotlightRect = { ...spotlight };
  let vel = { x: 0, y: 0, width: 0, height: 0 };
  let animFrame = 0;
  let animTime = 0;
  let resizeObserver: ResizeObserver | null = null;
  let activeElement: HTMLElement | null = null;

  function bindRuntimeHooks(hooks: TourRuntimeHooks) {
    runtimeHooks = hooks;
  }

  function registerScenario(scenario: TourScenario) {
    registry.set(scenario.id, scenario);
  }

  function registerScenarios(list: TourScenario[]) {
    for (const item of list) {
      registry.set(item.id, item);
    }
  }

  function unregisterScenario(id: string) {
    registry.delete(id);
  }

  const scenarios = computed(() => Array.from(registry.values()));
  const activeScenario = computed(() =>
    activeScenarioId.value ? registry.get(activeScenarioId.value) ?? null : null,
  );
  const activeSteps = computed<TourStep[]>(() => activeScenario.value?.steps || []);
  const currentStep = computed<TourStep | null>(
    () => activeSteps.value[currentStepIndex.value] ?? null,
  );
  const isOpen = computed(() => Boolean(activeScenario.value && currentStep.value));
  const isFirstStep = computed(() => currentStepIndex.value <= 0);
  const isLastStep = computed(() => currentStepIndex.value >= activeSteps.value.length - 1);

  function resolveStepElement(step: TourStep | null): HTMLElement | null {
    if (!step?.target) return null;
    if (typeof step.target === 'function') return step.target();
    return document.querySelector<HTMLElement>(step.target);
  }

  function stepSpringFrame(now: number) {
    const dt = Math.min(0.05, (now - animTime) / 1000);
    animTime = now;
    let settled = true;

    for (const key of ['x', 'y', 'width', 'height'] as const) {
      const offset = spotlight[key] - targetRect[key];
      const v = vel[key];
      // 单位质量过阻尼弹簧 k=1200, c=80 -> 特征根 -20 与 -60，零超调咬合
      const slow = ((v + 60 * offset) / 40) * Math.exp(-20 * dt);
      const fast = (offset - (v + 60 * offset) / 40) * Math.exp(-60 * dt);
      const next = slow + fast;
      if (Math.abs(next) < 0.35 && Math.abs(v) < 2) {
        spotlight[key] = targetRect[key];
        vel[key] = 0;
      } else {
        spotlight[key] = targetRect[key] + next;
        vel[key] = -20 * slow - 60 * fast;
        settled = false;
      }
    }

    spotlight.radius = targetRect.radius;
    if (!settled) {
      animFrame = requestAnimationFrame(stepSpringFrame);
    } else {
      animFrame = 0;
    }
  }

  function animateSpotlightTo(next: SpotlightRect, immediate = false) {
    targetRect = next;
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (immediate || reduced) {
      if (animFrame) {
        cancelAnimationFrame(animFrame);
        animFrame = 0;
      }
      Object.assign(spotlight, next);
      vel = { x: 0, y: 0, width: 0, height: 0 };
      return;
    }
    if (!animFrame) {
      animTime = performance.now();
      animFrame = requestAnimationFrame(stepSpringFrame);
    }
  }

  function computeBestPlacement(
    rect: DOMRect,
    preferred: TourPlacement = 'auto',
  ): Exclude<TourPlacement, 'auto'> {
    if (preferred !== 'auto') return preferred;
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const cardW = 360;
    const cardH = 210;

    const spaceBottom = vh - rect.bottom;
    const spaceTop = rect.top;
    const spaceRight = vw - rect.right;
    const spaceLeft = rect.left;

    if (spaceBottom >= cardH + 24) return 'bottom';
    if (spaceTop >= cardH + 24) return 'top';
    if (spaceRight >= cardW + 24) return 'right';
    if (spaceLeft >= cardW + 24) return 'left';
    return spaceBottom >= spaceTop ? 'bottom' : 'top';
  }

  function measureActiveTarget(immediate = false) {
    const step = currentStep.value;
    if (!step) return;
    const el = resolveStepElement(step);
    activeElement = el;

    if (!el || step.placement === 'center') {
      hasTarget.value = false;
      resolvedPlacement.value = 'center';
      animateSpotlightTo(
        {
          x: window.innerWidth / 2,
          y: window.innerHeight / 2,
          width: 0,
          height: 0,
          radius: 8,
        },
        immediate,
      );
      return;
    }

    const box = el.getBoundingClientRect();
    const pad = step.padding ?? 6;
    const rad = step.radius ?? 6;
    hasTarget.value = true;
    resolvedPlacement.value = computeBestPlacement(box, step.placement ?? 'auto');

    animateSpotlightTo(
      {
        x: Math.max(4, box.left - pad),
        y: Math.max(4, box.top - pad),
        width: Math.min(window.innerWidth - 8, box.width + pad * 2),
        height: Math.min(window.innerHeight - 8, box.height + pad * 2),
        radius: rad,
      },
      immediate,
    );
  }

  function attachTargetObservers() {
    detachTargetObservers();
    window.addEventListener('resize', onViewportChange, { passive: true });
    window.addEventListener('scroll', onViewportChange, { capture: true, passive: true });
    if (activeElement && typeof ResizeObserver !== 'undefined') {
      resizeObserver = new ResizeObserver(() => measureActiveTarget(false));
      resizeObserver.observe(activeElement);
    }
  }

  function detachTargetObservers() {
    window.removeEventListener('resize', onViewportChange);
    window.removeEventListener('scroll', onViewportChange, { capture: true });
    resizeObserver?.disconnect();
    resizeObserver = null;
  }

  function onViewportChange() {
    if (isOpen.value && !transitioning.value) {
      measureActiveTarget(true);
    }
  }

  async function enterStep(index: number, immediateGeometry = false) {
    const scenario = activeScenario.value;
    if (!scenario) return;
    const targetStep = scenario.steps[index];
    if (!targetStep) return;

    transitioning.value = true;
    try {
      const prevStep = scenario.steps[currentStepIndex.value];
      if (prevStep && index !== currentStepIndex.value && prevStep.afterLeave) {
        await prevStep.afterLeave({
          ...runtimeHooks,
          scenarioId: scenario.id,
          stepIndex: currentStepIndex.value,
        });
      }

      currentStepIndex.value = index;
      if (targetStep.beforeEnter) {
        await targetStep.beforeEnter({
          ...runtimeHooks,
          scenarioId: scenario.id,
          stepIndex: index,
        });
      }

      await nextTick();
      await waitFrames(80);

      const el = resolveStepElement(targetStep);
      if (el) {
        const rect = el.getBoundingClientRect();
        if (rect.top < 64 || rect.bottom > window.innerHeight - 40) {
          el.scrollIntoView({ block: 'center', inline: 'nearest', behavior: 'smooth' });
          await waitFrames(180);
        }
      }

      measureActiveTarget(immediateGeometry);
      attachTargetObservers();
    } finally {
      transitioning.value = false;
    }
  }

  async function start(scenarioId: string, startStep = 0) {
    const scenario = registry.get(scenarioId);
    if (!scenario || !scenario.steps.length) return;
    transitioning.value = true;
    try {
      if (scenario.requiresDemo) {
        await runtimeHooks.ensureDemoMode();
      }
      activeScenarioId.value = scenarioId;
      currentStepIndex.value = startStep;
      await enterStep(startStep, true);
    } finally {
      transitioning.value = false;
    }
  }

  async function next() {
    if (transitioning.value || !activeScenario.value) return;
    if (isLastStep.value) {
      await stop();
      return;
    }
    await enterStep(currentStepIndex.value + 1, false);
  }

  async function prev() {
    if (transitioning.value || isFirstStep.value) return;
    await enterStep(currentStepIndex.value - 1, false);
  }

  async function jumpTo(index: number) {
    if (
      transitioning.value ||
      !activeScenario.value ||
      index < 0 ||
      index >= activeScenario.value.steps.length ||
      index === currentStepIndex.value
    ) {
      return;
    }
    await enterStep(index, false);
  }

  async function stop() {
    const scenario = activeScenario.value;
    const step = currentStep.value;
    detachTargetObservers();
    if (animFrame) {
      cancelAnimationFrame(animFrame);
      animFrame = 0;
    }
    if (scenario && step?.afterLeave) {
      try {
        await step.afterLeave({
          ...runtimeHooks,
          scenarioId: scenario.id,
          stepIndex: currentStepIndex.value,
        });
      } catch {
        /* ignore cleanup errors */
      }
    }
    activeScenarioId.value = null;
    currentStepIndex.value = 0;
    hasTarget.value = false;
  }

  return {
    scenarios,
    activeScenarioId,
    activeScenario,
    activeSteps,
    currentStepIndex,
    currentStep,
    isOpen,
    isFirstStep,
    isLastStep,
    transitioning,
    hasTarget,
    spotlight,
    resolvedPlacement,
    bindRuntimeHooks,
    registerScenario,
    registerScenarios,
    unregisterScenario,
    measureActiveTarget,
    start,
    next,
    prev,
    jumpTo,
    stop,
  };
});
