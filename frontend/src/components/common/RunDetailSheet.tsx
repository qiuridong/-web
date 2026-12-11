/**
 * <RunDetailSheet> — 单次执行详情右抽屉
 *
 * 头部：状态 + 脚本/实例名称 + 取消入口；
 * 正文：故障诊断卡片（失败/异常/超时态） → 元信息砖 → 结果摘要 → 日志输出（失败态优先展开 stderr） → 结构化结果。
 * 日志采用终端风格深色块，仅渲染展示副本（displayText），复制按钮保留原始文本。
 */
import { useState, type ReactNode } from 'react';
import {
  AlertTriangle,
  ChevronDown,
  Copy,
  FileCode2,
  Loader2,
  TerminalSquare,
  Wrench,
} from 'lucide-react';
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

/** 结构化报错阶段英文标识到中文可读名称的映射 */
const STAGE_LABEL: Record<string, string> = {
  config_check: '配置参数校验',
  script_load: '脚本加载检查',
  dependency_install: '依赖环境检查',
  cf_bypass: 'Cloudflare 验证',
  login: '账号登录认证',
  check_status: '签到状态检查',
  sign_in: '执行签到请求',
  click_sign: '签到按钮交互',
  parse_response: '响应内容解析',
  runtime_exception: '运行期异常',
  timeout: '执行超时终止',
  network: '网络请求通信',
  browser_init: '浏览器初始化',
};

interface DiagnosticField {
  label: string;
  value: string;
}

interface RunDiagnosis {
  rawStage?: string;
  stageLabel?: string;
  errorClass?: string;
  fileLocation?: string;
  suggestion?: string;
  reason?: string;
  tracebackTail?: string;
  contextFields: DiagnosticField[];
}

function toNonEmptyString(val: unknown): string | undefined {
  if (typeof val === 'string') {
    const trimmed = val.trim();
    return trimmed || undefined;
  }
  if (typeof val === 'number' || typeof val === 'boolean') {
    return String(val);
  }
  return undefined;
}

/** 兼容读取后端已反序列化的 result_data 或旧版 result_data_json 字符串 */
function resolveResultData(
  resultData?: Record<string, unknown> | null,
  resultDataJson?: string | null,
): Record<string, unknown> | null {
  if (resultData && typeof resultData === 'object' && !Array.isArray(resultData)) {
    return resultData;
  }
  if (typeof resultDataJson === 'string' && resultDataJson.trim()) {
    try {
      const parsed: unknown = JSON.parse(resultDataJson);
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
        return parsed as Record<string, unknown>;
      }
    } catch {
      // 非标准 JSON 字符串时忽略结构化提取，交由原始日志区块展示
    }
  }
  return null;
}

/**
 * 从 result_data 与遵循 "[阶段] 原因 —— 处理建议" 规范的 result_message 中提取故障诊断要素。
 */
