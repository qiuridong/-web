import { describe, expect, it } from 'vitest';
import { instanceSchedule, instanceStatusToBadge, isInstancePaused } from './instance-state';

const now = Date.parse('2026-09-09T14:29:00Z');
const active = { enabled: true, next_run_at: '2026-09-10T01:00:00' };

describe('实例调度语义与UTC倒计时', () => {
  it('禁用实例即使残留next_run_at也不宣称会运行', () => {
    expect(instanceSchedule({ ...active, enabled: false }, now).text).toBe('已禁用，不参与定时调度');
    expect(instanceSchedule({ ...active, enabled: false, paused_until: '2026-09-10T02:00:00' }, now).text).toBe('已禁用，不参与定时调度');
  });
  it('代班与启用是独立状态，禁用中的代班实例仍有有效调度', () => {
    expect(instanceSchedule({ ...active, enabled: false, relay_active: true }, now).text).toBe('代班下次 631 分钟内');
    expect(instanceSchedule({ enabled: false, relay_active: true }, now).text).toBe('代班中，暂无下次调度时间');
  });
  it('暂停优先于残留next，达到到期时间也不假定服务端已经恢复', () => {
    const instance = { ...active, paused_until: '2026-09-09T14:30:00' };
    expect(isInstancePaused(instance, now)).toBe(true);
    expect(instanceSchedule(instance, now).text).toMatch(/^暂停至 /);
    expect(isInstancePaused(instance, now + 60_000)).toBe(false);
    expect(instanceSchedule(instance, now + 60_000).text).toBe('暂停已到期，等待调度同步');
    expect(instanceSchedule({ ...instance, relay_active: true }, now).text).toMatch(/^暂停至 /);
  });
  it('共享算法对三种UTC编码一致，并随同一个clock递减', () => {
    for (const next_run_at of ['2026-09-10T01:00:00', '2026-09-10T01:00:00Z', '2026-09-10T09:00:00+08:00']) {
      expect(instanceSchedule({ ...active, next_run_at }, now).text).toBe('下次 631 分钟内');
      expect(instanceSchedule({ ...active, next_run_at }, now + 60_000).text).toBe('下次 630 分钟内');
    }
  });
  it('缺失、无效、过期时间不能变成零分钟内或假装已经执行', () => {
    expect(instanceSchedule({ enabled: true }, now).text).toBe('暂无下次调度时间');
    expect(instanceSchedule({ ...active, next_run_at: 'invalid' }, now).text).toBe('暂无下次调度时间');
    expect(instanceSchedule({ ...active, next_run_at: '2026-09-09T14:28:00' }, now).text).toBe('等待调度更新');
    expect(instanceSchedule({ ...active, paused_until: 'invalid' }, now).text).toBe('暂停状态待确认');
  });
});

describe('实例执行结果保留准确状态', () => {
  it.each(['success', 'failure', 'error', 'timeout', 'cancelled', 'pending', 'running'])('%s不被合并为失败', (status) => {
    expect(instanceStatusToBadge(status)).toBe(status);
  });
  it('从未运行和未知服务端状态分开', () => {
    expect(instanceStatusToBadge(null)).toBe('never_run');
    expect(instanceStatusToBadge(undefined)).toBe('never_run');
    expect(instanceStatusToBadge('new-status')).toBe('unknown');
  });
});
