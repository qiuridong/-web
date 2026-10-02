/**
 * 通知中心 · 渠道:卡片网格(类型图标砖 / 启用状态 / 上次测试结果 / 测试发送)+ 新建/编辑抽屉。
 * 请求失败与「没有渠道」严格区分:失败显示 QueryFeedback,绝不显示空态。
 */
import { useMemo, useState, type FormEvent } from 'react';
import {
  Bell,
  Globe,
  Loader2,
  Mail,
  MessageCircle,
  MoreHorizontal,
  Pencil,
  Plus,
  Send,
  Smartphone,
  Sparkles,
  Trash2,
  TriangleAlert,
  Webhook,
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
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import EmptyState from '@/components/common/EmptyState';
import SecretInput from '@/components/common/SecretInput';
import {
  useCreateChannel,
  useDeleteChannel,
  useNotificationChannels,
  useTestChannel,
  useUpdateChannel,
  type ChannelCreatePayload,
  type ChannelUpdatePayload,
  type NotificationChannel,
} from '@/api/hooks/notifications';
import { formatRelative } from '@/lib/format';
import { entityGradient } from '@/lib/entity-color';
import { cn } from '@/lib/utils';
import { StatusPill } from '@/components/common/StatusIndicator';
import { Skeleton } from '@/components/ui/skeleton';
import { CHANNEL_PRESETS } from '@/lib/notification-presets';
import { QueryFeedback } from '@/components/common/QueryFeedback';

function channelIcon(url: string | null | undefined) {
  const scheme = (url ?? '').split(':')[0]?.toLowerCase() ?? '';
  if (scheme.startsWith('tgram') || scheme.startsWith('telegram'))
    return MessageCircle;
  if (scheme === 'mailto' || scheme.startsWith('smtp')) return Mail;
  if (
    scheme.startsWith('ding') ||
    scheme.startsWith('lark') ||
    scheme.startsWith('wxteams')
  )
    return MessageCircle;
  if (
    scheme.startsWith('http') ||
    scheme.startsWith('json') ||
    scheme.startsWith('xml')
  )
    return Webhook;
  if (scheme.startsWith('sms') || scheme.startsWith('twilio'))
    return Smartphone;
  if (scheme.startsWith('bark')) return Bell;
  if (scheme === '' || scheme === 'null') return Globe;
  return Globe;
}

export function ChannelsPanel() {
  const {
    data: channels,
    isLoading,
    isError,
    error,
    refetch,
    dataUpdatedAt,
  } = useNotificationChannels();
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState<NotificationChannel | undefined>(
    undefined,
  );
  const [deleteTarget, setDeleteTarget] = useState<NotificationChannel | null>(
    null,
  );
  const remove = useDeleteChannel();
  const test = useTestChannel();

  function openCreate() {
    setEditing(undefined);
    setOpen(true);
  }

  function openEdit(c: NotificationChannel) {
    setEditing(c);
    setOpen(true);
  }

  function handleClose(o: boolean) {
    setOpen(o);
    if (!o) setEditing(undefined);
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="text-sm text-muted-foreground">
          {isLoading
            ? '正在加载渠道'
            : isError && !channels
              ? '渠道状态未获取'
              : channels && channels.length > 0
                ? `共 ${channels.length} 个渠道`
                : '尚未配置任何渠道'}
        </div>
        <Button size="sm" onClick={openCreate}>
          <Plus />
          新建渠道
        </Button>
      </div>

      {isError && (
        <QueryFeedback
          error={error}
          hasData={!!channels}
          updatedAt={dataUpdatedAt}
          onRetry={() => refetch()}
        />
      )}
      {isError && !channels ? null : isLoading ? (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3" role="status" aria-label="正在加载渠道">
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} className="h-[200px] rounded-2xl" />
          ))}
        </div>
      ) : !channels || channels.length === 0 ? (
        <div className="panel">
          <EmptyState
            icon={Bell}
            title="还没有通知渠道"
            description="配置 apprise URL（如 Telegram / 邮件 / 飞书 / 钉钉等）即可接收签到结果推送。"
            action={
              <Button onClick={openCreate}>
                <Sparkles />
                立即创建
              </Button>
            }
          />
        </div>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {channels.map((c) => (
            <ChannelCard
              key={c.id}
              channel={c}
              onTest={() => test.mutate({ id: c.id })}
              testing={test.isPending && test.variables?.id === c.id}
              onEdit={() => openEdit(c)}
              onDelete={() => setDeleteTarget(c)}
            />
          ))}
        </div>
      )}

      <ChannelSheet open={open} onOpenChange={handleClose} channel={editing} />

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
              确认删除渠道「{deleteTarget?.name}」？
            </AlertDialogTitle>
            <AlertDialogDescription>
              <strong className="text-foreground">将级联删除该渠道下的所有通知规则</strong>，不可恢复。
            </AlertDialogDescription>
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

