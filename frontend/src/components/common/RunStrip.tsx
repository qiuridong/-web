/**
 * <RunStrip> — 最近若干次执行的状态条(最旧 → 最新)，一眼看出稳定性。
 * 空位用虚线槽占满，表示「还没有这么多次」，而不是失败。
 */
import { formatDate } from '@/lib/format';
import { STATE_META, toRunState } from '@/lib/run-state';
import { cn } from '@/lib/utils';

export interface RunStripItem {
  id: number;
  status: string | null;
  started_at?: string | null;
}

const BAR: Record<string, string> = {
  success: 'bg-success',
  failure: 'bg-danger',
  error: 'bg-danger',
  timeout: 'bg-warning',
  running: 'bg-info animate-pulse',
  pending: 'bg-warning/60',
  cancelled: 'bg-muted-foreground/40',
};

export function RunStrip({
  runs,
  slots = 12,
  className,
  size = 'md',
}: {
  /** 最新在前(与接口一致)，组件内部翻转为时间正序 */
  runs: RunStripItem[];
  slots?: number;
  className?: string;
  size?: 'sm' | 'md';
}) {
  const ordered = runs.slice(0, slots).reverse();
  const empty = Math.max(0, slots - ordered.length);
  const ok = runs.slice(0, slots).filter((run) => run.status === 'success').length;
  const finished = runs.slice(0, slots).filter((run) => run.status && !['running', 'pending'].includes(run.status)).length;
  return (
    <div
      className={cn('flex items-end gap-[3px]', className)}
      role="img"
      aria-label={runs.length ? `最近 ${Math.min(runs.length, slots)} 次执行，成功 ${ok} 次 / 已结束 ${finished} 次` : '暂无执行记录'}
    >
      {Array.from({ length: empty }, (_, i) => (
        <span
          key={`empty-${i}`}
          className={cn('w-[5px] shrink-0 rounded-full border border-dashed border-border', size === 'sm' ? 'h-3.5' : 'h-5')}
        />
      ))}
      {ordered.map((run) => {
        const state = toRunState(run.status, 'unknown');
        return (
          <span
            key={run.id}
            title={`${STATE_META[state].label}${run.started_at ? ` · ${formatDate(run.started_at, 'MM-dd HH:mm')}` : ''}`}
            className={cn(
              'w-[5px] shrink-0 rounded-full',
              size === 'sm' ? 'h-3.5' : 'h-5',
              BAR[run.status ?? ''] ?? 'bg-muted-foreground/30',
            )}
          />
        );
      })}
    </div>
  );
}

export default RunStrip;
