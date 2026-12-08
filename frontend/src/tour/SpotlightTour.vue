<script setup lang="ts">
import { computed, onMounted, onUnmounted, type CSSProperties } from 'vue';
import { Button as TButton } from 'tdesign-vue-next';
import LabIcon from '@/components/LabIcon.vue';
import StreamingText from '@/components/StreamingText.vue';
import { tr } from '@/i18n';
import { useTourStore } from './useTour';

const tour = useTourStore();

const CARD_WIDTH = 364;
const GAP = 14;

const cardStyle = computed<CSSProperties>(() => {
  if (!tour.hasTarget || tour.resolvedPlacement === 'center') {
    return {
      top: '50%',
      left: '50%',
      transform: 'translate(-50%, -50%)',
      width: `min(${CARD_WIDTH}px, calc(100vw - 28px))`,
    };
  }

  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const s = tour.spotlight;
  const w = Math.min(CARD_WIDTH, vw - 24);

  const clampX = (raw: number) => Math.max(12, Math.min(vw - w - 12, raw));
  const clampY = (raw: number) => Math.max(12, Math.min(vh - 230, raw));

  switch (tour.resolvedPlacement) {
    case 'top':
      return {
        left: `${clampX(s.x + s.width / 2 - w / 2)}px`,
        bottom: `${Math.max(12, vh - s.y + GAP)}px`,
        width: `${w}px`,
      };
    case 'right':
      return {
        left: `${clampX(s.x + s.width + GAP)}px`,
        top: `${clampY(s.y)}px`,
        width: `${w}px`,
      };
    case 'left':
      return {
        left: `${clampX(s.x - w - GAP)}px`,
        top: `${clampY(s.y)}px`,
        width: `${w}px`,
      };
    case 'bottom':
    default:
      return {
        left: `${clampX(s.x + s.width / 2 - w / 2)}px`,
        top: `${clampY(s.y + s.height + GAP)}px`,
        width: `${w}px`,
      };
  }
});

const stepCounterLabel = computed(() => {
  const cur = String(tour.currentStepIndex + 1).padStart(2, '0');
  const tot = String(tour.activeSteps.length).padStart(2, '0');
  return `${cur} / ${tot}`;
});

function onGlobalKeydown(event: KeyboardEvent) {
  if (!tour.isOpen) return;
  const tag = (document.activeElement as HTMLElement | null)?.tagName;
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') {
    if (event.key === 'Escape') {
      event.preventDefault();
      void tour.stop();
    }
    return;
  }
  if (event.key === 'Escape') {
    event.preventDefault();
    void tour.stop();
  } else if (event.key === 'ArrowRight') {
    event.preventDefault();
    void tour.next();
  } else if (event.key === 'ArrowLeft') {
    event.preventDefault();
    void tour.prev();
  }
}

onMounted(() => {
  window.addEventListener('keydown', onGlobalKeydown);
});

onUnmounted(() => {
  window.removeEventListener('keydown', onGlobalKeydown);
});
</script>

