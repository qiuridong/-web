/** A tiny deterministic SVG plot. Heavy charting is reserved for interactive history. */
import { memo, useId } from 'react';
import { cn } from '@/lib/utils';
import { buildSparklinePaths } from '@/lib/sparkline';
export interface SparklineProps {
  data: number[];
  variant?: 1 | 2 | 3 | 4 | 5;
  width?: number | string;
  height?: number;
  className?: string;
}
function SparklineImpl({
  data,
  variant = 1,
  width = '100%',
  height = 24,
  className,
}: SparklineProps) {
  const id = useId().replace(/:/g, '');
  const paths = buildSparklinePaths(data);
  return (
    <svg
      width={width}
      height={height}
      viewBox="0 0 100 50"
      preserveAspectRatio="none"
      className={cn('overflow-visible', className)}
      aria-hidden
    >
      <defs>
        <linearGradient id={id} x1="0" y1="0" x2="0" y2="1">
          <stop
            offset="0%"
            stopColor={`var(--chart-${variant})`}
            stopOpacity=".2"
          />
          <stop
            offset="100%"
            stopColor={`var(--chart-${variant})`}
            stopOpacity="0"
          />
        </linearGradient>
      </defs>
      {paths.map((path, i) => (
        <path
          key={i}
          d={path}
          fill="none"
          stroke={`var(--chart-${variant})`}
          strokeWidth="1.5"
          vectorEffect="non-scaling-stroke"
          strokeLinejoin="round"
        />
      ))}
    </svg>
  );
}
export const Sparkline = memo(SparklineImpl);
