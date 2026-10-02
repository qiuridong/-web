import type { NodeMetricLatest, NodeMetricSeries, NodeMonitorItem, NodeMonitorResponse } from '@/api/hooks/nodes';

/** Deterministic test data. This module is imported only by tests, never by production queries. */
export const MONITOR_TIME = '2026-09-09T14:30:00Z';
export const METRIC_SAMPLE: NodeMetricLatest = {
  ts: '2026-09-09T14:29:40Z', cpu_percent: 6.15,
  load1: 0.31, load5: 0.28, load15: 0.22,
  mem_used: 676_000_000, mem_total: 2_057_805_824,
  swap_used: 0, swap_total: 0,
  disk_used: 11_549_609_984, disk_total: 42_182_569_984,
  net_rx_bytes: 43_494_229_411, net_tx_bytes: 49_086_490_439,
  net_rx_rate: 70_895.7, net_tx_rate: 12_004.1,
  uptime_sec: 691_200, process_count: 150, tcp_count: 44,
};
export function monitorNode(overrides: Partial<NodeMonitorItem> = {}): NodeMonitorItem {
  return {
    id: 1, slug: 'edge-one', name: '边缘节点一', is_local: false,
    enabled: true, online: true, connection_state: 'online',
    last_seen_at: '2026-09-09T14:29:45Z', version: '1.3.0',
    os: 'Linux', hostname: 'edge-one-host', metrics_supported: true,
    latest: { ...METRIC_SAMPLE }, metric_status: 'fresh',
    collection_scope: 'host', collection_scope_detail: '宿主机系统指标',
    active_alerts: [], ...overrides,
  };
}
export function monitorPayload(): NodeMonitorResponse {
  return { total: 4, server_time: MONITOR_TIME, stale_after_sec: 120, sample_interval_sec: 30, items: [
    monitorNode(),
    monitorNode({ id: 2, slug: 'edge-two', name: '边缘节点二', latest: { ...METRIC_SAMPLE, ts: '2026-09-09T12:30:00Z', cpu_percent: 18.2 }, metric_status: 'stale' }),
    monitorNode({ id: 3, slug: 'paused-node', name: '停用节点', enabled: false, online: false, connection_state: 'disabled', latest: null, metric_status: 'pending', metrics_supported: false }),
    monitorNode({ id: 4, slug: 'new-node', name: '新接入节点', latest: null, metric_status: 'pending', metrics_supported: false }),
  ] };
}
export function historyPayload(nodeId = 1, hours = 24): NodeMetricSeries {
  return { node_id: nodeId, hours, ts: ['2026-09-09T14:15:00Z', '2026-09-09T14:20:00Z', '2026-09-09T14:25:00Z'], cpu_percent: [10, null, 20], mem_percent: [32, null, 35], disk_percent: [27, null, 28], load1: [0.2, null, 0.3], net_rx_rate: [1000, null, 2000], net_tx_rate: [500, null, 800] };
}
