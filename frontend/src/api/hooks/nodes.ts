/**
 * Nodes 数据 hooks(MVP-1 远程 agent)
 *
 * 后端 API:`backend/app/api/v1/nodes.py`
 * 设计稿:`进度/设计/远程VPS脚本执行调研.md` § 7
 *
 * Query keys:
 *   ['nodes']                    — root,创建/删除/regenerate 后 invalidate
 *   ['nodes', 'list']            — 列表
 *   ['nodes', 'detail', id]      — 详情
 *
 * 注意:
 *   - HTTP 路径和参数由生成的 OpenAPI 类型检查，业务接口保留可选增量字段以兼容旧服务
 *   - create / regenerate-token 返回明文 token,**只展示一次**,前端组件要 modal 显示给用户复制
 */
import {
  useMutation,
  useQuery,
  useQueryClient,
  type UseMutationResult,
  type UseQueryResult,
} from '@tanstack/react-query';
import { toast } from 'sonner';

import { apiClient } from '@/api/client';
import type { components } from '@/api/schema';
import { formatError } from '@/lib/error';

// ====================== 类型 ======================

export interface NodeListItem {
  id: number;
  slug: string;
  name: string | null;
  description: string | null;
  is_local: boolean;
  last_seen_at: string | null;
  version: string | null;
  metadata: Record<string, unknown>;
  enabled: boolean;
  online: boolean;
  created_at: string;
  updated_at: string;
}

export interface NodeDetail extends NodeListItem {
  /** agent 上报的已部署脚本 {slug: {sha256, deployed_at}} */
  deployed_scripts?: Record<string, { sha256?: string; deployed_at?: string }>;
  /** 待 agent 执行的指令(sync 拉取 / delete 删除) */
  pending_actions?: { sync?: string[]; delete?: string[] };
}

export interface NodeListResponse {
  items: NodeListItem[];
  total: number;
}

export interface NodeCreate {
  slug: string;
  name?: string | null;
  description?: string | null;
}

export interface NodeUpdate {
  name?: string | null;
  description?: string | null;
  enabled?: boolean;
}

/** 创建响应 — 含一次性明文 token */
export interface NodeCreateResponse {
  node: NodeDetail;
  token: string;
}

export interface NodeTokenResponse {
  token: string;
}

// ====================== Fetch helpers ======================

function normalizeNode(raw: components['schemas']['NodeListItem']): NodeListItem {
  return {
    ...raw,
    name: raw.name ?? null,
    description: raw.description ?? null,
    last_seen_at: raw.last_seen_at ?? null,
    version: raw.version ?? null,
    metadata: raw.metadata ?? {},
  };
}

function normalizeDetail(raw: components['schemas']['NodeDetail']): NodeDetail {
  const deployed = Object.fromEntries(Object.entries(raw.deployed_scripts ?? {}).map(([slug, detail]) => [slug, {
    sha256: typeof detail.sha256 === 'string' ? detail.sha256 : undefined,
    deployed_at: typeof detail.deployed_at === 'string' ? detail.deployed_at : undefined,
  }]));
  return {
    ...normalizeNode(raw), deployed_scripts: deployed,
    pending_actions: { sync: raw.pending_actions?.sync ?? [], delete: raw.pending_actions?.delete ?? [] },
  };
}

async function fetchNodes(signal?: AbortSignal): Promise<NodeListResponse> {
  const { data, error, response } = await apiClient.GET(
    '/api/v1/nodes',
    { signal },
  );
  if (error) {
    throw Object.assign(new Error(formatError(error)), {
      status: response?.status,
      detail: error,
    });
  }
  if (!data || !Array.isArray(data.items)) throw new Error('节点列表响应不完整，请重试');
  return { items: data.items.map(normalizeNode), total: data.total ?? data.items.length };
}

async function fetchNodeDetail(id: number, signal?: AbortSignal): Promise<NodeDetail> {
  const { data, error, response } = await apiClient.GET(
    '/api/v1/nodes/{node_id}',
    { params: { path: { node_id: id } }, signal },
  );
  if (error) {
    throw Object.assign(new Error(formatError(error)), {
      status: response?.status,
      detail: error,
    });
  }
  if (!data) throw new Error('节点详情响应为空，请重试');
  return normalizeDetail(data);
}

async function createNode(payload: NodeCreate): Promise<NodeCreateResponse> {
  const { data, error, response } = await apiClient.POST(
    '/api/v1/nodes',
    { body: payload },
  );
  if (error) {
    throw Object.assign(new Error(formatError(error)), {
      status: response?.status,
      detail: error,
    });
  }
  if (!data?.token || !data.node) throw new Error('注册响应不完整，请检查节点列表后再重试');
  return { token: data.token, node: normalizeDetail(data.node) };
}

