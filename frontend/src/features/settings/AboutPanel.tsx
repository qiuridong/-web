import { Activity, Clock, Database, Radio, RefreshCw, ShieldAlert, ShieldCheck } from 'lucide-react';
import { useSettings } from '@/api/hooks/settings';
import { useReadiness } from '@/api/hooks/readiness';
import { Button } from '@/components/ui/button';
import { QueryFeedback } from '@/components/common/QueryFeedback';
import { SectionCard } from '@/components/common/SectionCard';
import { StatusPill } from '@/components/common/StatusIndicator';

export function AboutPanel() {
  const settings = useSettings();
  const readiness = useReadiness();
  const localTimezone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  return (
    <div className="grid gap-4 sm:gap-5 lg:grid-cols-2">
      <SectionCard
        title="服务就绪"
        description="存活只说明进程在运行；就绪同时验证存储与调度器。"
        icon={Activity}
        actions={
          <Button variant="outline" size="sm" disabled={readiness.isFetching} onClick={() => readiness.refetch()}>
            <RefreshCw className={readiness.isFetching ? 'animate-spin' : ''} />
            重新检查
          </Button>
        }
      >
        {readiness.isError ? (
          <QueryFeedback error={readiness.error} onRetry={() => readiness.refetch()} />
        ) : (
          <ul className="space-y-2.5">
            {[
              { key: 'database', label: '数据库与迁移字段', Icon: Database },
              { key: 'scheduler', label: '任务调度器', Icon: Radio },
            ].map(({ key, label, Icon }) => {
              const ok = readiness.data?.checks[key as 'database' | 'scheduler'];
              return (
                <li key={key} className="flex items-center gap-3 rounded-xl border border-border bg-surface-2/60 px-3.5 py-3">
                  <span className="grid size-9 place-items-center rounded-[10px] bg-card text-muted-foreground shadow-xs">
                    <Icon size={16} aria-hidden />
                  </span>
                  <span className="text-sm font-medium">{label}</span>
                  <span className="ml-auto">
                    {readiness.isPending ? (
                      <StatusPill size="sm" state="pending" label="检查中" />
                    ) : ok ? (
                      <StatusPill size="sm" state="success" label="已就绪" />
                    ) : (
                      <StatusPill size="sm" state="failure" label="未就绪" />
                    )}
                  </span>
                </li>
              );
            })}
          </ul>
        )}
      </SectionCard>
      <SectionCard title="时间口径" description="同一时刻，在每个地方都表达清楚。" icon={Clock}>
        <dl className="space-y-2.5 text-[13px]">
          {[
            { label: '计划执行时区', value: String(settings.data?.timezone?.value ?? '未获取') },
            { label: '浏览器显示时区', value: localTimezone },
            { label: '服务端时间传输', value: 'ISO 8601 / UTC' },
          ].map((row) => (
            <div key={row.label} className="flex items-center justify-between gap-3 border-b border-dashed border-border pb-2.5">
              <dt className="text-muted-foreground">{row.label}</dt>
              <dd className="font-mono font-medium">{row.value}</dd>
            </div>
          ))}
        </dl>
        <p className="mt-4 text-[13px] leading-6 text-muted-foreground">
          计划按调度时区执行；界面里的绝对与相对时间统一从 UTC 转换为浏览器本地时间显示，不会改变任务实际执行时刻。
        </p>
      </SectionCard>
      <SectionCard title="数据与密钥" description="你的配置，仍由你掌握。" icon={ShieldCheck} className="lg:col-span-2">
        <p className="text-[13px] leading-6 text-muted-foreground">
          实例密钥和通知渠道使用 Fernet 加密。请独立备份 encryption.key：数据库备份与主密钥必须配套，主密钥丢失后加密配置将无法解密。
        </p>
        <p className="mt-3 flex items-center gap-2 rounded-xl bg-warning/[0.08] px-3.5 py-2.5 text-[13px] text-warning">
          <ShieldAlert size={16} className="shrink-0" aria-hidden />
          上传脚本的预运行会执行其代码，仅运行你信任的脚本。
        </p>
      </SectionCard>
    </div>
  );
}
