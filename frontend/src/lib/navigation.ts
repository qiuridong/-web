import {
  Activity,
  Bell,
  Boxes,
  Gauge,
  LayoutDashboard,
  ScrollText,
  Server,
  Settings,
  Store,
  type LucideIcon,
} from 'lucide-react';

export type NavGroup = 'overview' | 'manage' | 'system';

export interface NavItem {
  label: string;
  to: string;
  icon: LucideIcon;
  group: NavGroup;
  /** 手机底栏的固定入口(其余放进「更多」抽屉) */
  tab?: boolean;
}

export const NAV_GROUP_LABEL: Record<NavGroup, string> = {
  overview: '概览',
  manage: '管理',
  system: '系统',
};

export const NAV_ITEMS: NavItem[] = [
  { label: '仪表盘', to: '/dashboard', icon: LayoutDashboard, group: 'overview', tab: true },
  { label: '执行历史', to: '/runs', icon: Activity, group: 'overview', tab: true },
  { label: '节点监控', to: '/monitor', icon: Gauge, group: 'overview' },
  { label: '脚本', to: '/scripts', icon: ScrollText, group: 'manage', tab: true },
  { label: '全部实例', to: '/instances', icon: Boxes, group: 'manage', tab: true },
  { label: '节点管理', to: '/nodes', icon: Server, group: 'manage' },
  { label: '脚本市场', to: '/scripts/marketplace', icon: Store, group: 'manage' },
  { label: '通知', to: '/notifications', icon: Bell, group: 'manage' },
  { label: '设置', to: '/settings', icon: Settings, group: 'system' },
];

export function currentNavigation(pathname: string) {
  return NAV_ITEMS.filter(
    (item) => pathname === item.to || pathname.startsWith(item.to + '/'),
  ).sort((a, b) => b.to.length - a.to.length)[0];
}
