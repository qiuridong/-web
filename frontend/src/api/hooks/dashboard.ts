/** Real dashboard queries. Failures remain failures; only actual cached data is retained. */
import { useQuery } from '@tanstack/react-query';
import { apiClient } from '@/api/client';
import { formatError } from '@/lib/error';
import type { DashboardOverview, UpcomingItem, RecentFailureItem, TimelineRow } from '@/api/types/dashboard';

export type { DashboardOverview, UpcomingItem, RecentFailureItem, TimelineRow } from '@/api/types/dashboard';

async function getData<T>(request: Promise<{ data?: unknown; error?: unknown; response: Response }>): Promise<T> {
  const { data, error, response } = await request;
  if (error || data == null) {
    throw Object.assign(new Error(formatError(error) || '数据加载失败'), { status: response?.status, detail: error });
  }
  return data as T;
}

export function useDashboardOverview() {
  return useQuery({
    queryKey: ['dashboard', 'overview'],
    queryFn: ({ signal }) => getData<DashboardOverview>(apiClient.GET('/api/v1/dashboard/overview', { signal })),
    refetchInterval: 30_000,
  });
}
export function useDashboardUpcoming(limit = 5) {
  return useQuery({
    queryKey: ['dashboard', 'upcoming', { limit }],
    queryFn: ({ signal }) => getData<UpcomingItem[]>(apiClient.GET('/api/v1/dashboard/upcoming', { params: { query: { limit } }, signal })),
    refetchInterval: 30_000,
  });
}
/** 按天(设置时区)的执行结果分桶;failure 不含 error/timeout,前端自行合并。 */
export interface TrendBucket {
  ts: string;
  success: number;
  failure: number;
  error: number;
  timeout: number;
}
export function useDashboardTrend(days = 14) {
  return useQuery({
    queryKey: ['dashboard', 'trend', { days }],
    queryFn: ({ signal }) =>
      getData<TrendBucket[]>(
        apiClient.GET('/api/v1/dashboard/timeline', { params: { query: { bucket: 'day', days } }, signal }),
      ),
    refetchInterval: 60_000,
  });
}
/** 最近 24 个整点桶(UTC 整点,末桶为当前小时)。 */
export function useDashboardHourly() {
  return useQuery({
    queryKey: ['dashboard', 'trend', { hours: 24 }],
    queryFn: ({ signal }) =>
      getData<TrendBucket[]>(
        apiClient.GET('/api/v1/dashboard/timeline', { params: { query: { bucket: 'hour', days: 1 } }, signal }),
      ),
    refetchInterval: 60_000,
  });
}
export function useDashboardRecentFailures(limit = 5) {
  return useQuery({
    queryKey: ['dashboard', 'recent-failures', { limit }],
    queryFn: ({ signal }) => getData<RecentFailureItem[]>(apiClient.GET('/api/v1/dashboard/recent-failures', { params: { query: { limit } }, signal })),
    refetchInterval: 30_000,
  });
}
interface RunDTO {
  id: number;
  instance_id: number;
  instance_name?: string | null;
  script_slug: string;
  script_name?: string | null;
  trigger_type: TimelineRow['trigger_type'];
  status: TimelineRow['status'];
  result_message?: string | null;
  started_at: string;
  duration_ms?: number | null;
}
export function useDashboardTimeline(limit = 12) {
  return useQuery({
    queryKey: ['dashboard', 'timeline', { limit }],
    queryFn: async ({ signal }): Promise<TimelineRow[]> => {
      const raw = await getData<{ items: RunDTO[] }>(apiClient.GET('/api/v1/runs', { params: { query: { page_size: limit } }, signal }));
      if (!Array.isArray(raw.items)) throw new Error('执行记录响应格式不正确');
      return raw.items.map((r) => ({
        run_id: r.id, timestamp: r.started_at,
        script_slug: r.script_slug, script_name: r.script_name ?? r.script_slug,
        instance_id: r.instance_id, instance_name: r.instance_name ?? `#${r.instance_id}`,
        status: r.status, duration_ms: r.duration_ms ?? null,
        trigger_type: r.trigger_type, result_message: r.result_message ?? null,
      }));
    },
    refetchInterval: 30_000,
  });
}
