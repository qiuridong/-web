/**
 * <TrendBars> — 按天堆叠的成功 / 失败柱状图(纯 CSS，不引入图表库)。
 * 没有执行的日期画成浅色底槽；失败包含 failure / error / timeout。
 */
import { useMemo } from 'react';
import { formatDate } from '@/lib/format';
import { cn } from '@/lib/utils';

export interface TrendDay {
  ts: string;
  success: number;
  failure: number;
  /** 已按业务时区算好的日期文字(如「10月3日」);缺省时按浏览器时区格式化 ts */
  label?: string;
}


export function TrendBars({
  days,
  height = 168,
  className,
  compact = false,
}: {
  days: TrendDay[];
  height?: number;
  className?: string;
  compact?: boolean;
}) {
  const max = useMemo(() => Math.max(1, ...days.map((d) => d.success + d.failure)), [days]);
  const labelEvery = days.length > 10 ? 2 : 1;
  const gap = compact ? 'gap-[2px]' : 'gap-[clamp(3px,1.2vw,10px)]';
  return (
    <div className={cn('w-full', className)}>
      <div className="relative" style={{ height }}>
        {!compact ? (
          <div className="pointer-events-none absolute inset-0 flex flex-col justify-between" aria-hidden>
            {[0, 1, 2, 3].map((i) => (
              <span key={i} className="border-t border-dashed border-border/70" />
            ))}
          </div>
        ) : null}
        <ol className={cn('relative flex h-full items-end', gap)} aria-label="每日执行趋势">
          {days.map((day) => {
            const total = day.success + day.failure;
            const pct = (total / max) * 100;
            const failPct = total ? (day.failure / total) * 100 : 0;
            const label = `${day.label ?? formatDate(day.ts, 'M月d日')}：成功 ${day.success} 次，失败 ${day.failure} 次`;
            return (
              <li key={day.ts} className="group relative flex h-full min-w-0 flex-1 flex-col justify-end" aria-label={label} title={label}>
                {total ? (
                  <div
                    className={cn(
                      'flex w-full flex-col overflow-hidden transition-[filter] duration-200 group-hover:brightness-110',
                      compact ? 'rounded-[2px]' : 'rounded-t-md rounded-b-[3px]',
                    )}
                    style={{ height: `${Math.max(pct, 4)}%` }}
                  >
                    {day.failure ? (
                      <span className="w-full bg-danger/85" style={{ height: `${failPct}%`, minHeight: 3 }} />
                    ) : null}
                    <span className="w-full flex-1 bg-gradient-to-t from-primary/70 to-primary" />
                  </div>
                ) : (
                  <span className={cn('w-full rounded-full bg-muted', compact ? 'h-[3px]' : 'h-1')} />
                )}
                {!compact ? (
                  <span className="pointer-events-none absolute -top-7 left-1/2 z-10 hidden -translate-x-1/2 whitespace-nowrap rounded-md bg-foreground px-1.5 py-0.5 text-[11px] font-medium text-background shadow-md group-hover:block">
                    {total ? `${day.success} / ${day.failure}` : '无执行'}
                  </span>
                ) : null}
              </li>
            );
          })}
        </ol>
      </div>
      {!compact ? (
        <div className={cn('mt-2 flex text-[11px] text-muted-foreground', gap)} aria-hidden>
          {days.map((day, i) => (
            <span key={day.ts} className="min-w-0 flex-1 truncate text-center num">
              {i % labelEvery === (days.length - 1) % labelEvery ? formatDate(day.ts, 'd') : ''}
            </span>
          ))}
        </div>
      ) : null}
    </div>
  );
}

export default TrendBars;
