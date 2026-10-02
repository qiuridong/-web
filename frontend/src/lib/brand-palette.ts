/**
 * 品牌主题色：用户自选的一个 hex 生成浅色 / 深色两套 --primary。
 *
 * 状态色(成功 / 失败 / 警告)与品牌色相互独立，不随主题色变化。
 * 服务器外观设置里的 accent_color 优先；localStorage 只做首屏缓存，
 * 让 index.html 在 React 挂载前就能套上颜色，避免闪烁。
 */
export const PALETTE_HEX_KEY = 'signin-panel-palette-hex';
/** index.html 首屏脚本读取这段 CSS(格式受正则约束),React 挂载前就套上主题色。 */
export const PALETTE_CSS_KEY = 'signin-panel-palette-css';
const HEX = /^#[a-f\d]{6}$/i;

export interface AccentPreset {
  name: string;
  hex: string;
}

/** 内置主题色。第一项与 index.css 的默认 --primary 一致。 */
export const ACCENT_PRESETS: AccentPreset[] = [
  { name: '靛蓝', hex: '#5048e5' },
  { name: '海蓝', hex: '#2563eb' },
  { name: '青碧', hex: '#0d9488' },
  { name: '翠绿', hex: '#16a34a' },
  { name: '琥珀', hex: '#d97706' },
  { name: '珊瑚', hex: '#e11d48' },
  { name: '品红', hex: '#c026d3' },
  { name: '石墨', hex: '#334155' },
];
export const DEFAULT_ACCENT = ACCENT_PRESETS[0]!.hex;

export function isHexColor(value: unknown): value is string {
  return typeof value === 'string' && HEX.test(value);
}

function channels(hex: string): [number, number, number] {
  return [1, 3, 5].map((offset) => parseInt(hex.slice(offset, offset + 2), 16)) as [number, number, number];
}

function luminance(hex: string): number {
  const [r, g, b] = channels(hex).map((v) => {
    const c = v / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  }) as [number, number, number];
  return r * 0.2126 + g * 0.7152 + b * 0.0722;
}

function toHex(rgb: number[]): string {
  return `#${rgb.map((v) => Math.round(Math.max(0, Math.min(255, v))).toString(16).padStart(2, '0')).join('')}`;
}

/** 与白色混合：深色模式下按钮/链接需要更亮的同色相。 */
export function lighten(hex: string, amount: number): string {
  return toHex(channels(hex).map((v) => v + (255 - v) * amount));
}

/** 在白字与深字之间选对比度更高的一个。 */
export function readableOn(hex: string): string {
  const l = luminance(hex);
  const white = 1.05 / (l + 0.05);
  const dark = (l + 0.05) / (luminance('#0c0e1a') + 0.05);
  return white >= dark ? '#ffffff' : '#0c0e1a';
}

/** 深色背景上至少保持与默认靛蓝相近的亮度，过暗的颜色逐步提亮。 */
export function darkVariant(hex: string): string {
  let value = lighten(hex, 0.18);
  for (let i = 0; i < 6 && luminance(value) < 0.26; i += 1) value = lighten(value, 0.14);
  return value;
}

export function readBrandPalette(): string | null {
  try {
    const value = localStorage.getItem(PALETTE_HEX_KEY);
    return isHexColor(value) ? value : null;
  } catch {
    return null;
  }
}

export function cacheBrandPalette(value: string | null) {
  try {
    if (value && isHexColor(value)) localStorage.setItem(PALETTE_HEX_KEY, value);
    else localStorage.removeItem(PALETTE_HEX_KEY);
  } catch {
    /* 隐私模式或配额满：只影响首屏缓存。 */
  }
}

export function brandPaletteCss(value: string): string {
  const dark = darkVariant(value);
  return (
    `:root{--primary:${value};--primary-foreground:${readableOn(value)};--ring:${value};}` +
    `.dark{--primary:${dark};--primary-foreground:${readableOn(dark)};--ring:${dark};}`
  );
}

export function applyBrandPalette(value: string | null) {
  const id = 'theme-overrides';
  let style = document.getElementById(id) as HTMLStyleElement | null;
  if (!style) {
    style = document.createElement('style');
    style.id = id;
    document.head.appendChild(style);
  }
  const css = value && isHexColor(value) && value.toLowerCase() !== DEFAULT_ACCENT ? brandPaletteCss(value) : '';
  style.textContent = css;
  try {
    if (css) localStorage.setItem(PALETTE_CSS_KEY, css);
    else localStorage.removeItem(PALETTE_CSS_KEY);
  } catch {
    /* 首屏缓存不可用时仅多一次重绘。 */
  }
}
