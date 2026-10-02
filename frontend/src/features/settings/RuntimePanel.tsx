import { useEffect, useState } from 'react';
import { Bell, Clock, Loader2, ScanSearch, Save, type LucideIcon } from 'lucide-react';
import {
  useSettings,
  useUpdateSetting,
  type SettingValue,
} from '@/api/hooks/settings';
import { QueryFeedback } from '@/components/common/QueryFeedback';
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

const GROUPS: { title: string; description: string; icon: LucideIcon; keys: Field['key'][] }[] = [
  {
    title: '调度与执行',
    description: '时区、并发、超时与日志保留。',
    icon: Clock,
    keys: ['timezone', 'concurrent_runs_max', 'default_timeout_sec', 'default_max_log_bytes'],
  },
  {
    title: '脚本扫描',
    description: '自动发现 scripts/ 目录里新增或修改的脚本。',
    icon: ScanSearch,
    keys: ['script_scan_interval_sec', 'script_scan_on_startup'],
  },
  {
    title: '通知与登录安全',
    description: '失败通知节奏、会话有效期与密码锁定策略。',
    icon: Bell,
    keys: ['notify_on_first_failure_only', 'session_ttl_hours', 'lockout_threshold', 'lockout_minutes'],
  },
];

export function RuntimePanel() {
  const query = useSettings();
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
          const fields = FIELDS.filter((field) => group.keys.includes(field.key) && query.data?.[field.key]);
          if (!fields.length) return null;
          return (
            <SectionCard key={group.title} title={group.title} description={group.description} icon={group.icon}>
              {fields.map((field) => (
                <SettingRow key={field.key} field={field} setting={query.data![field.key]!} />
              ))}
            </SectionCard>
          );
        })
      )}
    </div>
  );
}
