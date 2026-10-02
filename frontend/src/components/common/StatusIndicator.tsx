/** 状态点与状态胶囊；语义定义见 `@/lib/run-state`。 */
import { STATE_META, type RunState } from '@/lib/run-state';
import { cn } from '@/lib/utils';

export type { RunState } from '@/lib/run-state';

/* ============ 圆点：表格、列表行尾 ============ */

export function StatusDot({
  state,
  label,
  showLabel = true,
  className,
}: {
  state: RunState;
  label?: string;
  showLabel?: boolean;
  className?: string;
}) {
  const meta = STATE_META[state] ?? STATE_META.unknown;
  const text = label ?? meta.label;
  return (
    <span className={cn('inline-flex items-center gap-2', className)} role="status" aria-label={text}>
      <span className={cn('relative inline-flex size-2 shrink-0', meta.tone)} aria-hidden>
        <span className={cn('block size-2 rounded-full bg-current', meta.pulse && 'dot-pulse')} />
      </span>
      {showLabel ? <span className="text-[13px] font-medium leading-none text-foreground">{text}</span> : null}
    </span>
  );
}

/* ============ 胶囊：卡片、详情 ============ */

export function StatusPill({
  state,
  label,
  className,
  size = 'md',
}: {
  state: RunState;
  label?: string;
  className?: string;
  size?: 'sm' | 'md';
}) {
  const meta = STATE_META[state] ?? STATE_META.unknown;
  const Icon = meta.icon;
  const text = label ?? meta.label;
  return (
    <span
      className={cn(
        'inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-full font-medium',
        size === 'sm' ? 'h-6 px-2 text-xs' : 'h-7 px-2.5 text-[13px]',
        meta.soft,
        meta.tone,
        className,
      )}
      role="status"
      aria-label={text}
    >
      <Icon
        className={cn(size === 'sm' ? 'size-3.5' : 'size-4', 'shrink-0', state === 'running' && 'animate-spin')}
        strokeWidth={2.2}
        aria-hidden
      />
      <span>{text}</span>
    </span>
  );
}