interface ChannelCardProps {
  channel: NotificationChannel;
  testing: boolean;
  onTest: () => void;
  onEdit: () => void;
  onDelete: () => void;
}

function ChannelCard({
  channel,
  testing,
  onTest,
  onEdit,
  onDelete,
}: ChannelCardProps) {
  const maskedUrl = channel.apprise_url_masked ?? channel.apprise_url ?? null;
  const Icon = channelIcon(maskedUrl);
  const testState = channel.last_test_ok === true ? 'success' : channel.last_test_ok === false ? 'failure' : 'never_run';
  const testLabel = testState === 'success' ? '测试通过' : testState === 'failure' ? '测试失败' : '尚未测试';
  return (
    <article className={cn('panel flex min-w-0 flex-col', !channel.enabled && 'bg-surface-2/60')}>
      <div className="flex items-start gap-3 p-4 pb-3">
        <span
          className={cn('grid size-11 shrink-0 place-items-center rounded-xl text-white shadow-sm', !channel.enabled && 'opacity-55 grayscale')}
          style={{ backgroundImage: entityGradient(channel.type || channel.name) }}
          aria-hidden
        >
          <Icon className="size-5" />
        </span>
        <div className="min-w-0 flex-1">
          <h4 className="truncate text-sm font-semibold text-foreground">{channel.name}</h4>
          <p className="truncate text-xs text-muted-foreground">{channel.description || '类型：' + channel.type}</p>
        </div>
        {channel.enabled ? <Badge variant="success">启用</Badge> : <Badge variant="muted">停用</Badge>}
      </div>

      <p className="mx-4 truncate rounded-xl bg-surface-2 px-3 py-2 font-mono text-xs text-muted-foreground" title="地址以脱敏形式显示">
        {maskedUrl ?? '未配置推送地址'}
      </p>

      <div className="flex items-center gap-2 px-4 py-3 text-xs text-muted-foreground">
        <StatusPill size="sm" state={testState} label={testLabel} />
        {channel.last_test_at ? <span>{formatRelative(channel.last_test_at)}</span> : null}
      </div>

      <div className="mt-auto flex items-center gap-1.5 border-t border-border px-3 py-2.5">
        <Button variant="outline" size="sm" onClick={onTest} disabled={testing}>
          {testing ? <Loader2 className="animate-spin" /> : <Send />}
          测试发送
        </Button>
        <Button variant="ghost" size="sm" onClick={onEdit}>
          <Pencil />
          编辑
        </Button>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button variant="ghost" size="icon-sm" className="ml-auto" aria-label="更多渠道操作">
              <MoreHorizontal />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="w-44">
            <DropdownMenuLabel>渠道操作</DropdownMenuLabel>
            <DropdownMenuSeparator />
            <DropdownMenuItem onClick={onDelete} className="text-danger focus:text-danger [&_svg]:!text-danger">
              <Trash2 />
              删除渠道
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
    </article>
  );
}

interface ChannelSheetProps {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  channel?: NotificationChannel;
}

