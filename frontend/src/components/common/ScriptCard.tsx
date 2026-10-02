/**
 * <ScriptCard> — 脚本卡片(脚本列表卡片视图)
 *
 * 布局:彩色图标砖 + 名称/版本 → 描述 → 三格指标(实例 / 近 7 天成功率 / 下次执行)
 * → 近 14 天执行条 → 底部状态与操作。
 *
 * 尺寸用容器查询(cqw)随卡片宽度缩放:同一张卡在 3 列桌面和单列手机上
 * 都保持合适的留白和字号(2026-07-01 跨机型适配的约定,保留)。
 */
import { memo } from 'react';
import { MoreHorizontal, Play, Settings2, Trash2 } from 'lucide-react';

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
import { StatusPill } from '@/components/common/StatusIndicator';
import { TrendBars } from '@/components/common/TrendBars';
import type { ScriptDailyStat } from '@/api/types/scripts';
import { dayLabel, formatRelative } from '@/lib/format';
import { toRunState, type RunState } from '@/lib/run-state';
import { cn } from '@/lib/utils';

export interface ScriptCardData {
  slug: string;
  name: string;
  description?: string | null;
  version?: string;
  enabled?: boolean;
  instance_count?: number;
  instance_enabled_count?: number;
  last_run_status?:
    | 'success'
    | 'failure'
    | 'error'
    | 'timeout'
    | 'pending'
    | 'running'
    | 'cancelled'
    | null;
  last_run_at?: string | null;
  next_run_at?: string | null;
  /** 近 7 天成功率(0~1),null = 没有终态执行 */
  success_rate_7d?: number | null;
  icon_svg?: string | null;
  daily_14d?: ScriptDailyStat[];
}

export interface ScriptCardProps {
  script: ScriptCardData;
  onTrigger?: (slug: string) => void;
  onConfigure?: (slug: string) => void;
  onClick?: (slug: string) => void;
  /** 删除(logical=仅移除登记保留磁盘;full=彻底删含磁盘文件) */
  onDelete?: (mode: 'logical' | 'full') => void;
  className?: string;
}

const LAST_LABEL: Partial<Record<RunState, string>> = {
  success: '上次成功',
  failure: '上次失败',
  error: '上次错误',
  timeout: '上次超时',
  pending: '等待中',
  running: '执行中',
  cancelled: '已取消',
  never_run: '尚未执行',
};

