/**
 * /monitor — 节点监控
 *
 * 汇总条(节点数 / 在线 / 待关注 / 停用 + 快照时间) → 节点卡片(可搜索、仅看待关注)
 * → 选中节点的读数与诊断入口 → 共享时间窗的历史曲线 → 告警与恢复。
 *
 * 时间基准取服务端 server_time,浏览器只累计响应后的经过时间,避免本机时钟偏差;
 * 同步失败时保留上次快照并持续计时样本年龄,不把失败显示成「没有节点」。
 */
import { lazy, Suspense, useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router';
import {
  ArrowUpRight,
  CircleAlert,
  CircleDot,
  Gauge,
  Plus,
  RefreshCw,
  Search,
  Server,
  SlidersHorizontal,
  X,
} from 'lucide-react';
import { useNodesMonitor } from '@/api/hooks/nodes';
import { EmptyState } from '@/components/common/EmptyState';
import PageHeader from '@/components/common/PageHeader';
import { PageShell } from '@/components/layout/PageShell';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { NodeFleet } from '@/features/monitor/NodeFleet';
import { NodeReadouts } from '@/features/monitor/NodeReadouts';
import { NodeEvents } from '@/features/monitor/NodeEvents';
import {
  compactDuration,
  connectionState,
  metricState,
  METRIC_LABEL,
  needsAttention,
  sampleAge,
  samplingMessage,
  timestamp,
} from '@/features/monitor/model';
import { formatDate } from '@/lib/format';
import { cn } from '@/lib/utils';

const MetricHistory = lazy(() => import('@/features/monitor/MetricHistory'));

export function NodeMonitor() {
  const query = useNodesMonitor();
  const [params, setParams] = useSearchParams();
  const [search, setSearch] = useState('');
  const [attentionOnly, setAttentionOnly] = useState(false);
  const [initialSelection, setInitialSelection] = useState<number | null>(null);
  const [clock, setClock] = useState(Date.now);
  useEffect(() => {
    const id = window.setInterval(() => setClock(Date.now()), 15_000);
    return () => window.clearInterval(id);
  }, []);

  const items = query.data?.items ?? [];
  const serverNow = timestamp(query.data?.server_time);
  const now = serverNow === null ? clock : serverNow + Math.max(0, clock - query.dataUpdatedAt);
  const staleAfter = query.data?.stale_after_sec ?? 120;
  const selectedId = Number(params.get('node'));
  const selected =
    items.find((node) => node.id === selectedId) ??
    items.find((node) => node.id === initialSelection) ??
    items.find((node) => needsAttention(node, now, staleAfter)) ??
    items[0];
  useEffect(() => {
    if (selected && initialSelection === null) setInitialSelection(selected.id);
  }, [selected, initialSelection]);
  const online = items.filter((node) => connectionState(node) === 'online').length;
  const attention = items.filter((node) => needsAttention(node, now, staleAfter)).length;
  const disabled = items.filter((node) => !node.enabled).length;
  const hoursParam = Number(params.get('hours'));
  const hours = [1, 6, 24].includes(hoursParam) ? hoursParam : 24;
  const needle = search.trim().toLocaleLowerCase();
  const visible = items.filter((node) => {
    if (attentionOnly && !needsAttention(node, now, staleAfter)) return false;
    return !needle || [node.name, node.slug, node.hostname].some((text) => text?.toLocaleLowerCase().includes(needle));
  });
  const setSelection = (id: number) =>
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.set('node', String(id));
        return next;
      },
      { replace: true },
    );
  const setHours = (value: number) =>
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.set('hours', String(value));
        return next;
      },
      { replace: true },
    );
  const known = !!query.data;

  return (
    <PageShell>
      <PageHeader
        title="节点监控"
        icon={Gauge}
        description="各执行节点的连接、资源占用与告警。数据来自定时采样，不是浏览器实时连接。"
        actions={
          <>
            <Button variant="outline" onClick={() => void query.refetch()} disabled={query.isFetching}>
              <RefreshCw className={cn(query.isFetching && 'animate-spin')} aria-hidden />
              {query.isFetching ? '同步中' : '刷新快照'}
            </Button>
            <Button asChild>
              <Link to="/nodes">
                <SlidersHorizontal aria-hidden />
                管理节点
              </Link>
            </Button>
          </>
        }
      />

      <section className="panel flex flex-col gap-4 p-4 sm:flex-row sm:items-center sm:justify-between sm:p-5">
        <div className="flex items-center gap-4">
          <span className="grid size-12 place-items-center rounded-2xl bg-gradient-to-br from-primary to-brand-2 text-white shadow-brand dark:text-[#0c0e1a]">
            <Server size={22} aria-hidden />
          </span>
          <div>
            <p className="text-[26px] font-bold leading-none num">
              {known ? items.length : '—'}
              <span className="ml-1.5 text-sm font-medium text-muted-foreground">个节点</span>
            </p>
            <p className={cn('mt-1.5 flex items-center gap-1.5 text-[13px]', query.isError ? 'text-warning' : 'text-muted-foreground')}>
              <CircleDot size={13} aria-hidden />
              {query.isError ? '快照同步中断' : query.isPending ? '正在建立观测快照' : '定时采集 · 非实时连接'}
              {query.data ? (
                <span className="text-muted-foreground max-sm:hidden">
                  · 快照 {formatDate(query.data.server_time, 'HH:mm:ss')} · {query.data.sample_interval_sec ?? 30} 秒采样
                </span>
              ) : null}
            </p>
          </div>
        </div>
        <dl className="grid grid-cols-3 gap-2 sm:min-w-[22rem]" aria-label="节点健康汇总">
          {[
            { label: '在线', value: online, tone: 'text-success', ring: 'bg-success/10' },
            { label: '待关注', value: attention, tone: attention ? 'text-warning' : 'text-foreground', ring: attention ? 'bg-warning/12' : 'bg-muted' },
            { label: '停用', value: disabled, tone: 'text-muted-foreground', ring: 'bg-muted' },
          ].map((stat) => (
            <div key={stat.label} className={cn('rounded-xl px-3 py-2.5 text-center', stat.ring)}>
              <dt className="text-xs text-muted-foreground">{stat.label}</dt>
              <dd className={cn('mt-0.5 text-xl font-bold num', known && stat.tone)}>{known ? stat.value : '—'}</dd>
            </div>
          ))}
        </dl>
      </section>

      {query.isError ? (
        <div className="flex items-start gap-2.5 rounded-2xl border border-warning/30 bg-warning/[0.07] px-4 py-3 text-sm" role="alert">
          <CircleAlert size={18} className="mt-0.5 shrink-0 text-warning" aria-hidden />
          <span>
            <strong className="font-semibold">监控数据同步失败。</strong> {query.error.message}。
            {query.data ? '保留上次快照，样本年龄持续计时，请勿据此判断当前健康。' : '节点数量和资源状态暂时未知。'}
          </span>
        </div>
      ) : null}

      {query.isPending ? (
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3" role="status" aria-label="正在加载节点监控">
          {[0, 1, 2].map((i) => (
            <div key={i} className="panel skeleton-shimmer h-[168px]" />
          ))}
        </div>
      ) : !query.data && query.isError ? (
        <div className="panel">
          <EmptyState
            icon={CircleAlert}
            title="暂时无法读取观测数据"
            description="请检查面板连接或稍后重试；请求失败不代表节点离线。"
            action={
              <Button onClick={() => void query.refetch()} variant="outline">
                <RefreshCw aria-hidden />
                重新读取
              </Button>
            }
          />
        </div>
      ) : items.length === 0 ? (
        <div className="panel">
          <EmptyState
            icon={Server}
            title="还没有注册节点"
            description="添加第一个执行节点，建立资源采集与异常追踪。"
            action={
              <Button asChild>
                <Link to="/nodes">
                  <Plus aria-hidden />
                  添加节点
                </Link>
              </Button>
            }
          />
        </div>
      ) : selected ? (
        <>
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
            <div className="relative w-full sm:max-w-xs">
              <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
              <Input
                value={search}
                onChange={(event) => setSearch(event.target.value)}
                placeholder="搜索名称、标识或主机名"
                aria-label="搜索观测节点"
                className="pl-9"
              />
            </div>
            <button
              type="button"
              aria-pressed={attentionOnly}
              onClick={() => setAttentionOnly((value) => !value)}
              className={cn(
                'inline-flex h-10 items-center gap-1.5 self-start rounded-full border px-3.5 text-[13px] font-medium transition-colors sm:h-9 sm:self-auto',
                attentionOnly ? 'border-warning/40 bg-warning/12 text-warning' : 'border-border bg-card text-muted-foreground hover:text-foreground',
              )}
            >
              <CircleAlert size={14} aria-hidden />
              仅待关注{attention ? ` ${attention}` : ''}
            </button>
          </div>

          {/* 目录容器始终挂载:筛选为空时只是没有子项,选择状态与读屏焦点不丢失 */}
          <NodeFleet
            nodes={visible}
            allNodes={items}
            selectedId={selected.id}
            onSelect={setSelection}
            now={now}
            staleAfter={staleAfter}
          />
          {visible.length === 0 ? (
            <>
              <div className="panel flex flex-col items-center gap-2 px-6 py-8 text-center">
                <p className="text-sm text-muted-foreground">没有符合条件的节点。</p>
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => {
                    setSearch('');
                    setAttentionOnly(false);
                  }}
                >
                  <X aria-hidden />
                  清空筛选
                </Button>
              </div>
            </>
          ) : null}

          <div className="grid gap-4 xl:grid-cols-[minmax(0,1.6fr)_minmax(20rem,1fr)] xl:gap-5">
            <NodeReadouts node={selected} now={now} staleAfter={staleAfter} />
            <div className="flex flex-col gap-4">
              <section
                className={cn(
                  'panel flex items-start gap-3 p-5',
                  metricState(selected, now, staleAfter) !== 'fresh' && 'border-warning/30 bg-warning/[0.05]',
                )}
                role="status"
              >
                <span
                  className={cn(
                    'grid size-9 shrink-0 place-items-center rounded-xl',
                    metricState(selected, now, staleAfter) === 'fresh' ? 'bg-success/12 text-success' : 'bg-warning/14 text-warning',
                  )}
                >
                  <CircleDot size={17} aria-hidden />
                </span>
                <div className="min-w-0 text-[13px] leading-6">
                  <strong className="text-sm font-semibold">{METRIC_LABEL[metricState(selected, now, staleAfter)]}</strong>
                  <p className="text-muted-foreground">{samplingMessage(selected, now, staleAfter)}</p>
                  {!selected.enabled ? <p className="text-muted-foreground">节点已停用，不接收任务且不参与故障判断。</p> : null}
                </div>
              </section>
              {selected.active_alerts?.length ? (
                <a
                  className="panel flex items-center gap-3 border-warning/35 bg-warning/[0.06] p-4 text-warning transition-colors hover:bg-warning/10"
                  href="#events-heading"
                >
                  <CircleAlert size={18} className="shrink-0" aria-hidden />
                  <span className="min-w-0 flex-1">
                    <strong className="block text-sm font-semibold">{selected.active_alerts.length} 条活动告警</strong>
                    <small className="block truncate text-xs text-muted-foreground">
                      {selected.active_alerts.map((alert) => alert.title).join(' · ')}
                    </small>
                  </span>
                  <ArrowUpRight size={16} aria-hidden />
                </a>
              ) : null}
              <section className="panel p-5" aria-label="当前节点诊断入口">
                <p className="text-xs text-muted-foreground">正在观测</p>
                <p className="mt-0.5 truncate text-[15px] font-semibold">{selected.name || selected.slug}</p>
                <p className="text-[13px] text-muted-foreground">样本 {compactDuration(sampleAge(selected, now))} 前</p>
                <nav aria-label="节点相关操作" className="mt-4 grid gap-2">
                  {[
                    { to: `/nodes?node=${selected.id}`, label: '节点配置' },
                    { to: `/instances?node=${selected.id}`, label: '关联实例' },
                    { to: `/runs?node=${selected.id}`, label: '执行记录' },
                  ].map((link) => (
                    <Link
                      key={link.label}
                      to={link.to}
                      className="flex h-10 items-center justify-between rounded-xl border border-border px-3.5 text-[13px] font-medium transition-colors hover:border-primary/30 hover:bg-accent"
                    >
                      {link.label}
                      <ArrowUpRight size={15} className="text-muted-foreground" aria-hidden />
                    </Link>
                  ))}
                </nav>
              </section>
            </div>
          </div>

          <Suspense fallback={<div className="panel skeleton-shimmer h-[360px]" role="status" aria-label="正在加载历史图表" />}>
            <MetricHistory nodeId={selected.id} nodeName={selected.name || selected.slug} hours={hours} onHoursChange={setHours} />
          </Suspense>
          <NodeEvents nodeId={selected.id} />
        </>
      ) : null}
    </PageShell>
  );
}

export default NodeMonitor;
