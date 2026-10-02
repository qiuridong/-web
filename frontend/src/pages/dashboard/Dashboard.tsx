import { useMemo, useState, type ReactNode } from 'react';
import { Link, useNavigate } from 'react-router';
import {
  Activity,
  ArrowRight,
  ArrowUpRight,
  Boxes,
  CalendarClock,
  CheckCircle2,
  Gauge,
  LayoutDashboard,
  Loader2,
  RefreshCw,
  ScanSearch,
  ScrollText,
  Server,
  ShieldCheck,
  TrendingUp,
  TriangleAlert,
  XCircle,
} from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { PageShell } from '@/components/layout/PageShell';
import PageHeader from '@/components/common/PageHeader';
import { SectionCard } from '@/components/common/SectionCard';
import { StatCard } from '@/components/common/StatCard';
import { StatusDot, StatusPill, type RunState } from '@/components/common/StatusIndicator';
import { EntityIcon } from '@/components/common/EntityIcon';
import { Meter } from '@/components/common/Meter';
import { TrendBars, type TrendDay } from '@/components/common/TrendBars';
import { EmptyState } from '@/components/common/EmptyState';
import { QueryFeedback } from '@/components/common/QueryFeedback';
import {
  useDashboardHourly,
  useDashboardOverview,
  useDashboardUpcoming,
  useDashboardRecentFailures,
  useDashboardTimeline,
  useDashboardTrend,
  type TrendBucket,
} from '@/api/hooks/dashboard';
import { useScripts, useScanScripts } from '@/api/hooks/scripts';
import { useNodes } from '@/api/hooks/nodes';
import { useReadiness } from '@/api/hooks/readiness';
import { useCurrentUser } from '@/api/hooks/auth';
import { useClock } from '@/hooks/use-clock';
import { STATE_META, toRunState } from '@/lib/run-state';
import {
  countdownText,
  dayLabel,
  formatDate,
  formatDuration,
  formatRelative,
  greetingFor,
} from '@/lib/format';
import { cn } from '@/lib/utils';

function ListSkeleton({ rows = 3 }: { rows?: number }) {
  return (
    <div className="space-y-3">
      {Array.from({ length: rows }, (_, i) => (
        <Skeleton key={i} className="h-12 w-full" />
      ))}
    </div>
  );
}

function CardLink({ to, children }: { to: string; children: ReactNode }) {
  return (
    <Link
      to={to}
      className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[13px] font-medium text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
    >
      {children}
      <ArrowUpRight size={14} aria-hidden />
    </Link>
  );
}

function HeroStat({ label, value, tone }: { label: string; value: ReactNode; tone?: 'danger' }) {
  return (
    <div className="min-w-[5.5rem] rounded-2xl bg-white/12 px-3.5 py-2.5 ring-1 ring-white/15 backdrop-blur-sm">
      <p className="text-xs text-white/75">{label}</p>
      <p className={cn('mt-0.5 text-xl font-bold num', tone === 'danger' && 'text-[#ffd1d4]')} data-stat-value>
        {value}
      </p>
    </div>
  );
}

function HeroRing({ rate, compact = false, className }: { rate: number | null; compact?: boolean; className?: string }) {
  const size = compact ? 80 : 148;
  const stroke = compact ? 8 : 12;
  const r = (size - stroke) / 2;
  const c = 2 * Math.PI * r;
  return (
    <div className={cn('relative mx-auto shrink-0 place-items-center', className)} style={{ width: size, height: size }}>
      <svg width={size} height={size} className="-rotate-90" aria-hidden>
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="rgb(255 255 255 / 0.18)" strokeWidth={stroke} />
        {rate !== null ? (
          <circle
            cx={size / 2}
            cy={size / 2}
            r={r}
            fill="none"
            stroke="#fff"
            strokeWidth={stroke}
            strokeLinecap="round"
            strokeDasharray={`${(Math.max(0, Math.min(rate, 100)) / 100) * c} ${c}`}
            className="transition-[stroke-dasharray] duration-700 ease-[var(--ease-instrument)]"
          />
        ) : null}
      </svg>
      <div className="absolute inset-0 grid place-items-center text-center">
        <div>
          <p className={cn('font-bold leading-none num', compact ? 'text-xl' : 'text-[34px]')} data-stat-value>
            {rate === null ? '—' : compact ? rate.toFixed(0) : rate.toFixed(1)}
            {rate === null ? null : (
              <span className={cn('ml-0.5 font-semibold text-white/80', compact ? 'text-xs' : 'text-base')}>%</span>
            )}
          </p>
          <p className={cn('text-white/75', compact ? 'mt-1 text-[10px]' : 'mt-1.5 text-xs')}>
            {compact ? '成功率' : '24 小时成功率'}
          </p>
        </div>
      </div>
    </div>
  );
}

