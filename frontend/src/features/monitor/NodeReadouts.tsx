import type { ReactNode } from 'react';
import { Activity, ArrowDownLeft, ArrowUpRight, Clock3, Cpu, HardDrive, MemoryStick, type LucideIcon } from 'lucide-react';
import type { NodeMonitorItem } from '@/api/hooks/nodes';
import { Meter } from '@/components/common/Meter';
import { formatBytes, formatDate } from '@/lib/format';
import { cn } from '@/lib/utils';
import { compactDuration, finite, metricState, METRIC_LABEL, NO_VALUE, percent, sampleAge, SCOPE_LABEL } from './model';

function Usage({ label, icon: Icon, value, detail, stale }: {
  label: string; icon: LucideIcon; value: number | null; detail?: string; stale: boolean;
}) {
  const high = !stale && value !== null && value >= 90;
  return (
    <div className="rounded-2xl border border-border bg-surface-2/60 p-4">
      <div className="flex items-center justify-between gap-2">
        <span className="flex items-center gap-1.5 text-[13px] font-medium text-muted-foreground">
          <Icon size={15} aria-hidden />
          {label}
        </span>
        {stale && value !== null ? <span className="text-[11.5px] text-warning">最后一次采样</span> : null}
      </div>
      <p className={cn('metric-figure mt-2 text-[28px]', high && 'text-danger', stale && 'text-muted-foreground')}>
        {value === null ? NO_VALUE : value.toFixed(1)}
        <span className="ml-0.5 text-sm font-medium text-muted-foreground">%</span>
      </p>
      <Meter
        className="mt-3"
        label={label}
        value={value}
        tone={stale ? 'muted' : 'auto'}
        emptyText="暂无采样数据"
        valueText={value !== null && stale ? `${value.toFixed(1)}%，最后一次采样` : undefined}
      />
      <p className="mt-2 truncate text-xs text-muted-foreground num">{detail || '暂无明细'}</p>
    </div>
  );
}

function Rate({ label, icon: Icon, value }: { label: string; icon: LucideIcon; value: number | null | undefined }) {
  const rate = finite(value);
  return (
    <div className="min-w-0">
      <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
        <Icon size={14} aria-hidden />
        {label}
      </p>
      <p className="mt-1 text-lg font-semibold num">
        {rate === null ? NO_VALUE : formatBytes(rate, 1)}
        {rate !== null ? <span className="ml-0.5 text-xs font-normal text-muted-foreground">/s</span> : null}
      </p>
    </div>
  );
}

export function NodeReadouts({ node, now, staleAfter }: { node: NodeMonitorItem; now: number; staleAfter: number }) {
  const l = node.latest;
  const state = metricState(node, now, staleAfter);
  const stale = state !== 'fresh';
  const name = node.name || node.slug;
  return (
    <section className="panel flex flex-col gap-4 p-5 sm:p-6" aria-label={`${name} 资源读数`}>
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="truncate text-[17px] font-semibold">{name}</h2>
          <p className="mt-0.5 truncate text-[13px] text-muted-foreground">{node.os || node.hostname || node.slug}</p>
        </div>
        <span
          className={cn(
            'shrink-0 rounded-full px-2.5 py-1 text-xs font-medium',
            state === 'fresh' ? 'bg-success/12 text-success' : 'bg-warning/14 text-warning',
          )}
        >
          {METRIC_LABEL[state]}
        </span>
      </div>
      <div className="grid gap-3 sm:grid-cols-3">
        <Usage
          label="CPU"
          icon={Cpu}
          value={finite(l?.cpu_percent)}
          stale={stale}
          detail={l?.load1 != null ? `负载 ${[l.load1, l.load5, l.load15].map((v) => finite(v)?.toFixed(2) ?? NO_VALUE).join(' / ')}` : undefined}
        />
        <Usage
          label="内存"
          icon={MemoryStick}
          value={percent(l?.mem_used, l?.mem_total)}
          stale={stale}
          detail={l?.mem_total ? `${formatBytes(l.mem_used)} / ${formatBytes(l.mem_total)}` : undefined}
        />
        <Usage
          label="磁盘"
          icon={HardDrive}
          value={percent(l?.disk_used, l?.disk_total)}
          stale={stale}
          detail={l?.disk_total ? `${formatBytes(l.disk_used)} / ${formatBytes(l.disk_total)}` : undefined}
        />
      </div>
      {(l?.swap_total ?? 0) > 0 ? (
        <div className="flex items-center gap-3 rounded-xl border border-border px-4 py-2.5">
          <span className="w-12 shrink-0 text-xs font-medium text-muted-foreground">SWAP</span>
          <Meter className="flex-1" label="SWAP" value={percent(l?.swap_used, l?.swap_total)} tone={stale ? 'muted' : 'auto'} emptyText="暂无采样数据" />
          <span className="shrink-0 text-xs text-muted-foreground num">
            {formatBytes(l?.swap_used)} / {formatBytes(l?.swap_total)}
          </span>
        </div>
      ) : null}
      <div className="grid grid-cols-2 gap-4 rounded-xl border border-border px-4 py-3">
        <Rate label="下行速率" icon={ArrowDownLeft} value={stale ? null : l?.net_rx_rate} />
        <Rate label="上行速率" icon={ArrowUpRight} value={stale ? null : l?.net_tx_rate} />
      </div>
      <dl className="grid grid-cols-1 gap-x-6 gap-y-2.5 text-[13px] sm:grid-cols-2">
        <Info label="运行时长" icon={Clock3}>{compactDuration(l?.uptime_sec)}</Info>
        <Info label="进程 / 连接" icon={Activity}>
          {l?.process_count ?? NO_VALUE} / {l?.tcp_count ?? NO_VALUE}
        </Info>
        <Info label="累计下行 / 上行">
          {formatBytes(l?.net_rx_bytes)} / {formatBytes(l?.net_tx_bytes)}
        </Info>
        <Info label="采样口径">{SCOPE_LABEL[node.collection_scope ?? 'unknown']}</Info>
        <Info label="最后采样">{formatDate(node.last_sample_at ?? l?.ts, 'MM-dd HH:mm:ss')}</Info>
        <Info label="样本年龄">{compactDuration(sampleAge(node, now))}</Info>
      </dl>
      <p className="text-xs leading-5 text-muted-foreground">
        {node.collection_scope_detail || '此节点尚未声明采集口径，读数不应被默认理解为整台宿主机。'}
      </p>
    </section>
  );
}

function Info({ label, icon: Icon, children }: { label: string; icon?: LucideIcon; children: ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-3 border-b border-dashed border-border pb-2">
      <dt className="flex shrink-0 items-center gap-1.5 text-muted-foreground">
        {Icon ? <Icon size={14} aria-hidden /> : null}
        {label}
      </dt>
      <dd className="min-w-0 text-right font-medium num [overflow-wrap:anywhere]">{children}</dd>
    </div>
  );
}
