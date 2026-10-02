import { Server, ServerOff, TriangleAlert } from 'lucide-react';
import type { NodeMonitorItem } from '@/api/hooks/nodes';
import { cn } from '@/lib/utils';
import {
  CONNECTION_LABEL,
  connectionState,
  finite,
  metricState,
  METRIC_LABEL,
  percent,
  type ConnectionState,
} from './model';

const CONNECTION_TONE: Record<ConnectionState, string> = {
  online: 'bg-success/12 text-success',
  offline: 'bg-danger/12 text-danger',
  disabled: 'bg-muted text-muted-foreground',
  pending: 'bg-warning/14 text-warning',
};

/** 卡片里的迷你占用条只做视觉概览(aria-hidden);可读数值在按钮文字与右侧读数区里。 */
function MiniUsage({ label, value, stale }: { label: string; value: number | null; stale: boolean }) {
  const tone = value === null ? '' : stale ? 'bg-muted-foreground/45' : value >= 90 ? 'bg-danger' : value >= 75 ? 'bg-warning' : 'bg-primary';
  return (
    <div className="min-w-0">
      <div className="flex items-baseline justify-between gap-1 text-[11.5px]">
        <span className="text-muted-foreground">{label}</span>
        <span className={cn('font-semibold num', stale && 'text-muted-foreground')}>{value === null ? '—' : `${Math.round(value)}%`}</span>
      </div>
      <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-muted" aria-hidden>
        {value !== null ? <div className={cn('h-full rounded-full', tone)} style={{ width: `${Math.min(100, value)}%` }} /> : null}
      </div>
    </div>
  );
}

export function NodeFleet({
  nodes,
  allNodes,
  selectedId,
  onSelect,
  now,
  staleAfter,
}: {
  nodes: NodeMonitorItem[];
  allNodes: NodeMonitorItem[];
  selectedId: number;
  onSelect: (id: number) => void;
  now: number;
  staleAfter: number;
}) {
  return (
    <div className="grid gap-3 empty:hidden sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4" role="group" aria-label="选择观测节点">
      {nodes.map((node) => {
        const connection = connectionState(node);
        const metric = metricState(node, now, staleAfter);
        const stale = metric !== 'fresh';
        const l = node.latest;
        const alerts = node.active_alerts?.length ?? 0;
        const selected = node.id === selectedId;
        const Icon = connection === 'offline' ? ServerOff : Server;
        return (
          <button
            key={node.id}
            type="button"
            onClick={() => onSelect(node.id)}
            aria-pressed={selected}
            className={cn(
              'panel flex min-w-0 flex-col gap-3 p-4 text-left transition-[box-shadow,border-color,transform] duration-200 hover:-translate-y-0.5 hover:shadow-md',
              selected ? 'border-primary/50 ring-2 ring-primary/25' : 'hover:border-primary/25',
              !node.enabled && 'bg-surface-2/60',
            )}
          >
            <div className="flex items-start gap-3">
              <span
                className={cn(
                  'grid size-10 shrink-0 place-items-center rounded-xl',
                  selected ? 'bg-primary text-primary-foreground' : 'bg-primary/10 text-primary',
                  connection === 'offline' && !selected && 'bg-danger/10 text-danger',
                )}
              >
                <Icon size={19} aria-hidden />
              </span>
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm font-semibold">{node.name || node.slug}</span>
                <span className="block truncate text-xs text-muted-foreground">
                  {node.is_local ? '本地采集' : node.hostname || node.slug}
                </span>
              </span>
              <span className={cn('shrink-0 rounded-full px-2 py-0.5 text-xs font-medium', CONNECTION_TONE[connection])}>
                {CONNECTION_LABEL[connection]}
              </span>
            </div>
            <div className="grid grid-cols-3 gap-3">
              <MiniUsage label="CPU" value={finite(l?.cpu_percent)} stale={stale} />
              <MiniUsage label="内存" value={percent(l?.mem_used, l?.mem_total)} stale={stale} />
              <MiniUsage label="磁盘" value={percent(l?.disk_used, l?.disk_total)} stale={stale} />
            </div>
            <div className="flex items-center gap-2 text-xs">
              <span className={cn(stale ? 'text-warning' : 'text-muted-foreground')}>{METRIC_LABEL[metric]}</span>
              {alerts ? (
                <span className="ml-auto inline-flex items-center gap-1 font-medium text-warning">
                  <TriangleAlert size={13} aria-hidden />
                  {alerts} 条活动告警
                </span>
              ) : (
                <span className="ml-auto text-muted-foreground num">#{String(allNodes.indexOf(node) + 1).padStart(2, '0')}</span>
              )}
            </div>
          </button>
        );
      })}
    </div>
  );
}
