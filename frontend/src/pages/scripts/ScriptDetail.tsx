/**
 * /scripts/:slug — 脚本详情页
 *
 * 页头(彩色图标 + 名称 + 状态 + 操作) → 指标条(实例 / 7 天成功率 / 上次 / 下次 + 14 天分布)
 * → 分段标签:概览 / 实例 / 配置字段 / 执行历史 / 实时日志 / README。
 *
 * 实例 Tab 里「立即运行」成功后切到实时日志并选中新 run(InstancesPanel onTriggered)。
 * 标签写进 URL(?tab=),仪表盘与实例列表可深链到具体实例(?tab=instances&instance=)。
 */
import { lazy, Suspense, useEffect, useMemo, useState, type ReactNode } from 'react';
import { useLocation, useNavigate, useParams, useSearchParams } from 'react-router';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {
  ArrowLeft,
  CalendarClock,
  CircleCheck,
  Clock,
  ExternalLink,
  FileCode2,
  History,
  Info,
  Layers,
  Loader2,
  Pause,
  PlayCircle,
  RefreshCw,
  ScrollText,
  Settings,
  Terminal,
  TriangleAlert,
  User,
} from 'lucide-react';

import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';

import EmptyState from '@/components/common/EmptyState';
import InstancesPanel from '@/components/common/InstancesPanel';
import PageHeader from '@/components/common/PageHeader';
import RunsPanel from '@/components/common/RunsPanel';
import { EntityIcon } from '@/components/common/EntityIcon';
import { StatusPill } from '@/components/common/StatusIndicator';
import { TrendBars } from '@/components/common/TrendBars';
import FileEditDialog from './components/FileEditDialog';
import ScriptFileList from './components/ScriptFileList';
import type { ScriptFileItem } from '@/api/hooks/useScriptFiles';

import {
  useDisableScript,
  useEnableScript,
  useScanScripts,
  useScript,
  type ScriptDetail as ScriptDetailModel,
  type ScriptField,
  type ScriptFieldType,
} from '@/api/hooks/scripts';
import { useRuns } from '@/api/hooks/runs';
import { QueryFeedback } from '@/components/common/QueryFeedback';
import { dayLabel, formatDate, formatRelative } from '@/lib/format';
import { STATE_META, toRunState } from '@/lib/run-state';
import { cn } from '@/lib/utils';

type TabValue = 'overview' | 'instances' | 'schema' | 'history' | 'logs' | 'readme';
const TAB_VALUES: TabValue[] = ['overview', 'instances', 'schema', 'history', 'logs', 'readme'];

const LogViewer = lazy(() => import('@/components/common/LogViewer'));

