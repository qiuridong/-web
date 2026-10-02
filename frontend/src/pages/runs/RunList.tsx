/**
 * /runs — 全局执行历史
 *
 * 桌面:状态快筛 + 筛选条 + 表格;手机:同一份数据渲染为记录卡片(取消入口保持 40px+ 触控)。
 * 状态不压缩:失败 / 错误 / 超时 / 取消在视觉上可区分(见 lib/run-state)。
 * 状态筛选写进 URL(?status=),仪表盘「最近失败 → 全部」可直接深链。
 */
import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { useNavigate, useParams, useSearchParams } from 'react-router';
import {
  Activity,
  Ban,
  CalendarRange,
  Eraser,
  Eye,
  History,
  Loader2,
  MoreHorizontal,
  Radio,
  RefreshCw,
  Timer,
  X,
} from 'lucide-react';
import type { ColumnDef } from '@tanstack/react-table';

import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from '@/components/ui/popover';
import { Label } from '@/components/ui/label';
import { Input } from '@/components/ui/input';
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { Switch } from '@/components/ui/switch';

import DataTable from '@/components/common/DataTable';
import EmptyState from '@/components/common/EmptyState';
import RunDetailSheet from '@/components/common/RunDetailSheet';
import { PageShell } from '@/components/layout/PageShell';
import PageHeader from '@/components/common/PageHeader';
import { FilterRail } from '@/components/common/FilterRail';
import { StatusPill } from '@/components/common/StatusIndicator';
import { EntityIcon } from '@/components/common/EntityIcon';
import { NodeScopeBanner } from '@/components/common/NodeScopeBanner';
import { QueryFeedback } from '@/components/common/QueryFeedback';

import {
  useCancelRun,
  useCleanupRuns,
  useRuns,
  type RunListItem,
  type RunStatus,
  type RunTriggerType,
  type RunsFilter,
} from '@/api/hooks/runs';
import { useScriptLookup, useScripts } from '@/api/hooks/scripts';
import { useSettings, useUpdateSetting } from '@/api/hooks/settings';
import { formatDate, formatDuration, formatRelative } from '@/lib/format';
import { toRunState } from '@/lib/run-state';
import { cn } from '@/lib/utils';
import { useNodeScope } from '@/hooks/use-node-scope';
import { displayText } from '@/lib/display-text';

type StatusFilter = 'all' | RunStatus;
type TriggerFilter = 'all' | RunTriggerType;

const STATUS_OPTIONS: { value: StatusFilter; label: string }[] = [
  { value: 'all', label: '全部' },
  { value: 'success', label: '成功' },
  { value: 'failure', label: '失败' },
  { value: 'error', label: '错误' },
  { value: 'timeout', label: '超时' },
  { value: 'running', label: '运行中' },
  { value: 'pending', label: '等待中' },
  { value: 'cancelled', label: '已取消' },
];

const TRIGGER_OPTIONS: { value: TriggerFilter; label: string }[] = [
  { value: 'all', label: '全部触发' },
  { value: 'manual', label: '手动' },
  { value: 'scheduled', label: '计划' },
  { value: 'retry', label: '重试' },
  { value: 'api', label: 'API' },
  { value: 'relay', label: '接力' },
];

const TRIGGER_LABEL: Record<string, string> = {
  manual: '手动',
  scheduled: '计划',
  retry: '重试',
  api: 'API',
  relay: '接力',
};

function dateToInputValue(d: Date | null | undefined): string {
  if (!d) return '';
  const yr = d.getFullYear();
  const mo = String(d.getMonth() + 1).padStart(2, '0');
  const da = String(d.getDate()).padStart(2, '0');
  return `${yr}-${mo}-${da}`;
}

function inputValueToDate(v: string): Date | null {
  if (!v) return null;
  const d = new Date(v + 'T00:00:00');
  return Number.isNaN(d.getTime()) ? null : d;
}

interface DateRange {
  from: Date | null;
  to: Date | null;
}

function runNames(run: RunListItem) {
  return {
    script: run.script_name ?? run.script?.name ?? run.script_slug ?? '—',
    instance: run.instance_name ?? run.instance?.name ?? `实例 #${run.instance_id}`,
  };
}

