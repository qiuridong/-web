/**
 * <PageHeader> — 全站统一页头：可选面包屑 → 标题 + 说明 → 右侧操作区。
 *
 * 标题用正常字距的中文粗体(不再使用负字距与等宽英文刻度)；
 * 窄屏时操作区换到标题下方并允许横向滑动，按钮保持可点尺寸。
 */
import { Fragment, type ReactNode } from 'react';
import { Link } from 'react-router';
import { ChevronRight, type LucideIcon } from 'lucide-react';
import { cn } from '@/lib/utils';

export interface PageCrumb {
  label: string;
  to?: string;
}

export interface PageHeaderProps {
  title: string;
  description?: ReactNode;
  breadcrumb?: PageCrumb[];
  actions?: ReactNode;
  /** 标题右侧的状态信息(如实时跟随开关、服务状态) */
  aside?: ReactNode;
  /** 标题左侧图标 */
  icon?: LucideIcon;
  /** 自定义标题左侧媒体(如脚本彩色图标砖);优先于 icon */
  media?: ReactNode;
  className?: string;
}

/** @deprecated 使用 PageCrumb */
export type BreadcrumbItem = PageCrumb;

export function PageHeader({
  title,
  description,
  breadcrumb,
  actions,
  aside,
  icon: Icon,
  media,
  className,
}: PageHeaderProps) {
  return (
    <header className={cn('flex flex-col gap-4', className)}>
      {breadcrumb?.length ? (
        <nav aria-label="面包屑" className="flex flex-wrap items-center gap-1.5 text-[13px] text-muted-foreground">
          {breadcrumb.map((crumb, index) => (
            <Fragment key={index}>
              {index > 0 && <ChevronRight size={14} aria-hidden className="opacity-60" />}
              {crumb.to ? (
                <Link className="rounded-md px-1 py-0.5 transition-colors hover:bg-accent hover:text-foreground" to={crumb.to}>
                  {crumb.label}
                </Link>
              ) : (
                <span aria-current="page" className="px-1 text-foreground">
                  {crumb.label}
                </span>
              )}
            </Fragment>
          ))}
        </nav>
      ) : null}
      <div className="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
        <div className="flex min-w-0 items-start gap-3.5">
          {media ? (
            <div className="shrink-0">{media}</div>
          ) : Icon ? (
            <span className="mt-0.5 hidden size-11 shrink-0 place-items-center rounded-2xl bg-primary/10 text-primary ring-1 ring-primary/15 sm:grid">
              <Icon size={22} strokeWidth={1.9} aria-hidden />
            </span>
          ) : null}
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
              <h1 className="text-[22px] font-bold leading-tight text-foreground sm:text-[26px]">{title}</h1>
              {aside ? <div className="flex items-center">{aside}</div> : null}
            </div>
            {description ? (
              <div className="mt-1.5 max-w-3xl text-sm leading-6 text-muted-foreground text-pretty">{description}</div>
            ) : null}
          </div>
        </div>
        {actions ? (
          <div className="no-scrollbar -mx-1 flex shrink-0 items-center gap-2 overflow-x-auto px-1 pb-0.5 lg:mx-0 lg:overflow-visible lg:px-0 lg:pb-0">
            {actions}
          </div>
        ) : null}
      </div>
    </header>
  );
}

export default PageHeader;
