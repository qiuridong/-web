import { BellRing, CircleAlert, CircleCheck, RefreshCw } from 'lucide-react';
import { Link } from 'react-router';
import { useNodeAlerts, type NodeAlertSummary } from '@/api/hooks/nodes';
import { Button } from '@/components/ui/button';
import { formatDate } from '@/lib/format';
import { cn } from '@/lib/utils';
import { compactDuration } from './model';

const DELIVERY: Record<NodeAlertSummary['notification_status'], string> = {
  pending: '通知待发送', sent: '通知已发送', partial: '通知部分送达', failed: '通知发送失败', unconfigured: '未配置通知渠道',
};

export function NodeEvents({ nodeId }: { nodeId: number }) {
  const query = useNodeAlerts(nodeId);
  return (
    <section className="panel flex flex-col gap-4 p-5 sm:p-6" aria-labelledby="events-heading">
      <div className="flex items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <span className="grid size-9 place-items-center rounded-xl bg-primary/10 text-primary">
            <BellRing size={18} aria-hidden />
          </span>
          <div>
            <h2 id="events-heading" className="text-[15px] font-semibold">告警与恢复</h2>
            <p className="text-[13px] text-muted-foreground">持续异常确认后记录，恢复时间点同样保留</p>
          </div>
        </div>
        <Link to="/notifications" className="rounded-lg px-2 py-1 text-[13px] font-medium text-muted-foreground hover:bg-accent hover:text-foreground">
          通知设置
        </Link>
      </div>
      {query.isError ? (
        <div className="flex flex-wrap items-start gap-2.5 rounded-xl border border-warning/30 bg-warning/8 px-4 py-3 text-[13px]" role="alert">
          <CircleAlert size={16} className="mt-0.5 shrink-0 text-warning" aria-hidden />
          <span className="min-w-0 flex-1">
            {query.error.message}
            {query.data ? '，以下是上次读取的记录。' : '；记录读取失败，不代表没有告警。'}
          </span>
          <Button size="sm" variant="outline" onClick={() => void query.refetch()}>
            <RefreshCw aria-hidden />
            重试
          </Button>
        </div>
      ) : null}
      {query.isPending ? (
        <p className="py-6 text-center text-[13px] text-muted-foreground" role="status">正在读取事件记录…</p>
      ) : query.data?.items.length ? (
        <ol className="relative space-y-1 before:absolute before:bottom-4 before:left-[15px] before:top-4 before:w-px before:bg-border">
          {query.data.items.map((event) => {
            const resolved = event.status === 'resolved';
            return (
              <li key={event.id} className="relative flex items-start gap-3 rounded-xl py-2.5 pr-2">
                <span
                  className={cn(
                    'relative z-10 grid size-8 shrink-0 place-items-center rounded-full ring-4 ring-card',
                    resolved ? 'bg-success/12 text-success' : 'bg-warning/14 text-warning',
                  )}
                >
                  {resolved ? <CircleCheck size={16} aria-hidden /> : <CircleAlert size={16} aria-hidden />}
                </span>
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-baseline justify-between gap-2">
                    <strong className="text-sm font-semibold">{event.title}</strong>
                    <span className={cn('text-xs font-medium', resolved ? 'text-success' : 'text-warning')}>
                      {resolved ? '已恢复' : '持续中'}
                    </span>
                  </div>
                  <p className="mt-0.5 text-[13px] text-muted-foreground num">
                    确认条件始于 {formatDate(event.started_at, 'MM-dd HH:mm:ss')}
                    {event.resolved_at ? ` → ${formatDate(event.resolved_at, 'MM-dd HH:mm:ss')}` : ''} · 持续 {compactDuration(event.duration_sec)}
                  </p>
                  {event.value !== null && event.threshold !== null ? (
                    <p className="text-[13px] text-muted-foreground">
                      {event.kind === 'offline' || event.kind === 'metrics_stale'
                        ? `静默 ${compactDuration(event.value)} / 阈值 ${compactDuration(event.threshold)}`
                        : `记录值 ${event.value.toFixed(1)}% / 阈值 ${event.threshold.toFixed(1)}%`}
                    </p>
                  ) : null}
                  <p className="mt-0.5 text-xs text-muted-foreground">{DELIVERY[event.notification_status]}</p>
                </div>
              </li>
            );
          })}
        </ol>
      ) : !query.isError ? (
        <div className="flex flex-col items-center gap-2 rounded-xl border border-dashed border-border px-6 py-8 text-center">
          <CircleCheck size={24} strokeWidth={1.5} className="text-success" aria-hidden />
          <strong className="text-sm font-semibold">当前没有已确认的告警记录</strong>
          <p className="text-[13px] text-muted-foreground">持续异常确认后记入此处；恢复也会保留时间点，不由界面推测。</p>
        </div>
      ) : null}
    </section>
  );
}