function buildRunDiagnosis(
  status: string,
  resultMessage: string | null | undefined,
  data: Record<string, unknown> | null,
): RunDiagnosis {
  let bracketStage: string | undefined;
  let messageReason: string | undefined;
  let messageSuggestion: string | undefined;

  if (typeof resultMessage === 'string' && resultMessage.trim()) {
    let rest = resultMessage.trim();
    const stageMatch = /^\[([^\]]+)\]\s*(.*)$/s.exec(rest);
    if (stageMatch) {
      bracketStage = stageMatch[1]?.trim() || undefined;
      rest = stageMatch[2]?.trim() ?? '';
    }
    // 匹配中文破折号 "——" 或两侧带空白的 " — "，避免误切 CLI 参数（如 --headless）或 URL
    const splitMatch = /^(.*?)\s*(?:——|\s—\s)\s*(.+)$/s.exec(rest);
    if (splitMatch) {
      messageReason = splitMatch[1]?.trim() || undefined;
      messageSuggestion = splitMatch[2]?.trim() || undefined;
    } else {
      messageReason = rest || undefined;
    }
  }

  const rawStage = toNonEmptyString(data?.stage) ?? (status === 'timeout' ? 'timeout' : undefined);
  const stageLabel = rawStage
    ? (STAGE_LABEL[rawStage] ?? rawStage)
    : bracketStage;
  const errorClass = toNonEmptyString(data?.error_class);
  const fileLocation = toNonEmptyString(data?.file_location);
  const suggestion =
    toNonEmptyString(data?.suggestion) ??
    messageSuggestion ??
    (status === 'timeout'
      ? '任务超过执行限时被终止，请检查目标站点连通性、验证码阻塞，或在实例设置中适当调大超时秒数。'
      : undefined);

  let tracebackTail: string | undefined;
  if (typeof data?.traceback_tail === 'string' && data.traceback_tail.trim()) {
    tracebackTail = data.traceback_tail.trim();
  } else if (Array.isArray(data?.traceback_tail)) {
    const joined = data.traceback_tail
      .filter((line): line is string => typeof line === 'string')
      .join('\n')
      .trim();
    if (joined) tracebackTail = joined;
  }

  const contextFields: DiagnosticField[] = [];
  const endpoint = toNonEmptyString(data?.endpoint) ?? toNonEmptyString(data?.url);
  if (endpoint) contextFields.push({ label: '请求端点', value: endpoint });

  const statusCode = toNonEmptyString(data?.status_code) ?? toNonEmptyString(data?.http_status);
  if (statusCode) contextFields.push({ label: 'HTTP 状态码', value: statusCode });

  const screenshot = toNonEmptyString(data?.screenshot) ?? toNonEmptyString(data?.screenshot_path);
  if (screenshot) contextFields.push({ label: '诊断截图', value: screenshot });

  const rawOutlets = data?.burned_outlets;
  if (Array.isArray(rawOutlets) && rawOutlets.length > 0) {
    const formatted = rawOutlets.map((item) => String(item)).filter(Boolean).join(' / ');
    if (formatted) contextFields.push({ label: '失效线路', value: formatted });
  } else {
    const outletText = toNonEmptyString(rawOutlets);
    if (outletText) contextFields.push({ label: '失效线路', value: outletText });
  }

  return {
    rawStage,
    stageLabel,
    errorClass,
    fileLocation,
    suggestion,
    reason: messageReason,
    tracebackTail,
    contextFields,
  };
}

