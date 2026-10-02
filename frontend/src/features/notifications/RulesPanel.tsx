/**
 * 通知中心 · 规则:把「事件 → 渠道」绑定起来。
 * 桌面表格、手机卡片二选一渲染;匹配优先级实例 > 脚本 > 全局,同一渠道只触发最具体的一条。
 */
import { useMemo, useRef, useState, type FormEvent } from 'react';
import type { ColumnDef } from '@tanstack/react-table';
import {
  ArrowRight,
  Bell,
  BookOpen,
  Loader2,
  Pencil,
  Plus,
  Sparkles,
  Timer,
  Trash2,
  TriangleAlert,
  PlugZap,
  Shuffle,
} from 'lucide-react';
import { toast } from 'sonner';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Switch } from '@/components/ui/switch';
import { Textarea } from '@/components/ui/textarea';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet';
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
import DataTable from '@/components/common/DataTable';
import EmptyState from '@/components/common/EmptyState';
import {
  useCreateRule,
  useDeleteRule,
  useNotificationChannels,
  useNotificationRules,
  useUpdateRule,
  type NotificationEvent,
  type NotificationRule,
  type NotificationScope,
  type RuleCreatePayload,
  type RuleUpdatePayload,
} from '@/api/hooks/notifications';
import { useScripts } from '@/api/hooks/scripts';
import { useInstances } from '@/api/hooks/instances';
import {
  TEMPLATE_FIELD_GROUPS,
  TEMPLATE_FORMAT_NOTE,
  TEMPLATE_PRESETS,
} from '@/lib/notification-presets';
import { QueryFeedback } from '@/components/common/QueryFeedback';
import { StatusDot } from '@/components/common/StatusIndicator';
import { useIsMobile } from '@/hooks/use-mobile';

const SCOPE_LABEL: Record<NotificationScope, string> = {
  global: '全局',
  script: '脚本',
  instance: '实例',
};

const EVENT_LABEL: Record<string, string> = {
  any: '任意结果',
  success: '成功',
  failure: '失败',
  error: '错误',
  timeout: '超时',
  node_offline: '节点掉线',
  node_recovered: '节点恢复',
  node_resource: '资源超阈值',
  node_normal: '资源恢复',
  node_metrics: '采集中断',
  node_metrics_ok: '采集恢复',
  relay_activated: '接力启动',
};

const EVENT_TONE: Record<string, 'success' | 'danger' | 'warning' | 'info' | 'soft' | 'muted'> = {
  any: 'soft',
  success: 'success',
  failure: 'danger',
  error: 'danger',
  timeout: 'warning',
  node_offline: 'danger',
  node_recovered: 'success',
  node_resource: 'warning',
  node_normal: 'success',
  node_metrics: 'warning',
  node_metrics_ok: 'success',
  relay_activated: 'info',
};

function scopeDetail(r: NotificationRule): string {
  if (r.scope === 'global') return '所有脚本';
  return [r.script?.name, r.instance?.name].filter(Boolean).join(' / ') || '—';
}

function throttleLabel(seconds: number): string {
  if (!seconds) return '不限';
  if (seconds % 3600 === 0) return `${seconds / 3600} 小时`;
  if (seconds % 60 === 0) return `${seconds / 60} 分钟`;
  return `${seconds} 秒`;
}