export function RunList() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const { nodeId, clearNodeScope } = useNodeScope();
  const params = useParams<{ id?: string }>();
  const lookup = useScriptLookup();

  // 路由参数 /runs/:id 时自动打开 detail sheet
  const [selected, setSelected] = useState<number | undefined>(undefined);
  useEffect(() => {
    if (params.id) {
      const idNum = Number(params.id);
      if (!Number.isNaN(idNum) && idNum > 0) {
        setSelected(idNum);
      }
    }
  }, [params.id]);

  function handleDetailOpenChange(open: boolean) {
    if (!open) {
      setSelected(undefined);
      if (params.id) navigate('/runs', { replace: true });
    }
  }

  const [scriptFilter, setScriptFilter] = useState<string>('__all__');
  const statusParam = searchParams.get('status');
  const statusFilter: StatusFilter = STATUS_OPTIONS.some((option) => option.value === statusParam)
    ? (statusParam as StatusFilter)
    : 'all';
  function setStatusFilter(value: StatusFilter) {
    setSearchParams(
      (previous) => {
        const next = new URLSearchParams(previous);
        if (value === 'all') next.delete('status');
        else next.set('status', value);
        return next;
      },
      { replace: true },
    );
  }
  const [triggerFilter, setTriggerFilter] = useState<TriggerFilter>('all');
  const [dateRange, setDateRange] = useState<DateRange>({ from: null, to: null });
  const [following, setFollowing] = useState(false);

  const filterArg = useMemo<RunsFilter>(() => {
    const out: RunsFilter = { page_size: 100, ...(nodeId !== undefined ? { node_id: nodeId } : {}) };
    if (scriptFilter !== '__all__') out.script_slug = scriptFilter;
    if (statusFilter !== 'all') out.status = statusFilter;
    if (triggerFilter !== 'all') out.trigger_type = triggerFilter;
    if (dateRange.from) {
      const from = new Date(dateRange.from);
      from.setHours(0, 0, 0, 0);
      out.started_after = from.toISOString();
    }
    if (dateRange.to) {
      const to = new Date(dateRange.to);
      to.setHours(23, 59, 59, 999);
      out.started_before = to.toISOString();
    }
    return out;
  }, [scriptFilter, statusFilter, triggerFilter, dateRange, nodeId]);

  const { data: runs, isLoading, isFetching, refetch, dataUpdatedAt, isError, error } = useRuns(filterArg);

  // 实时跟随:开启时 3s 一次刷新(页面隐藏时暂停)
  useEffect(() => {
    if (!following) return;
    const id = setInterval(() => {
      if (!document.hidden) void refetch();
    }, 3000);
    return () => clearInterval(id);
  }, [following, refetch]);

  const { data: scripts } = useScripts();
  const cancel = useCancelRun();
  const cleanup = useCleanupRuns();
  const { data: settingsMap } = useSettings();
  const updateSetting = useUpdateSetting();
  const autoCleanEnabled = Boolean(settingsMap?.runs_autoclean_enabled?.value);
  const autoCleanDays = String(settingsMap?.retention_days?.value ?? 30);

  const [cleanupOpen, setCleanupOpen] = useState(false);
  const [keepDays, setKeepDays] = useState<string>('14');

  const total = runs?.length ?? 0;
  const hasFilter =
    nodeId !== undefined ||
    scriptFilter !== '__all__' ||
    statusFilter !== 'all' ||
    triggerFilter !== 'all' ||
    !!dateRange.from ||
    !!dateRange.to;

  function clearFilters() {
    setSearchParams({}, { replace: true });
    setScriptFilter('__all__');
    setTriggerFilter('all');
    setDateRange({ from: null, to: null });
  }

  const columns = useMemo<ColumnDef<RunListItem>[]>(
    () => [
      {
        id: 'status',
        accessorKey: 'status',
        header: '状态',
        enableSorting: false,
        cell: ({ row }) => (
          <div className="flex flex-col items-start gap-1">
            <StatusPill size="sm" state={toRunState(row.original.status, 'unknown')} />
            {row.original.status === 'running' && row.original.cancel_requested_at ? (
              <span className="text-xs text-warning">等待终止确认</span>
            ) : null}
          </div>
        ),
      },
      {
        id: 'target',
        header: '脚本 / 实例',
        enableSorting: false,
        cell: ({ row }) => {
          const r = row.original;
          const names = runNames(r);
          return (
            <div className="flex min-w-0 max-w-[22rem] items-center gap-3">
              <EntityIcon size="sm" seed={r.script_slug} name={names.script} svg={lookup.get(r.script_slug)?.icon_svg} />
              <div className="min-w-0">
                <div className="truncate text-sm font-medium text-foreground">{names.script}</div>
                <div className="truncate text-xs text-muted-foreground">{names.instance}</div>
              </div>
            </div>
          );
        },
      },
      {
        accessorKey: 'trigger_type',
        header: '触发',
        enableSorting: false,
        cell: ({ getValue }) => {
          const v = (getValue() as RunTriggerType) ?? 'manual';
          return <Badge variant={v === 'relay' ? 'soft' : 'muted'}>{TRIGGER_LABEL[v] ?? v}</Badge>;
        },
      },
      {
        accessorKey: 'started_at',
        header: '开始时间',
        enableSorting: false,
        cell: ({ getValue }) => {
          const v = getValue() as string | undefined;
          return (
            <div className="whitespace-nowrap">
              <div className="text-[13px] text-foreground num">{formatDate(v, 'MM-dd HH:mm')}</div>
              <div className="text-xs text-muted-foreground">{v ? formatRelative(v) : '—'}</div>
            </div>
          );
        },
      },
      {
        accessorKey: 'duration_ms',
        header: '耗时',
        enableSorting: false,
        cell: ({ getValue }) => (
          <span className="whitespace-nowrap text-[13px] num">{formatDuration((getValue() as number) ?? null)}</span>
        ),
      },
      {
        accessorKey: 'result_message',
        header: '结果摘要',
        enableSorting: false,
        cell: ({ getValue }) => {
          const v = getValue() as string | null | undefined;
          if (!v) return <span className="text-muted-foreground/60">—</span>;
          return (
            <span className="line-clamp-2 max-w-[26rem] text-[13px] text-muted-foreground" title={v}>
              {displayText(v)}
            </span>
          );
        },
      },
      {
        id: 'actions',
        header: '',
        enableHiding: false,
        cell: ({ row }) => {
          const r = row.original;
          const canCancel = (r.status === 'pending' || r.status === 'running') && !r.cancel_requested_at;
          return (
            <div className="flex justify-end">
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button
                    variant="ghost"
                    size="icon-sm"
                    aria-label="执行操作"
                    onClick={(e) => e.stopPropagation()}
                  >
                    <MoreHorizontal />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end" className="w-40" onClick={(e) => e.stopPropagation()}>
                  <DropdownMenuLabel>执行操作</DropdownMenuLabel>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem
                    onClick={(e) => {
                      e.stopPropagation();
                      setSelected(r.id);
                    }}
                  >
                    <Eye />
                    查看详情
                  </DropdownMenuItem>
                  {canCancel ? (
                    <DropdownMenuItem
                      className="text-danger focus:text-danger [&_svg]:!text-danger"
                      onClick={(e) => {
                        e.stopPropagation();
                        cancel.mutate(r.id);
                      }}
                    >
                      <Ban />
                      取消执行
                    </DropdownMenuItem>
                  ) : null}
                </DropdownMenuContent>
              </DropdownMenu>
            </div>
          );
        },
      },
    ],
    [cancel, lookup],
  );

  const lastFetched = dataUpdatedAt ? formatRelative(new Date(dataUpdatedAt)) : '—';
  const showEmptyNoFilter = !isLoading && total === 0 && !hasFilter;
  const showEmptyFiltered = !isLoading && total === 0 && hasFilter;

  return (
    <PageShell>
      <PageHeader
        title="执行历史"
        icon={Activity}
        description={
          total > 0
            ? `共 ${total} 条记录 · 上次刷新 ${lastFetched}`
            : '每一次签到执行的结果、耗时与日志都记录在这里。'
        }
        aside={
          <label
            htmlFor="follow-toggle"
            className={cn(
              'inline-flex h-8 cursor-pointer select-none items-center gap-2 rounded-full border px-3 text-[13px] font-medium transition-colors',
              following ? 'border-success/30 bg-success/10 text-success' : 'border-border bg-card text-muted-foreground',
            )}
          >
            <Radio className={cn('size-3.5', following && 'animate-pulse')} aria-hidden />
            实时跟随
            <Switch
              id="follow-toggle"
              checked={following}
              onCheckedChange={setFollowing}
              aria-label="实时跟随"
              className="scale-[0.8]"
            />
          </label>
        }
        actions={
          <>
            <Button variant="outline" onClick={() => refetch()} disabled={isFetching}>
              <RefreshCw className={cn(isFetching && 'animate-spin')} />
              刷新
            </Button>
            <Button variant="outline" onClick={() => setCleanupOpen(true)}>
              <Eraser />
              清理旧记录
            </Button>
          </>
        }
      />

      <NodeScopeBanner nodeId={nodeId} onClear={clearNodeScope} />
      {isError && (
        <QueryFeedback error={error} hasData={!!runs} updatedAt={dataUpdatedAt} onRetry={() => refetch()} fetching={isFetching} />
      )}

      <div className="flex flex-col gap-3">
        <div className="no-scrollbar -mx-1 flex gap-1.5 overflow-x-auto px-1 pb-0.5" role="group" aria-label="按状态筛选">
          {STATUS_OPTIONS.map((option) => {
            const active = statusFilter === option.value;
            return (
              <button
                key={option.value}
                type="button"
                aria-pressed={active}
                onClick={() => setStatusFilter(option.value)}
                className={cn(
                  'inline-flex h-9 shrink-0 items-center gap-1.5 rounded-full border px-3.5 text-[13px] font-medium transition-colors',
                  active
                    ? 'border-primary/30 bg-primary text-primary-foreground shadow-sm'
                    : 'border-border bg-card text-muted-foreground hover:border-hairline-strong hover:text-foreground',
                )}
              >
                {option.label}
              </button>
            );
          })}
        </div>
        <FilterRail label="执行历史筛选">
          <FilterRail.Item>
            <Select value={scriptFilter} onValueChange={(v) => setScriptFilter(v)}>
              <SelectTrigger className="w-[11rem] sm:w-[13rem]">
                <SelectValue placeholder="脚本" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="__all__">全部脚本</SelectItem>
                {(scripts ?? []).map((s) => (
                  <SelectItem key={s.slug} value={s.slug}>
                    {s.name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </FilterRail.Item>
          <FilterRail.Item>
            <Select value={triggerFilter} onValueChange={(v) => setTriggerFilter(v as TriggerFilter)}>
              <SelectTrigger className="w-[8rem]">
                <SelectValue placeholder="触发方式" />
              </SelectTrigger>
              <SelectContent>
                {TRIGGER_OPTIONS.map((opt) => (
                  <SelectItem key={opt.value} value={opt.value}>
                    {opt.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </FilterRail.Item>
          <FilterRail.Item>
            <DateRangeButton value={dateRange} onChange={setDateRange} />
          </FilterRail.Item>
          {hasFilter ? (
            <FilterRail.Trailing>
              <Button variant="ghost" onClick={clearFilters}>
                <X />
                清空筛选
              </Button>
            </FilterRail.Trailing>
          ) : null}
        </FilterRail>
      </div>

      {isError && !runs ? null : showEmptyNoFilter ? (
        <div className="panel">
          <EmptyState
            icon={History}
            title="尚无执行历史"
            description="实例触发后，记录会出现在这里。"
            action={
              <Button onClick={() => navigate('/scripts')}>
                <Activity />
                去触发一次
              </Button>
            }
          />
        </div>
      ) : showEmptyFiltered ? (
        <div className="panel">
          <EmptyState
            icon={History}
            title="没有匹配的记录"
            description="尝试清空筛选或扩大日期范围。"
            action={
              <Button variant="outline" onClick={clearFilters}>
                清空筛选
              </Button>
            }
          />
        </div>
      ) : (
        <>
          <ul className="flex flex-col gap-2.5 md:hidden" aria-label="执行记录">
            {isLoading && total === 0
              ? [0, 1, 2, 3, 4].map((i) => (
                  <li key={i} className="panel h-[6.5rem] p-4">
                    <div className="skeleton-shimmer h-3 w-24 rounded-full" />
                    <div className="skeleton-shimmer mt-3 h-3 w-2/3 rounded-full" />
                    <div className="skeleton-shimmer mt-3 h-2.5 w-1/3 rounded-full" />
                  </li>
                ))
              : (runs ?? []).map((r) => (
                  <RunCard
                    key={r.id}
                    run={r}
                    icon={lookup.get(r.script_slug)?.icon_svg}
                    onOpen={() => setSelected(r.id)}
                    onCancel={() => cancel.mutate(r.id)}
                  />
                ))}
          </ul>

          <div className="hidden md:block">
            <DataTable<RunListItem, unknown>
              columns={columns}
              data={runs ?? []}
              loading={isLoading}
              onRowClick={(row) => setSelected(row.id)}
              getRowId={(row) => String((row as RunListItem).id)}
              hideColumnVisibility
              empty={<EmptyState icon={History} title="尚无执行历史" description="实例触发后，记录会出现在这里。" />}
            />
          </div>
        </>
      )}

      <RunDetailSheet runId={selected} open={selected !== undefined} onOpenChange={handleDetailOpenChange} />

      <AlertDialog open={cleanupOpen} onOpenChange={setCleanupOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle className="flex items-center gap-2.5">
              <span className="grid size-9 place-items-center rounded-xl bg-warning/12 text-warning">
                <Eraser className="size-[18px]" aria-hidden />
              </span>
              清理旧的执行记录
            </AlertDialogTitle>
            <AlertDialogDescription>
              将删除指定天数之前的所有记录（含 stdout / stderr），该操作不可恢复。
            </AlertDialogDescription>
          </AlertDialogHeader>

          <div className="rounded-2xl border border-border bg-surface-2 p-4">
            <div className="flex items-center justify-between gap-3">
              <div className="min-w-0">
                <p className="text-sm font-medium">定时自动清理</p>
                <p className="mt-0.5 text-[13px] leading-5 text-muted-foreground">
                  每天自动删除「保留天数」之前的记录，长期运行也不会堆满。
                </p>
              </div>
              <Switch
                checked={autoCleanEnabled}
                disabled={updateSetting.isPending}
                onCheckedChange={(v) => updateSetting.mutate({ key: 'runs_autoclean_enabled', value: v })}
                aria-label="定时自动清理开关"
              />
            </div>
            {autoCleanEnabled && (
              <div className="mt-3 flex items-center gap-2">
                <Label className="shrink-0 text-muted-foreground">自动保留</Label>
                <Select
                  value={autoCleanDays}
                  onValueChange={(v) => updateSetting.mutate({ key: 'retention_days', value: Number(v) })}
                >
                  <SelectTrigger className="w-28">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="7">7 天</SelectItem>
                    <SelectItem value="14">14 天</SelectItem>
                    <SelectItem value="30">30 天</SelectItem>
                    <SelectItem value="60">60 天</SelectItem>
                    <SelectItem value="90">90 天</SelectItem>
                  </SelectContent>
                </Select>
              </div>
            )}
          </div>

          <div>
            <Label className="mb-2 block">立即清理，保留最近</Label>
            <Select value={keepDays} onValueChange={setKeepDays}>
              <SelectTrigger className="w-full">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="7">7 天</SelectItem>
                <SelectItem value="14">14 天</SelectItem>
                <SelectItem value="30">30 天</SelectItem>
              </SelectContent>
            </Select>
            <p className="mt-2 text-[13px] text-muted-foreground">即清除 {keepDays} 天前的所有记录。</p>
          </div>

          <AlertDialogFooter>
            <AlertDialogCancel disabled={cleanup.isPending}>取消</AlertDialogCancel>
            <AlertDialogAction
              className="bg-danger text-danger-foreground hover:bg-danger/90"
              disabled={cleanup.isPending}
              onClick={(e) => {
                e.preventDefault();
                cleanup.mutate({ keep_days: Number(keepDays) }, { onSuccess: () => setCleanupOpen(false) });
              }}
            >
              {cleanup.isPending ? <Loader2 className="animate-spin" /> : <Timer />}
              确认清理
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </PageShell>
  );
}

/* ====================== 手机端:单条执行记录 ====================== */

function RunCard({
  run,
  icon,
  onOpen,
  onCancel,
}: {
  run: RunListItem;
  icon?: string | null;
  onOpen: () => void;
  onCancel: () => void;
}) {
  const names = runNames(run);
  const isLive = run.status === 'running' || run.status === 'pending';
  const canCancel = isLive && !run.cancel_requested_at;
  const trigger = TRIGGER_LABEL[run.trigger_type ?? 'manual'] ?? run.trigger_type;
  return (
    <li className={cn('panel overflow-hidden', isLive && 'scan-line')}>
      <button
        type="button"
        onClick={onOpen}
        className="flex w-full flex-col gap-3 p-4 text-left transition-colors active:bg-accent/60"
      >
        <div className="flex items-center gap-3">
          <EntityIcon size="sm" seed={run.script_slug} name={names.script} svg={icon} />
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-semibold">{names.script}</p>
            <p className="truncate text-xs text-muted-foreground">{names.instance}</p>
          </div>
          <StatusPill size="sm" state={toRunState(run.status, 'unknown')} />
        </div>
        {run.result_message ? (
          <p className="line-clamp-2 text-[13px] leading-5 text-muted-foreground">{displayText(run.result_message)}</p>
        ) : null}
        <div className="flex items-center gap-2 text-xs text-muted-foreground">
          <Badge variant="muted">{trigger}</Badge>
          <span className="num" title={formatDate(run.started_at)}>
            {run.started_at ? formatRelative(run.started_at) : '—'}
          </span>
          <span className="ml-auto num">{formatDuration(run.duration_ms ?? null)}</span>
        </div>
        {isLive && run.cancel_requested_at ? <span className="text-xs text-warning">等待终止确认</span> : null}
      </button>
      {canCancel ? (
        <div className="border-t border-border">
          <Button
            variant="ghost"
            className="h-11 w-full rounded-none text-danger hover:text-danger"
            onClick={(e) => {
              e.stopPropagation();
              onCancel();
            }}
          >
            <Ban />
            取消这次执行
          </Button>
        </div>
      ) : null}
    </li>
  );
}

/* ====================== 日期范围 ====================== */

function DateRangeButton({ value, onChange }: { value: DateRange; onChange: (next: DateRange) => void }) {
  const label = useMemo(() => {
    if (value.from && value.to) {
      return `${formatDate(value.from, 'MM-dd')} ~ ${formatDate(value.to, 'MM-dd')}`;
    }
    if (value.from) return `自 ${formatDate(value.from, 'MM-dd')}`;
    if (value.to) return `至 ${formatDate(value.to, 'MM-dd')}`;
    return '日期范围';
  }, [value]);

  function applyPreset(days: number) {
    const to = new Date();
    const from = new Date();
    from.setDate(from.getDate() - days + 1);
    onChange({ from, to });
  }

  const active = !!(value.from || value.to);

  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button variant="outline" className={cn(active && 'border-primary/40 bg-primary/8 text-primary')}>
          <CalendarRange />
          <span className="whitespace-nowrap">{label}</span>
        </Button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-72">
        <div className="space-y-3">
          <div className="grid grid-cols-2 gap-2">
            <div className="space-y-1.5">
              <Label htmlFor="dr-from">开始</Label>
              <Input
                id="dr-from"
                type="date"
                value={dateToInputValue(value.from)}
                onChange={(e) => onChange({ ...value, from: inputValueToDate(e.target.value) })}
                className="num"
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="dr-to">结束</Label>
              <Input
                id="dr-to"
                type="date"
                value={dateToInputValue(value.to)}
                onChange={(e) => onChange({ ...value, to: inputValueToDate(e.target.value) })}
                className="num"
              />
            </div>
          </div>
          <div className="flex flex-wrap gap-1.5 border-t border-border pt-3">
            <PresetButton onClick={() => applyPreset(1)}>今天</PresetButton>
            <PresetButton onClick={() => applyPreset(7)}>近 7 天</PresetButton>
            <PresetButton onClick={() => applyPreset(14)}>近 14 天</PresetButton>
            <PresetButton onClick={() => applyPreset(30)}>近 30 天</PresetButton>
          </div>
          {active ? (
            <Button variant="ghost" size="sm" className="w-full" onClick={() => onChange({ from: null, to: null })}>
              <X />
              清空日期
            </Button>
          ) : null}
        </div>
      </PopoverContent>
    </Popover>
  );
}

function PresetButton({ children, onClick }: { children: ReactNode; onClick: () => void }) {
  return (
    <Button type="button" variant="secondary" size="sm" onClick={onClick}>
      {children}
    </Button>
  );
}

export default RunList;
