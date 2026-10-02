import { useMediaQuery } from './use-media-query';

/** 与 Tailwind `md` 断点一致:窄于 768px 视为手机布局(表格改为卡片)。 */
export function useIsMobile() {
  return useMediaQuery('(max-width: 767px)');
}
