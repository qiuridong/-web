/**
 * <RunDetailSheet> — 单次执行详情右抽屉
 *
 * 头部:状态 + 脚本/实例名称 + 取消入口;正文:元信息砖 → 结果摘要 → stdout / stderr / result_data。
 * 日志用终端风格深色块,只渲染展示副本(displayText),复制按钮复制原文。
 */
import { useState, type ReactNode } from 'react';
import { ChevronDown, Copy, Loader2, TerminalSquare } from 'lucide-react';
import { toast } from 'sonner';

import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from '@/components/ui/collapsible';
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet';

import { StatusPill } from '@/components/common/StatusIndicator';
import { EntityIcon } from '@/components/common/EntityIcon';
import { CancelRunButton } from '@/components/common/CancelRunButton';
import { useRun } from '@/api/hooks/runs';
import { useScriptLookup } from '@/api/hooks/scripts';
import { formatDate, formatDuration, formatRelative } from '@/lib/format';
import { toRunState } from '@/lib/run-state';
import { cn } from '@/lib/utils';
import { QueryFeedback } from '@/components/common/QueryFeedback';
import { displayText } from '@/lib/display-text';

export interface RunDetailSheetProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  runId: number | undefined;
}

const TRIGGER_LABEL: Record<string, string> = {
  manual: '手动触发',
  scheduled: '计划任务',
  retry: '自动重试',
  api: 'API 调用',
  relay: '接力执行',
};

export function RunDetailSheet({ open, onOpenChange, runId }: RunDetailSheetProps) {
  const { data: run, isLoading, isError, error, refetch } = useRun(runId);
  const lookup = useScriptLookup();
  const scriptName = run ? (run.script_name ?? run.script?.name ?? run.script_slug) : null;
  const instanceName = run ? (run.instance_name ?? run.instance?.name ?? `实例 #${run.instance_id}`) : null;

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="flex w-full flex-col gap-0 overflow-hidden p-0 sm:max-w-2xl">
        <SheetHeader className="border-b border-border px-5 py-4 sm:px-6">
          <div className="flex items-start gap-3">
            {run ? (
              <EntityIcon seed={run.script_slug} name={scriptName ?? ''} svg={lookup.get(run.script_slug)?.icon_svg} />
            ) : (
              <span className="grid size-10 place-items-center rounded-xl bg-muted text-muted-foreground">
                <TerminalSquare size={20} aria-hidden />
              </span>
            )}
            <div className="min-w-0 flex-1 space-y-1">
              <SheetTitle className="truncate">{scriptName ?? '执行详情'}</SheetTitle>
              <SheetDescription className="truncate">
                {run ? `${instanceName} · 第 ${run.id} 次执行` : runId ? `执行 #${runId}` : '—'}
              </SheetDescription>
            </div>
          </div>
          {run ? (
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <StatusPill state={toRunState(run.status, 'unknown')} />
              <Badge variant="muted">{TRIGGER_LABEL[run.trigger_type] ?? run.trigger_type}</Badge>
              <CancelRunButton
                runId={run.id}
                status={run.status}
                cancelRequested={!!run.cancel_requested_at}
                className="ml-auto shrink-0"
              />
            </div>
          ) : null}
        </SheetHeader>

        <div className="flex-1 overflow-y-auto px-5 py-5 sm:px-6">
          {isError && <QueryFeedback error={error} hasData={!!run} onRetry={() => refetch()} />}
          {isError && !run ? null : isLoading ? (
            <div className="flex items-center gap-2 text-sm text-muted-foreground" role="status">
              <Loader2 className="size-4 animate-spin" aria-hidden />
              正在读取执行详情…
            </div>
          ) : !run ? (
            <p className="text-sm text-muted-foreground">无数据</p>
          ) : (
            <div className="space-y-6">
              {run.status === 'running' && run.cancel_requested_at ? (
                <p className="rounded-xl border border-warning/30 bg-warning/8 px-3.5 py-2.5 text-[13px] text-warning" role="status">
                  已请求取消，等待执行端确认终止。离线或旧版 Agent 可能无法立即响应。
                </p>
              ) : null}
              <dl className="grid grid-cols-2 gap-2.5 sm:grid-cols-3">
                <Meta label="开始">
                  <span className="num" title={formatDate(run.started_at)}>
                    {formatDate(run.started_at, 'MM-dd HH:mm:ss')}
                  </span>
                  <span className="block text-xs font-normal text-muted-foreground">{formatRelative(run.started_at)}</span>
                </Meta>
                <Meta label="结束">
                  <span className="num" title={formatDate(run.finished_at)}>
                    {run.finished_at ? formatDate(run.finished_at, 'MM-dd HH:mm:ss') : '尚未结束'}
                  </span>
                </Meta>
                <Meta label="耗时">
                  <span className="num">{formatDuration(run.duration_ms)}</span>
                </Meta>
                <Meta label="退出码">
                  <code className="font-mono">{run.exit_code ?? '—'}</code>
                </Meta>
                <Meta label="脚本标识">
                  <code className="break-all font-mono text-[13px]">{run.script_slug ?? '—'}</code>
                </Meta>
                <Meta label="执行主机">
                  <code className="break-all font-mono text-[13px]">{run.host ?? '—'}</code>
                </Meta>
              </dl>

              {run.result_message ? (
                <section>
                  <h3 className="mb-2 text-[13px] font-semibold text-muted-foreground">结果摘要</h3>
                  <div className="rounded-xl border border-border bg-surface-2 px-4 py-3 text-sm leading-6">
                    {displayText(run.result_message)}
                  </div>
                </section>
              ) : null}

              <LogSection title="标准输出 stdout" content={run.stdout ?? ''} truncated={!!run.stdout_truncated} emptyText="没有 stdout 输出" />
              <LogSection
                title="错误输出 stderr"
                content={run.stderr ?? ''}
                truncated={!!run.stderr_truncated}
                emptyText="没有 stderr 输出"
                tone="danger"
              />
              {run.result_data || run.result_data_json ? (
                <LogSection
                  title="结构化结果 result_data"
                  content={run.result_data ? JSON.stringify(run.result_data, null, 2) : (run.result_data_json ?? '')}
                  emptyText="无"
                />
              ) : null}
            </div>
          )}
        </div>
      </SheetContent>
    </Sheet>
  );
}