<template>
  <Teleport to="body">
    <div
      v-if="tour.isOpen && tour.currentStep"
      class="tour-root"
      :class="{ 'tour-interactive': tour.currentStep.allowInteraction }"
      role="dialog"
      aria-modal="true"
      :aria-label="tr('产品交互导览', 'Interactive Product Tour')"
    >
      <!-- SVG 聚光灯遮罩层 -->
      <svg class="tour-backdrop-svg" aria-hidden="true">
        <defs>
          <mask id="labops-spotlight-mask">
            <rect x="0" y="0" width="100%" height="100%" fill="white" />
            <rect
              v-if="tour.hasTarget"
              :x="tour.spotlight.x"
              :y="tour.spotlight.y"
              :width="Math.max(0, tour.spotlight.width)"
              :height="Math.max(0, tour.spotlight.height)"
              :rx="tour.spotlight.radius"
              :ry="tour.spotlight.radius"
              fill="black"
            />
          </mask>
        </defs>
        <rect
          x="0"
          y="0"
          width="100%"
          height="100%"
          class="tour-dim-fill"
          mask="url(#labops-spotlight-mask)"
        />
      </svg>

      <!-- 当禁止与底层交互时拦截背景点击；允许交互时仅围绕镂空四周建立透明遮挡带 -->
      <div
        v-if="!tour.currentStep.allowInteraction"
        class="tour-scrim-shield"
        @click.stop
      />
      <template v-else-if="tour.hasTarget">
        <div
          class="tour-guard"
          :style="{ inset: `0 0 calc(100vh - ${tour.spotlight.y}px) 0` }"
        />
        <div
          class="tour-guard"
          :style="{ inset: `${tour.spotlight.y + tour.spotlight.height}px 0 0 0` }"
        />
        <div
          class="tour-guard"
          :style="{
            top: `${tour.spotlight.y}px`,
            height: `${tour.spotlight.height}px`,
            left: '0',
            width: `${tour.spotlight.x}px`,
          }"
        />
        <div
          class="tour-guard"
          :style="{
            top: `${tour.spotlight.y}px`,
            height: `${tour.spotlight.height}px`,
            left: `${tour.spotlight.x + tour.spotlight.width}px`,
            right: '0',
          }"
        />
      </template>

      <!-- 双环咬合聚光灯高亮外框 (铁律 2) -->
      <div
        v-if="tour.hasTarget"
        class="tour-focus-ring"
        aria-hidden="true"
        :style="{
          left: `${tour.spotlight.x}px`,
          top: `${tour.spotlight.y}px`,
          width: `${tour.spotlight.width}px`,
          height: `${tour.spotlight.height}px`,
          borderRadius: `${tour.spotlight.radius}px`,
        }"
      />

      <!-- 无边框微明度导览浮层卡片 (铁律 1 / 4 / 6 / 8 / 9) -->
      <section class="tour-card" :style="cardStyle">
        <header class="tour-card-head">
          <div class="tour-meta-row">
            <span class="tour-badge">
              {{ tour.currentStep.badge || tour.activeScenario?.name }}
            </span>
            <span class="tour-counter mono">{{ stepCounterLabel }}</span>
          </div>
          <button
            type="button"
            class="icon-button tour-close"
            :aria-label="tr('退出导览', 'Exit tour')"
            :title="tr('退出导览 (Esc)', 'Exit tour (Esc)')"
            @click="tour.stop()"
          >
            <LabIcon name="close" />
          </button>
        </header>

        <h3 :key="`title-${tour.activeScenarioId}-${tour.currentStepIndex}-${tour.currentStep.title}`" class="tour-title">
          <StreamingText :text="tour.currentStep.title" />
        </h3>

        <p class="tour-desc">{{ tour.currentStep.description }}</p>

        <div class="tour-dots" role="tablist" :aria-label="tr('导览步骤进度', 'Tour step progress')">
          <button
            v-for="(step, idx) in tour.activeSteps"
            :key="step.id"
            type="button"
            class="tour-dot"
            :class="{ 'dot-active': idx === tour.currentStepIndex, 'dot-done': idx < tour.currentStepIndex }"
            :aria-label="tr(`跳至第 ${idx + 1} 步：${step.title}`, `Jump to step ${idx + 1}: ${step.title}`)"
            :aria-selected="idx === tour.currentStepIndex"
            @click="tour.jumpTo(idx)"
          />
        </div>

        <footer class="tour-footer">
          <button type="button" class="text-button tour-skip" @click="tour.stop()">
            {{ tr('结束导览', 'End Tour') }}
          </button>
          <div class="button-row">
            <TButton
              v-if="!tour.isFirstStep"
              size="small"
              variant="outline"
              :disabled="tour.transitioning"
              @click="tour.prev()"
            >{{ tr('上一步', 'Back') }}</TButton>
            <TButton
              size="small"
              theme="primary"
              :loading="tour.transitioning"
              @click="tour.next()"
            >
              <template v-if="tour.isLastStep" #icon>
                <LabIcon name="check" />
              </template>
              {{ tour.isLastStep ? tr('完成导览', 'Finish') : tr('下一步', 'Next') }}
            </TButton>
          </div>
        </footer>
      </section>
    </div>
  </Teleport>
</template>
