/**
 * Scripts 数据 hooks
 *
 * 设计契约:
 *   - 后端 API:`进度/设计/后端架构.md` § 2.2(`/api/v1/scripts/*`)
 *   - 前端 wireframe:`进度/设计/前端UI设计.md` § 3.4 / § 3.5
 *
 * Query keys:
 *   ['scripts']                          — root,扫描后 invalidate
 *   ['scripts', 'list', filter]          — 列表
 *   ['scripts', 'detail', slug]          — 详情
 *
 * 注意:
 *   - 请求路径/参数由真实 OpenAPI schema 检查；视图 DTO 保留兼容字段。
 *   - 列表暂留 fallback 到 mock 的逻辑(5B agent 的设定),仅在后端 5xx/网络错误时启用。
 *     401 会照旧抛出 → middleware 跳 /login。
 */
import { useMemo } from 'react';
import {
  useMutation,
  useQuery,
  useQueryClient,
  type UseMutationResult,
  type UseQueryResult,
} from '@tanstack/react-query';
import { toast } from 'sonner';

import { apiClient } from '@/api/client';
import { formatError } from '@/lib/error';
import type { ScriptListItem } from '@/api/types/scripts';

export type { ScriptListItem } from '@/api/types/scripts';

// ====================== 类型(详情 + 字段 schema,对齐 § 3.1 / § 3.2)======================

export type ScriptFieldType =
  | 'string'
  | 'secret'
  | 'integer'
  | 'boolean'
  | 'select'
  | 'multiselect'
  | 'multiline'
  | 'cron'
  | 'url'
  | 'json';

export interface ScriptFieldOption {
  value: string;
  label: string;
  description?: string;
}

export interface ScriptField {
  key: string;
  label: string;
  type: ScriptFieldType;
  required?: boolean;
  description?: string;
  placeholder?: string;
  group?: string;
  default?: unknown;
  min?: number;
  max?: number;
  step?: number;
  min_length?: number;
  max_length?: number;
  pattern?: string;
  rows?: number;
  options?: ScriptFieldOption[];
  min_items?: number;
  max_items?: number;
  schemes?: string[];
  schema?: string;
}

export interface ScriptRuntime {
  python_version?: string;
  isolated?: boolean;
  env_passthrough?: string[];
  dependencies_file?: string;
}

/**
 * 详情响应,对齐 § 2.2:
 *   列表字段 + fields_schema(已解析数组)+ requirements_present(bool)+ readme_md + icon_url + runtime?
 *
 * 列表 ScriptListItem 来自 mocks 文件(5B agent 领地),未声明 `default_timeout_sec` /
 * `last_scanned_at` / `icon_url`;在详情类型这里补全(后端 § 2.2 列表 + 详情都会返这些字段)。
 */
export interface ScriptDetail extends ScriptListItem {
  default_timeout_sec?: number | null;
  last_scanned_at?: string | null;
  fields_schema: ScriptField[];
  requirements_present: boolean;
  readme_md?: string | null;
  icon_url?: string | null;
  runtime?: ScriptRuntime;
}

export interface ScanScriptsResponse {
  added: string[];
  updated: string[];
  removed: string[];
  errors: { slug: string; error: string }[];
}

export interface ScriptsFilter {
  enabled?: boolean;
  /** 关键字筛选,后端 `q` 参数;前端 fallback 时也做本地子串匹配 */
  search?: string;
}

// ====================== 内部工具 ======================

function applyFilter(items: ScriptListItem[], filter: ScriptsFilter): ScriptListItem[] {
  let out = items;
  if (filter.enabled !== undefined) {
    out = out.filter((s) => s.enabled === filter.enabled);
  }
  if (filter.search && filter.search.trim()) {
    const q = filter.search.trim().toLowerCase();
    out = out.filter(
      (s) =>
        s.slug.toLowerCase().includes(q) ||
        s.name.toLowerCase().includes(q) ||
        (s.description ?? '').toLowerCase().includes(q),
    );
  }
  return out;
}

