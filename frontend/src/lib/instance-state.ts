import { formatDate, minutesUntil, parseApiDate } from '@/lib/format';

export type InstanceBadgeStatus =
  | 'success'
  | 'failure'
  | 'error'
  | 'timeout'
  | 'cancelled'
  | 'running'
  | 'pending'
  | 'disabled'
  | 'never_run'
  | 'unknown';

export interface InstanceSchedulingState {
  enabled: boolean;
  relay_active?: boolean;
  paused_until?: string | null;
  next_run_at?: string | null;
}

export function instanceStatusToBadge(status?: string | null): InstanceBadgeStatus {
  if (!status) return 'never_run';
  switch (status) {
    case 'success':
    case 'failure':
    case 'error':
    case 'timeout':
    case 'cancelled':
    case 'running':
    case 'pending':
      return status;
    default:
      return 'unknown';
  }
}

export function isInstancePaused(instance: InstanceSchedulingState, now: number): boolean {
  return !!instance.paused_until && parseApiDate(instance.paused_until).getTime() > now;
}

/** User intent, relay duty and pause state take precedence over a cached next_run_at. */
export function instanceSchedule(instance: InstanceSchedulingState, now: number): { text: string; title?: string } {
  if (!instance.enabled && !instance.relay_active) {
    return { text: '已禁用，不参与定时调度' };
  }
  if (instance.paused_until) {
    const until = parseApiDate(instance.paused_until).getTime();
    if (!Number.isFinite(until)) return { text: '暂停状态待确认' };
    const title = `暂停到期 ${formatDate(instance.paused_until)}`;
    return {
      text: until > now ? `暂停至 ${formatDate(instance.paused_until, 'MM-dd HH:mm')}` : '暂停已到期，等待调度同步',
      title,
    };
  }
  const minutes = minutesUntil(instance.next_run_at, now);
  const prefix = instance.relay_active ? '代班中，' : '';
  if (minutes === null) return { text: `${prefix}暂无下次调度时间` };
  if (minutes === 0) return { text: `${prefix}等待调度更新`, title: formatDate(instance.next_run_at) };
  return {
    text: `${instance.relay_active ? '代班下次' : '下次'} ${minutes} 分钟内`,
    title: formatDate(instance.next_run_at),
  };
}
