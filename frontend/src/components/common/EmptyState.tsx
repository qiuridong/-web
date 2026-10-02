/**
 * <EmptyState> — 通用空态：柔和图标砖 → 标题 → 说明 → 主操作。
 * 只用于「确实没有数据」；请求失败请用 <QueryFeedback>，两者不能互相冒充。
 */
import type { LucideIcon } from 'lucide-react';
import type { ReactNode } from 'react';

import { cn } from '@/lib/utils';

export interface EmptyStateProps {
  icon: LucideIcon;
  title: string;
  description?: string;
  action?: ReactNode;
  className?: string;
  /** 紧凑版：用于卡片内部的小区块 */
  compact?: boolean;
}

export function EmptyState({
  icon: Icon,
  title,
  description,
  action,
  className,
  compact = false,
}: EmptyStateProps) {
  return (
    <div
      className={cn(
        'flex w-full flex-col items-center justify-center text-center',
        compact ? 'gap-2 px-4 py-8' : 'gap-3 px-6 py-14',
        className,
      )}
    >
      <div
        className={cn(
          'relative grid place-items-center rounded-2xl bg-gradient-to-br from-primary/12 to-brand-2/12 text-primary ring-1 ring-primary/10',
          compact ? 'mb-1 size-11' : 'mb-2 size-14',
        )}
      >
        <Icon size={compact ? 20 : 26} strokeWidth={1.75} aria-hidden />
      </div>
      <h3 className={cn('font-semibold text-foreground', compact ? 'text-sm' : 'text-[15px]')}>{title}</h3>
      {description ? (
        <p className="max-w-md text-[13px] leading-6 text-muted-foreground text-pretty">{description}</p>
      ) : null}
      {action ? <div className="mt-2 flex flex-wrap justify-center gap-2">{action}</div> : null}
    </div>
  );
}

export default EmptyState;
