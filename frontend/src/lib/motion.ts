/**
 * 动效契约 — Instrument 设计系统的物理参数集中地
 *
 * 原则:
 *   1. **一切动效走 spring,不用 duration ease**。面板是仪器,元素要有质量感;
 *      线性 tween 看起来像 PPT 转场,spring 看起来像物理世界。
 *   2. **尊重 prefers-reduced-motion**。这是可访问性硬要求(WCAG 2.3.3),
 *      也是前庭功能障碍用户的实际需求 —— 用 `useMotionPrefs()` 拿到降级后的参数,
 *      不要在组件里各自判断。
 *   3. **位移幅度随视口收敛**。手机上 24px 的入场位移会让人晕,桌面上才合适。
 */
import { useEffect, useState } from 'react';
import type { Transition, Variants } from 'framer-motion';

/* ============ 物理参数 ============ */

/** 标准弹簧:UI 元素入场 / 布局变化。略带回弹,不过冲太多 */
export const SPRING: Transition = {
  type: 'spring',
  stiffness: 260,
  damping: 30,
  mass: 0.9,
};

/** 柔和弹簧:大块面板 / 抽屉,重量感更强 */
export const SPRING_SOFT: Transition = {
  type: 'spring',
  stiffness: 170,
  damping: 26,
  mass: 1.1,
};

/** 磁吸弹簧:hover / press 微交互,要快且脆 */
export const SPRING_SNAP: Transition = {
  type: 'spring',
  stiffness: 420,
  damping: 32,
  mass: 0.6,
};

/** 数字滚动弹簧:count-up 用,收尾要稳(不能在最后一位反复抖) */
export const SPRING_NUMERAL: Transition = {
  type: 'spring',
  stiffness: 90,
  damping: 24,
  mass: 0.8,
  restDelta: 0.01,
};

/* ============ reduced-motion ============ */

/**
 * 监听 `prefers-reduced-motion`。
 * 返回 `true` 时:调用方应把位移/缩放降为 0,只保留不透明度渐变。
 */
export function usePrefersReducedMotion(): boolean {
  const [reduced, setReduced] = useState(() => {
    if (typeof window === 'undefined' || !window.matchMedia) return false;
    return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  });

  useEffect(() => {
    if (typeof window === 'undefined' || !window.matchMedia) return;
    const mq = window.matchMedia('(prefers-reduced-motion: reduce)');
    const onChange = (e: MediaQueryListEvent) => setReduced(e.matches);
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, []);

  return reduced;
}

/**
 * 一站式动效偏好。组件拿到的是**已经降级好**的参数,直接用即可。
 *
 * ```tsx
 * const m = useMotionPrefs();
 * <motion.div {...m.riseIn(0.05)} />
 * ```
 */
export function useMotionPrefs() {
  const reduced = usePrefersReducedMotion();

  return {
    reduced,
    spring: reduced ? { duration: 0.01 } : SPRING,
    springSoft: reduced ? { duration: 0.01 } : SPRING_SOFT,
    springSnap: reduced ? { duration: 0.01 } : SPRING_SNAP,
    springNumeral: reduced ? { duration: 0.01 } : SPRING_NUMERAL,

    /** 上浮入场。reduced 时只淡入,不位移 */
    riseIn(delay = 0) {
      return {
        initial: { opacity: 0, y: reduced ? 0 : 14 },
        animate: { opacity: 1, y: 0 },
        transition: reduced
          ? { duration: 0.18, delay: 0 }
          : { ...SPRING, delay },
      };
    },

    /** 由虚到实入场(带模糊),用在标题类大字上 */
    focusIn(delay = 0) {
      if (reduced) {
        return {
          initial: { opacity: 0 },
          animate: { opacity: 1 },
          transition: { duration: 0.18 },
        };
      }
      return {
        initial: { opacity: 0, y: 18, filter: 'blur(6px)' },
        animate: { opacity: 1, y: 0, filter: 'blur(0px)' },
        transition: { ...SPRING_SOFT, delay },
      };
    },

    /** 悬浮抬升(桌面 hover)。reduced 或触摸设备下无位移 */
    lift(distance = -3) {
      return reduced ? {} : { y: distance };
    },
  };
}

/* ============ 列表交错入场 ============ */

/**
 * 父容器 variants:让子项按 index 交错入场。
 * `stagger` 别超过 0.06s —— 再大列表就显得"卡"。
 */
export function staggerParent(stagger = 0.04, delayChildren = 0): Variants {
  return {
    hidden: {},
    show: {
      transition: { staggerChildren: stagger, delayChildren },
    },
  };
}

export const staggerChild: Variants = {
  hidden: { opacity: 0, y: 12 },
  show: { opacity: 1, y: 0, transition: SPRING },
};

/** reduced-motion 版本:只淡入 */
export const staggerChildReduced: Variants = {
  hidden: { opacity: 0 },
  show: { opacity: 1, transition: { duration: 0.18 } },
};
