import { describe, expect, it } from 'vitest';
import { metricBuckets } from '@/api/hooks/nodes';
import { connectionState, finite, historyPoints, metricState, needsAttention, percent, sampleAge, samplingMessage, timestamp } from '@/features/monitor/model';
import { historyPayload, METRIC_SAMPLE, MONITOR_TIME, monitorNode } from './monitor-fixtures';

const NOW = new Date(MONITOR_TIME).getTime();

describe('监控状态矩阵：连接、采集、调度状态独立', () => {
  it('在线并有新鲜样本才判为采样正常', () => {
    const node = monitorNode();
    expect(connectionState(node)).toBe('online');
    expect(metricState(node, NOW)).toBe('fresh');
    expect(sampleAge(node, NOW)).toBe(20);
    expect(needsAttention(node, NOW)).toBe(false);
  });
  it('在线心跳不会把两小时前的样本变为实时；保留原读数', () => {
    const node = monitorNode({ latest: { ...METRIC_SAMPLE, ts: '2026-09-09T12:30:00Z' } });
    expect(connectionState(node)).toBe('online');
    expect(metricState(node, NOW)).toBe('stale');
    expect(samplingMessage(node, NOW)).toContain('不是实时读数');
    expect(node.latest?.cpu_percent).toBe(6.15);
  });
  it('浏览器失去同步后会继续计算样本年龄，不永久冻结为fresh', () => {
    expect(metricState(monitorNode(), NOW + 180_000)).toBe('stale');
  });
  it('无首样本不能推断agent版本低', () => {
    const node = monitorNode({ latest: null, metric_status: undefined, metrics_supported: false });
    expect(metricState(node, NOW)).toBe('pending');
    expect(samplingMessage(node, NOW)).not.toMatch(/升级|版本/);
  });
  it.each(['unsupported', 'error'] as const)('服务端明确报告%s时采用能力原因而非0', (state) => {
    const node = monitorNode({ latest: null, metric_status: state, metric_reason: '采集器说明' });
    expect(metricState(node, NOW)).toBe(state);
    expect(samplingMessage(node, NOW)).toBe('采集器说明');
  });
  it('停用不计作故障离线', () => {
    const node = monitorNode({ enabled: false, online: false, latest: null });
    expect(connectionState(node)).toBe('disabled');
    expect(needsAttention(node, NOW)).toBe(false);
  });
  it('空值、非法值与0分别处理', () => {
    expect(finite(0)).toBe(0);
    expect(finite(Number.NaN)).toBeNull();
    expect(finite(-1)).toBeNull();
    expect(percent(null, 10)).toBeNull();
    expect(percent(0, 10)).toBe(0);
    expect(percent(0, 0)).toBeNull();
    expect(sampleAge(monitorNode({ latest: null }), NOW)).toBeNull();
  });
  it('无时区ISO按UTC，不能误差8小时', () => {
    expect(timestamp('2026-09-09T14:30:00')).toBe(NOW);
    expect(timestamp('2026-09-09T22:30:00+08:00')).toBe(NOW);
    expect(timestamp('bad-date')).toBeNull();
  });
  it('历史null桶原样留空，0仍是有效样本', () => {
    const data = historyPayload();
    data.cpu_percent = [0, null, 20];
    const points = historyPoints(data);
    expect(points.map((point) => point.cpu)).toEqual([0, null, 20]);
    expect(points.map((point) => point.rx)).toEqual([1000, null, 2000]);
  });
});

describe('历史曲线桶宽', () => {
  it('每个范围的桶都不窄于 1 分钟,30 秒采样不会被空桶隔成孤点', () => {
    for (const hours of [1, 6, 24]) {
      expect((hours * 3600) / metricBuckets(hours)).toBeGreaterThanOrEqual(60);
    }
    expect(metricBuckets(1)).toBe(60);
    expect(metricBuckets(24)).toBe(288);
  });
});