function unwrapList(raw: unknown): ScriptListItem[] {
  if (Array.isArray(raw)) return raw as ScriptListItem[];
  if (raw && typeof raw === 'object' && Array.isArray((raw as { items?: unknown[] }).items)) {
    return (raw as { items: ScriptListItem[] }).items;
  }
  throw new Error('脚本列表响应格式不正确');
}

async function fetchScripts(filter: ScriptsFilter, signal?: AbortSignal): Promise<ScriptListItem[]> {
  const { data, error, response } = await apiClient.GET('/api/v1/scripts', {
    params: { query: { enabled: filter.enabled, q: filter.search?.trim() || undefined, page_size: 200 } }, signal,
  });
  if (error || data == null) {
    throw Object.assign(new Error(formatError(error)), { status: response?.status, detail: error });
  }
  return applyFilter(unwrapList(data), { search: filter.search });
}

async function fetchScriptDetail(slug: string, signal?: AbortSignal): Promise<ScriptDetail> {
  const { data, error, response } = await apiClient.GET(
    '/api/v1/scripts/{slug}',
    { params: { path: { slug: slug } }, signal, },
  );
  if (error) {
    throw Object.assign(new Error(formatError(error)), {
      status: response?.status,
      detail: error,
    });
  }
  // 容错:后端尚未实现完整详情时,fields_schema 缺省给空数组
  const detail = (data ?? {}) as Partial<ScriptDetail>;
  if (!Array.isArray(detail.fields_schema)) {
    detail.fields_schema = [];
  }
  if (detail.requirements_present === undefined) {
    detail.requirements_present = false;
  }
  return detail as ScriptDetail;
}

async function postScanScripts(): Promise<ScanScriptsResponse> {
  const { data, error, response } = await apiClient.POST(
    '/api/v1/scripts/scan',
    {},
  );
  if (error) {
    throw Object.assign(new Error(formatError(error)), {
      status: response?.status,
      detail: error,
    });
  }
  // 兼容后端 stub 阶段返回空对象 / 旧字段
  const raw = (data ?? {}) as Partial<ScanScriptsResponse> & {
    scanned?: number;
    new?: number;
    updated?: number;
  };
  if (Array.isArray(raw.added) || Array.isArray(raw.updated) || Array.isArray(raw.removed)) {
    return {
      added: raw.added ?? [],
      updated: Array.isArray(raw.updated) ? raw.updated : [],
      removed: raw.removed ?? [],
      errors: raw.errors ?? [],
    };
  }
  // 旧 stub 字段 -> 转 added 数组占位
  return {
    added: raw.new ? Array.from({ length: raw.new }, (_, i) => `new-${i}`) : [],
    updated: typeof raw.updated === 'number' && raw.updated > 0
      ? Array.from({ length: raw.updated }, (_, i) => `updated-${i}`)
      : [],
    removed: [],
    errors: [],
  };
}

async function postEnableScript(slug: string): Promise<void> {
  const { error, response } = await apiClient.POST(
    '/api/v1/scripts/{slug}/enable',
    { params: { path: { slug: slug } }, },
  );
  if (error) {
    throw Object.assign(new Error(formatError(error)), {
      status: response?.status,
      detail: error,
    });
  }
}

async function postDisableScript(slug: string): Promise<void> {
  const { error, response } = await apiClient.POST(
    '/api/v1/scripts/{slug}/disable',
    { params: { path: { slug: slug } }, },
  );
  if (error) {
    throw Object.assign(new Error(formatError(error)), {
      status: response?.status,
      detail: error,
    });
  }
}

async function deleteScriptApi(slug: string): Promise<void> {
  const { error, response } = await apiClient.DELETE(
    '/api/v1/scripts/{slug}',
    { params: { path: { slug }, query: { confirm: true } } },
  );
  if (error) {
    throw Object.assign(new Error(formatError(error)), {
      status: response?.status,
      detail: error,
    });
  }
}

// ====================== Query keys ======================

