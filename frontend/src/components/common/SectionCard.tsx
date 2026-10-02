/** 带标题栏的内容卡片：标题、说明、右侧动作，正文自由排布。 */
import type { ReactNode } from 'react';
import type { LucideIcon } from 'lucide-react';
import { cn } from '@/lib/utils';

export function SectionCard({
  title,
  description,
  icon: Icon,
  actions,
  children,
  className,
  bodyClassName,
  id,
  as: Tag = 'section',
}: {
  title?: ReactNode;
  description?: ReactNode;
  icon?: LucideIcon;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
  bodyClassName?: string;
  id?: string;
  as?: 'section' | 'div';
}) {
  const headingId = id ? `${id}-title` : undefined;
  return (
    <Tag className={cn('panel flex min-w-0 flex-col', className)} aria-labelledby={headingId}>
      {title || actions ? (
        <div className="flex items-start justify-between gap-3 px-5 pb-1 pt-5 sm:px-6">
          <div className="flex min-w-0 items-start gap-3">
            {Icon ? (
              <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-primary/10 text-primary">
                <Icon size={18} strokeWidth={1.9} aria-hidden />
              </span>
            ) : null}
            <div className="min-w-0">
              {title ? (
                <h2 id={headingId} className="text-[15px] font-semibold leading-snug text-foreground">
                  {title}
                </h2>
              ) : null}
              {description ? <p className="mt-0.5 text-[13px] leading-5 text-muted-foreground">{description}</p> : null}
            </div>
          </div>
          {actions ? <div className="flex shrink-0 items-center gap-1.5">{actions}</div> : null}
        </div>
      ) : null}
      <div className={cn('min-w-0 flex-1 px-5 pb-5 pt-4 sm:px-6', bodyClassName)}>{children}</div>
    </Tag>
  );
}

export default SectionCard;
