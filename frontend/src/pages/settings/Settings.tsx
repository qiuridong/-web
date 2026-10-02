/**
 * /settings/:tab — 设置页
 *
 * 布局:lg 以上左侧为纵向分类导航卡(图标 + 名称 + 一句说明),右侧为当前面板;
 * lg 以下退化为可横滑的分段控件。两种形态共用同一个 TabsList,
 * 只靠响应式样式切换外观,不会出现重复的 tab 语义。
 *
 * 面板按需懒加载;切换分类只替换 URL(replace),不堆积浏览历史。
 */
import { lazy, Suspense } from 'react';
import { useNavigate, useParams } from 'react-router';
import {
  Archive,
  Info,
  Palette,
  Settings as SettingsIcon,
  SlidersHorizontal,
  UserRound,
} from 'lucide-react';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { Skeleton } from '@/components/ui/skeleton';
import { PageShell } from '@/components/layout/PageShell';
import PageHeader from '@/components/common/PageHeader';
import { useMediaQuery } from '@/hooks/use-media-query';

const AccountPanel = lazy(() =>
  import('@/features/settings/AccountPanel').then((module) => ({
    default: module.AccountPanel,
  })),
);
const AppearancePanel = lazy(() =>
  import('@/features/settings/AppearancePanel').then((module) => ({
    default: module.AppearancePanel,
  })),
);
const BackupPanel = lazy(() =>
  import('@/features/settings/BackupPanel').then((module) => ({
    default: module.BackupPanel,
  })),
);
const RuntimePanel = lazy(() =>
  import('@/features/settings/RuntimePanel').then((module) => ({
    default: module.RuntimePanel,
  })),
);
const AboutPanel = lazy(() =>
  import('@/features/settings/AboutPanel').then((module) => ({
    default: module.AboutPanel,
  })),
);

const TABS = [
  { value: 'account', label: '账户', hint: '个人资料与登录密码', Icon: UserRound, Panel: AccountPanel },
  { value: 'appearance', label: '外观', hint: '主题模式、主题色与品牌', Icon: Palette, Panel: AppearancePanel },
  { value: 'runtime', label: '运行', hint: '调度、日志与登录策略', Icon: SlidersHorizontal, Panel: RuntimePanel },
  { value: 'backup', label: '备份', hint: '导出快照与暂存恢复包', Icon: Archive, Panel: BackupPanel },
  { value: 'about', label: '系统', hint: '服务就绪、时区与密钥', Icon: Info, Panel: AboutPanel },
] as const;

function PanelSkeleton() {
  return (
    <div className="flex flex-col gap-4 sm:gap-5" aria-busy="true" aria-label="正在加载设置">
      <Skeleton className="h-40 w-full rounded-2xl" />
      <Skeleton className="h-72 w-full rounded-2xl" />
    </div>
  );
}

export function Settings() {
  const params = useParams<{ tab?: string }>();
  const navigate = useNavigate();
  // lg 以上导航纵向排列,方向键也随之改为上下。
  const wide = useMediaQuery('(min-width: 1024px)');
  const tab = TABS.some((item) => item.value === params.tab) ? params.tab : 'account';

  return (
    <PageShell>
      <PageHeader title="设置" icon={SettingsIcon} description="让工作台，按照你的方式运行。" />
      <Tabs
        value={tab}
        onValueChange={(value) => navigate('/settings/' + value, { replace: true })}
        orientation={wide ? 'vertical' : 'horizontal'}
        className="flex min-w-0 flex-col gap-4 lg:grid lg:grid-cols-[15.5rem_minmax(0,1fr)] lg:items-start lg:gap-6"
      >
        <div className="min-w-0 lg:sticky lg:top-6">
          <TabsList
            aria-label="设置分类"
            className="h-12 w-full lg:flex lg:h-auto lg:flex-col lg:items-stretch lg:gap-1 lg:overflow-visible lg:rounded-2xl lg:border lg:border-border lg:bg-card lg:p-2 lg:shadow-sm"
          >
            {TABS.map(({ value, label, hint, Icon }) => (
              <TabsTrigger
                key={value}
                value={value}
                className="group h-10 min-w-[4.5rem] flex-1 gap-1.5 px-3 lg:h-auto lg:min-w-0 lg:flex-none lg:justify-start lg:gap-3 lg:rounded-xl lg:px-2.5 lg:py-2 lg:text-left lg:data-[state=inactive]:hover:bg-accent lg:data-[state=active]:bg-primary/[0.08] lg:data-[state=active]:shadow-none"
              >
                <span className="grid shrink-0 place-items-center transition-colors lg:size-9 lg:rounded-[10px] lg:bg-muted lg:text-muted-foreground lg:group-data-[state=active]:bg-primary/12 lg:group-data-[state=active]:text-primary lg:[&_svg]:size-[18px]">
                  <Icon aria-hidden />
                </span>
                <span className="min-w-0">
                  <span className="block text-[13px] font-medium lg:text-sm lg:font-semibold lg:text-foreground">{label}</span>
                  <span aria-hidden className="hidden truncate text-xs font-normal text-muted-foreground lg:block">
                    {hint}
                  </span>
                </span>
              </TabsTrigger>
            ))}
          </TabsList>
        </div>
        <div className="min-w-0">
          {TABS.map(({ value, Panel }) => (
            <TabsContent value={value} key={value} className="mt-0">
              <Suspense fallback={<PanelSkeleton />}>
                <Panel />
              </Suspense>
            </TabsContent>
          ))}
        </div>
      </Tabs>
    </PageShell>
  );
}
export default Settings;