export const scriptsQueryKeys = {
  all: ['scripts'] as const,
  list: (filter: ScriptsFilter = {}) => ['scripts', 'list', filter] as const,
  detail: (slug: string) => ['scripts', 'detail', slug] as const,
};

// ====================== Hooks ======================

/**
 * GET /api/v1/scripts — 列表
 */
export function useScripts(
  filter: ScriptsFilter = {},
): UseQueryResult<ScriptListItem[], Error> {
  return useQuery({
    queryKey: scriptsQueryKeys.list(filter),
    queryFn: ({ signal }) => fetchScripts(filter, signal),
    staleTime: 30_000,
  });
}

/** slug → 名称/图标:执行记录、实例列表复用脚本列表缓存显示图标,不额外请求。 */
export function useScriptLookup(): Map<string, Pick<ScriptListItem, 'name' | 'icon_svg'>> {
  const { data } = useScripts();
  return useMemo(
    () => new Map((data ?? []).map((script) => [script.slug, { name: script.name, icon_svg: script.icon_svg }])),
    [data],
  );
}

/**
 * GET /api/v1/scripts/{slug} — 详情
 */
export function useScript(slug: string | undefined): UseQueryResult<ScriptDetail, Error> {
  return useQuery({
    queryKey: scriptsQueryKeys.detail(slug ?? ''),
    queryFn: ({ signal }) => fetchScriptDetail(slug as string, signal),
    enabled: !!slug,
    staleTime: 30_000,
  });
}

/**
 * POST /api/v1/scripts/scan — 触发全量扫描
 */
export function useScanScripts(): UseMutationResult<ScanScriptsResponse, Error, void> {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => postScanScripts(),
    onSuccess: (data) => {
      void qc.invalidateQueries({ queryKey: scriptsQueryKeys.all });
      void qc.invalidateQueries({ queryKey: ['dashboard'] });
      const parts: string[] = [];
      if (data.added.length) parts.push(`新增 ${data.added.length}`);
      if (data.updated.length) parts.push(`更新 ${data.updated.length}`);
      if (data.removed.length) parts.push(`移除 ${data.removed.length}`);
      if (data.errors.length) parts.push(`错误 ${data.errors.length}`);
      const msg = parts.length > 0 ? parts.join(' · ') : '无变化';
      if (data.errors.length > 0) {
        toast.warning(`扫描完成:${msg}`);
      } else {
        toast.success(`扫描完成:${msg}`);
      }
    },
  });
}

/**
 * POST /api/v1/scripts/{slug}/enable
 */
export function useEnableScript(): UseMutationResult<void, Error, string> {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (slug: string) => postEnableScript(slug),
    onSuccess: (_data, slug) => {
      void qc.invalidateQueries({ queryKey: scriptsQueryKeys.all });
      void qc.invalidateQueries({ queryKey: scriptsQueryKeys.detail(slug) });
      toast.success('已启用');
    },
  });
}

/**
 * POST /api/v1/scripts/{slug}/disable
 */
export function useDisableScript(): UseMutationResult<void, Error, string> {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (slug: string) => postDisableScript(slug),
    onSuccess: (_data, slug) => {
      void qc.invalidateQueries({ queryKey: scriptsQueryKeys.all });
      void qc.invalidateQueries({ queryKey: scriptsQueryKeys.detail(slug) });
      toast.success('已禁用');
    },
  });
}

/**
 * DELETE /api/v1/scripts/{slug}?confirm=true
 *
 * **注意**:仅删 DB 登记,不动磁盘文件(后端 § 2.2 + 禁区约束)。
 */
export function useDeleteScript(): UseMutationResult<void, Error, string> {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (slug: string) => deleteScriptApi(slug),
    onSuccess: (_data, slug) => {
      void qc.invalidateQueries({ queryKey: scriptsQueryKeys.all });
      qc.removeQueries({ queryKey: scriptsQueryKeys.detail(slug) });
      toast.success('脚本已从登记中移除(磁盘文件未删)');
    },
  });
}
