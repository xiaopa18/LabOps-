export type TourPlacement = 'top' | 'bottom' | 'left' | 'right' | 'auto' | 'center';

export interface SpotlightRect {
  x: number;
  y: number;
  width: number;
  height: number;
  radius: number;
}

export interface TourRuntimeHooks {
  navigate: (hash: string) => void | Promise<void>;
  ensureDemoMode: () => Promise<void>;
  exitDemoMode: () => Promise<void>;
  openModal: (kind: string) => void;
  closeModal: () => void;
}

export interface TourStepContext extends TourRuntimeHooks {
  scenarioId: string;
  stepIndex: number;
}

export interface TourStep {
  id: string;
  badge?: string;
  title: string;
  description: string;
  /** CSS 选择器或动态返回 DOM 元素的函数；缺省或未命中时自动居中展示导览卡片 */
  target?: string | (() => HTMLElement | null);
  placement?: TourPlacement;
  padding?: number;
  radius?: number;
  /** 是否允许用户在导览聚焦期间直接点击聚光灯镂空区域内的真实控件 */
  allowInteraction?: boolean;
  beforeEnter?: (ctx: TourStepContext) => void | Promise<void>;
  afterLeave?: (ctx: TourStepContext) => void | Promise<void>;
}

export interface TourScenario {
  id: string;
  name: string;
  summary: string;
  /** 是否需要在启动导览前自动切入独立的 demo_workspace/ 演示沙箱 */
  requiresDemo?: boolean;
  steps: TourStep[];
}