/** 英雄区底部的 24 小时节奏条:每小时一根,白色为成功、粉色为失败,空小时画成细槽。 */
function HourStrip({ buckets }: { buckets: TrendBucket[] }) {
  const counts = buckets.map((b) => ({ ts: b.ts, success: b.success, failed: b.failure + b.error + b.timeout }));
  const max = Math.max(1, ...counts.map((c) => c.success + c.failed));
  return (
    <div>
      <div className="mb-2 flex items-center justify-between gap-3 text-xs text-white/70">
        <span>24 小时执行节奏</span>
        <span className="num">{formatDate(counts[0]!.ts, 'HH:mm')} → 现在</span>
      </div>
      <ol className="flex h-10 items-end gap-[3px]" aria-label="过去 24 小时每小时执行次数">
        {counts.map((c) => {
          const n = c.success + c.failed;
          const label = `${formatDate(c.ts, 'HH:00')}：成功 ${c.success} 次，失败 ${c.failed} 次`;
          return (
            <li key={c.ts} className="flex h-full min-w-0 flex-1 flex-col justify-end" title={label} aria-label={label}>
              {n ? (
                <span
                  className="flex w-full flex-col overflow-hidden rounded-[3px]"
                  style={{ height: `${Math.max(22, (n / max) * 100)}%` }}
                >
                  {c.failed ? <span className="w-full bg-[#ffb4bb]" style={{ height: `${(c.failed / n) * 100}%` }} /> : null}
                  <span className="w-full flex-1 bg-white/85" />
                </span>
              ) : (
                <span className="h-[3px] w-full rounded-full bg-white/20" />
              )}
            </li>
          );
        })}
      </ol>
    </div>
  );
}

const NODE_STATES = [
  { key: 'online', label: '在线', dot: 'bg-success' },
  { key: 'offline', label: '离线', dot: 'bg-danger' },
  { key: 'pending', label: '等待接入', dot: 'bg-warning' },
  { key: 'disabled', label: '已停用', dot: 'bg-muted-foreground/50' },
] as const;
type NodeStateKey = (typeof NODE_STATES)[number]['key'];

function nodeStateKey(node: { enabled: boolean; online: boolean; last_seen_at?: string | null }): NodeStateKey {
  if (!node.enabled) return 'disabled';
  if (node.online) return 'online';
  return node.last_seen_at ? 'offline' : 'pending';
}

const NODE_DOT: Record<NodeStateKey, RunState> = {
  online: 'success',
  offline: 'failure',
  pending: 'pending',
  disabled: 'disabled',
};