export function RulesPanel() {
  const {
    data: rules,
    isLoading,
    isError,
    error,
    refetch,
    dataUpdatedAt,
  } = useNotificationRules();
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState<NotificationRule | undefined>(
    undefined,
  );
  const [deleteTarget, setDeleteTarget] = useState<NotificationRule | null>(
    null,
  );
  const remove = useDeleteRule();
  const isMobile = useIsMobile();

  function openCreate() {
    setEditing(undefined);
    setOpen(true);
  }

  function openEdit(r: NotificationRule) {
    setEditing(r);
    setOpen(true);
  }

  function handleClose(o: boolean) {
    setOpen(o);
    if (!o) setEditing(undefined);
  }

  const columns = useMemo<ColumnDef<NotificationRule>[]>(
    () => [
      {
        accessorKey: 'name',
        header: '规则',
        cell: ({ row }) => (
          <div className="flex min-w-0 items-center gap-2.5">
            <StatusDot
              state={row.original.enabled ? 'success' : 'disabled'}
              label={row.original.enabled ? '启用' : '停用'}
              showLabel={false}
            />
            <span className="truncate text-sm font-medium">{row.original.name}</span>
          </div>
        ),
      },
      {
        accessorKey: 'scope',
        header: '作用范围',
        cell: ({ row }) => (
          <div className="flex min-w-0 items-center gap-1.5 text-[13px]">
            <Badge variant="outline">{SCOPE_LABEL[row.original.scope] ?? row.original.scope}</Badge>
            <span className="truncate text-muted-foreground">{scopeDetail(row.original)}</span>
          </div>
        ),
      },
      {
        accessorKey: 'event',
        header: '事件 → 渠道',
        cell: ({ row }) => (
          <div className="flex min-w-0 items-center gap-1.5 text-[13px]">
            <Badge variant={EVENT_TONE[row.original.event] ?? 'muted'}>
              {EVENT_LABEL[row.original.event] ?? row.original.event}
            </Badge>
            <ArrowRight className="size-3.5 shrink-0 text-muted-foreground" aria-hidden />
            <span className="truncate">{row.original.channel?.name ?? `#${row.original.channel_id}`}</span>
          </div>
        ),
      },
      {
        accessorKey: 'min_interval_sec',
        header: '节流',
        cell: ({ getValue }) => (
          <span className="text-[13px] text-muted-foreground num">{throttleLabel((getValue() as number) ?? 0)}</span>
        ),
      },
      {
        id: 'actions',
        header: '',
        enableHiding: false,
        cell: ({ row }) => (
          <div className="flex justify-end gap-1">
            <Button
              variant="ghost"
              size="icon-sm"
              onClick={(e) => {
                e.stopPropagation();
                openEdit(row.original);
              }}
              aria-label="编辑"
            >
              <Pencil />
            </Button>
            <Button
              variant="ghost"
              size="icon-sm"
              className="text-danger hover:text-danger"
              onClick={(e) => {
                e.stopPropagation();
                setDeleteTarget(row.original);
              }}
              aria-label="删除"
            >
              <Trash2 />
            </Button>
          </div>
        ),
      },
    ],
    [],
  );

  const emptyState = (
    <EmptyState
      icon={Bell}
      title="尚未配置规则"
      description="规则把「事件 → 渠道」绑定起来，例如「所有脚本失败 → 运维 TG」。"
      action={
        <Button onClick={openCreate}>
          <Sparkles />
          新建规则
        </Button>
      }
    />
  );

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="text-sm text-muted-foreground">
          {rules && rules.length > 0 ? `共 ${rules.length} 条规则` : '尚未配置任何规则'}
        </div>
        <Button size="sm" onClick={openCreate}>
          <Plus />
          新建规则
        </Button>
      </div>

      {isError && (
        <QueryFeedback error={error} hasData={!!rules} updatedAt={dataUpdatedAt} onRetry={() => refetch()} />
      )}
      {(!isError || !!rules) &&
        (isMobile ? (
          isLoading ? (
            <div className="panel h-40 skeleton-shimmer" role="status" aria-label="正在加载规则" />
          ) : rules && rules.length ? (
            <ul className="grid gap-3">
              {rules.map((rule) => (
                <li key={rule.id}>
                  <button
                    type="button"
                    onClick={() => openEdit(rule)}
                    className="panel flex w-full flex-col gap-2.5 p-4 text-left transition-colors active:bg-accent/60"
                  >
                    <div className="flex items-center gap-2">
                      <StatusDot
                        state={rule.enabled ? 'success' : 'disabled'}
                        label={rule.enabled ? '启用' : '停用'}
                        showLabel={false}
                      />
                      <span className="min-w-0 flex-1 truncate text-sm font-semibold">{rule.name}</span>
                      <Badge variant="outline">{SCOPE_LABEL[rule.scope] ?? rule.scope}</Badge>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5 text-[13px]">
                      <Badge variant={EVENT_TONE[rule.event] ?? 'muted'}>{EVENT_LABEL[rule.event] ?? rule.event}</Badge>
                      <ArrowRight className="size-3.5 text-muted-foreground" aria-hidden />
                      <span className="truncate">{rule.channel?.name ?? `#${rule.channel_id}`}</span>
                    </div>
                    <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
                      <span className="truncate">{scopeDetail(rule)}</span>
                      <span aria-hidden>·</span>
                      <Timer className="size-3.5" aria-hidden />
                      {throttleLabel(rule.min_interval_sec ?? 0)}
                    </p>
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <div className="panel">{emptyState}</div>
          )
        ) : (
          <DataTable<NotificationRule, unknown>
            columns={columns}
            data={rules ?? []}
            loading={isLoading}
            onRowClick={(r) => openEdit(r)}
            empty={emptyState}
            hideColumnVisibility
          />
        ))}

      <RuleSheet open={open} onOpenChange={handleClose} rule={editing} />

      <AlertDialog
        open={!!deleteTarget}
        onOpenChange={(o) => !o && setDeleteTarget(null)}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle className="flex items-center gap-2.5">
              <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-danger/10 text-danger">
                <TriangleAlert className="size-[18px]" aria-hidden />
              </span>
              确认删除规则「{deleteTarget?.name}」？
            </AlertDialogTitle>
            <AlertDialogDescription>规则将立即停用，不可恢复。</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={remove.isPending}>
              取消
            </AlertDialogCancel>
            <AlertDialogAction
              className="bg-danger text-danger-foreground hover:bg-danger/90"
              disabled={remove.isPending}
              onClick={(e) => {
                e.preventDefault();
                if (!deleteTarget) return;
                remove.mutate(deleteTarget.id, {
                  onSuccess: () => setDeleteTarget(null),
                });
              }}
            >
              {remove.isPending ? <Loader2 className="animate-spin" /> : <Trash2 />}
              确认删除
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}

interface RuleSheetProps {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  rule?: NotificationRule;
}

function RuleSheet({ open, onOpenChange, rule }: RuleSheetProps) {
  const isEdit = !!rule;
  const create = useCreateRule();
  const update = useUpdateRule();
  const submitting = create.isPending || update.isPending;

  const { data: channels } = useNotificationChannels();
  const { data: scripts } = useScripts();

  const [name, setName] = useState('');
  const [scope, setScope] = useState<NotificationScope>('global');
  const [scriptId, setScriptId] = useState<number | undefined>(undefined);
  const [instanceId, setInstanceId] = useState<number | undefined>(undefined);
  const [event, setEvent] = useState<NotificationEvent>('failure');
  const [channelId, setChannelId] = useState<number | undefined>(undefined);
  const [template, setTemplate] = useState('');
  const [minInterval, setMinInterval] = useState('0');
  const [enabled, setEnabled] = useState(true);
  const [templatePresetId, setTemplatePresetId] = useState<string>('');
  const [showFields, setShowFields] = useState(false);
  const templateRef = useRef<HTMLTextAreaElement | null>(null);

  const currentTemplatePreset = useMemo(
    () => TEMPLATE_PRESETS.find((p) => p.id === templatePresetId),
    [templatePresetId],
  );

  // 当 scope=instance 时按 script_id 拉实例
  const scriptSlug = useMemo(() => {
    return scripts?.find((s) => s.id === scriptId)?.slug;
  }, [scripts, scriptId]);
  const { data: instances } = useInstances(
    { script_slug: scriptSlug },
    scope === 'instance' && !!scriptSlug,
  );

  useMemo(() => {
    if (!open) return;
    setName(rule?.name ?? '');
    setScope(rule?.scope ?? 'global');
    setScriptId(rule?.script_id ?? undefined);
    setInstanceId(rule?.instance_id ?? undefined);
    setEvent(rule?.event ?? 'failure');
    setChannelId(rule?.channel_id ?? undefined);
    setTemplate(rule?.template ?? '');
    setMinInterval(String(rule?.min_interval_sec ?? 0));
    setEnabled(rule?.enabled ?? true);
    setTemplatePresetId('');
    setShowFields(false);
  }, [open, rule]);

  function applyTemplatePreset(id: string) {
    setTemplatePresetId(id);
    const preset = TEMPLATE_PRESETS.find((p) => p.id === id);
    if (!preset) return;
    if (template && template.trim() && template !== preset.content) {
      // 用户已经写过内容,提示一下再覆盖(直接覆盖,toast 告知)
      toast.info('已用预设模板覆盖你的输入', { duration: 3000 });
    }
    setTemplate(preset.content);
  }

  function insertField(snippet: string) {
    const el = templateRef.current;
    if (!el) {
      setTemplate((t) => (t ? `${t}${snippet}` : snippet));
      return;
    }
    const start = el.selectionStart ?? template.length;
    const end = el.selectionEnd ?? template.length;
    const next = template.slice(0, start) + snippet + template.slice(end);
    setTemplate(next);
    // 等下一帧把光标定位到插入末尾
    requestAnimationFrame(() => {
      el.focus();
      const caret = start + snippet.length;
      el.setSelectionRange(caret, caret);
    });
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (!name.trim()) {
      toast.error('请填写规则名');
      return;
    }
    if (!channelId) {
      toast.error('请选择渠道');
      return;
    }
    if ((scope === 'script' || scope === 'instance') && !scriptId) {
      toast.error('请选择脚本');
      return;
    }
    if (scope === 'instance' && !instanceId) {
      toast.error('请选择实例');
      return;
    }

    const intervalNum = Number(minInterval);
    if (isEdit && rule) {
      const payload: RuleUpdatePayload = {
        name,
        scope,
        script_id: scope === 'global' ? null : scriptId,
        instance_id: scope === 'instance' ? instanceId : null,
        event,
        channel_id: channelId,
        template: template || null,
        min_interval_sec: Number.isFinite(intervalNum) ? intervalNum : 0,
        enabled,
      };
      await update.mutateAsync({ id: rule.id, payload });
    } else {
      const payload: RuleCreatePayload = {
        name,
        scope,
        script_id: scope === 'global' ? undefined : scriptId,
        instance_id: scope === 'instance' ? instanceId : undefined,
        event,
        channel_id: channelId,
        template: template || undefined,
        min_interval_sec: Number.isFinite(intervalNum) ? intervalNum : 0,
        enabled,
      };
      await create.mutateAsync(payload);
    }
    onOpenChange(false);
  }

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent
        side="right"
        className="flex w-full flex-col gap-0 p-0 sm:max-w-md"
      >
        <SheetHeader className="shrink-0 border-b border-border px-6 pb-4 pt-6">
          <SheetTitle>{isEdit ? '编辑规则' : '新建规则'}</SheetTitle>
          <SheetDescription>匹配优先级：实例 &gt; 脚本 &gt; 全局，同一渠道只触发最具体的一条。</SheetDescription>
        </SheetHeader>

        <form onSubmit={handleSubmit} className="flex min-h-0 flex-1 flex-col">
          <div className="flex-1 space-y-5 overflow-y-auto px-6 py-5 [scrollbar-gutter:stable]">
            <div className="space-y-1.5">
              <Label htmlFor="r-name">
                规则名<span className="ml-0.5 text-danger">*</span>
              </Label>
              <Input
                id="r-name"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="例如 失败时通知运维"
               
              />
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <Label>作用域</Label>
                <Select
                  value={scope}
                  onValueChange={(v) => setScope(v as NotificationScope)}
                  disabled={
                    event.startsWith('node_') || event === 'relay_activated'
                  }
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent className="max-h-[280px]">
                    <SelectItem value="global">全局</SelectItem>
                    <SelectItem value="script">脚本</SelectItem>
                    <SelectItem value="instance">实例</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1.5">
                <Label>事件</Label>
                <Select
                  value={event}
                  onValueChange={(v) => {
                    const ev = v as NotificationEvent;
                    setEvent(ev);
                    // 节点/接力事件固定全局(后端只匹配 scope=global 的非 run 规则)
                    if (ev.startsWith('node_') || ev === 'relay_activated') {
                      setScope('global');
                      setScriptId(undefined);
                      setInstanceId(undefined);
                    }
                  }}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent className="max-h-[280px]">
                    <SelectItem value="any">任意(运行)</SelectItem>
                    <SelectItem value="success">成功</SelectItem>
                    <SelectItem value="failure">失败</SelectItem>
                    <SelectItem value="error">错误</SelectItem>
                    <SelectItem value="timeout">超时</SelectItem>
                    <SelectItem value="node_offline">
                      <span className="inline-flex items-center gap-2">
                        <PlugZap className="size-3.5 shrink-0 text-danger" />
                        节点掉线
                      </span>
                    </SelectItem>
                    <SelectItem value="relay_activated">
                      <span className="inline-flex items-center gap-2">
                        <Shuffle className="size-3.5 shrink-0 text-accent-2" />
                        实例接力已启动
                      </span>
                    </SelectItem>
                    <SelectItem value="node_recovered">节点恢复在线</SelectItem>
                    <SelectItem value="node_resource">
                      资源持续超阈值
                    </SelectItem>
                    <SelectItem value="node_normal">资源恢复正常</SelectItem>
                    <SelectItem value="node_metrics">指标采集中断</SelectItem>
                    <SelectItem value="node_metrics_ok">
                      指标采集恢复
                    </SelectItem>
                  </SelectContent>
                </Select>
              </div>
            </div>

            {scope === 'script' || scope === 'instance' ? (
              <div className="space-y-1.5">
                <Label>脚本</Label>
                <Select
                  value={scriptId ? String(scriptId) : ''}
                  onValueChange={(v) => {
                    setScriptId(v ? Number(v) : undefined);
                    setInstanceId(undefined);
                  }}
                >
                  <SelectTrigger>
                    <SelectValue placeholder="选择脚本" />
                  </SelectTrigger>
                  <SelectContent className="max-h-[280px]">
                    {(scripts ?? []).map((s) => (
                      <SelectItem key={s.id} value={String(s.id)}>
                        {s.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            ) : null}

            {scope === 'instance' ? (
              <div className="space-y-1.5">
                <Label>实例</Label>
                <Select
                  value={instanceId ? String(instanceId) : ''}
                  onValueChange={(v) =>
                    setInstanceId(v ? Number(v) : undefined)
                  }
                  disabled={!scriptId || !instances || instances.length === 0}
                >
                  <SelectTrigger>
                    <SelectValue
                      placeholder={
                        !scriptId
                          ? '请先选脚本'
                          : !instances?.length
                            ? '该脚本无实例'
                            : '选择实例'
                      }
                    />
                  </SelectTrigger>
                  <SelectContent className="max-h-[280px]">
                    {(instances ?? []).map((i) => (
                      <SelectItem key={i.id} value={String(i.id)}>
                        {i.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            ) : null}

            <div className="space-y-1.5">
              <Label>
                渠道<span className="ml-0.5 text-danger">*</span>
              </Label>
              <Select
                value={channelId ? String(channelId) : ''}
                onValueChange={(v) => setChannelId(v ? Number(v) : undefined)}
              >
                <SelectTrigger>
                  <SelectValue placeholder="选择推送渠道" />
                </SelectTrigger>
                <SelectContent className="max-h-[280px]">
                  {(channels ?? []).map((c) => (
                    <SelectItem key={c.id} value={String(c.id)}>
                      {c.name} · {c.type}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="r-interval">节流间隔(秒,0 = 不限)</Label>
              <Input
                id="r-interval"
                type="number"
                min={0}
                value={minInterval}
                onChange={(e) => setMinInterval(e.target.value)}
                className="num"
              />
            </div>

            <div className="space-y-1.5">
              <div className="flex items-center justify-between gap-2">
                <Label htmlFor="r-tpl">自定义模板(可选,Jinja2)</Label>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="text-muted-foreground hover:text-foreground"
                  onClick={() => setShowFields((s) => !s)}
                  aria-pressed={showFields}
                >
                  <BookOpen />
                  字段速查
                </Button>
              </div>
              <Select
                value={templatePresetId}
                onValueChange={applyTemplatePreset}
              >
                <SelectTrigger>
                  <SelectValue placeholder="选预设模板(可选,选中后会覆盖下方内容)" />
                </SelectTrigger>
                <SelectContent className="max-h-[280px]">
                  {TEMPLATE_PRESETS.map((p) => (
                    <SelectItem key={p.id} value={p.id}>
                      {p.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              {currentTemplatePreset ? (
                <p className="text-xs leading-relaxed text-muted-foreground">
                  {currentTemplatePreset.description}
                </p>
              ) : null}
              <Textarea
                ref={templateRef}
                id="r-tpl"
                value={template}
                onChange={(e) => setTemplate(e.target.value)}
                rows={8}
                placeholder="留空使用默认模板;或从上方下拉选预设,再按需调整"
                className="font-mono text-xs"
              />
              <p className="text-xs text-muted-foreground">
                {TEMPLATE_FORMAT_NOTE}
              </p>

              {showFields ? (
                <div className="mt-2 space-y-3 rounded-xl border border-border bg-surface-2 p-3.5">
                  <p className="text-xs text-muted-foreground">
                    点击下方任意字段即可插入到模板光标位置。
                  </p>
                  {TEMPLATE_FIELD_GROUPS.map((group) => (
                    <div key={group.label} className="space-y-1">
                      <div className="text-xs font-semibold text-foreground">
                        {group.label}
                      </div>
                      <div className="flex flex-wrap gap-1">
                        {group.fields.map((f) => (
                          <button
                            type="button"
                            key={f.name}
                            onClick={() => insertField(f.name)}
                            title={f.note ?? f.name}
                            className="rounded-md border border-border bg-card px-1.5 py-0.5 font-mono text-[11.5px] text-foreground transition-colors hover:border-primary/40 hover:bg-primary/[0.06]"
                          >
                            {f.name}
                          </button>
                        ))}
                      </div>
                    </div>
                  ))}
                </div>
              ) : null}
            </div>

            <div className="flex items-center gap-3">
              <Switch
                id="r-enabled"
                checked={enabled}
                onCheckedChange={setEnabled}
              />
              <Label htmlFor="r-enabled" className="text-sm font-normal">
                启用该规则
              </Label>
            </div>
          </div>

          <SheetFooter className="flex shrink-0 flex-row-reverse gap-2 border-t border-border bg-popover px-6 py-4">
            <Button type="submit" disabled={submitting}>
              {submitting ? <Loader2 className="animate-spin" /> : null}
              {isEdit ? '保存修改' : '创建规则'}
            </Button>
            <Button
              type="button"
              variant="outline"
              onClick={() => onOpenChange(false)}
              disabled={submitting}
            >
              取消
            </Button>
          </SheetFooter>
        </form>
      </SheetContent>
    </Sheet>
  );
}
