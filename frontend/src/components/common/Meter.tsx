/** 线性占用条与环形仪表。未知值不画进度，不把缺失伪装成 0%。 */
import type { ReactNode } from 'react';
import { cn } from '@/lib/utils';

export type MeterTone = 'auto' | 'primary' | 'success' | 'warning' | 'danger' | 'muted';

function toneFor(value: number, tone: MeterTone): string {
  if (tone !== 'auto') return `var(--${tone === 'muted' ? 'muted-foreground' : tone})`;
  if (value >= 90) return 'var(--danger)';
  if (value >= 75) return 'var(--warning)';
  return 'var(--primary)';
}

export function Meter({
  value,
  tone = 'auto',
  label,
  className,
  size = 'md',
  emptyText = '暂无数据',
  valueText,
}: {
  value: number | null;
  tone?: MeterTone;
  label: string;
  className?: string;
  size?: 'sm' | 'md';
  /** 未知值的读屏文案 */
  emptyText?: string;
  /** 覆盖默认的「12.3%」读屏文案(如标注为最后一次采样) */
  valueText?: string;
}) {
  const pct = value === null ? null : Math.max(0, Math.min(100, value));
  return (
    <div
      className={cn('relative w-full overflow-hidden rounded-full bg-muted', size === 'sm' ? 'h-1.5' : 'h-2', className)}
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={pct ?? undefined}
      aria-valuetext={pct === null ? emptyText : (valueText ?? `${pct.toFixed(1)}%`)}
    >
      {pct !== null ? (
        <span
          className="absolute inset-y-0 left-0 rounded-full transition-[width] duration-500 ease-[var(--ease-instrument)]"
          style={{ width: `${pct}%`, background: toneFor(pct, tone) }}
        />
      ) : null}
    </div>
  );
}

export function RingGauge({
  value,
  size = 64,
  stroke = 7,
  tone = 'auto',
  label,
  children,
  className,
}: {
  value: number | null;
  size?: number;
  stroke?: number;
  tone?: MeterTone;
  label: string;
  children?: ReactNode;
  className?: string;
}) {
  const radius = (size - stroke) / 2;
  const circumference = 2 * Math.PI * radius;
  const pct = value === null ? null : Math.max(0, Math.min(100, value));
  return (
    <div
      className={cn('relative inline-grid shrink-0 place-items-center', className)}
      style={{ width: size, height: size }}
      role="img"
      aria-label={pct === null ? `${label}：暂无数据` : `${label}：${pct.toFixed(1)}%`}
    >
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} className="-rotate-90" aria-hidden>
        <circle cx={size / 2} cy={size / 2} r={radius} fill="none" stroke="var(--muted)" strokeWidth={stroke} />
        {pct !== null ? (
          <circle
            cx={size / 2}
            cy={size / 2}
            r={radius}
            fill="none"
            stroke={toneFor(pct, tone)}
            strokeWidth={stroke}
            strokeLinecap="round"
            strokeDasharray={`${(pct / 100) * circumference} ${circumference}`}
            className="transition-[stroke-dasharray] duration-700 ease-[var(--ease-instrument)]"
          />
        ) : null}
      </svg>
      {children ? <div className="absolute inset-0 grid place-items-center">{children}</div> : null}
    </div>
  );
}
