/**
 * <PageShell> — 页面级容器:纵向节奏 + 阅读宽度收窄 + 安全区
 *
 * ## 背景(2026-08-24 手机端重构)
 *
 * 手机端"挤"的首要结构性原因是**水平内边距叠加**:
 *   - `AppLayout` 的 `.app-page` 已给水平内边距与最大宽度
 *   - 但 6 个页面又各自套了 `mx-auto w-full max-w-[1440px] px-6 py-8`(且无移动端变体)
 *   → 360px 屏上 12px + 24px 双边 = 72px 被吃掉,内容只剩 288px
 *
 * ## 契约:水平内边距**只由 `AppLayout` 提供**
 *
 * 本组件**故意不带任何水平 padding / max-width 放大**,只做三件事:
 *   1. 纵向节奏(段间距 + 底部留白)
 *   2. 可选收窄(表单/设置页读起来不至于一行拉太长)
 *   3. iOS 横向安全区补偿(刘海机横屏)
 *
 * 这样 `PageShell` 与 `AppLayout` 不会打架,且**未迁移的页面**
 * (NodeList / Placeholder 这类裸 `space-y-6`)行为完全不变 —— 可逐页安全迁移。
 *
 * ⚠️ 若日后要把移动端边距从 12px 提到 16px、或让数据页超过 1440px,
 *    改 `AppLayout` 的 `<main>` 内层**一处**即可,不要在这里加 padding。
 *
 * ## 用法
 * ```tsx
 * export function RunList() {
 *   return (
 *     <PageShell>
 *       <Masthead title="执行历史" />
 *       …
 *     </PageShell>
 *   );
 * }
 * ```
 */
import type { ReactNode } from 'react';

import { cn } from '@/lib/utils';

export interface PageShellProps {
  children: ReactNode;
  /**
   * 阅读宽度。
   * - `default` 继承 `AppLayout` 的 1440px(常规页面)
   * - `narrow` 收窄到 900px:阅读向页面(设置 / 长表单)
   * - `prose` 收窄到 760px:纯文档
   */
  width?: 'default' | 'narrow' | 'prose';
  /** 关掉纵向节奏(页面自己完全接管间距时用) */
  flush?: boolean;
  className?: string;
}

const WIDTH_CLASS: Record<NonNullable<PageShellProps['width']>, string> = {
  default: '',
  narrow: 'mx-auto max-w-[900px]',
  prose: 'mx-auto max-w-[760px]',
};

export function PageShell({
  children,
  width = 'default',
  flush = false,
  className,
}: PageShellProps) {
  return (
    <div
      className={cn(
        'w-full',
        WIDTH_CLASS[width],
        // iOS 刘海机横屏时补偿横向安全区(纵向持屏为 0,无副作用)
        'px-safe',
        // 纵向节奏:段间距(底部留白由 AppLayout 的 .app-page 统一提供)
        !flush && 'flex flex-col gap-4 sm:gap-5',
        className,
      )}
    >
      {children}
    </div>
  );
}

export default PageShell;
