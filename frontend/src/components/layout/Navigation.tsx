import { Link, useLocation } from 'react-router';
import { PanelLeftClose, PanelLeftOpen } from 'lucide-react';
import {
  NAV_GROUP_LABEL,
  NAV_ITEMS,
  currentNavigation,
  type NavGroup,
} from '@/lib/navigation';
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from '@/components/ui/tooltip';
import type { AppearanceData } from '@/api/hooks/appearance';
import { useDashboardOverview } from '@/api/hooks/dashboard';
import { useReadiness } from '@/api/hooks/readiness';
import { BrandMark } from './BrandMark';
import { cn } from '@/lib/utils';

const GROUPS: NavGroup[] = ['overview', 'manage', 'system'];

function ServiceHealth({ collapsed }: { collapsed: boolean }) {
  const readiness = useReadiness();
  const ready = readiness.data?.status === 'ready' && !readiness.isError;
  const label = readiness.isPending
    ? '正在检查服务'
    : readiness.isError
      ? '服务状态未确认'
      : ready
        ? '调度服务运行中'
        : '调度服务未就绪';
  const tone = readiness.isPending ? 'text-muted-foreground' : ready ? 'text-success' : 'text-warning';
  const dot = (
    <span className={cn('relative inline-flex size-2 shrink-0', tone)} aria-hidden>
      <span className={cn('block size-2 rounded-full bg-current', ready && 'dot-pulse')} />
    </span>
  );
  if (collapsed) {
    return (
      <Tooltip>
        <TooltipTrigger asChild>
          <span className="mx-auto grid size-9 place-items-center" role="status" aria-label={label}>
            {dot}
          </span>
        </TooltipTrigger>
        <TooltipContent side="right">{label}</TooltipContent>
      </Tooltip>
    );
  }
  return (
    <div className="app-health" role="status">
      {dot}
      <div className="min-w-0">
        <p className="font-medium text-foreground">{label}</p>
        <p className="text-muted-foreground">
          {readiness.data
            ? `数据库${readiness.data.checks.database ? '正常' : '异常'} · 调度器${readiness.data.checks.scheduler ? '正常' : '异常'}`
            : '每 30 秒自动复查'}
        </p>
      </div>
    </div>
  );
}

export function Navigation({
  collapsed,
  onToggle,
  appearance,
  mobile = false,
}: {
  collapsed: boolean;
  onToggle: () => void;
  appearance: AppearanceData;
  mobile?: boolean;
}) {
  const { pathname } = useLocation();
  const active = currentNavigation(pathname);
  const overview = useDashboardOverview();
  const failures = overview.data?.runs_24h.failure ?? 0;

  return (
    <aside className="app-sidebar" data-collapsed={collapsed || undefined}>
      <Link to="/dashboard" className="app-brand" aria-label={appearance.site_title || '签到管家'}>
        <BrandMark appearance={appearance} />
        {!collapsed && (
          <div className="min-w-0">
            <div className="app-brand-title truncate">{appearance.site_title || '签到管家'}</div>
            <div className="app-brand-subtitle truncate">
              {appearance.site_subtitle || '自动签到控制台'}
            </div>
          </div>
        )}
      </Link>
      <nav aria-label="主导航" className="app-nav">
        {GROUPS.map((group) => (
          <div key={group}>
            <div className="app-nav-label">{NAV_GROUP_LABEL[group]}</div>
            {NAV_ITEMS.filter((item) => item.group === group).map((item) => {
              const Icon = item.icon;
              const isActive = active?.to === item.to;
              const count = item.to === '/runs' && failures > 0 ? failures : 0;
              const link = (
                <Link
                  to={item.to}
                  className="app-nav-link"
                  data-active={isActive}
                  aria-current={isActive ? 'page' : undefined}
                  aria-label={count ? `${item.label}，近 24 小时 ${count} 次失败` : item.label}
                >
                  <Icon size={18} strokeWidth={1.8} aria-hidden />
                  {!collapsed && <span className="truncate">{item.label}</span>}
                  {!collapsed && count > 0 && (
                    <span className="app-nav-count" aria-hidden>
                      {count > 99 ? '99+' : count}
                    </span>
                  )}
                </Link>
              );
              return collapsed ? (
                <Tooltip key={item.to}>
                  <TooltipTrigger asChild>{link}</TooltipTrigger>
                  <TooltipContent side="right">
                    {item.label}
                    {count ? ` · ${count} 次失败` : ''}
                  </TooltipContent>
                </Tooltip>
              ) : (
                <div key={item.to}>{link}</div>
              );
            })}
          </div>
        ))}
      </nav>
      <div className="app-sidebar-footer">
        <ServiceHealth collapsed={collapsed} />
        {!mobile && (
          <button
            type="button"
            onClick={onToggle}
            className="app-collapse"
            aria-label={collapsed ? '展开侧栏' : '收起侧栏'}
          >
            {collapsed ? (
              <PanelLeftOpen size={17} aria-hidden />
            ) : (
              <>
                <PanelLeftClose size={17} aria-hidden />
                <span>收起侧栏</span>
              </>
            )}
          </button>
        )}
      </div>
    </aside>
  );
}