export function RunDetailSheet({ open, onOpenChange, runId }: RunDetailSheetProps) {
  const { data: run, isLoading, isError, error, refetch } = useRun(runId);
  const lookup = useScriptLookup();
  const scriptName = run ? (run.script_name ?? run.script?.name ?? run.script_slug) : null;
  const instanceName = run ? (run.instance_name ?? run.instance?.name ?? `实例 #${run.instance_id}`) : null;

  const isFailedRun = Boolean(
    run && (run.status === 'failure' || run.status === 'error' || run.status === 'timeout'),
  );
  const parsedResultData = run ? resolveResultData(run.result_data, run.result_data_json) : null;
  const diagnosis =
    run && isFailedRun ? buildRunDiagnosis(run.status, run.result_message, parsedResultData) : null;
  const hasStderr = Boolean(run?.stderr && run.stderr.trim().length > 0);
  const prioritizeStderr = isFailedRun && hasStderr;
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
              {diagnosis ? (
                <DiagnosticCard
                  diagnosis={diagnosis}
                  hasStderr={hasStderr}
                  exitCode={run.exit_code}
                />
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

              {prioritizeStderr ? (
                <>
                  <LogSection
                    key={`${run.id}-stderr`}
                    title="错误输出 stderr"
                    content={run.stderr ?? ''}
                    truncated={!!run.stderr_truncated}
                    emptyText="没有 stderr 输出"
                    tone="danger"
                    defaultOpen
                  />
                  <LogSection
                    key={`${run.id}-stdout`}
                    title="标准输出 stdout"
                    content={run.stdout ?? ''}
                    truncated={!!run.stdout_truncated}
                    emptyText="没有 stdout 输出"
                  />
                </>
              ) : (
                <>
                  <LogSection
                    key={`${run.id}-stdout`}
                    title="标准输出 stdout"
                    content={run.stdout ?? ''}
                    truncated={!!run.stdout_truncated}
                    emptyText="没有 stdout 输出"
                  />
                  <LogSection
                    key={`${run.id}-stderr`}
                    title="错误输出 stderr"
                    content={run.stderr ?? ''}
                    truncated={!!run.stderr_truncated}
                    emptyText="没有 stderr 输出"
                    tone="danger"
                  />
                </>
              )}
              {run.result_data || run.result_data_json ? (
                <LogSection
                  key={`${run.id}-result-data`}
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

/** 失败/异常/超时态醒目展示的 Aurora 风格故障诊断卡片 */
function DiagnosticCard({
  diagnosis,
  hasStderr,
  exitCode,
}: {
  diagnosis: RunDiagnosis;
  hasStderr: boolean;
  exitCode?: number | null;
}) {
  const {
    rawStage,
    stageLabel,
    errorClass,
    fileLocation,
    suggestion,
    reason,
    tracebackTail,
    contextFields,
  } = diagnosis;
  const hasStructuredMeta = Boolean(
    stageLabel || errorClass || fileLocation || suggestion || contextFields.length > 0 || tracebackTail,
  );

  return (
    <section
      aria-label="故障诊断"
      className="space-y-3 rounded-2xl border border-danger/30 bg-danger/[0.05] p-4"
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="inline-flex items-center gap-1.5 text-sm font-semibold text-danger">
          <AlertTriangle className="size-4 shrink-0" aria-hidden />
          故障诊断
        </span>
        {stageLabel ? (
          <Badge variant="danger" title={rawStage}>
            {displayText(stageLabel)}
            {rawStage && STAGE_LABEL[rawStage] ? (
              <span className="font-mono opacity-80">· {displayText(rawStage)}</span>
            ) : null}
          </Badge>
        ) : null}
        {errorClass ? (
          <Badge variant="outline" className="font-mono text-[11.5px]">
            {displayText(errorClass)}
          </Badge>
        ) : null}
      </div>

      {fileLocation ? (
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="inline-flex items-center gap-1 text-muted-foreground">
            <FileCode2 className="size-3.5 shrink-0 text-danger/80" aria-hidden />
            代码位置
          </span>
          <code className="rounded-md border border-border/80 bg-background/80 px-2 py-0.5 font-mono text-xs text-foreground">
            {displayText(fileLocation)}
          </code>
        </div>
      ) : null}

      {reason && (suggestion || stageLabel || errorClass) ? (
        <p className="text-[13px] leading-5 text-foreground/90">{displayText(reason)}</p>
      ) : null}

      {suggestion ? (
        <div className="flex items-start gap-2.5 rounded-xl border border-warning/35 bg-warning/10 px-3.5 py-2.5 text-[13px] leading-5 text-foreground">
          <Wrench className="mt-0.5 size-4 shrink-0 text-warning" aria-hidden />
          <div className="min-w-0 flex-1">
            <span className="font-semibold text-warning">修复建议：</span>
            <span>{displayText(suggestion)}</span>
          </div>
        </div>
      ) : null}

      {contextFields.length > 0 ? (
        <dl className="grid grid-cols-1 gap-x-4 gap-y-1.5 rounded-xl border border-border/70 bg-background/60 px-3.5 py-2.5 text-xs sm:grid-cols-2">
          {contextFields.map((field) => (
            <div key={field.label} className="flex min-w-0 items-baseline gap-2">
              <dt className="shrink-0 text-muted-foreground">{field.label}</dt>
              <dd className="min-w-0 break-all font-mono text-foreground">{displayText(field.value)}</dd>
            </div>
          ))}
        </dl>
      ) : null}

      {tracebackTail && !hasStderr ? (
        <pre className="max-h-40 overflow-auto rounded-xl border border-white/5 bg-[#0d1017] p-3 font-mono text-xs leading-relaxed text-[#d7dcea]">
          {displayText(tracebackTail)}
        </pre>
      ) : null}

      {!hasStructuredMeta ? (
        <p className="text-[13px] leading-5 text-muted-foreground">
          {reason
            ? displayText(reason)
            : `执行异常终止（退出码 ${exitCode ?? '—'}），请查看下方错误输出排查具体原因。`}
        </p>
      ) : null}
    </section>
  );
}

function LogSection({
  title,
  content,
  truncated,
  emptyText,
  tone,
  defaultOpen = true,
}: {
  title: string;
  content: string;
  truncated?: boolean;
  emptyText: string;
  tone?: 'danger';
  defaultOpen?: boolean;
}) {
  const [open, setOpen] = useState(defaultOpen);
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