function Meta({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="rounded-xl border border-border bg-surface-2/70 px-3.5 py-2.5">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="mt-1 text-sm font-medium text-foreground">{children}</dd>
    </div>
  );
}

function LogSection({
  title,
  content,
  truncated,
  emptyText,
  tone,
}: {
  title: string;
  content: string;
  truncated?: boolean;
  emptyText: string;
  tone?: 'danger';
}) {
  const [open, setOpen] = useState(true);

  async function handleCopy() {
    if (!content) {
      toast.info(`${title} 为空`);
      return;
    }
    try {
      await navigator.clipboard.writeText(content);
      toast.success(`${title} 已复制`);
    } catch {
      toast.error('复制失败');
    }
  }

  return (
    <Collapsible open={open} onOpenChange={setOpen} className="space-y-2">
      <div className="flex items-center justify-between gap-2">
        <CollapsibleTrigger className="flex items-center gap-1.5 rounded-lg py-1 pr-2 text-[13px] font-semibold">
          <ChevronDown
            className={cn('size-4 text-muted-foreground transition-transform', !open && '-rotate-90')}
            aria-hidden
          />
          <span className={tone === 'danger' && content ? 'text-danger' : undefined}>{title}</span>
          {truncated ? <Badge variant="warning">已截断</Badge> : null}
        </CollapsibleTrigger>
        <Button variant="ghost" size="sm" onClick={handleCopy}>
          <Copy aria-hidden />
          复制
        </Button>
      </div>
      <CollapsibleContent>
        {content ? (
          <pre className="max-h-[42vh] overflow-auto rounded-xl border border-white/5 bg-[#0d1017] p-4 font-mono text-[12.5px] leading-relaxed text-[#d7dcea] shadow-inner">
            {displayText(content)}
          </pre>
        ) : (
          <p className="rounded-xl border border-dashed border-border px-4 py-3 text-[13px] text-muted-foreground">{emptyText}</p>
        )}
      </CollapsibleContent>
    </Collapsible>
  );
}

export default RunDetailSheet;
