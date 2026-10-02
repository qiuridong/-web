/**
 * /instances — 全局实例列表(跨脚本)
 *
 * 桌面:表格(实例 / 最近执行条 / 调度 / 成功次数 / 状态 / 操作);手机:同一份数据的实例卡片。
 * 两种形态由媒体查询二选一渲染,不会同时出现在 DOM 里(测试与读屏都只看到一份)。
 * 点行 → /scripts/:slug/instances/:id(重定向到脚本详情并打开该实例)。
 */
import { useCallback, useMemo, useState } from 'react';
import { useNavigate } from 'react-router';
import {
  Boxes,
  CalendarClock,
  Loader2,
  MoreHorizontal,
  Pause,
  Play,
  PlayCircle,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  Settings2,
  Trash2,
  TriangleAlert,
  X,
} from 'lucide-react';
import type { ColumnDef } from '@tanstack/react-table';

import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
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

import DataTable from '@/components/common/DataTable';
import EmptyState from '@/components/common/EmptyState';
import InstanceFormSheet from '@/components/common/InstanceFormSheet';
import PageHeader from '@/components/common/PageHeader';
import { PageShell } from '@/components/layout/PageShell';
import { FilterRail } from '@/components/common/FilterRail';
import { StatusDot } from '@/components/common/StatusIndicator';
import { EntityIcon } from '@/components/common/EntityIcon';
import { RunStrip } from '@/components/common/RunStrip';
import { InstanceCard } from '@/components/common/InstanceCard';

import {
  useDeleteInstance,
  useDisableInstance,
  useEnableInstance,
  useInstances,
  usePauseInstance,
  useResumeInstance,
  useTriggerInstance,
  type InstanceListItem,
} from '@/api/hooks/instances';
import { useScript, useScripts } from '@/api/hooks/scripts';
import { useDebounce } from '@/hooks/useDebounce';
import { useIsMobile } from '@/hooks/use-mobile';
import { cn } from '@/lib/utils';
import { useNodeScope } from '@/hooks/use-node-scope';
import { NodeScopeBanner } from '@/components/common/NodeScopeBanner';
import { QueryFeedback } from '@/components/common/QueryFeedback';
import { useClock } from '@/hooks/use-clock';
import { instanceSchedule, isInstancePaused } from '@/lib/instance-state';
import { toRunState } from '@/lib/run-state';

type EnabledFilter = 'all' | 'enabled' | 'disabled' | 'paused';

const ENABLED_OPTIONS: { value: EnabledFilter; label: string }[] = [
  { value: 'all', label: '全部' },
  { value: 'enabled', label: '已启用' },
  { value: 'paused', label: '暂停中' },
  { value: 'disabled', label: '已禁用' },
];

function getInstanceSlug(inst: InstanceListItem): string {
  return inst.script?.slug ?? inst.script_slug ?? '';
}

