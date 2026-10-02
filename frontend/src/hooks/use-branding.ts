import { useEffect, useState } from 'react';
import type { AppearanceData } from '@/api/hooks/appearance';
import {
  applyBrandPalette,
  cacheBrandPalette,
  isHexColor,
  readBrandPalette,
  PALETTE_HEX_KEY,
} from '@/lib/brand-palette';

/** 服务器保存的主题色优先；未设置时沿用本机缓存(兼容旧版仅存浏览器的设置)。 */
function effectiveAccent(appearance: AppearanceData): string | null {
  return isHexColor(appearance.accent_color) ? appearance.accent_color : readBrandPalette();
}

/** Keep user branding independent from layout and runtime status colors. */
export function useBranding(appearance: AppearanceData) {
  const [paletteVersion, setPaletteVersion] = useState(0);
  const serverAccent = isHexColor(appearance.accent_color) ? appearance.accent_color : null;

  useEffect(() => {
    if (serverAccent) cacheBrandPalette(serverAccent);
    applyBrandPalette(serverAccent ?? readBrandPalette());
    setPaletteVersion((n) => n + 1);
  }, [serverAccent]);

  useEffect(() => {
    // 设置页实时预览、其他标签页修改缓存时立即重绘。
    const update = (event?: Event) => {
      const preview = event instanceof CustomEvent && isHexColor(event.detail) ? event.detail : null;
      applyBrandPalette(preview ?? effectiveAccent(appearance));
      setPaletteVersion((n) => n + 1);
    };
    const storage = (event: StorageEvent) => {
      if (event.key === PALETTE_HEX_KEY) update();
    };
    window.addEventListener('palette:changed', update);
    window.addEventListener('storage', storage);
    return () => {
      window.removeEventListener('palette:changed', update);
      window.removeEventListener('storage', storage);
    };
  }, [appearance]);

  useEffect(() => {
    document.title = appearance.site_title || '签到管家';
  }, [appearance.site_title]);

  useEffect(() => {
    let cancelled = false;
    const canvas = document.createElement('canvas');
    canvas.width = 64;
    canvas.height = 64;
    const context = canvas.getContext('2d');
    if (!context) return;
    const publish = () => {
      if (cancelled) return;
      const data = canvas.toDataURL('image/png');
      const links = document.querySelectorAll<HTMLLinkElement>(
        'link[rel="icon"],link[rel="shortcut icon"],link[rel="apple-touch-icon"]',
      );
      if (!links.length) {
        const link = document.createElement('link');
        link.rel = 'icon';
        link.href = data;
        document.head.appendChild(link);
      } else
        links.forEach((link) => {
          link.type = 'image/png';
          link.href = data;
        });
    };
    const fallback = () => {
      if (cancelled) return;
      const primary =
        getComputedStyle(document.documentElement).getPropertyValue('--primary').trim() || '#5048e5';
      const gradient = context.createLinearGradient(0, 0, 64, 64);
      gradient.addColorStop(0, primary);
      gradient.addColorStop(1, '#8b5cf6');
      context.clearRect(0, 0, 64, 64);
      context.fillStyle = gradient;
      context.beginPath();
      context.roundRect(0, 0, 64, 64, 16);
      context.fill();
      context.fillStyle = '#ffffff';
      context.font = '700 34px system-ui, "PingFang SC", "Microsoft YaHei", sans-serif';
      context.textAlign = 'center';
      context.textBaseline = 'middle';
      context.fillText((appearance.sidebar_logo_text || '签').slice(0, 2), 32, 35);
      publish();
    };
    if (appearance.logo_image_data_url) {
      const img = new Image();
      img.onload = () => {
        if (!cancelled) {
          context.clearRect(0, 0, 64, 64);
          context.drawImage(img, 0, 0, 64, 64);
          publish();
        }
      };
      img.onerror = fallback;
      img.src = appearance.logo_image_data_url;
    } else fallback();
    return () => {
      cancelled = true;
    };
  }, [appearance.logo_image_data_url, appearance.sidebar_logo_text, paletteVersion]);
}