export function ScriptDetail() {
  const params = useParams<{ slug: string }>();
  const slug = params.slug;
  const navigate = useNavigate();
  const location = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const requestedTab = searchParams.get('tab');
  const requestedInstance = Number(searchParams.get('instance'));
  const focusInstanceId =
    Number.isSafeInteger(requestedInstance) && requestedInstance > 0 ? requestedInstance : undefined;

  const { data: script, isLoading, isError, error, refetch } = useScript(slug);
  const scan = useScanScripts();
  const enable = useEnableScript();
  const disable = useDisableScript();

  // location.state 支持 InstancesPanel onTriggered 跳转 tab + 选中 runId
  const initialState = (location.state ?? {}) as { activeTab?: TabValue; runId?: number };
  const [activeTab, setActiveTabState] = useState<TabValue>(
    TAB_VALUES.includes(requestedTab as TabValue) ? (requestedTab as TabValue) : (initialState.activeTab ?? 'overview'),
  );
  function setActiveTab(value: TabValue) {
    setActiveTabState(value);
    setSearchParams(
      (previous) => {
        const next = new URLSearchParams(previous);
        next.set('tab', value);
        return next;
      },
      { replace: true },
    );
  }
  useEffect(() => {
    if (requestedTab && TAB_VALUES.includes(requestedTab as TabValue)) setActiveTabState(requestedTab as TabValue);
  }, [requestedTab]);
  const [selectedRunId, setSelectedRunId] = useState<number | undefined>(initialState.runId);

  const [editingFile, setEditingFile] = useState<{ file: ScriptFileItem; mode: 'edit' | 'view' } | null>(null);

  // 实时日志 tab:列最近 20 条 run 供切换,默认最新一条
  const recentRunsQuery = useRuns({ script_slug: slug, page_size: 20, order: 'desc' });
  const recentRuns = recentRunsQuery.data;
  const fallbackRunId = useMemo(() => {
    if (selectedRunId) return selectedRunId;
    return recentRuns && recentRuns.length > 0 ? recentRuns[0]?.id : undefined;
  }, [selectedRunId, recentRuns]);

  if (isLoading) {
    return (
      <div className="w-full px-safe">
        <DetailSkeleton />
      </div>
    );
  }

  if (isError || !script) {
    return (
      <div className="w-full px-safe">
        <Button variant="ghost" size="sm" className="mb-4 -ml-2" onClick={() => navigate('/scripts')}>
          <ArrowLeft />
          返回脚本列表
        </Button>
        <div className="panel border-danger/30">
          <EmptyState
            icon={TriangleAlert}
            title="无法加载脚本详情"
            description={
              (error as Error | undefined)?.message ?? `slug = ${slug ?? '(无)'};可能已被移除或扫描尚未发现。`
            }
            action={
              <div className="flex gap-2">
                <Button variant="outline" onClick={() => refetch()}>
                  <RefreshCw />
                  重试
                </Button>
                <Button onClick={() => scan.mutate()} disabled={scan.isPending}>
                  {scan.isPending ? <Loader2 className="animate-spin" /> : <RefreshCw />}
                  扫描脚本
                </Button>
              </div>
            }
          />
        </div>
      </div>
    );
  }

  const summary = script.description?.split(/\r?\n/).find((line) => line.trim())?.replace(/[*_`#>]/g, '').slice(0, 160);
  const rate = typeof script.success_rate_7d === 'number' ? script.success_rate_7d : null;
  const lastState = toRunState(script.last_run_status);

  return (
    <div className="flex w-full flex-col gap-5 px-safe">
      <PageHeader
        title={script.name}
        description={summary ?? '管理脚本文件、实例与执行记录。'}
        breadcrumb={[{ label: '脚本', to: '/scripts' }, { label: script.name }]}
        media={<EntityIcon seed={script.slug} name={script.name} svg={script.icon_svg} size="xl" />}
        aside={
          <div className="flex flex-wrap items-center gap-1.5">
            {script.enabled ? <Badge variant="success">已启用</Badge> : <Badge variant="muted">已禁用</Badge>}
            <Badge variant="outline" className="font-mono">
              v{script.version}
            </Badge>
          </div>
        }
        actions={
          <>
            {script.enabled ? (
              <Button variant="outline" onClick={() => disable.mutate(script.slug)} disabled={disable.isPending}>
                {disable.isPending ? <Loader2 className="animate-spin" /> : <Pause />}
                禁用
              </Button>
            ) : (
              <Button variant="outline" onClick={() => enable.mutate(script.slug)} disabled={enable.isPending}>
                {enable.isPending ? <Loader2 className="animate-spin" /> : <PlayCircle />}
                启用
              </Button>
            )}
            <Button variant="outline" onClick={() => scan.mutate()} disabled={scan.isPending}>
              {scan.isPending ? <Loader2 className="animate-spin" /> : <RefreshCw />}
              扫描更新
            </Button>
            <Button onClick={() => setActiveTab('instances')}>
              <Layers />
              管理实例
            </Button>
          </>
        }
      />

      <section className="panel grid gap-4 p-4 sm:p-5 lg:grid-cols-[minmax(0,1fr)_minmax(16rem,22rem)] lg:items-center" aria-label="脚本概况">
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
          <Fact label="实例" icon={Layers}>
            <span className="num">{script.instance_count}</span>
            {typeof script.instance_enabled_count === 'number' && script.instance_count > 0 ? (
              <span
                className={cn(
                  'ml-1.5 text-xs font-normal',
                  script.instance_enabled_count === 0 ? 'text-warning' : 'text-muted-foreground',
                )}
              >
                {script.instance_enabled_count === script.instance_count
                  ? '全部启用'
                  : script.instance_enabled_count === 0
                    ? '均已停用'
                    : `${script.instance_enabled_count} 个启用`}
              </span>
            ) : null}
          </Fact>
          <Fact label="近 7 天成功率" icon={CircleCheck}>
            <span
              className={cn(
                'num',
                rate === null ? 'text-muted-foreground' : rate >= 0.9 ? 'text-success' : rate >= 0.6 ? 'text-warning' : 'text-danger',
              )}
            >
              {rate === null ? '暂无' : `${(rate * 100).toFixed(1)}%`}
            </span>
          </Fact>
          <Fact label="上次执行" icon={Clock}>
            <span className={cn('text-sm', STATE_META[lastState].tone)}>{STATE_META[lastState].label}</span>
            <span className="ml-1.5 text-xs font-normal text-muted-foreground">
              {script.last_run_at ? formatRelative(script.last_run_at) : ''}
            </span>
          </Fact>
          <Fact label="下次执行" icon={CalendarClock}>
            <span className="text-sm" title={formatDate(script.next_run_at)}>
              {script.next_run_at ? formatRelative(script.next_run_at) : '未安排'}
            </span>
          </Fact>
        </div>
        <div className="min-w-0 rounded-xl border border-border bg-surface-2/70 px-4 py-3">
          <div className="mb-2 flex items-center justify-between text-xs text-muted-foreground">
            <span>近 14 天执行</span>
            {script.daily_14d?.length ? (
              <span className="num">
                成功 {script.daily_14d.reduce((a, d) => a + d.success, 0)} · 失败{' '}
                {script.daily_14d.reduce((a, d) => a + d.failure, 0)}
              </span>
            ) : null}
          </div>
          {script.daily_14d?.length ? (
            <TrendBars
              compact
              height={40}
              days={script.daily_14d.map((day) => ({
                ts: day.date,
                label: dayLabel(day.date),
                success: day.success,
                failure: day.failure,
              }))}
            />
          ) : (
            <p className="py-2 text-[13px] text-muted-foreground">暂无执行分布</p>
          )}
        </div>
      </section>

      <Tabs value={activeTab} onValueChange={(v) => setActiveTab(v as TabValue)} className="w-full">
        <TabsList className="h-11 w-full justify-start sm:w-auto">
          <DetailTab value="overview" icon={Info}>
            概览
          </DetailTab>
          <DetailTab value="instances" icon={Layers}>
            实例
            {script.instance_count > 0 ? (
              <span className="ml-0.5 rounded-full bg-primary/12 px-1.5 text-[11px] font-semibold text-primary num">
                {script.instance_count}
              </span>
            ) : null}
          </DetailTab>
          <DetailTab value="schema" icon={Settings}>
            配置字段
          </DetailTab>
          <DetailTab value="history" icon={History}>
            执行历史
          </DetailTab>
          <DetailTab value="logs" icon={Terminal}>
            实时日志
          </DetailTab>
          <DetailTab value="readme" icon={ScrollText}>
            README
          </DetailTab>
        </TabsList>

        <TabsContent value="overview" className="mt-5 space-y-5">
          <OverviewPanel script={script} />
          <ScriptFileList
            slug={script.slug}
            onView={(file) => setEditingFile({ file, mode: 'view' })}
            onEdit={(file) => setEditingFile({ file, mode: 'edit' })}
          />
        </TabsContent>

        <TabsContent value="instances" className="mt-5">
          <InstancesPanel
            script={script}
            focusInstanceId={focusInstanceId}
            onFocusHandled={() =>
              setSearchParams(
                (previous) => {
                  const next = new URLSearchParams(previous);
                  next.delete('instance');
                  return next;
                },
                { replace: true },
              )
            }
            onTriggered={(_instanceId, runId) => {
              setSelectedRunId(runId);
              setActiveTab('logs');
            }}
          />
        </TabsContent>

        <TabsContent value="schema" className="mt-5">
          <SchemaPanel fields={script.fields_schema} />
        </TabsContent>

        <TabsContent value="history" className="mt-5">
          <RunsPanel filter={{ script_slug: script.slug }} />
        </TabsContent>

        <TabsContent value="logs" className="mt-5">
          <div className="space-y-3">
            {recentRunsQuery.isError && (
              <QueryFeedback
                error={recentRunsQuery.error}
                hasData={!!recentRuns}
                updatedAt={recentRunsQuery.dataUpdatedAt}
                onRetry={() => recentRunsQuery.refetch()}
                fetching={recentRunsQuery.isFetching}
              />
            )}
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-[13px] text-muted-foreground">查看哪一次执行的日志：</span>
              <Select
                value={fallbackRunId ? String(fallbackRunId) : ''}
                onValueChange={(v) => setSelectedRunId(v ? Number(v) : undefined)}
              >
                <SelectTrigger className="w-full min-w-0 sm:w-[300px]">
                  <SelectValue
                    placeholder={
                      recentRunsQuery.isPending
                        ? '正在读取运行记录'
                        : recentRunsQuery.isError && !recentRuns
                          ? '运行记录暂不可用'
                          : '暂无可选执行'
                    }
                  />
                </SelectTrigger>
                <SelectContent>
                  {(recentRuns ?? []).map((r) => (
                    <SelectItem key={r.id} value={String(r.id)}>
                      <span className="num">
                        #{r.id} · {STATE_META[toRunState(r.status, 'unknown')].label} ·{' '}
                        {formatDate(r.started_at, 'MM-dd HH:mm:ss')}
                      </span>
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <Badge variant="muted">{recentRuns ? `最近 ${recentRuns.length} 次` : '数量未获取'}</Badge>
            </div>
            {fallbackRunId ? (
              <Suspense fallback={<Skeleton className="h-[480px]" />}>
                <LogViewer key={fallbackRunId} runId={fallbackRunId} />
              </Suspense>
            ) : recentRunsQuery.isPending ? (
              <Skeleton className="h-[480px]" />
            ) : recentRunsQuery.isError ? null : (
              <div className="panel">
                <EmptyState
                  icon={Terminal}
                  title="还没有可以查看的执行"
                  description="在「实例」标签里点击「立即运行」，即可在这里实时查看日志。"
                />
              </div>
            )}
          </div>
        </TabsContent>

        <TabsContent value="readme" className="mt-5">
          <ReadmePanel md={script.readme_md ?? ''} />
        </TabsContent>
      </Tabs>

      {editingFile ? (
        <FileEditDialog
          open={!!editingFile}
          onOpenChange={(open) => {
            if (!open) setEditingFile(null);
          }}
          slug={script.slug}
          path={editingFile.file.path}
          meta={editingFile.file}
          mode={editingFile.mode}
        />
      ) : null}
    </div>
  );
}

// ============ 子组件 ============

function Fact({ label, icon: Icon, children }: { label: string; icon: typeof Info; children: ReactNode }) {
  return (
    <div className="min-w-0 rounded-xl px-1 py-1">
      <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
        <Icon size={13} aria-hidden />
        {label}
      </p>
      <p className="mt-1 truncate text-lg font-semibold leading-tight">{children}</p>
    </div>
  );
}

function DetailTab({ value, icon: Icon, children }: { value: TabValue; icon: typeof Info; children: ReactNode }) {
  return (
    <TabsTrigger value={value} className="px-3.5">
      <Icon aria-hidden />
      {children}
    </TabsTrigger>
  );
}

function OverviewPanel({ script }: { script: ScriptDetailModel }) {
  return (
    <div className="grid gap-4 lg:grid-cols-3">
      <section className="panel p-5 sm:p-6 lg:col-span-2">
        <h3 className="mb-4 flex items-center gap-2 text-[15px] font-semibold">
          <FileCode2 size={17} className="text-primary" aria-hidden />
          基本信息
        </h3>
        <dl className="grid grid-cols-1 gap-x-6 gap-y-4 text-sm sm:grid-cols-2">
          <Field label="脚本标识">
            <code className="font-mono text-[13px]">{script.slug}</code>
          </Field>
          <Field label="版本">
            <span className="font-mono">v{script.version}</span>
          </Field>
          <Field label="作者">
            {script.author ? (
              <span className="inline-flex items-center gap-1.5">
                <User size={14} className="text-muted-foreground" aria-hidden />
                {script.author}
              </span>
            ) : (
              <span className="text-muted-foreground">未填写</span>
            )}
          </Field>
          <Field label="主页">
            {script.homepage ? (
              <a
                href={script.homepage}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex max-w-full items-center gap-1 truncate text-primary hover:underline"
              >
                <span className="truncate">{script.homepage}</span>
                <ExternalLink className="size-3.5 shrink-0" aria-hidden />
              </a>
            ) : (
              <span className="text-muted-foreground">未填写</span>
            )}
          </Field>
          <Field label="默认计划">
            {script.default_cron ? (
              <code className="rounded-md bg-muted px-1.5 py-0.5 font-mono text-[13px]">{script.default_cron}</code>
            ) : (
              <span className="text-muted-foreground">无默认</span>
            )}
          </Field>
          <Field label="默认超时">
            {script.default_timeout_sec ? (
              <span className="num">{script.default_timeout_sec} 秒</span>
            ) : (
              <span className="text-muted-foreground">—</span>
            )}
          </Field>
          <Field label="依赖文件">
            {script.requirements_present ? (
              <Badge variant="info">requirements.txt</Badge>
            ) : (
              <span className="text-muted-foreground">无</span>
            )}
          </Field>
          <Field label="配置字段">
            <span className="num">{script.fields_schema.length} 个</span>
          </Field>
          <Field label="最近扫描">
            <span title={formatDate(script.last_scanned_at)}>{formatRelative(script.last_scanned_at)}</span>
          </Field>
        </dl>
      </section>

      <section className="panel p-5 sm:p-6">
        <h3 className="mb-4 flex items-center gap-2 text-[15px] font-semibold">
          <Terminal size={17} className="text-primary" aria-hidden />
          运行环境
        </h3>
        {script.runtime ? (
          <dl className="space-y-4 text-sm">
            <Field label="Python">
              <code className="font-mono text-[13px]">{script.runtime.python_version ?? '默认'}</code>
            </Field>
            <Field label="独立子进程">
              {script.runtime.isolated !== false ? (
                <Badge variant="success">是</Badge>
              ) : (
                <Badge variant="warning">否（同进程）</Badge>
              )}
            </Field>
            <Field label="透传环境变量">
              {script.runtime.env_passthrough && script.runtime.env_passthrough.length > 0 ? (
                <div className="flex flex-wrap gap-1">
                  {script.runtime.env_passthrough.map((v) => (
                    <code key={v} className="rounded-md bg-muted px-1.5 py-0.5 font-mono text-xs">
                      {v}
                    </code>
                  ))}
                </div>
              ) : (
                <span className="text-muted-foreground">—</span>
              )}
            </Field>
          </dl>
        ) : (
          <p className="text-sm text-muted-foreground">采用默认运行时配置。</p>
        )}
        <div className="mt-5 space-y-2 border-t border-border pt-4 text-[13px] text-muted-foreground">
          <p className="flex items-center gap-2">
            <CalendarClock className="size-4" aria-hidden />
            下次执行：{formatRelative(script.next_run_at)}
          </p>
          <p className="flex items-center gap-2">
            <Clock className="size-4" aria-hidden />
            上次执行：{formatRelative(script.last_run_at)}
          </p>
          <div className="pt-1">
            <StatusPill size="sm" state={toRunState(script.last_run_status)} />
          </div>
        </div>
      </section>
    </div>
  );
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="mb-1 text-xs text-muted-foreground">{label}</dt>
      <dd className="min-w-0 text-sm text-foreground">{children}</dd>
    </div>
  );
}

function SchemaPanel({ fields }: { fields: ScriptField[] }) {
  if (fields.length === 0) {
    return (
      <div className="panel">
        <EmptyState icon={Settings} title="未声明任何字段" description="manifest.yaml 的 fields 为空，创建实例时无需填写配置。" />
      </div>
    );
  }
  return (
    <div className="space-y-3">
      <p className="text-[13px] text-muted-foreground">
        以下是 manifest.yaml 声明的实例配置字段（只读预览），创建实例时会按此生成表单。
      </p>
      <div className="grid gap-3 md:grid-cols-2">
        {fields.map((f) => (
          <FieldPreview key={f.key} field={f} />
        ))}
      </div>
    </div>
  );
}

function FieldPreview({ field }: { field: ScriptField }) {
  return (
    <div className="panel p-4">
      <div className="mb-2 flex items-start justify-between gap-2">
        <div className="min-w-0">
          <h4 className="truncate text-sm font-semibold text-foreground">
            {field.label}
            {field.required ? (
              <span className="ml-1 text-danger" aria-label="必填">
                *
              </span>
            ) : null}
          </h4>
          <code className="mt-0.5 inline-block font-mono text-xs text-muted-foreground">{field.key}</code>
        </div>
        <FieldTypeBadge type={field.type} />
      </div>
      {field.description ? (
        <p className="mt-1 whitespace-pre-line text-[13px] leading-relaxed text-muted-foreground">{field.description}</p>
      ) : null}
      <FieldExtraAttrs field={field} />
    </div>
  );
}

const TYPE_TONE: Record<ScriptFieldType, string> = {
  string: 'bg-primary/10 text-primary',
  secret: 'bg-danger/10 text-danger',
  integer: 'bg-info/12 text-info',
  boolean: 'bg-warning/14 text-warning',
  select: 'bg-accent-2/12 text-accent-2',
  multiselect: 'bg-accent-2/12 text-accent-2',
  multiline: 'bg-primary/10 text-primary',
  cron: 'bg-info/12 text-info',
  url: 'bg-info/12 text-info',
  json: 'bg-warning/14 text-warning',
};

function FieldTypeBadge({ type }: { type: ScriptFieldType }) {
  return (
    <span className={cn('inline-flex shrink-0 items-center rounded-md px-1.5 py-0.5 font-mono text-[11px] font-medium', TYPE_TONE[type])}>
      {type}
    </span>
  );
}

function FieldExtraAttrs({ field }: { field: ScriptField }) {
  const items: { label: string; value: string }[] = [];
  if (field.default !== undefined && field.default !== null) {
    items.push({
      label: '默认值',
      value: typeof field.default === 'object' ? JSON.stringify(field.default) : String(field.default),
    });
  }
  if (field.placeholder) items.push({ label: '占位提示', value: field.placeholder });
  if (typeof field.min === 'number') items.push({ label: '最小值', value: String(field.min) });
  if (typeof field.max === 'number') items.push({ label: '最大值', value: String(field.max) });
  if (typeof field.step === 'number') items.push({ label: '步长', value: String(field.step) });
  if (typeof field.min_length === 'number') items.push({ label: '最短', value: String(field.min_length) });
  if (typeof field.max_length === 'number') items.push({ label: '最长', value: String(field.max_length) });
  if (field.pattern) items.push({ label: '格式', value: field.pattern });
  if (typeof field.rows === 'number') items.push({ label: '行数', value: String(field.rows) });
  if (typeof field.min_items === 'number') items.push({ label: '最少项', value: String(field.min_items) });
  if (typeof field.max_items === 'number') items.push({ label: '最多项', value: String(field.max_items) });
  if (field.schemes && field.schemes.length > 0) items.push({ label: '协议', value: field.schemes.join(', ') });

  const showOptions = (field.type === 'select' || field.type === 'multiselect') && field.options && field.options.length > 0;
  if (items.length === 0 && !showOptions) return null;

  return (
    <div className="mt-3 space-y-2 border-t border-border pt-3">
      {items.length > 0 ? (
        <dl className="grid grid-cols-1 gap-x-3 gap-y-1 text-xs sm:grid-cols-2">
          {items.map((it) => (
            <div key={it.label} className="flex min-w-0 gap-1.5">
              <dt className="shrink-0 text-muted-foreground">{it.label}</dt>
              <dd className="truncate font-mono text-foreground/80">{it.value}</dd>
            </div>
          ))}
        </dl>
      ) : null}
      {showOptions ? (
        <div className="flex flex-wrap gap-1">
          {field.options!.map((o) => (
            <span key={o.value} className="rounded-md bg-muted px-1.5 py-0.5 text-xs text-muted-foreground" title={o.description ?? o.label}>
              {o.label}
            </span>
          ))}
        </div>
      ) : null}
    </div>
  );
}

function ReadmePanel({ md }: { md: string }) {
  if (!md || md.trim() === '') {
    return (
      <div className="panel">
        <EmptyState icon={ScrollText} title="脚本未提供 README.md" description="在脚本目录添加 README.md，这里会自动渲染。" />
      </div>
    );
  }
  return (
    <div className="panel min-w-0 p-5 sm:p-7 md:p-8">
      {/* 整段 README 作为单一横向滚动区:窄内容按视口换行,超宽表格/代码块整段横滑 */}
      <article className="prose prose-zinc min-w-0 max-w-none overflow-x-auto break-words text-sm dark:prose-invert prose-headings:font-semibold prose-a:break-all prose-a:text-primary prose-code:break-words prose-pre:rounded-xl prose-pre:bg-[#0d1017] prose-table:text-[13px]">
        <ReactMarkdown
          remarkPlugins={[remarkGfm]}
          components={{
            a: ({ ...props }) => <a {...props} target="_blank" rel="noopener noreferrer" />,
            code: ({ className, children, node, ...props }) => {
              const isInline = node?.position?.start.line === node?.position?.end.line;
              return (
                <code {...props} className={cn(className, isInline && 'break-all whitespace-normal')}>
                  {children}
                </code>
              );
            },
            table: ({ className, ...props }) => <table {...props} className={cn(className, 'min-w-max')} />,
            pre: ({ className, ...props }) => <pre {...props} className={cn(className, 'min-w-max')} />,
          }}
        >
          {md}
        </ReactMarkdown>
      </article>
    </div>
  );
}

function DetailSkeleton() {
  return (
    <div className="space-y-5">
      <Skeleton className="h-4 w-32" />
      <div className="flex items-center gap-4">
        <Skeleton className="size-14 rounded-2xl" />
        <div className="flex-1 space-y-2">
          <Skeleton className="h-7 w-1/3" />
          <Skeleton className="h-4 w-1/2" />
        </div>
      </div>
      <Skeleton className="h-28 w-full" />
      <Skeleton className="h-11 w-full max-w-xl" />
      <div className="grid gap-4 lg:grid-cols-3">
        <Skeleton className="h-[300px] lg:col-span-2" />
        <Skeleton className="h-[300px]" />
      </div>
    </div>
  );
}

export default ScriptDetail;