export function Dashboard() {
  const navigate = useNavigate();
  const now = useClock();
  const user = useCurrentUser();
  const overviewQ = useDashboardOverview();
  const upcomingQ = useDashboardUpcoming(5);
  const failuresQ = useDashboardRecentFailures(4);
  const timelineQ = useDashboardTimeline(6);
  const trendQ = useDashboardTrend(14);
  const hourlyQ = useDashboardHourly();
  const scriptsQ = useScripts();
  const nodesQ = useNodes();
  const readiness = useReadiness();
  const scan = useScanScripts();
  const [refreshing, setRefreshing] = useState(false);

  const overview = overviewQ.data;
  const sampleCount = overview?.runs_24h.total ?? 0;
  const rate = overview && sampleCount > 0 ? overview.success_rate_24h * 100 : null;
  const name = user.data?.display_name || user.data?.username || '';
  const nodes = nodesQ.data?.items ?? [];
  const onlineNodes = nodes.filter((node) => node.enabled && node.online).length;
  const enabledNodes = nodes.filter((node) => node.enabled).length;
  const nodeCounts = nodes.reduce<Record<NodeStateKey, number>>(
    (acc, node) => {
      acc[nodeStateKey(node)] += 1;
      return acc;
    },
    { online: 0, offline: 0, pending: 0, disabled: 0 },
  );
  const trendDays: TrendDay[] = useMemo(
    () =>
      (trendQ.data ?? []).map((bucket) => ({
        ts: bucket.ts,
        success: bucket.success,
        failure: bucket.failure + bucket.error + bucket.timeout,
      })),
    [trendQ.data],
  );
  const trendTotals = trendDays.reduce(
    (acc, day) => ({ success: acc.success + day.success, failure: acc.failure + day.failure }),
    { success: 0, failure: 0 },
  );

  const refresh = async () => {
    setRefreshing(true);
    try {
      await Promise.all([
        overviewQ.refetch(),
        upcomingQ.refetch(),
        failuresQ.refetch(),
        timelineQ.refetch(),
        trendQ.refetch(),
        hourlyQ.refetch(),
        scriptsQ.refetch(),
        nodesQ.refetch(),
        readiness.refetch(),
      ]);
    } finally {
      setRefreshing(false);
    }
  };

  const serviceReady = readiness.data?.status === 'ready' && !readiness.isError;
  const headline = overviewQ.isPending
    ? '正在汇总今天的执行情况'
    : !overview
      ? '暂时无法读取执行概览'
      : sampleCount === 0
        ? '过去 24 小时还没有执行'
        : overview.runs_24h.failure > 0
          ? `有 ${overview.runs_24h.failure} 次执行需要关注`
          : '一切运行顺利';
  const summary = !overview
    ? '等待真实数据'
    : sampleCount === 0
      ? '暂无执行，成功率尚未形成。到了计划时间，结果会出现在这里。'
      : `过去 24 小时共执行 ${sampleCount} 次，成功 ${overview.runs_24h.success} 次${
          overview.runs_24h.running ? `，${overview.runs_24h.running} 次仍在进行` : ''
        }。`;
  const [first, ...rest] = upcomingQ.data ?? [];

  return (
    <PageShell>
      <PageHeader
        title="仪表盘"
        icon={LayoutDashboard}
        description="今天的签到进展、接下来的计划，以及需要你关注的事。"
        actions={
          <>
            <Button variant="outline" onClick={() => scan.mutate()} disabled={scan.isPending}>
              <ScanSearch className={scan.isPending ? 'animate-pulse' : ''} />
              {scan.isPending ? '扫描中' : '扫描脚本'}
            </Button>
            <Button asChild>
              <Link to="/instances">
                <Boxes />
                管理实例
              </Link>
            </Button>
            <Button
              variant="ghost"
              size="icon"
              aria-label="刷新仪表盘"
              onClick={() => void refresh()}
              disabled={refreshing}
            >
              <RefreshCw className={refreshing ? 'animate-spin' : ''} />
            </Button>
          </>
        }
      />

      {overviewQ.isError && (
        <QueryFeedback
          error={overviewQ.error}
          hasData={!!overview}
          updatedAt={overviewQ.dataUpdatedAt}
          onRetry={() => overviewQ.refetch()}
          fetching={overviewQ.isFetching}
        />
      )}
      {!readiness.isPending && !serviceReady && (
        <QueryFeedback
          error={
            readiness.error ??
            new Error(
              `数据库：${readiness.data?.checks.database ? '可用' : '未就绪'}；调度器：${readiness.data?.checks.scheduler ? '可用' : '未就绪'}`,
            )
          }
          title="平台就绪状态需要关注"
          onRetry={() => readiness.refetch()}
          fetching={readiness.isFetching}
        />
      )}

      <div className="grid gap-4 lg:grid-cols-12 lg:gap-5">
        <section
          aria-label="关键指标"
          className="hero-surface relative isolate flex flex-col overflow-hidden rounded-3xl p-5 shadow-lg sm:p-7 lg:col-span-8"
        >
          <div aria-hidden className="hero-grid pointer-events-none absolute inset-0 -z-10" />
          <div className="grid gap-6 md:grid-cols-[minmax(0,1fr)_auto] md:items-center">
            <div className="min-w-0">
              <div className="flex items-start justify-between gap-4">
                <div className="min-w-0">
                  <p className="text-sm font-medium text-white/80">
                    {greetingFor(new Date(now).getHours())}
                    {name ? `，${name}` : ''}
                  </p>
                  <h2 className="mt-1.5 text-[22px] font-bold leading-tight sm:text-[28px]">{headline}</h2>
                </div>
                <HeroRing rate={rate} compact className="mx-0 grid md:hidden" />
              </div>
              <p className="mt-2 max-w-xl text-pretty text-sm leading-6 text-white/80">{summary}</p>
              <div className="mt-5 grid grid-cols-2 gap-2.5 sm:flex sm:flex-wrap">
                <HeroStat label="24 小时执行" value={overview?.runs_24h.total ?? '—'} />
                <HeroStat label="成功" value={overview?.runs_24h.success ?? '—'} />
                <HeroStat
                  label="失败 / 异常"
                  value={overview?.runs_24h.failure ?? '—'}
                  tone={overview && overview.runs_24h.failure > 0 ? 'danger' : undefined}
                />
                <HeroStat label="运行中" value={overview?.runs_24h.running ?? '—'} />
              </div>
              <div className="mt-5 flex flex-wrap items-center gap-2">
                <Link
                  to="/runs"
                  className="inline-flex h-9 items-center gap-1.5 rounded-xl bg-white px-3.5 text-[13px] font-semibold text-[#2b2470] shadow-sm transition-transform hover:-translate-y-px"
                >
                  查看执行历史
                  <ArrowRight size={15} aria-hidden />
                </Link>
                <span
                  className={cn(
                    'inline-flex h-9 items-center gap-1.5 rounded-xl px-3 text-[13px] font-medium ring-1 ring-white/25',
                    serviceReady ? 'text-white' : 'text-[#ffe2b8]',
                  )}
                >
                  <ShieldCheck size={15} aria-hidden />
                  {readiness.isPending ? '正在检查服务' : serviceReady ? '调度服务已就绪' : '调度服务未就绪'}
                </span>
              </div>
            </div>
            <HeroRing rate={rate} className="hidden md:grid" />
          </div>
          {hourlyQ.data?.length ? (
            <div className="mt-auto hidden pt-6 sm:block">
              <HourStrip buckets={hourlyQ.data} />
            </div>
          ) : null}
        </section>

        <SectionCard
          title="即将执行"
          icon={CalendarClock}
          className="lg:col-span-4"
          actions={<CardLink to="/instances">计划</CardLink>}
        >
          {upcomingQ.isError && (
            <QueryFeedback
              error={upcomingQ.error}
              hasData={!!upcomingQ.data}
              updatedAt={upcomingQ.dataUpdatedAt}
              onRetry={() => upcomingQ.refetch()}
            />
          )}
          {upcomingQ.isPending ? (
            <ListSkeleton />
          ) : first ? (
            <div className="flex h-full flex-col">
              <Link
                to={`/scripts/${first.script_slug}?tab=instances&instance=${first.instance_id}`}
                className="group rounded-2xl bg-gradient-to-br from-primary/10 to-brand-2/10 p-4 ring-1 ring-primary/15 transition-colors hover:from-primary/15"
              >
                <p className="text-xs font-medium text-primary">下一次执行</p>
                <p className="mt-1 text-2xl font-bold num text-foreground">
                  {countdownText(first.next_run_at, now) ?? '时间未知'}
                </p>
                <p className="mt-2 truncate text-sm font-medium">{first.instance_name}</p>
                <p className="mt-0.5 flex items-center gap-1.5 text-xs text-muted-foreground">
                  <span className="truncate">{first.script_name}</span>
                  <span aria-hidden>·</span>
                  <span className="num">{formatDate(first.next_run_at, 'MM-dd HH:mm')}</span>
                </p>
              </Link>
              <ul className="mt-3 divide-y divide-border/70">
                {rest.slice(0, 3).map((item) => (
                  <li key={item.instance_id}>
                    <Link
                      to={`/scripts/${item.script_slug}?tab=instances&instance=${item.instance_id}`}
                      className="flex items-center gap-3 rounded-lg px-1 py-2.5 transition-colors hover:bg-accent/60"
                    >
                      <span className="w-12 shrink-0 rounded-md bg-muted px-1.5 py-0.5 text-center text-xs font-semibold num text-muted-foreground">
                        {formatDate(item.next_run_at, 'HH:mm')}
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-[13px] font-medium">{item.instance_name}</span>
                        <span className="block truncate text-xs text-muted-foreground">{item.script_name}</span>
                      </span>
                      <span className="shrink-0 text-xs text-muted-foreground num">
                        {countdownText(item.next_run_at, now)}
                      </span>
                    </Link>
                  </li>
                ))}
              </ul>
            </div>
          ) : (
            !upcomingQ.isError && (
              <EmptyState
                compact
                icon={CalendarClock}
                title="还没有执行计划"
                description="启用实例并设置时间后，下一次执行会显示在这里。"
              />
            )
          )}
        </SectionCard>
      </div>

      <section className="grid grid-cols-2 gap-3 sm:gap-4 xl:grid-cols-4" aria-label="资源概览">
        <StatCard
          label="脚本"
          icon={ScrollText}
          tone="primary"
          value={overview?.scripts.total ?? '—'}
          hint={overview ? `${overview.scripts.enabled} 个已启用` : '等待服务器数据'}
          to="/scripts"
        />
        <StatCard
          label="实例"
          icon={Boxes}
          tone="violet"
          value={overview?.instances.total ?? '—'}
          hint={
            overview
              ? `${overview.instances.enabled} 启用${overview.instances.paused ? ` · ${overview.instances.paused} 暂停` : ''}`
              : '等待服务器数据'
          }
          to="/instances"
        />
        <StatCard
          label="在线节点"
          icon={Server}
          tone="info"
          value={nodesQ.data ? onlineNodes : '—'}
          unit={nodesQ.data ? `/ ${enabledNodes}` : undefined}
          hint={nodesQ.data ? `共 ${nodes.length} 个节点` : nodesQ.isError ? '节点状态未获取' : '等待服务器数据'}
          to="/monitor"
        />
        <StatCard
          label="近 7 天成功率"
          icon={TrendingUp}
          tone="success"
          value={overview && overview.sparkline_7d_runs.some(Boolean) ? overview.success_rate_7d * 100 : '—'}
          unit="%"
          precision={1}
          hint={overview ? `近 7 天执行 ${overview.sparkline_7d_runs.reduce((a, b) => a + b, 0)} 次` : '等待服务器数据'}
          to="/runs"
        />
      </section>

      <div className="grid gap-4 lg:grid-cols-12 lg:gap-5">
        <SectionCard
          title="执行趋势"
          description="最近 14 天每日成功与失败次数"
          icon={Activity}
          className="lg:col-span-8"
          bodyClassName="flex flex-col justify-end"
          actions={
            trendQ.data ? (
              <div className="hidden items-center gap-3 text-xs text-muted-foreground sm:flex">
                <span className="flex items-center gap-1.5">
                  <i className="size-2.5 rounded-sm bg-primary" aria-hidden />
                  成功 {trendTotals.success}
                </span>
                <span className="flex items-center gap-1.5">
                  <i className="size-2.5 rounded-sm bg-danger/85" aria-hidden />
                  失败 {trendTotals.failure}
                </span>
              </div>
            ) : null
          }
        >
          {trendQ.isError && (
            <QueryFeedback
              error={trendQ.error}
              hasData={!!trendQ.data}
              updatedAt={trendQ.dataUpdatedAt}
              onRetry={() => trendQ.refetch()}
            />
          )}
          {trendQ.isPending ? (
            <Skeleton className="h-[188px] w-full" />
          ) : trendDays.length ? (
            <TrendBars days={trendDays} height={172} className="pt-6" />
          ) : null}
        </SectionCard>

        <SectionCard
          title="最近失败"
          icon={TriangleAlert}
          className="lg:col-span-4"
          actions={<CardLink to="/runs?status=failure">全部</CardLink>}
        >
          {failuresQ.isError && (
            <QueryFeedback
              error={failuresQ.error}
              hasData={!!failuresQ.data}
              updatedAt={failuresQ.dataUpdatedAt}
              onRetry={() => failuresQ.refetch()}
            />
          )}
          {failuresQ.isPending ? (
            <ListSkeleton />
          ) : failuresQ.data?.length ? (
            <ul className="-mx-1 space-y-1">
              {failuresQ.data.map((item) => (
                <li key={item.run_id}>
                  <Link
                    to={`/runs/${item.run_id}`}
                    className="flex items-start gap-3 rounded-xl px-2 py-2.5 transition-colors hover:bg-accent/70"
                  >
                    <span className="mt-0.5 grid size-8 shrink-0 place-items-center rounded-lg bg-danger/10 text-danger">
                      <XCircle size={16} aria-hidden />
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="flex items-center justify-between gap-2">
                        <span className="truncate text-[13px] font-semibold">{item.instance_name}</span>
                        <span className="shrink-0 text-xs text-muted-foreground">{formatRelative(item.finished_at)}</span>
                      </span>
                      <span className="mt-0.5 line-clamp-2 text-xs leading-5 text-muted-foreground">
                        {item.result_message || '未提供错误摘要'}
                      </span>
                    </span>
                  </Link>
                </li>
              ))}
            </ul>
          ) : (
            !failuresQ.isError && (
              <EmptyState
                compact
                icon={CheckCircle2}
                title="近期没有失败记录"
                description="之后的执行异常会集中显示在这里。"
              />
            )
          )}
        </SectionCard>
      </div>

      <div className="grid gap-4 lg:grid-cols-12 lg:gap-5">
        <SectionCard
          title="脚本健康度"
          description="近 7 天成功率与最近 14 天执行分布"
          icon={ScrollText}
          className="lg:col-span-8"
          actions={<CardLink to="/scripts">全部脚本</CardLink>}
        >
          {scriptsQ.isError && (
            <QueryFeedback
              error={scriptsQ.error}
              hasData={!!scriptsQ.data}
              updatedAt={scriptsQ.dataUpdatedAt}
              onRetry={() => scriptsQ.refetch()}
            />
          )}
          {scriptsQ.isPending ? (
            <div className="grid gap-3 sm:grid-cols-2">
              {[0, 1, 2, 3].map((i) => (
                <Skeleton key={i} className="h-[118px]" />
              ))}
            </div>
          ) : scriptsQ.data?.length ? (
            <div className="grid gap-3 sm:grid-cols-2">
              {scriptsQ.data.slice(0, 6).map((script) => {
                const success = script.success_rate_7d;
                return (
                  <button
                    key={script.slug}
                    type="button"
                    onClick={() => navigate(`/scripts/${script.slug}`)}
                    className="card-hover group flex min-w-0 flex-col gap-3 rounded-2xl border border-border bg-card p-4 text-left"
                  >
                    <div className="flex min-w-0 items-center gap-3">
                      <EntityIcon seed={script.slug} name={script.name} svg={script.icon_svg} />
                      <div className="min-w-0 flex-1">
                        <p className="truncate text-sm font-semibold">{script.name}</p>
                        <p className="truncate text-xs text-muted-foreground">
                          {script.instance_count} 个实例 · v{script.version}
                        </p>
                      </div>
                      <StatusPill size="sm" state={toRunState(script.last_run_status)} />
                    </div>
                    <div className="flex items-end gap-3">
                      <div className="min-w-0 flex-1">
                        <div className="mb-1.5 flex items-center justify-between text-xs">
                          <span className="text-muted-foreground">近 7 天成功率</span>
                          <span className="font-semibold num">
                            {success === null || success === undefined ? '暂无' : `${(success * 100).toFixed(0)}%`}
                          </span>
                        </div>
                        <Meter
                          size="sm"
                          label={`${script.name} 近 7 天成功率`}
                          value={success === null || success === undefined ? null : success * 100}
                          tone={success !== null && success !== undefined && success < 0.8 ? 'warning' : 'success'}
                        />
                      </div>
                      {script.daily_14d?.length ? (
                        <TrendBars
                          compact
                          height={30}
                          className="w-24 shrink-0"
                          days={script.daily_14d.map((day) => ({ ts: day.date, label: dayLabel(day.date), success: day.success, failure: day.failure }))}
                        />
                      ) : null}
                    </div>
                  </button>
                );
              })}
            </div>
          ) : (
            !scriptsQ.isError && (
              <EmptyState
                icon={ScrollText}
                title="还没有脚本"
                description="上传脚本或从脚本市场导入，开始你的第一次执行。"
                action={
                  <Button asChild>
                    <Link to="/scripts">
                      管理脚本
                      <ArrowRight />
                    </Link>
                  </Button>
                }
              />
            )
          )}
        </SectionCard>

        <SectionCard
          title="节点状态"
          icon={Gauge}
          className="lg:col-span-4"
          bodyClassName="flex flex-col gap-3"
          actions={<CardLink to="/monitor">监控</CardLink>}
        >
          {nodesQ.isError && (
            <QueryFeedback error={nodesQ.error} hasData={!!nodesQ.data} onRetry={() => nodesQ.refetch()} />
          )}
          {nodesQ.isPending ? (
            <ListSkeleton rows={2} />
          ) : nodes.length ? (
            <>
              <ul className="space-y-2">
                {nodes.slice(0, 5).map((node) => {
                  const key = nodeStateKey(node);
                  return (
                    <li key={node.id}>
                      <Link
                        to={`/monitor?node=${node.id}`}
                        className="flex items-center gap-3 rounded-xl border border-border/70 bg-surface-2/60 px-3 py-2.5 transition-colors hover:border-primary/30 hover:bg-accent"
                      >
                        <Server size={16} className="shrink-0 text-muted-foreground" aria-hidden />
                        <span className="min-w-0 flex-1">
                          <span className="block truncate text-[13px] font-medium">{node.name || node.slug}</span>
                          <span className="block truncate text-xs text-muted-foreground">
                            {node.is_local ? '本地节点' : node.last_seen_at ? `心跳 ${formatRelative(node.last_seen_at)}` : '尚未收到心跳'}
                          </span>
                        </span>
                        <StatusDot state={NODE_DOT[key]} label={NODE_STATES.find((s) => s.key === key)!.label} />
                      </Link>
                    </li>
                  );
                })}
              </ul>
              <div className="mt-auto flex flex-wrap items-center gap-x-3.5 gap-y-1 border-t border-border/70 pt-3 text-xs text-muted-foreground">
                {NODE_STATES.map((state) =>
                  nodeCounts[state.key] ? (
                    <span key={state.key} className="inline-flex items-center gap-1.5">
                      <i className={cn('size-1.5 rounded-full', state.dot)} aria-hidden />
                      {state.label}
                      <b className="font-semibold text-foreground num">{nodeCounts[state.key]}</b>
                    </span>
                  ) : null,
                )}
                {nodes.length > 5 ? <span className="ml-auto">另有 {nodes.length - 5} 个节点</span> : null}
              </div>
            </>
          ) : (
            !nodesQ.isError && (
              <EmptyState compact icon={Server} title="还没有节点" description="面板本地节点会在启动后自动出现。" />
            )
          )}
        </SectionCard>
      </div>

      <SectionCard
        title="最近执行"
        description="最新的执行结果与耗时"
        icon={Activity}
        actions={<CardLink to="/runs">历史</CardLink>}
      >
        {timelineQ.isError && (
          <QueryFeedback
            error={timelineQ.error}
            hasData={!!timelineQ.data}
            updatedAt={timelineQ.dataUpdatedAt}
            onRetry={() => timelineQ.refetch()}
          />
        )}
        {timelineQ.isPending ? (
          <ListSkeleton />
        ) : timelineQ.data?.length ? (
          <ol className="grid gap-2.5 sm:grid-cols-2 xl:grid-cols-3">
            {timelineQ.data.map((row) => {
              const state = toRunState(row.status);
              const meta = STATE_META[state];
              const Icon = meta.icon;
              return (
                <li key={row.run_id} className="min-w-0">
                  <Link
                    to={`/runs/${row.run_id}`}
                    className="flex items-center gap-3 rounded-xl border border-border/70 bg-surface-2/50 px-3 py-2.5 transition-colors hover:border-primary/30 hover:bg-accent"
                  >
                    <span className={cn('grid size-8 shrink-0 place-items-center rounded-lg', meta.soft, meta.tone)}>
                      <Icon size={16} className={cn(state === 'running' && 'animate-spin')} aria-hidden />
                      <span className="sr-only">{meta.label}</span>
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-[13px] font-medium">{row.script_name}</span>
                      <span className="block truncate text-xs text-muted-foreground">
                        {row.result_message || row.instance_name}
                      </span>
                    </span>
                    <span className="shrink-0 text-right text-xs text-muted-foreground num">
                      <span className="block">{formatDate(row.timestamp, 'HH:mm')}</span>
                      <span className="block">{formatDuration(row.duration_ms)}</span>
                    </span>
                  </Link>
                </li>
              );
            })}
          </ol>
        ) : (
          !timelineQ.isError && (
            <EmptyState compact icon={Loader2} title="还没有执行记录" description="任务完成后的结果会显示在这里。" />
          )
        )}
      </SectionCard>
    </PageShell>
  );
}
export default Dashboard;