export function InstanceList() {
  const now = useClock();
  const navigate = useNavigate();
  const isMobile = useIsMobile();
  const { nodeId, clearNodeScope } = useNodeScope();

  const [searchRaw, setSearchRaw] = useState('');
  const search = useDebounce(searchRaw, 250);
  const [scriptFilter, setScriptFilter] = useState<string>('__all__');
  const [enabledFilter, setEnabledFilter] = useState<EnabledFilter>('all');

  const filterArg = useMemo(
    () => ({
      ...(nodeId !== undefined ? { node_id: nodeId } : {}),
      ...(scriptFilter !== '__all__' ? { script_slug: scriptFilter } : {}),
      ...(enabledFilter === 'enabled' ? { enabled: true } : {}),
      ...(enabledFilter === 'disabled' ? { enabled: false } : {}),
    }),
    [scriptFilter, enabledFilter, nodeId],
  );

  const { data: rawInstances, isLoading, isFetching, refetch, isError, error, dataUpdatedAt } = useInstances(filterArg);
  const { data: scripts } = useScripts();
  const scriptMeta = useMemo(
    () => new Map((scripts ?? []).map((s) => [s.slug, { slug: s.slug, name: s.name, icon_svg: s.icon_svg }])),
    [scripts],
  );

  // 客户端 name 模糊 + paused 过滤(后端 enabled=true 仍包含 paused)
  const instances = useMemo(() => {
    let out = rawInstances ?? [];
    if (enabledFilter === 'paused') out = out.filter((instance) => isInstancePaused(instance, now));
    if (search && search.trim()) {
      const q = search.trim().toLowerCase();
      out = out.filter(
        (i) =>
          i.name.toLowerCase().includes(q) ||
          getInstanceSlug(i).toLowerCase().includes(q) ||
          (i.description ?? '').toLowerCase().includes(q),
      );
    }
    return out;
  }, [rawInstances, search, enabledFilter, now]);

  const total = rawInstances?.length ?? 0;
  const enabledCount = (rawInstances ?? []).filter((i) => i.enabled).length;
  const pausedCount = (rawInstances ?? []).filter((instance) => isInstancePaused(instance, now)).length;

  const enable = useEnableInstance();
  const disable = useDisableInstance();
  const pause = usePauseInstance();
  const resume = useResumeInstance();
  const trigger = useTriggerInstance();
  const remove = useDeleteInstance();

  const [sheetOpen, setSheetOpen] = useState(false);
  const [createScriptSlug, setCreateScriptSlug] = useState<string | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<InstanceListItem | null>(null);
  const [pauseTarget, setPauseTarget] = useState<InstanceListItem | null>(null);
  // 新建实例:已筛选脚本则直接打开表单,否则先选脚本
  const [pickScriptOpen, setPickScriptOpen] = useState(false);
  const { data: createScript } = useScript(createScriptSlug ?? undefined);

  function openCreate() {
    if (scriptFilter !== '__all__') {
      setCreateScriptSlug(scriptFilter);
      setSheetOpen(true);
    } else {
      setPickScriptOpen(true);
    }
  }

  function handleSheetChange(open: boolean) {
    setSheetOpen(open);
    if (!open) setCreateScriptSlug(null);
  }

  async function handlePauseConfirm() {
    if (!pauseTarget) return;
    const until = new Date(Date.now() + 60 * 60 * 1000).toISOString();
    await pause.mutateAsync({ id: pauseTarget.id, payload: { until }, scriptSlug: getInstanceSlug(pauseTarget) });
    setPauseTarget(null);
  }

  const toggle = useCallback(
    (inst: InstanceListItem) => {
      const scriptSlug = getInstanceSlug(inst);
      if (inst.enabled) disable.mutate({ id: inst.id, scriptSlug });
      else enable.mutate({ id: inst.id, scriptSlug });
    },
    [disable, enable],
  );

  const columns = useMemo<ColumnDef<InstanceListItem>[]>(
    () => [
      {
        id: 'name',
        accessorKey: 'name',
        header: '实例',
        enableSorting: true,
        cell: ({ row }) => {
          const inst = row.original;
          const slug = getInstanceSlug(inst);
          const meta = scriptMeta.get(slug);
          return (
            <div className="flex min-w-0 max-w-[20rem] items-center gap-3">
              <EntityIcon size="sm" seed={slug} name={meta?.name ?? inst.script?.name ?? slug} svg={meta?.icon_svg} />
              <div className="min-w-0">
                <div className="truncate text-sm font-medium text-foreground">{inst.name}</div>
                <div className="truncate text-xs text-muted-foreground">{inst.script?.name ?? slug ?? '—'}</div>
              </div>
            </div>
          );
        },
      },
      {
        id: 'last_run',
        header: '最近执行',
        enableSorting: false,
        cell: ({ row }) => (
          <div className="flex flex-col gap-1.5">
            <StatusDot state={toRunState(row.original.last_run_status)} />
            <RunStrip size="sm" runs={row.original.recent_runs ?? []} />
          </div>
        ),
      },
      {
        id: 'schedule',
        header: '调度',
        enableSorting: false,
        cell: ({ row }) => {
          const schedule = instanceSchedule(row.original, now);
          return (
            <div className="min-w-0 max-w-[15rem]">
              <span className="block truncate text-[13px] text-foreground" title={schedule.title}>
                {schedule.text}
              </span>
              {row.original.cron_expr ? (
                <code className="mt-1 inline-block font-mono text-xs text-muted-foreground">{row.original.cron_expr}</code>
              ) : null}
            </div>
          );
        },
      },
      {
        id: 'totals',
        header: '成功 / 执行',
        enableSorting: false,
        cell: ({ row }) => {
          const r = row.original;
          const rate = r.total_runs ? (r.total_successes / r.total_runs) * 100 : null;
          return (
            <div className="text-[13px] num">
              <span className="font-semibold text-success">{r.total_successes ?? 0}</span>
              <span className="mx-0.5 text-muted-foreground/60">/</span>
              <span>{r.total_runs ?? 0}</span>
              {rate !== null ? <span className="ml-1.5 text-xs text-muted-foreground">{rate.toFixed(0)}%</span> : null}
            </div>
          );
        },
      },
      {
        id: 'status',
        header: '状态',
        enableSorting: false,
        cell: ({ row }) => {
          const r = row.original;
          if ((r.enabled || r.relay_active) && isInstancePaused(r, now)) {
            return (
              <Badge variant="warning">
                <Pause />
                暂停中
              </Badge>
            );
          }
          if (r.relay_active) return <Badge variant="warning">代班中</Badge>;
          return r.enabled ? <Badge variant="success">启用</Badge> : <Badge variant="muted">禁用</Badge>;
        },
      },
      {
        id: 'actions',
        header: '',
        enableHiding: false,
        cell: ({ row }) => {
          const inst = row.original;
          const slug = getInstanceSlug(inst);
          const paused = isInstancePaused(inst, now);
          return (
            <div className="flex items-center justify-end gap-1">
              <Button
                variant="ghost"
                size="icon-sm"
                aria-label={`立即运行 ${inst.name}`}
                title="立即运行"
                disabled={trigger.isPending}
                onClick={(e) => {
                  e.stopPropagation();
                  trigger.mutate({ id: inst.id, scriptSlug: slug });
                }}
              >
                {trigger.isPending ? <Loader2 className="animate-spin" /> : <Play />}
              </Button>
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button variant="ghost" size="icon-sm" aria-label="操作" onClick={(e) => e.stopPropagation()}>
                    <MoreHorizontal />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end" className="w-44" onClick={(e) => e.stopPropagation()}>
                  <DropdownMenuLabel>实例操作</DropdownMenuLabel>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem onClick={() => navigate(`/scripts/${slug}/instances/${inst.id}`)}>
                    <Settings2 />
                    查看与编辑
                  </DropdownMenuItem>
                  <DropdownMenuItem onClick={() => toggle(inst)}>
                    {inst.enabled ? <Pause /> : <PlayCircle />}
                    {inst.enabled ? '禁用' : '启用'}
                  </DropdownMenuItem>
                  {paused ? (
                    <DropdownMenuItem onClick={() => resume.mutate({ id: inst.id, scriptSlug: slug })}>
                      <RotateCcw />
                      立即恢复
                    </DropdownMenuItem>
                  ) : (
                    <DropdownMenuItem onClick={() => setPauseTarget(inst)}>
                      <Pause />
                      暂停 1 小时
                    </DropdownMenuItem>
                  )}
                  <DropdownMenuSeparator />
                  <DropdownMenuItem
                    className="text-danger focus:text-danger [&_svg]:!text-danger"
                    onClick={() => setDeleteTarget(inst)}
                  >
                    <Trash2 />
                    删除实例
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            </div>
          );
        },
      },
    ],
    [navigate, resume, trigger, now, scriptMeta, toggle],
  );

  const description = !rawInstances
    ? isError
      ? '实例数量暂时不可用。'
      : '正在读取实例…'
    : total > 0
      ? `共 ${total} 个实例 · 启用 ${enabledCount} 个${pausedCount > 0 ? ` · 暂停 ${pausedCount} 个` : ''}`
      : '尚未创建任何实例，先去脚本页选一个脚本。';
  const hasFilter = nodeId !== undefined || scriptFilter !== '__all__' || enabledFilter !== 'all' || !!search;

  function clearFilters() {
    setSearchRaw('');
    setScriptFilter('__all__');
    setEnabledFilter('all');
    clearNodeScope();
  }

  return (
    <PageShell>
      <PageHeader
        title="实例"
        icon={Boxes}
        description={description}
        actions={
          <>
            <Button variant="outline" onClick={() => refetch()} disabled={isFetching}>
              <RefreshCw className={cn(isFetching && 'animate-spin')} />
              刷新
            </Button>
            <Button onClick={openCreate}>
              <Plus />
              新建实例
            </Button>
          </>
        }
      />

      <NodeScopeBanner nodeId={nodeId} onClear={clearNodeScope} />
      {isError && (
        <QueryFeedback error={error} hasData={!!rawInstances} updatedAt={dataUpdatedAt} fetching={isFetching} onRetry={() => refetch()} />
      )}

      <div className="flex flex-col gap-3 lg:flex-row lg:items-center">
        <div className="relative w-full lg:max-w-xs">
          <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
          <Input
            value={searchRaw}
            onChange={(e) => setSearchRaw(e.target.value)}
            placeholder="搜索实例名、脚本或备注"
            aria-label="搜索实例"
            className="pl-9"
          />
        </div>
        <FilterRail label="实例筛选" className="lg:flex-1">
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
          {ENABLED_OPTIONS.map((option) => (
            <FilterRail.Item key={option.value}>
              <button
                type="button"
                aria-pressed={enabledFilter === option.value}
                onClick={() => setEnabledFilter(option.value)}
                className={cn(
                  'h-10 rounded-full border px-3.5 text-[13px] font-medium transition-colors sm:h-9',
                  enabledFilter === option.value
                    ? 'border-primary/30 bg-primary text-primary-foreground shadow-sm'
                    : 'border-border bg-card text-muted-foreground hover:text-foreground',
                )}
              >
                {option.label}
              </button>
            </FilterRail.Item>
          ))}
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

      {isError && !rawInstances ? null : !isLoading && instances.length === 0 && !hasFilter ? (
        <div className="panel">
          <EmptyState
            icon={Boxes}
            title="尚未创建实例"
            description="实例是脚本的具体配置（账号 / Cookie / 计划 / 超时）。先选一个脚本，再为它创建实例。"
            action={
              <Button onClick={() => navigate('/scripts')}>
                <Boxes />
                去脚本页
              </Button>
            }
          />
        </div>
      ) : !isLoading && instances.length === 0 && hasFilter ? (
        <div className="panel">
          <EmptyState
            icon={Search}
            title="没有匹配的实例"
            description="尝试清空搜索或调整筛选。"
            action={
              <Button variant="outline" onClick={clearFilters}>
                清空筛选
              </Button>
            }
          />
        </div>
      ) : isMobile ? (
        <div className="grid gap-3">
          {isLoading
            ? [0, 1, 2].map((i) => <div key={i} className="panel h-[210px] skeleton-shimmer" />)
            : instances.map((inst) => {
                const slug = getInstanceSlug(inst);
                const meta = scriptMeta.get(slug) ?? { slug, name: inst.script?.name ?? slug };
                return (
                  <InstanceCard
                    key={inst.id}
                    instance={inst}
                    now={now}
                    script={meta}
                    onOpen={() => navigate(`/scripts/${slug}/instances/${inst.id}`)}
                    onEdit={() => navigate(`/scripts/${slug}/instances/${inst.id}`)}
                    onTrigger={() => trigger.mutate({ id: inst.id, scriptSlug: slug })}
                    onToggle={() => toggle(inst)}
                    onPause={() => setPauseTarget(inst)}
                    onResume={() => resume.mutate({ id: inst.id, scriptSlug: slug })}
                    onDelete={() => setDeleteTarget(inst)}
                    triggerPending={trigger.isPending}
                  />
                );
              })}
        </div>
      ) : (
        <DataTable<InstanceListItem, unknown>
          columns={columns}
          data={instances}
          loading={isLoading}
          onRowClick={(row) => navigate(`/scripts/${getInstanceSlug(row)}/instances/${row.id}`)}
          getRowId={(row) => String((row as InstanceListItem).id)}
          hideColumnVisibility
          empty={<EmptyState icon={Boxes} title="尚未创建实例" description="点击右上角「新建实例」开始，或先去脚本页。" />}
        />
      )}

      <AlertDialog open={pickScriptOpen} onOpenChange={setPickScriptOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle className="flex items-center gap-2.5">
              <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-primary/10 text-primary">
                <Plus className="size-[18px]" aria-hidden />
              </span>
              为哪个脚本新建实例？
            </AlertDialogTitle>
            <AlertDialogDescription>实例承载具体的账号、Cookie 与执行计划，需要先选择所属脚本。</AlertDialogDescription>
          </AlertDialogHeader>
          <div className="grid max-h-[50vh] gap-2 overflow-y-auto">
            {(scripts ?? []).map((s) => (
              <button
                key={s.slug}
                type="button"
                onClick={() => setCreateScriptSlug(s.slug)}
                aria-pressed={createScriptSlug === s.slug}
                className={cn(
                  'flex items-center gap-3 rounded-xl border px-3 py-2.5 text-left transition-colors',
                  createScriptSlug === s.slug ? 'border-primary bg-primary/8 ring-2 ring-primary/20' : 'border-border hover:bg-accent',
                )}
              >
                <EntityIcon size="sm" seed={s.slug} name={s.name} svg={s.icon_svg} />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm font-medium">{s.name}</span>
                  <span className="block truncate font-mono text-xs text-muted-foreground">{s.slug}</span>
                </span>
                <span className="text-xs text-muted-foreground num">{s.instance_count} 个实例</span>
              </button>
            ))}
          </div>
          <AlertDialogFooter>
            <AlertDialogCancel onClick={() => setCreateScriptSlug(null)}>取消</AlertDialogCancel>
            <AlertDialogAction
              disabled={!createScriptSlug}
              onClick={(e) => {
                e.preventDefault();
                if (!createScriptSlug) return;
                setPickScriptOpen(false);
                setSheetOpen(true);
              }}
            >
              下一步
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {/* 仅在脚本详情加载完成后挂载,避免 fields_schema 缺失 */}
      {sheetOpen && createScript ? (
        <InstanceFormSheet open={sheetOpen} onOpenChange={handleSheetChange} mode="create" script={createScript} />
      ) : null}

      <AlertDialog
        open={!!deleteTarget}
        onOpenChange={(o) => {
          if (!o) setDeleteTarget(null);
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle className="flex items-center gap-2.5">
              <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-danger/10 text-danger">
                <TriangleAlert className="size-[18px]" aria-hidden />
              </span>
              确认删除实例「{deleteTarget?.name}」？
            </AlertDialogTitle>
            <AlertDialogDescription>
              <strong className="text-foreground">将级联删除该实例的所有执行记录</strong>，操作不可恢复。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={remove.isPending}>取消</AlertDialogCancel>
            <AlertDialogAction
              className="bg-danger text-danger-foreground hover:bg-danger/90"
              disabled={remove.isPending}
              onClick={(e) => {
                e.preventDefault();
                if (!deleteTarget) return;
                remove.mutate(
                  { id: deleteTarget.id, scriptSlug: getInstanceSlug(deleteTarget) },
                  { onSuccess: () => setDeleteTarget(null) },
                );
              }}
            >
              {remove.isPending ? <Loader2 className="animate-spin" /> : <Trash2 />}
              确认删除
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <AlertDialog
        open={!!pauseTarget}
        onOpenChange={(o) => {
          if (!o) setPauseTarget(null);
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle className="flex items-center gap-2.5">
              <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-warning/12 text-warning">
                <CalendarClock className="size-[18px]" aria-hidden />
              </span>
              暂停实例「{pauseTarget?.name}」？
            </AlertDialogTitle>
            <AlertDialogDescription>将临时暂停调度，1 小时后自动恢复，期间不会触发计划任务。</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>取消</AlertDialogCancel>
            <AlertDialogAction
              onClick={(e) => {
                e.preventDefault();
                void handlePauseConfirm();
              }}
            >
              确认暂停
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </PageShell>
  );
}

export default InstanceList;
