/**
 * 彩色图标砖：脚本自带 SVG > 指定图标 > 名称首字。
 * 线框图标(currentColor)以 mask 着色在渐变砖上;自带配色的图标按原样铺满。
 */
import type { CSSProperties } from 'react';
import type { LucideIcon } from 'lucide-react';
import { entityGradient, isMonochromeSvg, svgDataUri, svgMaskUrl } from '@/lib/entity-color';
import { cn } from '@/lib/utils';

const SIZE = {
  sm: 'size-8 rounded-[10px] text-[13px]',
  md: 'size-10 rounded-xl text-sm',
  lg: 'size-12 rounded-[14px] text-base',
  xl: 'size-14 rounded-2xl text-lg',
} as const;
const GLYPH = { sm: 16, md: 20, lg: 24, xl: 28 } as const;

export function EntityIcon({
  seed,
  name,
  svg,
  icon: Icon,
  size = 'md',
  className,
}: {
  /** 决定颜色的稳定标识，通常是 slug */
  seed: string;
  name?: string;
  svg?: string | null;
  icon?: LucideIcon;
  size?: keyof typeof SIZE;
  className?: string;
}) {
  const glyph = GLYPH[size];
  const initial = Array.from((name || seed).trim())[0]?.toUpperCase() ?? '·';
  if (svg && !isMonochromeSvg(svg)) {
    return (
      <span className={cn('relative grid shrink-0 overflow-hidden bg-card shadow-sm ring-1 ring-black/5', SIZE[size], className)} aria-hidden>
        <img src={svgDataUri(svg)} alt="" className="size-full object-cover" draggable={false} />
      </span>
    );
  }
  const mask = svg ? svgMaskUrl(svg) : null;
  return (
    <span
      className={cn(
        'relative grid shrink-0 place-items-center overflow-hidden font-semibold text-white shadow-sm ring-1 ring-black/5',
        SIZE[size],
        className,
      )}
      style={{ backgroundImage: entityGradient(seed) }}
      aria-hidden
    >
      <span className="pointer-events-none absolute inset-0 bg-gradient-to-b from-white/25 to-transparent" />
      {mask ? (
        <span
          className="relative bg-current"
          style={
            {
              width: glyph,
              height: glyph,
              maskImage: mask,
              WebkitMaskImage: mask,
              maskSize: 'contain',
              WebkitMaskSize: 'contain',
              maskRepeat: 'no-repeat',
              WebkitMaskRepeat: 'no-repeat',
              maskPosition: 'center',
              WebkitMaskPosition: 'center',
            } as CSSProperties
          }
        />
      ) : Icon ? (
        <Icon className="relative" size={glyph} strokeWidth={2} />
      ) : (
        <span className="relative">{initial}</span>
      )}
    </span>
  );
}

export default EntityIcon;
