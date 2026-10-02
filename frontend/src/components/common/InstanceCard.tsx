/**
 * <InstanceCard> — 实例卡片(脚本详情「实例」标签 + 手机端实例列表共用)
 *
 * 名称与状态徽标 → 最近 12 次执行条 → 调度说明(instanceSchedule 的真实语义)→ 操作。
 * 上次结果用 StatusPill(role=status),禁用 / 暂停 / 代班用普通徽标,两类信息互不冒充。
 */
import {
  CalendarClock,
  Loader2,
  MoreHorizontal,
  Pause,
  Play,
  PlayCircle,
  RotateCcw,
  Settings2,
  Shuffle,
  Trash2,
} from 'lucide-react';

import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { EntityIcon } from '@/components/common/EntityIcon';
import { RunStrip } from '@/components/common/RunStrip';
import { StatusPill } from '@/components/common/StatusIndicator';
import type { InstanceListItem } from '@/api/hooks/instances';
import { instanceSchedule, isInstancePaused } from '@/lib/instance-state';
import { toRunState } from '@/lib/run-state';
import { cn } from '@/lib/utils';

export interface InstanceCardProps {
  instance: InstanceListItem;
  now: number;
  /** 跨脚本列表里显示所属脚本(图标 + 名称) */
  script?: { slug: string; name: string; icon_svg?: string | null };
  onOpen?: () => void;
  onEdit?: () => void;
  onTrigger: () => void;
  onToggle: () => void;
  onPause: () => void;
  onResume: () => void;
  onDelete: () => void;
  triggerPending: boolean;
}

export function InstanceCard({
  instance,
  now,
  script,
  onOpen,
  onEdit,
  onTrigger,
  onToggle,
  onPause,
  onResume,
  onDelete,
  triggerPending,
}: InstanceCardProps) {
  const paused = isInstancePaused(instance, now);
  const schedule = instanceSchedule(instance, now);
  const total = instance.total_runs ?? 0;
  const ok = instance.total_successes ?? 0;

  return (
    <article
      className={cn(
        'panel flex min-w-0 flex-col transition-[box-shadow,border-color] duration-200 hover:border-primary/25 hover:shadow-md',
        !instance.enabled && !instance.relay_active && 'bg-surface-2/60',
      )}
    >
      <div
        className={cn('flex items-start gap-3 p-4 pb-3', onOpen && 'cursor-pointer')}
        onClick={onOpen}
        role={onOpen ? 'link' : undefined}
        tabIndex={onOpen ? 0 : undefined}
        onKeyDown={onOpen ? (event) => event.key === 'Enter' && onOpen() : undefined}
      >
        {script ? <EntityIcon size="sm" seed={script.slug} name={script.name} svg={script.icon_svg} /> : null}
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <h4 className="truncate text-sm font-semibold text-foreground" title={instance.name}>
              {instance.name}
            </h4>
            {instance.relay_active ? (
              <Badge
                variant="warning"
                title={
                  instance.relay_source_name
                    ? `正在代替「${instance.relay_source_name}」执行(其节点不可用)`
                    : '正在代班执行'
                }
              >
                代班中
              </Badge>
            ) : null}
            {paused ? <Badge variant="warning">暂停中</Badge> : null}
            {!instance.enabled && !instance.relay_active ? <Badge variant="muted">已禁用</Badge> : null}
          </div>
          <p className="mt-0.5 truncate text-xs text-muted-foreground" title={script ? script.name : (instance.description ?? undefined)}>
            {script ? script.name : instance.description || '未填写备注'}
          </p>
        </div>
        <StatusPill size="sm" state={toRunState(instance.last_run_status)} />
      </div>

      <div className="flex items-center justify-between gap-3 px-4 pb-3">
        <RunStrip runs={instance.recent_runs ?? []} />
        <span className="shrink-0 text-xs text-muted-foreground num" title="累计成功 / 累计执行">
          {total ? `成功 ${ok}/${total}` : '尚无执行'}
        </span>
      </div>

      <div className="mx-4 mb-3 flex items-center gap-2 rounded-xl bg-surface-2 px-3 py-2 text-[13px]">
        <CalendarClock className="size-4 shrink-0 text-muted-foreground" aria-hidden />
        <span className="min-w-0 flex-1 truncate" title={schedule.title}>
          {schedule.text}
        </span>
        {instance.cron_expr ? (
          <code className="shrink-0 rounded-md bg-card px-1.5 py-0.5 font-mono text-[11.5px] text-muted-foreground ring-1 ring-border">
            {instance.cron_expr}
          </code>
        ) : null}
      </div>

      {instance.relay_enabled && instance.relay_target_instance_id ? (
        <p
          className="mx-4 -mt-1 mb-3 flex items-center gap-1.5 text-xs text-muted-foreground"
          title="本实例所在节点掉线时,自动改由备用实例执行;节点恢复后交还"
        >
          <Shuffle className="size-3.5 shrink-0 text-accent-2" aria-hidden />
          <span className="truncate">接力备用：{instance.relay_target_name ?? `实例 #${instance.relay_target_instance_id}`}</span>
        </p>
      ) : null}

      <div className="mt-auto flex items-center gap-1.5 border-t border-border px-3 py-2.5">
        <Button size="sm" onClick={onTrigger} disabled={triggerPending}>
          {triggerPending ? <Loader2 className="animate-spin" /> : <Play />}
          立即运行
        </Button>
        {onEdit ? (
          <Button variant="outline" size="sm" onClick={onEdit}>
            <Settings2 />
            编辑
          </Button>
        ) : null}
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button variant="ghost" size="icon-sm" className="ml-auto" aria-label="更多实例操作">
              <MoreHorizontal />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="w-44">
            <DropdownMenuLabel>实例操作</DropdownMenuLabel>
            <DropdownMenuSeparator />
            <DropdownMenuItem onClick={onToggle}>
              {instance.enabled ? <Pause /> : <PlayCircle />}
              {instance.enabled ? '禁用' : '启用'}
            </DropdownMenuItem>
            {paused ? (
              <DropdownMenuItem onClick={onResume}>
                <RotateCcw />
                立即恢复
              </DropdownMenuItem>
            ) : (
              <DropdownMenuItem onClick={onPause}>
                <Pause />
                暂停 1 小时
              </DropdownMenuItem>
            )}
            <DropdownMenuSeparator />
            <DropdownMenuItem className="text-danger focus:text-danger [&_svg]:!text-danger" onClick={onDelete}>
              <Trash2 />
              删除实例
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
    </article>
  );
}

export default InstanceCard;