async function updateNode(id: number, payload: NodeUpdate): Promise<NodeDetail> {
  const { data, error, response } = await apiClient.PATCH(
    '/api/v1/nodes/{node_id}',
    { params: { path: { node_id: id } }, body: payload },
  );
  if (error) {
    throw Object.assign(new Error(formatError(error)), {
      status: response?.status,
      detail: error,
    });
  }
  if (!data) throw new Error('节点更新响应为空，请刷新后确认结果');
  return normalizeDetail(data);
}

async function deleteNode(id: number): Promise<void> {
  const { error, response } = await apiClient.DELETE(
    '/api/v1/nodes/{node_id}',
    { params: { path: { node_id: id } } },
  );
  if (error) {
    throw Object.assign(new Error(formatError(error)), {
      status: response?.status,
      detail: error,
    });
  }
}

async function regenerateToken(id: number): Promise<NodeTokenResponse> {
  const { data, error, response } = await apiClient.POST(
    '/api/v1/nodes/{node_id}/regenerate-token',
    { params: { path: { node_id: id } } },
  );
  if (error) {
    throw Object.assign(new Error(formatError(error)), {
      status: response?.status,
      detail: error,
    });
  }
  if (!data?.token) throw new Error('Token 响应不完整，请检查服务后重新生成');
  return data;
}

async function uninstallNodeScript(nodeId: number, slug: string): Promise<void> {
  const { error, response } = await apiClient.POST(
    '/api/v1/nodes/{node_id}/deployed-scripts/{slug}/uninstall',
    { params: { path: { node_id: nodeId, slug } } },
  );
  if (error) {
    throw Object.assign(new Error(formatError(error)), {
      status: response?.status,
      detail: error,
    });
  }
}

// ====================== Query keys ======================

export const nodesQueryKeys = {
  all: ['nodes'] as const,
  list: () => ['nodes', 'list'] as const,
  detail: (id: number) => ['nodes', 'detail', id] as const,
  monitor: () => ['nodes', 'monitor'] as const,
  metrics: (id: number, hours: number) =>
    ['nodes', 'metrics', id, hours] as const,
  alerts: (id: number) => ['nodes', 'alerts', id] as const,
};

// ====================== Hooks ======================

/** GET /api/v1/nodes — 节点列表(含 online 派生字段) */
export function useNodes(): UseQueryResult<NodeListResponse, Error> {
  return useQuery({
    queryKey: nodesQueryKeys.list(),
    queryFn: ({ signal }) => fetchNodes(signal),
    staleTime: 15_000,
    refetchInterval: 30_000, // 每 30s 刷新 online 状态
  });
}

/** GET /api/v1/nodes/{id} — 节点详情 */
export function useNode(id: number | undefined): UseQueryResult<NodeDetail, Error> {
  return useQuery({
    queryKey: nodesQueryKeys.detail(id ?? 0),
    queryFn: ({ signal }) => fetchNodeDetail(id as number, signal),
    enabled: !!id,
    staleTime: 15_000,
    refetchInterval: 30_000,
  });
}

/** POST /api/v1/nodes — 创建节点(返回一次性明文 token) */
export function useCreateNode(): UseMutationResult<NodeCreateResponse, Error, NodeCreate> {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload) => createNode(payload),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: nodesQueryKeys.all });
      // 不直接 toast(由 NodeList Dialog 显示 token);避免 toast 闪一下盖住关键信息
    },
  });
}

/** PATCH /api/v1/nodes/{id} — 改 name/description/enabled */
export function useUpdateNode(): UseMutationResult<NodeDetail, Error, { id: number; payload: NodeUpdate }> {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, payload }) => updateNode(id, payload),
    onSuccess: (_, { id }) => {
      void qc.invalidateQueries({ queryKey: nodesQueryKeys.all });
      void qc.invalidateQueries({ queryKey: nodesQueryKeys.detail(id) });
      toast.success('节点已更新');
    },
  });
}

/** DELETE /api/v1/nodes/{id} */
export function useDeleteNode(): UseMutationResult<void, Error, number> {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id) => deleteNode(id),
    onSuccess: (_, id) => {
      void qc.invalidateQueries({ queryKey: nodesQueryKeys.all });
      qc.removeQueries({ queryKey: nodesQueryKeys.detail(id) });
      toast.success('节点已删除');
    },
  });
}

