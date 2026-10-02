/**
 * 由标识派生稳定色相：同一个脚本在列表、详情、仪表盘里永远是同一种颜色。
 * 色相避开与「失败红」过近的区段，免得普通脚本看起来像在报警。
 */
const HUES = [264, 236, 212, 190, 168, 150, 292, 312, 330, 40, 58, 18];

export function entityHue(key: string): number {
  let h = 0;
  for (let i = 0; i < key.length; i += 1) h = (h * 31 + key.charCodeAt(i)) | 0;
  return HUES[Math.abs(h) % HUES.length]!;
}

export function entityGradient(key: string): string {
  const hue = entityHue(key);
  return `linear-gradient(140deg, oklch(0.72 0.15 ${hue}), oklch(0.56 0.19 ${(hue + 26) % 360}))`;
}

export function entitySoft(key: string): string {
  return `oklch(0.66 0.16 ${entityHue(key)} / 0.14)`;
}

/** SVG 文本 → data URI。作为 <img> 或 CSS mask 使用时浏览器都不会执行其中的脚本。 */
export function svgDataUri(svg: string): string {
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
}

/** CSS mask-image 用的 url(...)。 */
export function svgMaskUrl(svg: string): string {
  return `url("${svgDataUri(svg)}")`;
}

/** 使用 currentColor 的线框图标适合单色着色;自带配色的图标按原样显示。 */
export function isMonochromeSvg(svg: string): boolean {
  return /currentColor/i.test(svg);
}
