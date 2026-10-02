/**
 * <FilterRail> — 可横滑的筛选条,取代到处硬编码 `w-[200px]` 的 flex-wrap 工具栏
 *
 * 为什么需要它(2026-08-24 手机端重构):
 *   旧写法 `flex flex-wrap` + `SelectTrigger w-[200px]` 在 360px 屏上:
 *     可用宽度 ≈ 288px(AppLayout px-3 + 页面自己 px-6 双重内边距)
 *     → 200px 的 Select 几乎顶满整行,后面 3 个控件各自换行,参差不齐
 *
 *   新写法:
 *     - 手机:单行横向 snap 滑轨,控件保持自然宽度,隐藏滚动条,边缘渐隐提示可滑
 *     - sm+:回归 flex-wrap,与桌面观感一致(桌面端不退化)
 *
 * ## 边缘渐隐为什么用 mask 而不是渐变遮罩层(2026-08-24 修复"右侧光斑")
 *
 * 初版在右边绝对定位了一个 `bg-gradient-to-l from-[var(--surface-0)]` 的盖层。
 * 两个问题叠在一起,在手机上表现为脚本页右侧一块**明显光斑**:
 *
 *   1. **颜色对不上底色。** 盖层画的是 `--surface-0`,但它实际盖住的是
 *      `--background`。浅色下 surface-0 = oklch(0.985 0.003 252) 压在纯白
 *      oklch(1 0 0) 上 → 灰蓝色块;深色下 surface-0 = oklch(0.13) 压在
 *      background oklch(0.16) 上 → 更暗的一坨。两边都是脏东西。
 *   2. **不管溢出与否都画。** 脚本页工具栏只有一个窄 Select + 视图 Tabs,
 *      根本不溢出,于是那块色斑纯属无来由的噪点。
 *
 * 改用 `mask-image` 从根上消掉这类 bug:mask 是把**内容本身**渐隐掉,
 * 不往底上刷任何颜色,所以无论放在白底、深色底还是卡片里都不可能"对不上色"。
 * 再配合真实溢出探测,只在确实还能滑的方向上才渐隐 —— 不溢出时完全不加 mask。
 *
 * 用法:
 *   <FilterRail>
 *     <FilterRail.Item><Select .../></FilterRail.Item>
 *     <FilterRail.Item><DateRangeButton .../></FilterRail.Item>
 *     <FilterRail.Trailing><Button>清空</Button></FilterRail.Trailing>
 *   </FilterRail>
 */
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from 'react';

import { cn } from '@/lib/utils';

/** 边缘渐隐宽度 —— 约等于半个控件,足够提示"还有内容"又不吃掉可读区 */
const FADE = '28px';

/**
 * 探测横向滑轨的溢出状态。
 *
 * 返回是否需要在左/右边缘渐隐:
 *   - 不溢出            → 两边都不渐隐(关键:避免无来由的边缘色差)
 *   - 溢出且不在最左    → 左边渐隐(提示可以滑回去)
 *   - 溢出且不在最右    → 右边渐隐(提示还有内容)
 *
 * sm+ 布局是 `flex-wrap + overflow-visible`,换行后 scrollWidth ≈ clientWidth,
 * 于是自动判定为不溢出、mask 自然失效 —— 不需要额外的断点判断。
 *
 * jsdom 下所有尺寸都是 0,同样判定为不溢出,测试里不会出现 mask。
 */
function useRailFade(): {
  ref: RefObject<HTMLDivElement>;
  fadeStart: boolean;
  fadeEnd: boolean;
} {
  const ref = useRef<HTMLDivElement>(null);
  const [fadeStart, setFadeStart] = useState(false);
  const [fadeEnd, setFadeEnd] = useState(false);

  const measure = useCallback(() => {
    const el = ref.current;
    if (!el) return;

    // 留 1px 容差:缩放 / 分数像素下 scrollLeft 到底也可能差零点几
    const max = el.scrollWidth - el.clientWidth;
    const overflowing = max > 1;

    setFadeStart(overflowing && el.scrollLeft > 1);
    setFadeEnd(overflowing && el.scrollLeft < max - 1);
  }, []);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;

    measure();

    el.addEventListener('scroll', measure, { passive: true });

    // 容器或内容尺寸变化(旋屏、控件文案变化、字体加载)后重新量
    let ro: ResizeObserver | undefined;
    if (typeof ResizeObserver !== 'undefined') {
      ro = new ResizeObserver(measure);
      ro.observe(el);
      // 观察内容宽度:子项变化(如「清空筛选」出现/消失)会改变 scrollWidth
      for (const child of Array.from(el.children)) ro.observe(child);
    }

    window.addEventListener('resize', measure);

    return () => {
      el.removeEventListener('scroll', measure);
      ro?.disconnect();
      window.removeEventListener('resize', measure);
    };
  }, [measure]);

  return { ref, fadeStart, fadeEnd };
}

/** 按需构造 mask;两边都不渐隐时返回 undefined —— 完全不加 mask 属性 */
function buildMask(fadeStart: boolean, fadeEnd: boolean): string | undefined {
  if (!fadeStart && !fadeEnd) return undefined;
  const stops = [
    fadeStart ? 'transparent 0' : '#000 0',
    `#000 ${FADE}`,
    `#000 calc(100% - ${FADE})`,
    fadeEnd ? 'transparent 100%' : '#000 100%',
  ];
  return `linear-gradient(to right, ${stops.join(', ')})`;
}

export interface FilterRailProps {
  children: ReactNode;
  className?: string;
  /** 无障碍标签,如 "执行历史筛选" */
  label?: string;
}

function FilterRailRoot({ children, className, label = '筛选' }: FilterRailProps) {
  const { ref, fadeStart, fadeEnd } = useRailFade();
  const mask = buildMask(fadeStart, fadeEnd);

  return (
    <div className={cn('relative', className)} role="group" aria-label={label}>
      <div
        ref={ref}
        className={cn(
          // 手机:横滑单行,不换行不挤压
          'snap-rail no-scrollbar gap-2 pb-1',
          // sm+:恢复自然换行布局
          'sm:flex sm:flex-wrap sm:overflow-visible sm:pb-0',
          // 让 snap 在 sm+ 失效
          'sm:[scroll-snap-type:none]',
        )}
        style={
          mask
            ? // WebkitMaskImage 给 iOS Safari(用户主要在手机上看)
              { maskImage: mask, WebkitMaskImage: mask }
            : undefined
        }
      >
        {children}
      </div>
    </div>
  );
}

/** 单个筛选控件外壳 — 保证手机上不被 flex 压缩 */
function FilterRailItem({
  children,
  className,
}: {
  children: ReactNode;
  className?: string;
}) {
  return <div className={cn('shrink-0 sm:shrink', className)}>{children}</div>;
}

/** 尾部动作(如「清空筛选」)— sm+ 推到最右 */
function FilterRailTrailing({
  children,
  className,
}: {
  children: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn('shrink-0 sm:ml-auto sm:shrink', className)}>{children}</div>
  );
}

export const FilterRail = Object.assign(FilterRailRoot, {
  Item: FilterRailItem,
  Trailing: FilterRailTrailing,
});

export default FilterRail;