/** POST /api/v1/nodes/{id}/regenerate-token */
export function useRegenerateNodeToken(): UseMutationResult<NodeTokenResponse, Error, number> {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id) => regenerateToken(id),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: nodesQueryKeys.all });
      // token 由 NodeList Dialog 显示
    },
  });
}

/** POST /api/v1/nodes/{id}/deployed-scripts/{slug}/uninstall — 下发删除指令给 agent */
export function useUninstallNodeScript(): UseMutationResult<
  void,
  Error,
  { nodeId: number; slug: string }
> {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ nodeId, slug }) => uninstallNodeScript(nodeId, slug),
    onSuccess: (_, { nodeId }) => {
      void qc.invalidateQueries({ queryKey: nodesQueryKeys.detail(nodeId) });
      void qc.invalidateQueries({ queryKey: nodesQueryKeys.all });
      toast.success('已下发删除指令,agent 下次拉取(最长 30s)时删除并回报');
    },
  });
}

// ====================== /monitor 资源监控 ======================
//
// 后端:GET /api/v1/nodes/monitor、GET /api/v1/nodes/{id}/metrics
// 服务:backend/app/services/node_metric_service.py
//
// 轮询节奏:agent 心跳 30s 一次、本地节点采样也是 30s,所以**比 15s 更快的轮询
// 拿不到新数据点**,只是白烧请求。这里取 15s(约等于半个采样周期),
// 保证一个新点最多 15s 就出现在界面上。

/** 一次采样的当前值(含后端派生的上下行速率) */
export interface NodeMetricLatest {
  ts: string;
  cpu_percent: number | null;
  load1: number | null;
  load5: number | null;
  load15: number | null;
  mem_used: number | null;
  mem_total: number | null;
  swap_used: number | null;
  swap_total: number | null;
  disk_used: number | null;
  disk_total: number | null;
  /** 网卡累计字节(可超 2^53?不会 —— 但已远超 int32) */
  net_rx_bytes: number | null;
  net_tx_bytes: number | null;
  /** byte/s;只有一个采样点或计数器归零时为 null */
  net_rx_rate: number | null;
  net_tx_rate: number | null;
  uptime_sec: number | null;
  process_count: number | null;
  tcp_count: number | null;
}

export interface NodeMonitorItem {
  id: number;
  slug: string;
  name: string | null;
  is_local: boolean;
  enabled: boolean;
  online: boolean;
  last_seen_at: string | null;
  version: string | null;
  os: string | null;
  hostname: string | null;
  latest: NodeMetricLatest | null;
  /** 旧接口兼容字段；展示以 metric_status/capabilities 为准，不能据此猜测 agent 版本。 */
  metrics_supported: boolean;
  /** 增量字段可选以兼容尚未升级的后端；不能用 legacy bool 推断 agent 版本。 */
  connection_state?: 'online' | 'offline' | 'disabled' | 'pending';
  metric_status?: 'fresh' | 'stale' | 'pending' | 'unsupported' | 'error';
  last_sample_at?: string | null;
  sample_age_sec?: number | null;
  metric_reason?: string | null;
  capabilities?: {
    metrics: boolean | null;
    schema_version: number | null;
    sample_interval_sec: number;
  };
  collection_scope?: 'host' | 'container' | 'mixed' | 'unsupported' | 'unknown';
  collection_scope_detail?: string;
  active_alerts?: NodeAlertSummary[];
}

export interface NodeMonitorResponse {
  items: NodeMonitorItem[];
  total: number;
  server_time: string;
  retention_hours?: number;
  sample_interval_sec?: number;
  stale_after_sec?: number;
}

export interface NodeAlertSummary {
  id: number;
  node_id: number;
  kind: 'offline' | 'metrics_stale' | 'cpu' | 'memory' | 'disk';
  title: string;
  severity: 'warning' | 'critical';
  status: 'active' | 'resolved';
  started_at: string;
  resolved_at: string | null;
  duration_sec: number;
  value: number | null;
  threshold: number | null;
  notification_status: 'pending' | 'sent' | 'partial' | 'failed' | 'unconfigured';
}

export interface NodeAlertResponse {
  items: NodeAlertSummary[];
  total: number;
  server_time: string;
}

/** 历史曲线 — 等长数组,null 表示该桶无数据(前端必须断线,不能补 0) */
export interface NodeMetricSeries {
  node_id: number;
  hours: number;
  ts: string[];
  cpu_percent: (number | null)[];
  mem_percent: (number | null)[];
  disk_percent: (number | null)[];
  load1: (number | null)[];
  net_rx_rate: (number | null)[];
  net_tx_rate: (number | null)[];
}

