import type { NodeMetricSeries, NodeMonitorItem } from '@/api/hooks/nodes';

export const NO_VALUE = '—';
export type MetricState = 'fresh' | 'stale' | 'pending' | 'unsupported' | 'error';
export type ConnectionState = 'online' | 'offline' | 'disabled' | 'pending';

/** 旧 SQLite API 的无时区时间按 UTC 解释；所有监控计算共用这个边界。 */
export function timestamp(value: string | null | undefined): number | null {
  if (!value) return null;
  const withZone = /([zZ]|[+-]\d{2}:?\d{2})$/.test(value) ? value : `${value}Z`;
  const result = new Date(withZone).getTime();
  return Number.isFinite(result) ? result : null;
}

export function finite(value: number | null | undefined): number | null {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null;
}

export function percent(used: number | null | undefined, total: number | null | undefined): number | null {
  const u = finite(used);
  const t = finite(total);
  return u === null || t === null || t === 0 ? null : Math.min(100, (u / t) * 100);
}

export function compactDuration(seconds: number | null | undefined): string {
  const s = finite(seconds);
  if (s === null) return NO_VALUE;
  if (s < 60) return `${Math.floor(s)} 秒`;
  if (s < 3600) return `${Math.floor(s / 60)} 分钟`;
  if (s < 86400) return `${Math.floor(s / 3600)} 小时 ${Math.floor((s % 3600) / 60)} 分`;
  return `${Math.floor(s / 86400)} 天 ${Math.floor((s % 86400) / 3600)} 小时`;
}

export function connectionState(node: NodeMonitorItem): ConnectionState {
  if (!node.enabled) return 'disabled';
  return node.connection_state ?? (node.online ? 'online' : node.last_seen_at ? 'offline' : 'pending');
}

export function sampleAge(node: NodeMonitorItem, now: number): number | null {
  const ts = timestamp(node.last_sample_at ?? node.latest?.ts);
  // 不把非法时间、未知年龄默认为 0。
  return ts === null ? null : Math.max(0, (now - ts) / 1000);
}

export function metricState(node: NodeMonitorItem, now: number, staleAfter = 120): MetricState {
  if (node.metric_status === 'unsupported' || node.metric_status === 'error') return node.metric_status;
  if (!node.latest) return node.metric_status === 'stale' ? 'stale' : 'pending';
  const age = sampleAge(node, now);
  // 即使上次响应是 fresh，浏览器断网后时间仍流逝，不能永久显示新鲜。
  if (age === null || age > staleAfter || node.metric_status === 'stale') return 'stale';
  return 'fresh';
}

export const CONNECTION_LABEL: Record<ConnectionState, string> = {
  online: '在线', offline: '离线', disabled: '已停用', pending: '等待接入',
};

export const METRIC_LABEL: Record<MetricState, string> = {
  fresh: '采样正常', stale: '采样陈旧', pending: '等待采样', unsupported: '不支持采集', error: '采集异常',
};

export function needsAttention(node: NodeMonitorItem, now: number, staleAfter = 120): boolean {
  if (!node.enabled) return false;
  return connectionState(node) === 'offline' || metricState(node, now, staleAfter) !== 'fresh'
    || (node.active_alerts?.length ?? 0) > 0;
}

export function samplingMessage(node: NodeMonitorItem, now: number, staleAfter = 120): string {
  const state = metricState(node, now, staleAfter);
  if (state === 'stale') return `保留最后一次采样，距今 ${compactDuration(sampleAge(node, now))}。以下不是实时读数。`;
  if (state === 'error') return node.metric_reason || '采集器报告异常；连接在线不代表资源采集正常。';
  if (state === 'unsupported') return node.metric_reason || '节点报告不支持资源采集，请在节点管理查看运行环境与安装信息。';
  if (state === 'pending') return node.metric_reason || '还没有收到有效采样。新接入节点请等待一个采样周期，持续无数据时检查采集服务。';
  return `最后采样距今 ${compactDuration(sampleAge(node, now))}。数据来自节点上报，不是浏览器实时连接。`;
}

export const SCOPE_LABEL = {
  host: '宿主机', container: '容器', mixed: '混合口径', unsupported: '不支持', unknown: '未声明',
} as const;

export interface HistoryPoint {
  t: number;
  cpu: number | null;
  mem: number | null;
  disk: number | null;
  load: number | null;
  rx: number | null;
  tx: number | null;
}

export function historyPoints(series: NodeMetricSeries | undefined): HistoryPoint[] {
  if (!series) return [];
  return series.ts.flatMap((ts, i) => {
    const t = timestamp(ts);
    if (t === null) return [];
    return [{
      t, cpu: finite(series.cpu_percent[i]), mem: finite(series.mem_percent[i]),
      disk: finite(series.disk_percent?.[i]), load: finite(series.load1?.[i]),
      rx: finite(series.net_rx_rate[i]), tx: finite(series.net_tx_rate[i]),
    }];
  });
}