/** 首段描述:去掉 URL 前缀与 Markdown 标记,卡片里只放一句人话。 */
function summary(description?: string | null): string | null {
  if (!description) return null;
  const firstLine = description.split(/\r?\n/).find((line) => line.trim()) ?? '';
  return firstLine.replace(/[*_`#>]/g, '').trim() || null;
}

function ScriptCardImpl({ script, onTrigger, onConfigure, onDelete, onClick, className }: ScriptCardProps) {
  const state = toRunState(script.last_run_status);
  const rate = typeof script.success_rate_7d === 'number' ? script.success_rate_7d : null;
  const text = summary(script.description);
  const disabled = script.enabled === false;

  return (
    <article
      className={cn(
        'panel group relative flex min-w-0 flex-col [container-type:inline-size]',
        '[--card-pad:clamp(1rem,5.4cqw,1.25rem)] [--card-gap:clamp(0.75rem,3.6cqw,0.95rem)] [--card-title:clamp(0.9375rem,4.2cqw,1rem)]',
        'gap-[var(--card-gap)] p-[var(--card-pad)]',
        'transition-[box-shadow,border-color,transform] duration-200 ease-[var(--ease-out-quart)]',
        onClick && 'cursor-pointer hover:-translate-y-0.5 hover:border-primary/30 hover:shadow-md',
        className,
      )}
      onClick={onClick ? () => onClick(script.slug) : undefined}
    >
      <div className="flex items-start gap-3">
        <EntityIcon
          seed={script.slug}
          name={script.name}
          svg={script.icon_svg}
          size="lg"
          className={cn(disabled && 'opacity-50 grayscale')}
        />
        <div className="min-w-0 flex-1 pt-0.5">
          <h3 className="truncate text-[length:var(--card-title)] font-semibold leading-snug text-foreground">
            {script.name}
          </h3>
          <p className="mt-0.5 truncate text-xs text-muted-foreground">
            <span className="font-mono">{script.slug}</span>
            {script.version ? <span className="ml-1.5">v{script.version}</span> : null}
          </p>
        </div>
        {disabled ? <Badge variant="muted">已禁用</Badge> : null}
        {onDelete ? (
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button
                variant="ghost"
                size="icon-sm"
                className="-mr-1.5 -mt-1 shrink-0 text-muted-foreground"
                aria-label="更多操作"
                onClick={(e) => e.stopPropagation()}
              >
                <MoreHorizontal />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="w-52" onClick={(e) => e.stopPropagation()}>
              <DropdownMenuLabel>删除脚本</DropdownMenuLabel>
              <DropdownMenuSeparator />
              <DropdownMenuItem
                className="text-danger focus:text-danger [&_svg]:!text-danger"
                onClick={(e) => {
                  e.stopPropagation();
                  onDelete('logical');
                }}
              >
                <Trash2 />
                移除登记（保留文件）
              </DropdownMenuItem>
              <DropdownMenuItem
                className="text-danger focus:text-danger [&_svg]:!text-danger"
                onClick={(e) => {
                  e.stopPropagation();
                  onDelete('full');
                }}
              >
                <Trash2 />
                彻底删除（含磁盘文件）
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        ) : null}
      </div>

      <p className={cn('line-clamp-2 min-h-[2.75rem] text-[13px] leading-[1.375rem]', text ? 'text-muted-foreground' : 'text-muted-foreground/60')}>
        {text ?? '没有填写描述'}
      </p>

      <dl className="grid grid-cols-3 divide-x divide-border rounded-xl border border-border bg-surface-2/70 text-center">
        <div className="px-2 py-2">
          <dt className="text-[11.5px] text-muted-foreground">实例</dt>
          <dd className="mt-0.5 text-sm font-semibold num">
            {script.instance_count ?? 0}
            {typeof script.instance_enabled_count === 'number' && script.instance_enabled_count !== script.instance_count ? (
              <span
                className={cn(
                  'ml-1 text-xs font-normal',
                  script.instance_enabled_count === 0 ? 'text-warning' : 'text-muted-foreground',
                )}
              >
                · {script.instance_enabled_count === 0 ? '均停用' : `${script.instance_enabled_count} 启用`}
              </span>
            ) : null}
          </dd>
        </div>
        <div className="px-2 py-2">
          <dt className="text-[11.5px] text-muted-foreground">7 天成功率</dt>
          <dd
            className={cn(
              'mt-0.5 text-sm font-semibold num',
              rate === null ? 'text-muted-foreground' : rate >= 0.9 ? 'text-success' : rate >= 0.6 ? 'text-warning' : 'text-danger',
            )}
          >
            {rate === null ? '暂无' : `${Math.round(rate * 100)}%`}
          </dd>
        </div>
        <div className="px-2 py-2">
          <dt className="text-[11.5px] text-muted-foreground">下次执行</dt>
          <dd className="mt-0.5 truncate text-sm font-semibold">
            {script.next_run_at ? formatRelative(script.next_run_at).replace('内', '') : '未安排'}
          </dd>
        </div>
      </dl>

      {script.daily_14d?.length ? (
        <div className="flex items-center gap-3">
          <span className="shrink-0 text-xs text-muted-foreground">近 14 天</span>
          <TrendBars
            compact
            height={22}
            className="min-w-0 flex-1"
            days={script.daily_14d.map((day) => ({
              ts: day.date,
              label: dayLabel(day.date),
              success: day.success,
              failure: day.failure,
            }))}
          />
        </div>
      ) : null}

      <div className="mt-auto flex flex-wrap items-center gap-2 border-t border-border pt-3">
        <StatusPill size="sm" state={state} label={LAST_LABEL[state] ?? '状态未知'} />
        {script.last_run_at ? (
          <span className="text-xs text-muted-foreground">{formatRelative(script.last_run_at)}</span>
        ) : null}
        <div className="ml-auto flex items-center gap-1.5">
          {onConfigure ? (
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label="查看与配置"
              onClick={(e) => {
                e.stopPropagation();
                onConfigure(script.slug);
              }}
            >
              <Settings2 />
            </Button>
          ) : null}
          {onTrigger ? (
            <Button
              size="sm"
              variant={disabled ? 'outline' : 'default'}
              onClick={(e) => {
                e.stopPropagation();
                onTrigger(script.slug);
              }}
            >
              <Play />
              运行
            </Button>
          ) : null}
        </div>
      </div>
    </article>
  );
}

export const ScriptCard = memo(ScriptCardImpl);
