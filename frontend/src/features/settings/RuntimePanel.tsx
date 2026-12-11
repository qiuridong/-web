/**
 * <RuntimePanel> — 系统运行参数配置面板
 *
 * 分组管理调度并发、日志保留与自动定时清理、脚本扫描与登录安全策略。
 * 每项设置独立保存并按服务端返回的生效时机提示；同时支持一键手动清理过期执行记录。
 */
import { useEffect, useState } from 'react';
import { Bell, Clock, Eraser, Loader2, ScanSearch, Save, type LucideIcon } from 'lucide-react';
import {
  useSettings,
  useUpdateSetting,
  type SettingValue,
} from '@/api/hooks/settings';
import { useCleanupRuns } from '@/api/hooks/runs';
import { QueryFeedback } from '@/components/common/QueryFeedback';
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
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Switch } from '@/components/ui/switch';
import { Skeleton } from '@/components/ui/skeleton';
import { Badge } from '@/components/ui/badge';
import { SectionCard } from '@/components/common/SectionCard';
const FIELDS = [
  {
    key: 'timezone',
    label: '调度时区',
    kind: 'text',
    note: '使用 IANA 时区名称，例如 Asia/Shanghai；保存后重新计算计划，不中断正在执行的任务。',
  },
  {
    key: 'concurrent_runs_max',
    label: '同时执行上限',
    kind: 'number',
    min: 1,
    max: 64,
    note: '降低上限时，现有任务自然结束后再放行新任务。',
  },
  {
    key: 'default_timeout_sec',
    label: '默认执行超时 / 秒',
    kind: 'number',
    min: 1,
    max: 86400,
    note: '实例和脚本未指定超时时使用。',
  },
  {
    key: 'default_max_log_bytes',
    label: '单次日志上限 / 字节',
    kind: 'number',
    min: 1024,
    max: 16777216,
    note: '分别限制标准输出与错误输出的保留大小。',
  },
  {
    key: 'runs_autoclean_enabled',
    label: '每日自动定时清理',
    kind: 'boolean',
    note: '默认开启；后台每日自动清理超过保留天数的执行记录、历史轮转日志归档、在线编辑旧备份与失败诊断截图。',
  },
  {
    key: 'retention_days',
    label: '日志与执行记录保留天数',
    kind: 'number',
    min: 1,
    max: 3650,
    note: '超过该天数的历史执行记录与磁盘过期归档将被自动回收（范围 1 ~ 3650 天）。',
  },
  {
    key: 'script_scan_interval_sec',
    label: '自动扫描间隔 / 秒',
    kind: 'number',
    min: 0,
    max: 86400,
    note: '设为 0 关闭定时扫描；手动扫描仍可使用。',
  },
  {
    key: 'script_scan_on_startup',
    label: '启动时扫描脚本',
    kind: 'boolean',
    note: '下一次启动服务时生效。',
  },
  {
    key: 'notify_on_first_failure_only',
    label: '连续失败仅首次通知',
    kind: 'boolean',
    note: '成功后重新开启下一轮首次失败通知；节点告警独立处理。',
  },
  {
    key: 'session_ttl_hours',
    label: '新会话有效期 / 小时',
    kind: 'number',
    min: 1,
    max: 720,
    note: '影响下一次登录，不延长已经创建的会话。',
  },
  {
    key: 'lockout_threshold',
    label: '错误密码锁定阈值',
    kind: 'number',
    min: 1,
    max: 1000,
    note: '登录失败达到此次数后暂时锁定该账户。',
  },
  {
    key: 'lockout_minutes',
    label: '账户锁定时长 / 分钟',
    kind: 'number',
    min: 1,
    max: 1440,
    note: '适用于后续触发的登录锁定。',
  },
] as const;
const APPLIES = {
  immediate: '即时生效',
  next_run: '下次执行',
  next_login: '后续登录',
  restart: '下次启动',
};
type Field = (typeof FIELDS)[number];
function SettingRow({
  field,
  setting,
}: {
  field: Field;
  setting: SettingValue;
}) {
  const mutation = useUpdateSetting();
  const [draft, setDraft] = useState<string | boolean>(
    field.kind === 'boolean'
      ? Boolean(setting.value)
      : String(setting.value ?? ''),
  );
  const [dirty, setDirty] = useState(false);
  const [validation, setValidation] = useState('');
  useEffect(() => {
    if (!dirty)
      setDraft(
        field.kind === 'boolean'
          ? Boolean(setting.value)
          : String(setting.value ?? ''),
      );
  }, [dirty, field.kind, setting.value]);
  const save = async () => {
    setValidation('');
    const value = field.kind === 'number' ? Number(draft) : draft;
    if (
      field.kind === 'number' &&
      (!String(draft).trim() ||
        !Number.isInteger(value) ||
        Number(value) < field.min ||
        Number(value) > field.max)
    ) {
      setValidation(`请输入 ${field.min} 至 ${field.max} 的整数`);
      return;
    }
    if (field.kind === 'text' && !String(value).trim()) {
      setValidation('此项不能为空');
      return;
    }
    try {
      await mutation.mutateAsync({ key: field.key, value });
      setDirty(false);
    } catch {
      /* Keep draft and show real API error. */
    }
  };
  return (
    <div className="border-b border-border py-4 first:pt-0 last:border-0 last:pb-0">
      <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center sm:gap-6">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <label htmlFor={'setting-' + field.key} className="text-sm font-medium">
              {field.label}
            </label>
            <Badge variant="muted">{setting.applies ? APPLIES[setting.applies] : '按服务端策略生效'}</Badge>
          </div>
          <p className="mt-1 max-w-xl text-[13px] leading-5 text-muted-foreground">{field.note}</p>
        </div>
        <div className="flex w-full min-w-0 items-center gap-2 sm:w-auto sm:shrink-0">
          {field.kind === 'boolean' ? (
            <Switch
              id={'setting-' + field.key}
              checked={Boolean(draft)}
              onCheckedChange={(value) => {
                setDraft(value);
                setDirty(true);
              }}
              disabled={mutation.isPending}
            />
          ) : (
            <Input
              id={'setting-' + field.key}
              className="min-w-0 flex-1 font-mono sm:w-48 sm:flex-none"
              type={field.kind === 'number' ? 'number' : 'text'}
              value={String(draft)}
              {...(field.kind === 'number' ? { min: field.min, max: field.max } : {})}
              onChange={(event) => {
                setDraft(event.target.value);
                setDirty(true);
              }}
              disabled={mutation.isPending}
            />
          )}
          <Button
            variant={dirty ? 'default' : 'outline'}
            size="sm"
            aria-label={'保存' + field.label}
            onClick={() => void save()}
            disabled={!dirty || mutation.isPending}
            className="ml-auto sm:ml-0"
          >
            {mutation.isPending ? <Loader2 className="animate-spin" /> : <Save />}
            保存
          </Button>
        </div>
      </div>
      {validation && (
        <p role="alert" className="mt-2 text-[13px] text-danger">
          {validation}
        </p>
      )}
      {mutation.isError && (
        <div className="mt-3">
          <QueryFeedback error={mutation.error} />
        </div>
      )}
    </div>
  );
}

