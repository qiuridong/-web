/**
 * /scripts — 脚本列表页
 *
 * 页头(扫描 / 市场 / 添加) → 搜索 + 状态分段 + 视图切换 → 卡片网格或表格。
 * 删除走二次确认:logical 仅移除登记(下次扫描会重新发现),full 连同磁盘文件删除。
 * 货架「导入到管家」跳转 /scripts?import=<url> 时自动打开上传对话框的 URL 导入分支。
 */
import { useEffect, useMemo, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router';
import { useDebounce } from '@/hooks/useDebounce';
import {
  ExternalLink,
  Eye,
  LayoutGrid,
  Loader2,
  MoreHorizontal,
  Pause,
  PlayCircle,
  Plus,
  RefreshCw,
  ScanSearch,
  ScrollText,
  Search,
  Store,
  Table as TableIcon,
  Trash2,
  TriangleAlert,
  X,
} from 'lucide-react';
import type { ColumnDef } from '@tanstack/react-table';

import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { Badge } from '@/components/ui/badge';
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
import PageHeader from '@/components/common/PageHeader';
import { PageShell } from '@/components/layout/PageShell';
import { ScriptCard } from '@/components/common/ScriptCard';
import { EntityIcon } from '@/components/common/EntityIcon';
import { StatusDot } from '@/components/common/StatusIndicator';
import { Meter } from '@/components/common/Meter';
import UploadScriptDialog from './components/UploadScriptDialog';

import { useScriptFullDelete } from '@/api/hooks/useScriptFiles';
import {
  useDeleteScript,
  useDisableScript,
  useEnableScript,
  useScanScripts,
  useScripts,
  type ScriptListItem,
} from '@/api/hooks/scripts';
import { formatRelative } from '@/lib/format';
import { toRunState } from '@/lib/run-state';
import { cn } from '@/lib/utils';
import { QueryFeedback } from '@/components/common/QueryFeedback';

type ViewMode = 'card' | 'table';
type EnabledFilter = 'all' | 'enabled' | 'disabled';

const ENABLED_OPTIONS: { value: EnabledFilter; label: string }[] = [
  { value: 'all', label: '全部' },
  { value: 'enabled', label: '已启用' },
  { value: 'disabled', label: '已禁用' },
];

export function ScriptList() {
  const navigate = useNavigate();

  const [searchRaw, setSearchRaw] = useState('');
  const search = useDebounce(searchRaw, 250);
  const [enabledFilter, setEnabledFilter] = useState<EnabledFilter>('all');
  const [view, setView] = useState<ViewMode>('card');

  const filter = useMemo(
    () => ({
      ...(enabledFilter === 'enabled' ? { enabled: true } : enabledFilter === 'disabled' ? { enabled: false } : {}),
      ...(search ? { search } : {}),
    }),
    [enabledFilter, search],
  );
  const { data: scripts, isLoading, isFetching, refetch, isError, error, dataUpdatedAt } = useScripts(filter);

  const scan = useScanScripts();
  const enable = useEnableScript();
  const disable = useDisableScript();
  const remove = useDeleteScript();
  const removeFull = useScriptFullDelete();

  // mode='logical' → 仅删 DB 登记(下次 scan 又会发现);mode='full' → 连同磁盘文件删除
  const [deleteTarget, setDeleteTarget] = useState<{ script: ScriptListItem; mode: 'logical' | 'full' } | null>(null);
  const deleting = remove.isPending || removeFull.isPending;

  const [uploadOpen, setUploadOpen] = useState(false);

  // 货架对接:?import=<bundle url> → 自动打开上传 Dialog 的「从 URL 导入」并预填
  const [searchParams, setSearchParams] = useSearchParams();
  const [importUrl, setImportUrl] = useState<string | null>(null);
  useEffect(() => {
    const imp = searchParams.get('import');
    if (imp) {
      setImportUrl(imp);
      setUploadOpen(true);
      // 消费后清掉 query,避免刷新/返回再次触发
      const next = new URLSearchParams(searchParams);
      next.delete('import');
      setSearchParams(next, { replace: true });
    }
  }, [searchParams, setSearchParams]);

  const isEmpty = !isLoading && (!scripts || scripts.length === 0);
  const showFiltered = enabledFilter !== 'all' || !!search;
  const enabledCount = scripts?.filter((s) => s.enabled).length ?? 0;

  const columns = useMemo<ColumnDef<ScriptListItem>[]>(
    () => [
      {
        id: 'name',
        accessorKey: 'name',
        header: '脚本',
        enableSorting: true,
        cell: ({ row }) => {
          const s = row.original;
          return (
            <div className="flex min-w-0 items-center gap-3">
              <EntityIcon size="sm" seed={s.slug} name={s.name} svg={s.icon_svg} />
              <div className="min-w-0">
                <div className="truncate text-sm font-medium text-foreground">{s.name}</div>
                <div className="truncate font-mono text-xs text-muted-foreground">
                  {s.slug} · v{s.version}
                </div>
              </div>
            </div>
          );
        },
      },
      {
        accessorKey: 'instance_count',
        header: '实例',
        enableSorting: true,
        cell: ({ row }) => {
          const c = row.original.instance_count ?? 0;
          const e = row.original.instance_enabled_count ?? 0;
          return (
            <span className="text-sm num">
              {c}
              {c !== e ? <span className="ml-1 text-xs text-muted-foreground">（{e} 启用）</span> : null}
            </span>
          );
        },
      },
      {
        id: 'rate',
        header: '近 7 天成功率',
        enableSorting: false,
        cell: ({ row }) => {
          const rate = row.original.success_rate_7d;
          return (
            <div className="flex w-36 items-center gap-2">
              <Meter
                size="sm"
                label={`${row.original.name} 近 7 天成功率`}
                value={rate === null || rate === undefined ? null : rate * 100}
                tone={rate !== null && rate !== undefined && rate < 0.8 ? 'warning' : 'success'}
              />
              <span className="w-10 shrink-0 text-right text-xs num text-muted-foreground">
                {rate === null || rate === undefined ? '暂无' : `${Math.round(rate * 100)}%`}
              </span>
            </div>
          );
        },
      },
      {
        accessorKey: 'last_run_status',
        header: '上次执行',
        enableSorting: false,
        cell: ({ row }) => (
          <div className="flex items-center gap-2 whitespace-nowrap">
            <StatusDot state={toRunState(row.original.last_run_status)} />
            <span className="text-xs text-muted-foreground">
              {row.original.last_run_at ? formatRelative(row.original.last_run_at) : ''}
            </span>
          </div>
        ),
      },
      {
        accessorKey: 'default_cron',
        header: '默认计划',
        enableSorting: false,
        cell: ({ getValue }) => (
          <code className="rounded-md bg-muted px-1.5 py-0.5 font-mono text-xs text-muted-foreground">
            {(getValue() as string) ?? '—'}
          </code>
        ),
      },
      {
        accessorKey: 'enabled',
        header: '状态',
        enableSorting: true,
        cell: ({ getValue }) =>
          (getValue() as boolean) ? <Badge variant="success">启用</Badge> : <Badge variant="muted">禁用</Badge>,
      },
      {
        id: 'actions',
        header: '',
        enableHiding: false,
        cell: ({ row }) => {
          const s = row.original;
          return (
            <div className="flex justify-end">
              <ScriptRowMenu
                script={s}
                onView={() => navigate(`/scripts/${s.slug}`)}
                onToggle={() => {
                  if (s.enabled) disable.mutate(s.slug);
                  else enable.mutate(s.slug);
                }}
                onDelete={(mode) => setDeleteTarget({ script: s, mode })}
              />
            </div>
          );
        },
      },
    ],
    [navigate, enable, disable],
  );

  return (
    <PageShell>
      <PageHeader
        title="脚本"
        icon={ScrollText}
        description={
          scripts && scripts.length > 0
            ? `已发现 ${scripts.length} 个脚本，其中 ${enabledCount} 个已启用。每个脚本可以创建多个实例分别签到。`
            : '把签到脚本放进 scripts/ 目录或从脚本市场导入，然后扫描发现它们。'
        }
        actions={
          <>
            <Button variant="ghost" size="icon" onClick={() => refetch()} disabled={isFetching} aria-label="刷新列表">
              <RefreshCw className={cn(isFetching && 'animate-spin')} />
            </Button>
            <Button variant="outline" onClick={() => scan.mutate()} disabled={scan.isPending}>
              {scan.isPending ? <Loader2 className="animate-spin" /> : <ScanSearch />}
              重新扫描
            </Button>
            <Button variant="outline" onClick={() => navigate('/scripts/marketplace')}>
              <Store />
              脚本市场
            </Button>
            <Button onClick={() => setUploadOpen(true)}>
              <Plus />
              添加脚本
            </Button>
          </>
        }
      />

      <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
        <div className="relative w-full sm:max-w-xs">
          <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
          <Input
            value={searchRaw}
            onChange={(e) => setSearchRaw(e.target.value)}
            placeholder="搜索名称、标识或描述"
            aria-label="搜索脚本"
            className="pl-9 pr-9"
          />
          {searchRaw ? (
            <button
              type="button"
              onClick={() => setSearchRaw('')}
              className="absolute right-1.5 top-1/2 grid size-7 -translate-y-1/2 place-items-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground"
              aria-label="清空搜索"
            >
              <X size={14} />
            </button>
          ) : null}
        </div>
        <div className="flex items-center justify-between gap-2 sm:flex-1">
          <div className="flex gap-1.5" role="group" aria-label="脚本状态筛选">
            {ENABLED_OPTIONS.map((option) => (
              <button
                key={option.value}
                type="button"
                aria-pressed={enabledFilter === option.value}
                onClick={() => setEnabledFilter(option.value)}
                className={cn(
                  'h-9 rounded-full border px-3.5 text-[13px] font-medium transition-colors',
                  enabledFilter === option.value
                    ? 'border-primary/30 bg-primary text-primary-foreground shadow-sm'
                    : 'border-border bg-card text-muted-foreground hover:text-foreground',
                )}
              >
                {option.label}
              </button>
            ))}
          </div>
          <Tabs value={view} onValueChange={(v) => setView(v as ViewMode)}>
            <TabsList>
              <TabsTrigger value="card" aria-label="卡片视图">
                <LayoutGrid />
                <span className="max-sm:hidden">卡片</span>
              </TabsTrigger>
              <TabsTrigger value="table" aria-label="表格视图">
                <TableIcon />
                <span className="max-sm:hidden">表格</span>
              </TabsTrigger>
            </TabsList>
          </Tabs>
        </div>
      </div>

      {isError && (
        <QueryFeedback error={error} hasData={!!scripts} updatedAt={dataUpdatedAt} onRetry={() => refetch()} fetching={isFetching} />
      )}
      {isError && !scripts ? null : isEmpty && !showFiltered ? (
        <div className="panel">
          <EmptyState
            icon={ScrollText}
            title="还没有脚本"
            description="在 scripts/ 目录放入 manifest.yaml 与 main.py，或从脚本市场一键导入。"
            action={
              <>
                <Button onClick={() => scan.mutate()} disabled={scan.isPending}>
                  {scan.isPending ? <Loader2 className="animate-spin" /> : <ScanSearch />}
                  立即扫描
                </Button>
                <Button variant="outline" onClick={() => navigate('/scripts/marketplace')}>
                  <Store />
                  浏览脚本市场
                </Button>
              </>
            }
          />
        </div>
      ) : isEmpty && showFiltered ? (
        <div className="panel">
          <EmptyState
            icon={Search}
            title="没有匹配的脚本"
            description="尝试清空搜索或调整状态筛选。"
            action={
              <Button
                variant="outline"
                onClick={() => {
                  setSearchRaw('');
                  setEnabledFilter('all');
                }}
              >
                清空筛选
              </Button>
            }
          />
        </div>
      ) : view === 'card' ? (
        isLoading ? (
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
            {Array.from({ length: 6 }).map((_, i) => (
              <div key={`sk-${i}`} className="panel h-[300px] skeleton-shimmer" />
            ))}
          </div>
        ) : (
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
            {(scripts ?? []).map((s) => (
              <ScriptCard
                key={s.slug}
                script={s}
                onClick={(slug) => navigate(`/scripts/${slug}`)}
                onTrigger={(slug) => navigate(`/scripts/${slug}?tab=instances`)}
                onConfigure={(slug) => navigate(`/scripts/${slug}`)}
                onDelete={(mode) => setDeleteTarget({ script: s, mode })}
              />
            ))}
          </div>
        )
      ) : (
        <DataTable<ScriptListItem, unknown>
          columns={columns}
          data={scripts ?? []}
          loading={isLoading}
          onRowClick={(row) => navigate(`/scripts/${row.slug}`)}
          hideColumnVisibility
          empty={<EmptyState icon={ScrollText} title="没有匹配的脚本" description="尝试清空筛选或扫描" />}
        />
      )}

      <AlertDialog
        open={!!deleteTarget}
        onOpenChange={(open) => {
          if (!open) setDeleteTarget(null);
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle className="flex items-center gap-2.5">
              <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-danger/10 text-danger">
                <TriangleAlert className="size-[18px]" aria-hidden />
              </span>
              {deleteTarget?.mode === 'full'
                ? `彻底删除「${deleteTarget?.script.name}」？`
                : `从登记中移除「${deleteTarget?.script.name}」？`}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {deleteTarget?.mode === 'full' ? (
                <>
                  将级联删除此脚本下的所有实例与运行记录，
                  <strong className="text-foreground">并永久删除磁盘文件</strong>（
                  <code className="font-mono text-xs">scripts/{deleteTarget?.script.slug}/</code>
                  ）。<strong className="text-danger">此操作不可恢复。</strong>
                </>
              ) : (
                <>
                  将级联删除此脚本下的所有实例与运行记录，
                  <strong className="text-foreground">磁盘文件保留</strong>，下次扫描仍可重新发现（适合临时下架）。
                </>
              )}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={deleting}>取消</AlertDialogCancel>
            <AlertDialogAction
              className="bg-danger text-danger-foreground hover:bg-danger/90"
              disabled={deleting}
              onClick={(e) => {
                e.preventDefault();
                if (!deleteTarget) return;
                const slug = deleteTarget.script.slug;
                const mutation = deleteTarget.mode === 'full' ? removeFull : remove;
                mutation.mutate(slug, { onSuccess: () => setDeleteTarget(null) });
              }}
            >
              {deleting ? <Loader2 className="animate-spin" /> : <Trash2 />}
              {deleteTarget?.mode === 'full' ? '彻底删除' : '确认移除'}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <UploadScriptDialog
        open={uploadOpen}
        onOpenChange={(o) => {
          setUploadOpen(o);
          if (!o) setImportUrl(null);
        }}
        importUrl={importUrl ?? undefined}
      />
    </PageShell>
  );
}

interface ScriptRowMenuProps {
  script: ScriptListItem;
  onView: () => void;
  onToggle: () => void;
  /** 'logical' = 软删(仅 DB);'full' = 硬删(DB + 磁盘文件,不可恢复) */
  onDelete: (mode: 'logical' | 'full') => void;
}

function ScriptRowMenu({ script, onView, onToggle, onDelete }: ScriptRowMenuProps) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="icon-sm" aria-label="操作" onClick={(e) => e.stopPropagation()}>
          <MoreHorizontal />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-52" onClick={(e) => e.stopPropagation()}>
        <DropdownMenuLabel>脚本操作</DropdownMenuLabel>
        <DropdownMenuSeparator />
        <DropdownMenuItem
          onClick={(e) => {
            e.stopPropagation();
            onView();
          }}
        >
          <Eye />
          查看详情
        </DropdownMenuItem>
        <DropdownMenuItem
          onClick={(e) => {
            e.stopPropagation();
            onToggle();
          }}
        >
          {script.enabled ? <Pause /> : <PlayCircle />}
          {script.enabled ? '禁用' : '启用'}
        </DropdownMenuItem>
        {script.homepage ? (
          <DropdownMenuItem
            onClick={(e) => {
              e.stopPropagation();
              window.open(script.homepage!, '_blank', 'noopener,noreferrer');
            }}
          >
            <ExternalLink />
            打开主页
          </DropdownMenuItem>
        ) : null}
        <DropdownMenuSeparator />
        <DropdownMenuItem
          className="text-danger focus:text-danger [&_svg]:!text-danger"
          onClick={(e) => {
            e.stopPropagation();
            onDelete('logical');
          }}
        >
          <Trash2 />
          移除登记（保留文件）
        </DropdownMenuItem>
        <DropdownMenuItem
          className="text-danger focus:text-danger [&_svg]:!text-danger"
          onClick={(e) => {
            e.stopPropagation();
            onDelete('full');
          }}
        >
          <Trash2 />
          彻底删除（含磁盘文件）
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export default ScriptList;