async function fetchNodesMonitor(signal?: AbortSignal): Promise<NodeMonitorResponse> {
  const { data, error, response } = await apiClient.GET(
    '/api/v1/nodes/monitor',
    { signal },
  );
  if (error) {
    throw Object.assign(new Error(formatError(error)), {
      status: response?.status,
      detail: error,
    });
  }
  const raw = data as Partial<NodeMonitorResponse> | undefined;
  if (!raw || !Array.isArray(raw.items) || typeof raw.server_time !== 'string') {
    throw new Error('监控响应不完整，请检查服务状态后重试');
  }
  return { ...raw, items: raw.items, total: raw.total ?? raw.items.length } as NodeMonitorResponse;
}

/**
 * 桶宽随时间范围变化:1h→1 分钟、6h→2.5 分钟、24h→5 分钟。
 * 服务端默认 288 桶是按 24h 设计的;1h 套用会得到 12.5 秒的桶,
 * 比 30 秒采样还窄,每个样本都被空桶隔开,曲线整段断成看不见的孤点。
 */
export function metricBuckets(hours: number): number {
  if (hours <= 1) return 60;
  if (hours <= 6) return 144;
  return 288;
}

async function fetchNodeMetrics(
  id: number,
  hours: number,
  signal?: AbortSignal,
): Promise<NodeMetricSeries> {
  const { data, error, response } = await apiClient.GET(
    '/api/v1/nodes/{node_id}/metrics',
    { params: { path: { node_id: id }, query: { hours, buckets: metricBuckets(hours) } }, signal },
  );
  if (error) {
    throw Object.assign(new Error(formatError(error)), {
      status: response?.status,
      detail: error,
    });
  }
  const raw = data as Partial<NodeMetricSeries> | undefined;
  if (!raw || !Array.isArray(raw.ts) || !Array.isArray(raw.cpu_percent)
    || !Array.isArray(raw.mem_percent) || !Array.isArray(raw.net_rx_rate)
    || !Array.isArray(raw.net_tx_rate)) {
    throw new Error('历史采样响应不完整，请重试');
  }
  return raw as NodeMetricSeries;
}

async function fetchNodeAlerts(id: number, signal?: AbortSignal): Promise<NodeAlertResponse> {
  const { data, error, response } = await apiClient.GET(
    '/api/v1/nodes/{node_id}/alerts',
    { params: { path: { node_id: id }, query: { limit: 20 } }, signal },
  );
  if (error) {
    throw Object.assign(new Error(
      response?.status === 404
        ? '当前服务尚未提供节点告警记录'
        : formatError(error) === '未知错误' ? `请求失败（HTTP ${response?.status ?? '未知'}）` : formatError(error),
    ), { status: response?.status });
  }
  const raw = data as Partial<NodeAlertResponse> | undefined;
  if (!raw || !Array.isArray(raw.items)) throw new Error('告警记录响应不完整，请重试');
  return raw as NodeAlertResponse;
}

/** 真实事件时间线；未接入服务时显示明确错误，不合成恢复事件。 */
export function useNodeAlerts(id: number | undefined): UseQueryResult<NodeAlertResponse, Error> {
  return useQuery({
    queryKey: nodesQueryKeys.alerts(id ?? 0),
    queryFn: ({ signal }) => fetchNodeAlerts(id as number, signal),
    enabled: !!id,
    staleTime: 15_000,
    refetchInterval: 30_000,
  });
}

/** GET /api/v1/nodes/monitor — 所有节点当前资源状态 */
export function useNodesMonitor(): UseQueryResult<NodeMonitorResponse, Error> {
  return useQuery({
    queryKey: nodesQueryKeys.monitor(),
    queryFn: ({ signal }) => fetchNodesMonitor(signal),
    // 采样周期 30s,15s 轮询保证新点最多半个周期就上屏;再快纯属浪费
    staleTime: 10_000,
    refetchInterval: 15_000,
  });
}

/** GET /api/v1/nodes/{id}/metrics — 某节点历史曲线 */
export function useNodeMetrics(
  id: number | undefined,
  hours = 24,
): UseQueryResult<NodeMetricSeries, Error> {
  return useQuery({
    queryKey: nodesQueryKeys.metrics(id ?? 0, hours),
    queryFn: ({ signal }) => fetchNodeMetrics(id as number, hours, signal),
    enabled: !!id,
    staleTime: 30_000,
    // 曲线是聚合值,60s 刷一次足够(桶宽 ≥ 1 分钟)
    refetchInterval: 60_000,
  });
}