/** 旧版后端若尚未返回新增的日志清理配置项时，在已有 settings 数据对象上提供兜底回显 */
const FALLBACK_SETTINGS: Partial<Record<Field['key'], SettingValue>> = {
  runs_autoclean_enabled: {
    key: 'runs_autoclean_enabled',
    value: true,
    is_secret: false,
    applies: 'immediate',
  },
  retention_days: {
    key: 'retention_days',
    value: 30,
    is_secret: false,
    applies: 'immediate',
  },
};

const GROUPS: {
  id: string;
  title: string;
  description: string;
  icon: LucideIcon;
  keys: Field['key'][];
}[] = [
  {
    id: 'schedule',
    title: '调度与执行',
    description: '时区、并发、超时与单次输出缓冲大小。',
    icon: Clock,
    keys: ['timezone', 'concurrent_runs_max', 'default_timeout_sec', 'default_max_log_bytes'],
  },
  {
    id: 'log-retention',
    title: '日志保留与定时清理',
    description:
      '主面板（app.log / error.log）与远程节点（agent.log / error.log）均已启用独立报错分流与按体积自动轮转，配合每日定时任务自动回收过期记录。',
    icon: Eraser,
    keys: ['runs_autoclean_enabled', 'retention_days'],
  },
  {
    id: 'script-scan',
    title: '脚本扫描',
    description: '自动发现 scripts/ 目录里新增或修改的脚本。',
    icon: ScanSearch,
    keys: ['script_scan_interval_sec', 'script_scan_on_startup'],
  },
  {
    id: 'security',
    title: '通知与登录安全',
    description: '失败通知节奏、会话有效期与密码锁定策略。',
    icon: Bell,
    keys: ['notify_on_first_failure_only', 'session_ttl_hours', 'lockout_threshold', 'lockout_minutes'],
  },
];

