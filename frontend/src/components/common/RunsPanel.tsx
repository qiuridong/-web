/**
 * <RunsPanel> — 执行历史(脚本详情「执行历史」标签)
 *
 * 接 useRuns(filter),桌面表格 / 手机卡片二选一渲染;点击打开 RunDetailSheet。
 */
import { useMemo, useState } from 'react';
import type { ColumnDef } from '@tanstack/react-table';
import { History, RefreshCw } from 'lucide-react';

import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';

import DataTable from '@/components/common/DataTable';
import EmptyState from '@/components/common/EmptyState';
import RunDetailSheet from '@/components/common/RunDetailSheet';
import { StatusPill } from '@/components/common/StatusIndicator';

import { useRuns, type RunListItem, type RunsFilter } from '@/api/hooks/runs';
import { useIsMobile } from '@/hooks/use-mobile';
import { formatDate, formatDuration, formatRelative } from '@/lib/format';
import { toRunState } from '@/lib/run-state';
import { displayText } from '@/lib/display-text';
import { cn } from '@/lib/utils';
import { QueryFeedback } from '@/components/common/QueryFeedback';

export interface RunsPanelProps {
  filter?: RunsFilter;
  className?: string;
}

const TRIGGER_LABEL: Record<string, string> = {
  manual: '手动',
  scheduled: '计划',
  retry: '重试',
  api: 'API',
  relay: '接力',
};

function instanceLabel(run: RunListItem): string {
  return run.instance_name ?? run.instance?.name ?? `实例 #${run.instance_id}`;
}

export function RunsPanel({ filter = {}, className }: RunsPanelProps) {
  const [selected, setSelected] = useState<number | undefined>(undefined);
  const isMobile = useIsMobile();
  const { data: runs, isLoading, isFetching, refetch, isError, error, dataUpdatedAt } = useRuns({
    page_size: 50,
    ...filter,
  });

  const columns = useMemo<ColumnDef<RunListItem>[]>(
    () => [
      {
        id: 'status',
        accessorKey: 'status',
        header: '状态',
        cell: ({ row }) => <StatusPill size="sm" state={toRunState(row.original.status, 'unknown')} />,
      },
      {
        id: 'instance',
        header: '实例',
        cell: ({ row }) => <span className="truncate text-sm font-medium">{instanceLabel(row.original)}</span>,
      },
      {
        accessorKey: 'started_at',
        header: '开始时间',
        cell: ({ getValue }) => {
          const v = getValue() as string;
          return (
            <div className="whitespace-nowrap">
              <div className="text-[13px] num">{formatDate(v, 'MM-dd HH:mm')}</div>
              <div className="text-xs text-muted-foreground">{formatRelative(v)}</div>
            </div>
          );
        },
      },
      {
        accessorKey: 'duration_ms',
        header: '耗时',
        cell: ({ getValue }) => <span className="text-[13px] num">{formatDuration((getValue() as number) ?? null)}</span>,
      },
      {
        accessorKey: 'trigger_type',
        header: '触发',
        cell: ({ getValue }) => <Badge variant="muted">{TRIGGER_LABEL[getValue() as string] ?? (getValue() as string) ?? '—'}</Badge>,
      },
      {
        accessorKey: 'result_message',
        header: '结果摘要',
        cell: ({ getValue }) => {
          const v = getValue() as string | null;
          return v ? (
            <span className="line-clamp-2 max-w-[24rem] text-[13px] text-muted-foreground" title={v}>
              {displayText(v)}
            </span>
          ) : (
            <span className="text-muted-foreground/60">—</span>
          );
        },
      },
    ],
    [],
  );

  return (
    <div className={cn('space-y-3', className)}>
      <div className="flex items-center justify-between gap-3">
        <div className="text-sm text-muted-foreground">
          {runs && runs.length > 0 ? (
            <>
              最近 <span className="font-semibold text-foreground num">{runs.length}</span> 条执行记录
            </>
          ) : (
            '尚无执行记录'
          )}
        </div>
        <Button variant="outline" size="sm" onClick={() => refetch()} disabled={isFetching}>
          <RefreshCw className={cn(isFetching && 'animate-spin')} />
          <span className="max-sm:hidden">刷新</span>
        </Button>
      </div>

      {isError && <QueryFeedback error={error} hasData={!!runs} updatedAt={dataUpdatedAt} onRetry={() => refetch()} />}
      {(!isError || !!runs) &&
        (isMobile ? (
          <ul className="grid gap-2.5">
            {(runs ?? []).map((run) => (
              <li key={run.id}>
                <button
                  type="button"
                  onClick={() => setSelected(run.id)}
                  className="panel flex w-full flex-col gap-2 p-4 text-left transition-colors active:bg-accent/60"
                >
                  <div className="flex items-center gap-2">
                    <StatusPill size="sm" state={toRunState(run.status, 'unknown')} />
                    <span className="min-w-0 flex-1 truncate text-sm font-medium">{instanceLabel(run)}</span>
                    <span className="shrink-0 text-xs text-muted-foreground num">{formatDuration(run.duration_ms ?? null)}</span>
                  </div>
                  {run.result_message ? (
                    <p className="line-clamp-2 text-[13px] text-muted-foreground">{displayText(run.result_message)}</p>
                  ) : null}
                  <p className="text-xs text-muted-foreground">
                    {TRIGGER_LABEL[run.trigger_type] ?? run.trigger_type} · {formatRelative(run.started_at)}
                  </p>
                </button>
              </li>
            ))}
            {!isLoading && (runs ?? []).length === 0 ? (
              <li className="panel">
                <EmptyState compact icon={History} title="尚无执行历史" description="实例执行后，记录会出现在这里。" />
              </li>
            ) : null}
          </ul>
        ) : (
          <DataTable<RunListItem, unknown>
            columns={columns}
            data={runs ?? []}
            loading={isLoading}
            onRowClick={(row) => setSelected(row.id)}
            empty={
              <EmptyState
                icon={History}
                title="尚无执行历史"
                description="在「实例」标签中点击「立即运行」，执行记录会出现在这里。"
              />
            }
            getRowId={(row) => String((row as RunListItem).id)}
            hideColumnVisibility
          />
        ))}

      <RunDetailSheet runId={selected} open={selected !== undefined} onOpenChange={(open) => !open && setSelected(undefined)} />
    </div>
  );
}

export default RunsPanel;
