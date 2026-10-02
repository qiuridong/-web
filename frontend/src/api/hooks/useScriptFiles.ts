/**
 * 脚本文件 CRUD hooks(MVP-5)
 *
 * 设计契约:`进度/设计/Web脚本编辑器.md` § 2.3(`/scripts/{slug}/files/*`)。
 *
 * Query keys:
 *   ['script-files', slug]            — 文件列表
 *   ['script-file', slug, path]       — 单文件内容
 *
 * 删除整脚本(`delete_files=true`)走 scripts.ts 既有 useDeleteScript;
 * 本文件 useScriptFullDelete 是带 delete_files=true 版本的 wrapper(MVP-5 才有"是否删磁盘"选项)。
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
import { formatError } from '@/lib/error';

// ====================== 类型 ======================

export interface ScriptFileItem {
  path: string;
  size: number;
  /** ISO 时间戳 */
  mtime: string;
  editable: boolean;
}

export interface ScriptFileListResponse {
  files: ScriptFileItem[];
}

export interface DryRunResult {
  passed: boolean;
  exit_code: number;
  duration_ms: number;
  stdout_excerpt: string;
  stderr_excerpt: string;
  timed_out: boolean;
}

export interface FileWriteResponse {
  saved: boolean;
  path: string;
  backup_path: string | null;
  dry_run: DryRunResult | null;
}

export interface SaveFilePayload {
  slug: string;
  path: string;
  content: string;
  /** 跳过 dry-run(危险,默认 false) */
  skip_dry_run?: boolean;
}

// ====================== Query keys ======================

export const scriptFilesQueryKeys = {
  list: (slug: string) => ['script-files', slug] as const,
  file: (slug: string, path: string) => ['script-file', slug, path] as const,
};

// ====================== Fetchers ======================

async function fetchScriptFiles(
  slug: string,
  signal?: AbortSignal,
): Promise<ScriptFileItem[]> {
  const { data, error, response } = await apiClient.GET(
    '/api/v1/scripts/{slug}/files',
    { params: { path: { slug: slug } }, signal, },
  );
  if (error) {
    throw Object.assign(new Error(formatError(error)), {
      status: response?.status,
      detail: error,
    });
  }
  const raw = (data ?? {}) as Partial<ScriptFileListResponse>;
  return Array.isArray(raw.files) ? raw.files : [];
}

/**
 * 读取真实 FileReadResponse JSON 包装,只将字符串内容交给编辑器。
 */
async function fetchScriptFile(
  slug: string,
  path: string,
  signal?: AbortSignal,
): Promise<string> {
  const { data, error, response } = await apiClient.GET('/api/v1/scripts/{slug}/files/{path}', {
    params: { path: { slug, path } }, signal,
  });
  if (error || !data) {
    throw Object.assign(new Error(formatError(error) || '文件内容响应为空'), {
      status: response.status, detail: error,
    });
  }
  return data.content;
}

async function saveScriptFile(payload: SaveFilePayload): Promise<FileWriteResponse> {
  const { data, error, response } = await apiClient.PUT('/api/v1/scripts/{slug}/files/{path}', {
    params: {
      path: { slug: payload.slug, path: payload.path },
      query: { skip_dry_run: payload.skip_dry_run },
    },
    headers: { 'Content-Type': 'text/plain; charset=utf-8' },
    body: payload.content,
    bodySerializer: (body) => body,
  });
  if (error || !data) {
    throw Object.assign(new Error(formatError(error) || '文件保存响应为空'), {
      status: response.status, detail: error?.error.details ?? error,
    });
  }
  return data as FileWriteResponse;
}

async function deleteScriptFull(slug: string): Promise<void> {
  // 带 delete_files=true,删 DB + 磁盘文件(MVP-5 新增)
  const { error, response } = await apiClient.DELETE(
    '/api/v1/scripts/{slug}',
    { params: { path: { slug }, query: { confirm: true, delete_files: true } } },
  );
  if (error) {
    throw Object.assign(new Error(formatError(error)), {
      status: response?.status,
      detail: error,
    });
  }
}

// ====================== Hooks ======================

/**
 * GET /api/v1/scripts/{slug}/files — 文件列表
 */
export function useScriptFiles(
  slug: string | undefined,
): UseQueryResult<ScriptFileItem[], Error> {
  return useQuery({
    queryKey: scriptFilesQueryKeys.list(slug ?? ''),
    queryFn: ({ signal }) => fetchScriptFiles(slug as string, signal),
    enabled: !!slug,
    staleTime: 30_000,
  });
}

/**
 * GET /api/v1/scripts/{slug}/files/{path} — 单文件内容
 * 只在 enabled === true 时启动,适合在 Dialog 打开后 lazy fetch。
 */
export function useScriptFile(
  slug: string | undefined,
  path: string | undefined,
  enabled = true,
): UseQueryResult<string, Error> {
  return useQuery({
    queryKey: scriptFilesQueryKeys.file(slug ?? '', path ?? ''),
    queryFn: ({ signal }) => fetchScriptFile(slug as string, path as string, signal),
    enabled: enabled && !!slug && !!path,
    staleTime: 0, // 文件改完要立刻拿到最新版本,不缓存
    gcTime: 0,
    retry: false, // 文本读失败不要重试,UI 显示错误就好
  });
}

/**
 * PUT /api/v1/scripts/{slug}/files/{path} — 保存单文件 + 自动 dry-run
 */
export function useScriptFileSave(): UseMutationResult<
  FileWriteResponse,
  Error,
  SaveFilePayload
> {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: saveScriptFile,
    onSuccess: (data, vars) => {
      // 文件改了 → 失效列表(mtime/size 变了)
      void qc.invalidateQueries({ queryKey: scriptFilesQueryKeys.list(vars.slug) });
      // 单文件缓存也清(下次打开拿新内容,虽然 staleTime=0 也会拿)
      void qc.invalidateQueries({ queryKey: scriptFilesQueryKeys.file(vars.slug, vars.path) });
      // manifest.yaml 改了的话,脚本元数据也变,刷脚本详情
      if (vars.path === 'manifest.yaml') {
        void qc.invalidateQueries({ queryKey: ['scripts'] });
      }
      // 成功 toast 留给 Dialog 自己决定(避免静默成功)
      if (data.saved) {
        toast.success(
          data.backup_path
            ? '已保存(旧版备份到 .backups/)'
            : '已保存',
        );
      }
    },
    // onError 走全局,不重复 toast(query-client.ts 已统一);
    // 但 UploadDialog / FileEditDialog 自己读 error.detail 渲染细节
  });
}

/**
 * DELETE /api/v1/scripts/{slug}?confirm=true&delete_files=true
 *
 * 与 scripts.ts useDeleteScript 的区别:**会**真的删磁盘文件夹。
 * UI 必须二次确认 + 提示不可逆。
 */
export function useScriptFullDelete(): UseMutationResult<void, Error, string> {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: deleteScriptFull,
    onSuccess: (_data, slug) => {
      void qc.invalidateQueries({ queryKey: ['scripts'] });
      qc.removeQueries({ queryKey: ['scripts', 'detail', slug] });
      qc.removeQueries({ queryKey: scriptFilesQueryKeys.list(slug) });
      toast.success('脚本及其磁盘文件已删除');
    },
  });
}