/** 手动触发清理操作区：复用 useCleanupRuns({ keep_days }) 并提供二次确认防误触 */
function ManualLogCleanupAction({ retentionDays }: { retentionDays: number }) {
  const cleanup = useCleanupRuns();
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [lastDeleted, setLastDeleted] = useState<number | null>(null);

  const keepDays =
    Number.isInteger(retentionDays) && retentionDays >= 1 && retentionDays <= 3650
      ? retentionDays
      : 30;

  return (
    <div className="border-t border-border pt-4">
      <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center sm:gap-6">
        <div className="min-w-0">
          <p className="text-sm font-medium text-foreground">手动回收历史记录</p>
          <p className="mt-1 max-w-xl text-[13px] leading-5 text-muted-foreground">
            按当前保留周期（{keepDays} 天）立即清理数据库中的过期执行记录；正在排队或运行中的任务受保护不会删除。
          </p>
          {lastDeleted !== null ? (
            <p role="status" className="mt-1.5 text-[13px] text-success">
              最近一次清理已完成，共移除 {lastDeleted} 条过期执行记录。
            </p>
          ) : null}
        </div>
        <div className="flex shrink-0 items-center">
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={cleanup.isPending}
            onClick={() => setConfirmOpen(true)}
          >
            {cleanup.isPending ? <Loader2 className="animate-spin" /> : <Eraser />}
            立即清理过期日志
          </Button>
        </div>
      </div>

      {cleanup.isError ? (
        <div className="mt-3">
          <QueryFeedback error={cleanup.error} />
        </div>
      ) : null}

      <AlertDialog open={confirmOpen} onOpenChange={setConfirmOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>确认立即清理过期日志？</AlertDialogTitle>
            <AlertDialogDescription>
              将立即删除早于 {keepDays} 天的历史执行记录（含标准输出与错误输出日志），该操作不可恢复。正在排队或执行中的任务不受影响。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={cleanup.isPending}>取消</AlertDialogCancel>
            <AlertDialogAction
              className="bg-danger text-danger-foreground hover:bg-danger/90"
              disabled={cleanup.isPending}
              onClick={(event) => {
                event.preventDefault();
                cleanup.mutate(
                  { keep_days: keepDays },
                  {
                    onSuccess: (res) => {
                      setLastDeleted(res.deleted);
                      setConfirmOpen(false);
                    },
                  },
                );
              }}
            >
              {cleanup.isPending ? <Loader2 className="animate-spin" /> : <Eraser />}
              确认清理
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}

export function RuntimePanel() {
  const query = useSettings();
  const settingsData = query.data;
  const hasLoadedSettings = Boolean(settingsData && Object.keys(settingsData).length > 0);
  const rawRetention = Number(settingsData?.retention_days?.value ?? 30);

  return (
    <div className="flex flex-col gap-4 sm:gap-5">
      <p className="text-[13px] leading-6 text-muted-foreground">
        每项独立保存，生效时点由服务端返回；打开页面不会修改任何运行配置。
      </p>
      {query.isError && (
        <QueryFeedback
          error={query.error}
          hasData={!!query.data}
          updatedAt={query.dataUpdatedAt}
          onRetry={() => query.refetch()}
        />
      )}
      {query.isPending ? (
        <Skeleton className="h-72 w-full rounded-2xl" />
      ) : (
        GROUPS.map((group) => {
          if (!settingsData) return null;
          const entries = FIELDS.filter((field) => group.keys.includes(field.key))
            .map((field) => ({
              field,
              setting:
                settingsData[field.key] ??
                (hasLoadedSettings ? FALLBACK_SETTINGS[field.key] : undefined),
            }))
            .filter(
              (item): item is { field: Field; setting: SettingValue } => Boolean(item.setting),
            );
          if (!entries.length) return null;
          return (
            <SectionCard
              key={group.id}
              id={`runtime-${group.id}`}
              title={group.title}
              description={group.description}
              icon={group.icon}
            >
              {entries.map(({ field, setting }) => (
                <SettingRow key={field.key} field={field} setting={setting} />
              ))}
              {group.id === 'log-retention' ? (
                <ManualLogCleanupAction retentionDays={rawRetention} />
              ) : null}
            </SectionCard>
          );
        })
      )}
    </div>
  );
}