function ChannelSheet({ open, onOpenChange, channel }: ChannelSheetProps) {
  const isEdit = !!channel;
  const create = useCreateChannel();
  const update = useUpdateChannel();
  const submitting = create.isPending || update.isPending;

  const [name, setName] = useState('');
  const [apprise_url, setUrl] = useState('');
  const [urlTouched, setUrlTouched] = useState(false);
  const [description, setDescription] = useState('');
  const [enabled, setEnabled] = useState(true);
  const [presetId, setPresetId] = useState<string>('');

  const currentPreset = useMemo(
    () => CHANNEL_PRESETS.find((p) => p.id === presetId),
    [presetId],
  );

  // 在打开时初始化
  useMemo(() => {
    if (!open) return;
    setName(channel?.name ?? '');
    setUrl('');
    setUrlTouched(false);
    setDescription(channel?.description ?? '');
    setEnabled(channel?.enabled ?? true);
    setPresetId('');
  }, [open, channel]);

  function applyChannelPreset(id: string) {
    setPresetId(id);
    const preset = CHANNEL_PRESETS.find((p) => p.id === id);
    if (!preset) return;
    setUrl(preset.urlTemplate);
    setUrlTouched(true);
    if (preset.urlTemplate) {
      toast.info(
        '已填入示例 URL,请把占位符(如 BOT_TOKEN、CHAT_ID)换成你的实际值',
        {
          duration: 5000,
        },
      );
    }
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (!name.trim()) {
      toast.error('请填写名称');
      return;
    }
    if (isEdit && channel) {
      const payload: ChannelUpdatePayload = {
        name,
        description: description || undefined,
        enabled,
      };
      if (urlTouched && apprise_url.trim()) {
        payload.apprise_url = apprise_url.trim();
      }
      await update.mutateAsync({ id: channel.id, payload });
    } else {
      if (!apprise_url.trim()) {
        toast.error('请填写 apprise URL');
        return;
      }
      const payload: ChannelCreatePayload = {
        name,
        apprise_url: apprise_url.trim(),
        description: description || undefined,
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
          <SheetTitle>{isEdit ? '编辑渠道' : '新建渠道'}</SheetTitle>
          <SheetDescription>通过 apprise 支持 80+ 种渠道：Telegram、邮件、钉钉、飞书等。</SheetDescription>
        </SheetHeader>

        <form onSubmit={handleSubmit} className="flex min-h-0 flex-1 flex-col">
          <div className="flex-1 space-y-5 overflow-y-auto px-6 py-5 [scrollbar-gutter:stable]">
            <div className="space-y-1.5">
              <Label htmlFor="ch-name">
                名称<span className="ml-0.5 text-danger">*</span>
              </Label>
              <Input
                id="ch-name"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="例如 运维 TG / 个人邮箱"
              />
            </div>

            <div className="space-y-1.5">
              <Label>渠道类型预设</Label>
              <Select value={presetId} onValueChange={applyChannelPreset}>
                <SelectTrigger>
                  <SelectValue placeholder="选一个常用渠道，自动填入 URL 模板" />
                </SelectTrigger>
                <SelectContent className="max-h-[280px]">
                  {CHANNEL_PRESETS.map((p) => (
                    <SelectItem key={p.id} value={p.id}>
                      {p.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              {currentPreset && currentPreset.id !== 'custom' ? (
                <p className="text-xs leading-relaxed text-muted-foreground">
                  {currentPreset.helper}
                </p>
              ) : (
                <p className="text-xs text-muted-foreground">
                  选中后会把 URL 模板填到下方,你只需替换占位符;不熟悉可看{' '}
                  <a
                    href="https://github.com/caronc/apprise/wiki"
                    target="_blank"
                    rel="noopener noreferrer"
                    className="underline hover:text-foreground"
                  >
                    apprise wiki
                  </a>
                  。
                </p>
              )}
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="ch-url">
                Apprise URL
                {!isEdit && <span className="ml-0.5 text-danger">*</span>}
              </Label>
              <SecretInput
                id="ch-url"
                value={apprise_url}
                onChange={(v) => setUrl(v)}
                onTouched={() => setUrlTouched(true)}
                isSet={isEdit && !!(channel?.apprise_url_masked ?? channel?.apprise_url)}
                mode={isEdit ? 'edit' : 'create'}
                placeholder="tgram://BOTTOKEN/CHATID"
              />
              <p className="text-xs text-muted-foreground">
                默认以密文显示,点眼睛图标切换明文以编辑占位符。
              </p>
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="ch-desc">备注</Label>
              <Textarea
                id="ch-desc"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                rows={2}
                placeholder="给自己看的说明,可选"
              />
            </div>

            <div className="flex items-center gap-3">
              <Switch
                id="ch-enabled"
                checked={enabled}
                onCheckedChange={setEnabled}
              />
              <Label htmlFor="ch-enabled" className="text-sm font-normal">
                启用该渠道
              </Label>
            </div>
          </div>

          <SheetFooter className="flex shrink-0 flex-row-reverse gap-2 border-t border-border bg-popover px-6 py-4">
            <Button type="submit" disabled={submitting}>
              {submitting ? <Loader2 className="animate-spin" /> : null}
              {isEdit ? '保存修改' : '创建渠道'}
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
