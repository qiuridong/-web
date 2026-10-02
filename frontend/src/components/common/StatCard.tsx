/**
 * <StatCard> — 指标卡：图标砖 + 标签 + 大数字 + 补充说明。
 *
 * 数字宽度稳定(2026-08-25 真机反馈的回归保护):动画帧与终值使用同一套
 * 位数格式，并用不可见的终值占位撑出宽度，单位不会随动画左右跳动。
 */
import { memo, useEffect, useMemo, useState, type ReactNode } from 'react';
import {
  motion,
  useMotionValue,
  useReducedMotion,
  useSpring,
  useTransform,
} from 'framer-motion';
import type { LucideIcon } from 'lucide-react';
import { Link } from 'react-router';
import { cn } from '@/lib/utils';

export type StatTone = 'primary' | 'success' | 'warning' | 'danger' | 'info' | 'violet';

const TONE: Record<StatTone, string> = {
  primary: 'bg-primary/10 text-primary',
  success: 'bg-success/12 text-success',
  warning: 'bg-warning/14 text-warning',
  danger: 'bg-danger/12 text-danger',
  info: 'bg-info/12 text-info',
  violet: 'bg-accent-2/12 text-accent-2',
};

function fractionDigits(n: number): number {
  if (Number.isInteger(n)) return 0;
  const s = String(Math.abs(n));
  const dot = s.indexOf('.');
  return dot === -1 ? 0 : Math.min(s.length - dot - 1, 2);
}

function figureFormatter(digits: number): Intl.NumberFormat {
  return new Intl.NumberFormat('zh-CN', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

function Unit({ unit }: { unit?: string }) {
  return unit ? (
    <span className="ml-1 text-[0.5em] font-medium tracking-normal text-muted-foreground">{unit}</span>
  ) : null;
}

/** spring count-up;reduced-motion 下直接落终值 */
function CountUp({ to, unit, precision }: { to: number; unit?: string; precision?: number }) {
  const reduce = useReducedMotion();
  const mv = useMotionValue(to);
  const spring = useSpring(mv, { stiffness: 82, damping: 24, mass: 0.7 });
  const digits = precision ?? fractionDigits(to);
  const fmt = useMemo(() => figureFormatter(digits), [digits]);
  const settled = fmt.format(to);
  const text = useTransform(spring, (latest) => fmt.format(latest));
  useEffect(() => {
    mv.set(to);
  }, [to, mv]);
  return (
    <span className="inline-flex items-baseline">
      <span className="inline-grid">
        <span aria-hidden className="invisible" style={{ gridArea: '1 / 1' }}>
          {settled}
        </span>
        {reduce ? (
          <span style={{ gridArea: '1 / 1' }}>{settled}</span>
        ) : (
          <motion.span style={{ gridArea: '1 / 1' }}>{text}</motion.span>
        )}
      </span>
      <Unit unit={unit} />
    </span>
  );
}

export interface StatCardProps {
  label: string;
  /** number → 平滑滚动；string/节点 → 直接显示(如 "—") */
  value: number | string | ReactNode;
  unit?: string;
  /** 固定小数位：跨刷新保持同宽必须传 */
  precision?: number;
  icon?: LucideIcon;
  tone?: StatTone;
  hint?: ReactNode;
  loading?: boolean;
  to?: string;
  className?: string;
  /** 右下角自定义内容(迷你图等) */
  footer?: ReactNode;
}

function StatCardImpl({
  label,
  value,
  unit,
  precision,
  icon: Icon,
  tone = 'primary',
  hint,
  loading,
  to,
  className,
  footer,
}: StatCardProps) {
  const [mounted, setMounted] = useState(false);
  useEffect(() => setMounted(true), []);
  const body = loading ? (
    <>
      <div className="skeleton-shimmer h-3 w-16 rounded-full" />
      <div className="skeleton-shimmer mt-4 h-8 w-20 rounded-lg" />
      <div className="skeleton-shimmer mt-3 h-2.5 w-24 rounded-full" />
    </>
  ) : (
    <>
      <div className="flex items-center justify-between gap-3">
        <span className="text-[13px] font-medium text-muted-foreground">{label}</span>
        {Icon ? (
          <span className={cn('grid size-8 shrink-0 place-items-center rounded-[10px]', TONE[tone])}>
            <Icon size={17} strokeWidth={2} aria-hidden />
          </span>
        ) : null}
      </div>
      <div className="metric-figure mt-2 text-[30px] text-foreground sm:text-[32px]">
        {typeof value === 'number' ? (
          mounted ? (
            <CountUp to={value} unit={unit} precision={precision} />
          ) : (
            <span>
              {figureFormatter(precision ?? fractionDigits(value)).format(value)}
              <Unit unit={unit} />
            </span>
          )
        ) : (
          <span>
            {value}
            {typeof value === 'string' && value !== '—' ? <Unit unit={unit} /> : null}
          </span>
        )}
      </div>
      {hint || footer ? (
        <div className="mt-1.5 flex min-h-5 items-end justify-between gap-2 text-[13px] text-muted-foreground">
          <span className="min-w-0 truncate">{hint}</span>
          {footer}
        </div>
      ) : null}
    </>
  );
  const classes = cn('panel relative block min-w-0 overflow-hidden p-4 sm:p-5', to && 'card-hover', className);
  return to && !loading ? (
    <Link to={to} className={classes} aria-label={`${label}，查看详情`}>
      {body}
    </Link>
  ) : (
    <div className={classes}>{body}</div>
  );
}

export const StatCard = memo(StatCardImpl);
export default StatCard;
