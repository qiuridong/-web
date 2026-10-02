import type { AppearanceData } from '@/api/hooks/appearance';
import { displayText } from '@/lib/display-text';
import { cn } from '@/lib/utils';

/** 品牌图标：自定义 Logo 图 > 自定义文字 > 默认「签」。 */
export function BrandMark({
  appearance,
  className,
}: {
  appearance: Pick<AppearanceData, 'logo_image_data_url' | 'sidebar_logo_text'>;
  className?: string;
}) {
  const text = displayText(appearance.sidebar_logo_text?.trim() || '签').slice(0, 2);
  return (
    <span className={cn('app-brand-mark', className)} aria-hidden>
      {appearance.logo_image_data_url ? (
        <img src={appearance.logo_image_data_url} alt="" className="size-full object-cover" />
      ) : (
        <span className={text.length > 1 ? 'text-[13px]' : undefined}>{text}</span>
      )}
    </span>
  );
}
