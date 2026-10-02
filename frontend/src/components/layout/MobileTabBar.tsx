import { Link, useLocation } from 'react-router';
import { LayoutGrid } from 'lucide-react';
import { NAV_ITEMS, currentNavigation } from '@/lib/navigation';

const TABS = NAV_ITEMS.filter((item) => item.tab);

/** 手机底栏：四个高频入口 + 「更多」打开完整导航。 */
export function MobileTabBar({ onMore }: { onMore: () => void }) {
  const { pathname } = useLocation();
  const active = currentNavigation(pathname);
  const moreActive = !!active && !active.tab;
  return (
    <nav className="app-tabbar" aria-label="快捷导航">
      {TABS.map((item) => {
        const Icon = item.icon;
        const isActive = active?.to === item.to;
        return (
          <Link
            key={item.to}
            to={item.to}
            className="app-tab"
            data-active={isActive}
            aria-current={isActive ? 'page' : undefined}
          >
            <Icon size={20} strokeWidth={isActive ? 2.1 : 1.8} aria-hidden />
            <span>{item.label === '全部实例' ? '实例' : item.label === '执行历史' ? '执行' : item.label}</span>
          </Link>
        );
      })}
      <button type="button" className="app-tab" data-active={moreActive} onClick={onMore} aria-label="打开完整导航">
        <LayoutGrid size={20} strokeWidth={moreActive ? 2.1 : 1.8} aria-hidden />
        <span>{moreActive ? active.label.slice(0, 4) : '更多'}</span>
      </button>
    </nav>
  );
}
