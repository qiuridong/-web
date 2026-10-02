import { useEffect, useRef, useState, type CSSProperties } from 'react';
import { Outlet, useLocation, useNavigate, Navigate } from 'react-router';
import { ChevronRight, Loader2, Search } from 'lucide-react';
import {
  Sheet,
  SheetContent,
  SheetTitle,
  SheetDescription,
} from '@/components/ui/sheet';
import { TooltipProvider } from '@/components/ui/tooltip';
import { useUIStore } from '@/stores/ui.store';
import { useCurrentUser } from '@/api/hooks/auth';
import { useAppearance, DEFAULT_APPEARANCE } from '@/api/hooks/appearance';
import { CommandPalette } from '@/components/common/CommandPalette';
import { QueryFeedback } from '@/components/common/QueryFeedback';
import { useBranding } from '@/hooks/use-branding';
import { NAV_GROUP_LABEL, currentNavigation } from '@/lib/navigation';
import { Navigation } from './Navigation';
import { MobileTabBar } from './MobileTabBar';
import { BrandMark } from './BrandMark';
import { ThemeControl } from './ThemeControl';
import { AccountMenu } from './AccountMenu';

export function AppLayout() {
  const collapsed = useUIStore((s) => s.sidebarCollapsed);
  const setCollapsed = useUIStore((s) => s.setSidebarCollapsed);
  const toggleCommandPalette = useUIStore((s) => s.toggleCommandPalette);
  const location = useLocation();
  const navigate = useNavigate();
  const userQ = useCurrentUser();
  const { data: appearance } = useAppearance();
  const appearanceData = appearance ?? DEFAULT_APPEARANCE;
  useBranding(appearanceData);
  const [mobileOpen, setMobileOpen] = useState(false);
  const scrollRef = useRef<HTMLElement>(null);
  const current = currentNavigation(location.pathname);

  useEffect(() => {
    setMobileOpen(false);
    scrollRef.current?.scrollTo({ top: 0, behavior: 'instant' });
  }, [location.pathname]);
  useEffect(() => {
    const handler = () =>
      navigate(
        '/login?from=' +
          encodeURIComponent(location.pathname + location.search),
        { replace: true },
      );
    window.addEventListener('app:unauthorized', handler);
    return () => window.removeEventListener('app:unauthorized', handler);
  }, [navigate, location.pathname, location.search]);
  useEffect(() => {
    const mq = window.matchMedia('(min-width:768px)');
    const close = () => {
      if (mq.matches) setMobileOpen(false);
    };
    mq.addEventListener('change', close);
    return () => mq.removeEventListener('change', close);
  }, []);
  const isAuthFailure =
    userQ.error &&
    typeof userQ.error === 'object' &&
    'status' in userQ.error &&
    userQ.error.status === 401;
  if (isAuthFailure)
    return (
      <Navigate
        to={
          '/login?from=' +
          encodeURIComponent(location.pathname + location.search)
        }
        replace
      />
    );
  if (!userQ.data)
    return (
      <div className="grid min-h-dvh place-items-center bg-background p-6">
        {userQ.isError ? (
          <QueryFeedback
            error={userQ.error}
            title="暂时未能验证会话"
            onRetry={() => userQ.refetch()}
            fetching={userQ.isFetching}
          />
        ) : (
          <div className="flex flex-col items-center gap-4 text-sm text-muted-foreground" role="status">
            <BrandMark appearance={appearanceData} className="size-12 rounded-2xl text-xl" />
            <span className="flex items-center gap-2">
              <Loader2 className="size-4 animate-spin" aria-hidden />
              正在连接工作台
            </span>
          </div>
        )}
      </div>
    );

  const wallpaper = appearanceData.background_image_data_url;
  return (
    <TooltipProvider delayDuration={250}>
      <a href="#workspace-content" className="app-skip">
        跳到主要内容
      </a>
      <div
        className="app-shell"
        style={{ '--nav-width': collapsed ? '76px' : '256px' } as CSSProperties}
      >
        <div className="app-desktop-nav">
          <Navigation
            collapsed={collapsed}
            onToggle={() => setCollapsed(!collapsed)}
            appearance={appearanceData}
          />
        </div>
        <Sheet open={mobileOpen} onOpenChange={setMobileOpen}>
          <SheetContent
            side="left"
            className="!w-[288px] !max-w-[86vw] border-0 !p-0 md:hidden"
          >
            <SheetTitle className="sr-only">主导航</SheetTitle>
            <SheetDescription className="sr-only">
              选择工作台页面
            </SheetDescription>
            <Navigation
              collapsed={false}
              onToggle={() => setMobileOpen(false)}
              appearance={appearanceData}
              mobile
            />
          </SheetContent>
        </Sheet>
        <div className="app-main">
          <div aria-hidden className="app-aurora" />
          {wallpaper && (
            <div
              aria-hidden
              className="app-wallpaper"
              style={
                {
                  backgroundImage: `url("${wallpaper}")`,
                  backgroundBlendMode: appearanceData.background_blend_mode,
                  '--wallpaper-opacity': Math.max(
                    0,
                    Math.min(1, appearanceData.background_opacity),
                  ),
                  '--wallpaper-blur': `${Math.max(0, Math.min(40, appearanceData.background_blur))}px`,
                } as CSSProperties
              }
            />
          )}
          <header className="app-topbar">
            <div className="flex min-w-0 items-center gap-2.5 md:hidden">
              <BrandMark appearance={appearanceData} className="size-8 rounded-[10px] text-sm" />
              <span className="truncate text-[15px] font-semibold">
                {current?.label ?? appearanceData.site_title ?? '签到管家'}
              </span>
            </div>
            <div className="app-crumbs max-md:hidden">
              <span>{current ? NAV_GROUP_LABEL[current.group] : '工作台'}</span>
              <ChevronRight size={14} aria-hidden />
              <strong>{current?.label ?? '详情'}</strong>
            </div>
            <button
              type="button"
              className="app-search"
              onClick={toggleCommandPalette}
              aria-label="打开命令面板"
            >
              <Search size={16} aria-hidden />
              <span>搜索页面、脚本与操作</span>
              <kbd>Ctrl K</kbd>
            </button>
            <div className="flex items-center gap-0.5 md:gap-1">
              <ThemeControl />
              <AccountMenu />
            </div>
          </header>
          <main
            id="workspace-content"
            tabIndex={-1}
            ref={scrollRef}
            className="app-scroll relative"
          >
            <div className="app-page">
              <Outlet />
            </div>
          </main>
        </div>
        <MobileTabBar onMore={() => setMobileOpen(true)} />
        <CommandPalette />
      </div>
    </TooltipProvider>
  );
}
