/**
 * <UploadScriptDialog> — 脚本包上传与远端 URL 导入弹窗
 *
 * 支持本地文件夹 / .zip 拖拽上传与脚本货架 URL 一键导入，上传前在客户端预检必填文件、
 * manifest.yaml 格式以及脚本包体积配额（整包 ≤ 5 MiB、单文件 ≤ 2 MiB、条目数 ≤ 500）。
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router';
import { useDropzone } from 'react-dropzone';
import JSZip from 'jszip';
import yaml from 'js-yaml';
import { toast } from 'sonner';
import {
  AlertCircle,
  BookOpen,
  CheckCircle2,
  Circle,
  Download,
  Files,
  FolderUp,
  Link2,
  Loader2,
  Package,
  Server,
  Upload as UploadIcon,
  X,
  XCircle,
} from 'lucide-react';

import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Progress } from '@/components/ui/progress';
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs';

import {
  useScriptUpload,
  type UploadError,
  type UploadResponse,
} from '@/api/hooks/useScriptUpload';
import { useUploadScriptFromUrl } from '@/api/hooks/useUploadScriptFromUrl';
import { useNodes } from '@/api/hooks/nodes';
import { formatBytes } from '@/lib/format';
import {
  SCRIPT_REQUIRED_FILES,
  buildTemplateZip,
  downloadBlob,
} from '@/lib/script-template';
import { cn } from '@/lib/utils';

import { ScriptDevGuideSheet } from './ScriptDevGuideSheet';

// ============ 脚本包四端统一体积与条目上限契约 ============

/** 脚本包总字节数上限：5 MiB */
export const MAX_ZIP_TOTAL_BYTES = 5 * 1024 * 1024;
/** 脚本包内单文件字节数上限：2 MiB */
export const MAX_FILE_BYTES = 2 * 1024 * 1024;
/** 脚本包最大文件条目数：500 */
export const MAX_ZIP_ENTRIES = 500;

// ============ 上传前的文件清单解析 ============

interface ManifestSummary {
  slug: string;
  name: string;
  version: string;
  fieldCount: number;
}

interface FileAnalysis {
  /** 每个必填/可选标准文件的存在状态 */
  checklist: Record<string, 'present' | 'missing'>;
  /** manifest.yaml 解析摘要，失败为 null */
  manifestSummary: ManifestSummary | null;
  /** YAML 解析错误信息（若有） */
  yamlError: string | null;
  /** 除 main.py 外的额外 Python 模块数量 */
  extraPyCount: number;
  /** 包内实际文件条目总数 */
  entryCount: number;
  /** 包内文件解压后总字节数 */
  totalBytes: number;
  /** 违反四端体积或条目数契约的错误列表 */
  limitErrors: string[];
}

/** 读取 JSZip 条目的解压后真实字节长度，无内部元信息时回退读取字节数组 */
async function readZipEntrySize(entry: JSZip.JSZipObject): Promise<number> {
  if ('_data' in entry && entry._data && typeof entry._data === 'object' && 'uncompressedSize' in entry._data) {
    const size = entry._data.uncompressedSize;
    if (typeof size === 'number' && size >= 0) return size;
  }
  return (await entry.async('uint8array')).byteLength;
}

/**
 * 解析上传的 .zip 或文件夹，返回文件清单、manifest 摘要与体积配额校验结果。
 */
async function analyzeUpload(files: File[]): Promise<FileAnalysis> {
  type Entry = { path: string; size: number; getText: () => Promise<string> };
  const entries: Entry[] = [];
  const limitErrors: string[] = [];

  const single = files.length === 1 ? files[0] : undefined;
  if (single && single.name.toLowerCase().endsWith('.zip')) {
    if (single.size > MAX_ZIP_TOTAL_BYTES) {
      limitErrors.push(
        `压缩包大小（${formatBytes(single.size)}）超过整包上限 ${formatBytes(MAX_ZIP_TOTAL_BYTES)}`,
      );
    }
    // 超大压缩包（> 20 MiB）直接阻断内存解压，避免浏览器卡顿
    if (single.size > MAX_ZIP_TOTAL_BYTES * 4) {
      return {
        checklist: Object.fromEntries(SCRIPT_REQUIRED_FILES.map((r) => [r.filename, 'missing'])),
        manifestSummary: null,
        yamlError: null,
        extraPyCount: 0,
        entryCount: 0,
        totalBytes: single.size,
        limitErrors,
      };
    }
    const buf = await single.arrayBuffer();
    const zip = await JSZip.loadAsync(buf);
    for (const [name, entry] of Object.entries(zip.files)) {
      if (entry.dir) continue;
      const entrySize = await readZipEntrySize(entry);
      entries.push({
        path: name,
        size: entrySize,
        getText: () => entry.async('text'),
      });
    }
  } else {
    for (const f of files) {
      const path =
        'webkitRelativePath' in f && typeof f.webkitRelativePath === 'string' && f.webkitRelativePath
          ? f.webkitRelativePath
          : f.name;
      entries.push({
        path,
        size: f.size,
        getText: () => f.text(),
      });
    }
  }

  const entryCount = entries.length;
  const totalBytes = entries.reduce((sum, item) => sum + item.size, 0);

  if (entryCount > MAX_ZIP_ENTRIES) {
    limitErrors.push(`文件条目数（${entryCount} 个）超过上限 ${MAX_ZIP_ENTRIES} 个`);
  }
  if (totalBytes > MAX_ZIP_TOTAL_BYTES) {
    limitErrors.push(
      `脚本包总大小（${formatBytes(totalBytes)}）超过整包上限 ${formatBytes(MAX_ZIP_TOTAL_BYTES)}`,
    );
  }
  for (const item of entries) {
    if (item.size > MAX_FILE_BYTES) {
      limitErrors.push(
        `单文件 ${item.path}（${formatBytes(item.size)}）超过单文件上限 ${formatBytes(MAX_FILE_BYTES)}`,
      );
    }
  }
  // 找 basename 在最浅深度的 entry
  function findShallowest(basename: string): Entry | null {
    let best: Entry | null = null;
    let bestDepth = Number.POSITIVE_INFINITY;
    for (const e of entries) {
      const parts = e.path.split(/[/\\]/);
      const last = parts[parts.length - 1];
      if (last === basename) {
        const depth = parts.length - 1;
        if (depth < bestDepth) {
          bestDepth = depth;
          best = e;
        }
      }
    }
    return best;
  }

  const checklist: Record<string, 'present' | 'missing'> = {};
  for (const r of SCRIPT_REQUIRED_FILES) {
    checklist[r.filename] = findShallowest(r.filename) ? 'present' : 'missing';
  }

  let manifestSummary: ManifestSummary | null = null;
  let yamlError: string | null = null;
  const manifestEntry = findShallowest('manifest.yaml');
  if (manifestEntry) {
    try {
      const text = await manifestEntry.getText();
      const parsed = yaml.load(text) as Record<string, unknown> | null;
      if (parsed && typeof parsed === 'object') {
        manifestSummary = {
          slug: String(parsed.slug || ''),
          name: String(parsed.name || ''),
          version: String(parsed.version || ''),
          fieldCount: Array.isArray(parsed.fields) ? parsed.fields.length : 0,
        };
      } else {
        yamlError = 'manifest.yaml 顶层必须是 mapping(键值对)';
      }
    } catch (e) {
      yamlError = e instanceof Error ? e.message : String(e);
    }
  }

  const extraPyCount = entries.filter((e) => {
    const last = e.path.split(/[/\\]/).pop() ?? '';
    return last.toLowerCase().endsWith('.py') && last !== 'main.py';
  }).length;

  return {
    checklist,
    manifestSummary,
    yamlError,
    extraPyCount,
    entryCount,
    totalBytes,
    limitErrors,
  };
}

interface UploadScriptDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /**
   * 货架对接:若提供(来自 /scripts?import=<url>),打开时自动切到「从 URL 导入」分支并预填该 URL。
   */
  importUrl?: string;
}

type Phase = 'idle' | 'uploading' | 'success' | 'error';
type Source = 'file' | 'url';

const SLUG_RE = /^[a-z][a-z0-9_-]{1,40}$/;
const HTTP_URL_RE = /^https?:\/\/.+/i;

export function UploadScriptDialog({ open, onOpenChange, importUrl }: UploadScriptDialogProps) {
  const navigate = useNavigate();
  const { upload, progress, isUploading, abort, reset } = useScriptUpload();
  const uploadFromUrl = useUploadScriptFromUrl();

  // 上传来源:本地文件 / 从 URL 导入(货架对接)
  const [source, setSource] = useState<Source>('file');
  const [urlValue, setUrlValue] = useState('');

  const [files, setFiles] = useState<File[]>([]);
  const [slug, setSlug] = useState('');
  const [force, setForce] = useState(false);
  const [dryRun, setDryRun] = useState(true);

  const [phase, setPhase] = useState<Phase>('idle');
  const [result, setResult] = useState<UploadResponse | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [errorDetail, setErrorDetail] = useState<unknown>(null);

  // 文件清单解析(拖入文件后立即跑)
  const [analysis, setAnalysis] = useState<FileAnalysis | null>(null);
  const [analyzing, setAnalyzing] = useState(false);
  const [analyzeError, setAnalyzeError] = useState<string | null>(null);

  // 开发指南 Sheet
  const [guideOpen, setGuideOpen] = useState(false);

  // 下载模板 loading
  const [downloadingTemplate, setDownloadingTemplate] = useState(false);

  // 同步到节点(可选,可多选)— MVP 仅 UI 提示,实际同步走按需 Pull
  const [selectedNodeIds, setSelectedNodeIds] = useState<number[]>([]);
  const { data: nodesData } = useNodes();
  const enabledNodes = useMemo(
    () => (nodesData?.items ?? []).filter((n) => n.enabled),
    [nodesData],
  );

  function toggleNodeId(id: number, checked: boolean) {
    setSelectedNodeIds((prev) =>
      checked ? [...prev, id] : prev.filter((x) => x !== id),
    );
  }

  // 客户端 slug 校验(留空也合法,后端会 fallback 到 manifest.yaml 里的 slug)
  const slugTrim = slug.trim();
  const slugError = useMemo(() => {
    if (!slugTrim) return null;
    if (!SLUG_RE.test(slugTrim)) {
      return '必须以小写字母开头,只含小写字母/数字/_/-,长度 2-41';
    }
    return null;
  }, [slugTrim]);

  // 是否处于"提交中"(file 走 XHR,url 走 mutation)
  const busy = isUploading || uploadFromUrl.isPending;

  // 客户端 URL 校验(url 分支)
  const urlTrim = urlValue.trim();
  const urlError = useMemo(() => {
    if (!urlTrim) return null;
    if (!HTTP_URL_RE.test(urlTrim)) return 'URL 必须以 http:// 或 https:// 开头';
    return null;
  }, [urlTrim]);

  // 货架对接:打开时若带 importUrl,自动切「从 URL 导入」分支 + 预填。
  // 同时默认关掉 dry-run:货架成品脚本多需真实凭证才能跑,空 config dry-run 必失败
  // (结构校验仍在;用户可手动勾回 dry-run)。
  useEffect(() => {
    if (open && importUrl) {
      setSource('url');
      setUrlValue(importUrl);
      setDryRun(false);
    }
  }, [open, importUrl]);

  // 拖拽 / 选文件 callback
  const onDrop = useCallback((accepted: File[]) => {
    if (accepted.length === 0) return;
    setFiles(accepted);
  }, []);

  const { getRootProps, getInputProps, isDragActive, open: openFilePicker } = useDropzone({
    onDrop,
    multiple: true,
    noClick: true, // 防止整个 zone 被点击触发(我们用专门按钮)
    noKeyboard: true,
  });

  // "选择文件夹"按钮 — react-dropzone 默认不传 webkitdirectory,
  // 我们自己造一个隐藏 input
  const onPickFolder = useCallback(() => {
    const input = document.createElement('input');
    input.type = 'file';
    // webkitdirectory 是 Chrome/Edge/Safari 都支持的非标 API;TS lib.dom 已收录
    (input as HTMLInputElement & { webkitdirectory: boolean }).webkitdirectory = true;
    input.multiple = true;
    input.onchange = () => {
      if (input.files && input.files.length > 0) {
        setFiles(Array.from(input.files));
      }
    };
    input.click();
  }, []);

  const totalSize = useMemo(
    () => files.reduce((s, f) => s + f.size, 0),
    [files],
  );

  // files 变化 → 立即跑分析(异步)
  useEffect(() => {
    if (files.length === 0) {
      setAnalysis(null);
      setAnalyzeError(null);
      return;
    }
    let cancelled = false;
    setAnalyzing(true);
    setAnalyzeError(null);
    analyzeUpload(files)
      .then((res) => {
        if (!cancelled) setAnalysis(res);
      })
      .catch((err) => {
        if (!cancelled) {
          setAnalysis(null);
          setAnalyzeError(err instanceof Error ? err.message : String(err));
        }
      })
      .finally(() => {
        if (!cancelled) setAnalyzing(false);
      });
    return () => {
      cancelled = true;
    };
  }, [files]);

  // 校验:必填文件是否齐全
  const missingRequired = useMemo(() => {
    if (!analysis) return [];
    return SCRIPT_REQUIRED_FILES.filter(
      (f) => f.required && analysis.checklist[f.filename] !== 'present',
    );
  }, [analysis]);

  // 下载模板 zip
  const handleDownloadTemplate = useCallback(async () => {
    setDownloadingTemplate(true);
    try {
      const blob = await buildTemplateZip('my-script-template');
      downloadBlob(blob, 'my-script-template.zip');
    } catch (e) {
      // 极少失败,只 log
      console.error('下载模板失败', e);
    } finally {
      setDownloadingTemplate(false);
    }
  }, []);

  // 重置整个 Dialog 状态(关闭时调用)
  const resetAll = useCallback(() => {
    setSource('file');
    setUrlValue('');
    setFiles([]);
    setSlug('');
    setForce(false);
    setDryRun(true);
    setPhase('idle');
    setResult(null);
    setErrorMsg(null);
    setErrorDetail(null);
    setAnalysis(null);
    setAnalyzing(false);
    setAnalyzeError(null);
    setSelectedNodeIds([]);
    reset();
    uploadFromUrl.reset();
  }, [reset, uploadFromUrl]);

  const handleClose = useCallback(
    (next: boolean) => {
      // 上传中关闭 → 主动 abort(仅 file 走 XHR 可 abort;url 分支下载很快,直接关)
      if (!next && isUploading) {
        abort();
      }
      if (!next) {
        // 延迟清理,避免动画期间内容闪烁
        setTimeout(resetAll, 220);
      }
      onOpenChange(next);
    },
    [abort, isUploading, onOpenChange, resetAll],
  );

  // 成功处理(file / url 共用):落结果 + 推送同步 toast
  const handleUploadSuccess = useCallback(
    (resp: UploadResponse) => {
      setResult(resp);
      setPhase('success');
      // MVP-2 推送同步:主面板已把 slug 加入选定节点的 pending_actions.sync
      // agent 下次 poll(最长 30s)会自动拉 bundle.zip 并解压
      if (resp.sync_requested_node_ids && resp.sync_requested_node_ids.length > 0) {
        const nodeNames = enabledNodes
          .filter((n) => resp.sync_requested_node_ids.includes(n.id))
          .map((n) => n.slug)
          .join(' / ');
        toast.info(
          `已要求 ${resp.sync_requested_node_ids.length} 个节点(${nodeNames})立即同步,最长 30 秒内完成`,
          { duration: 8000 },
        );
      }
    },
    [enabledNodes],
  );

  const startUpload = useCallback(async () => {
    setErrorMsg(null);
    setErrorDetail(null);

    // ===== 从 URL 导入(货架对接)=====
    if (source === 'url') {
      if (!urlTrim || urlError) return;
      setPhase('uploading');
      try {
        const resp = await uploadFromUrl.mutateAsync({
          zip_url: urlTrim,
          force,
          dry_run: dryRun,
          sync_to_nodes: selectedNodeIds.length > 0 ? selectedNodeIds : undefined,
        });
        handleUploadSuccess(resp);
      } catch (err) {
        const e = err as UploadError | Error;
        setErrorMsg(e.message || '导入失败');
        setErrorDetail('detail' in e ? (e as UploadError).detail : null);
        setPhase('error');
      }
      return;
    }

    // ===== 本地文件上传 =====
    if (files.length === 0 || slugError) return;
    setPhase('uploading');
    try {
      const resp = await upload(files, {
        slug: slugTrim || undefined,
        force,
        dry_run: dryRun,
        sync_to_nodes: selectedNodeIds.length > 0 ? selectedNodeIds : undefined,
      });
      handleUploadSuccess(resp);
    } catch (err) {
      // 用户点取消触发 AbortError → 回到 idle,不显示错误
      if (err instanceof DOMException && err.name === 'AbortError') {
        setPhase('idle');
        return;
      }
      // 业务错误(UploadError)or 网络错误
      const e = err as UploadError | Error;
      setErrorMsg(e.message || '上传失败');
      setErrorDetail('detail' in e ? e.detail : null);
      setPhase('error');
    }
  }, [
    source,
    urlTrim,
    urlError,
    uploadFromUrl,
    files,
    slugError,
    slugTrim,
    force,
    dryRun,
    selectedNodeIds,
    upload,
    handleUploadSuccess,
  ]);

  const canSubmit =
    source === 'url'
      ? !!urlTrim && !urlError && !busy
      : files.length > 0 &&
        !slugError &&
        !busy &&
        !analyzing &&
        missingRequired.length === 0 &&
        (!analysis || analysis.limitErrors.length === 0) &&
        !analyzeError;
  return (
    <>
    <Dialog open={open} onOpenChange={handleClose}>
      <DialogContent className="max-w-xl gap-0 p-0">
        <DialogHeader className="border-b border-border px-6 py-4">
          <DialogTitle className="flex items-center gap-2 text-base">
            <UploadIcon className="size-4 text-primary" />
            添加脚本
          </DialogTitle>
          <DialogDescription className="text-xs">
            拖入脚本目录 / .zip,或从「脚本货架」URL 一键导入。后端会自动校验 manifest.yaml + 入库。
          </DialogDescription>
        </DialogHeader>

        <div className="max-h-[70vh] overflow-y-auto p-6">
          {phase === 'success' && result ? (
            <SuccessPanel
              result={result}
              onJump={() => {
                handleClose(false);
                navigate(`/scripts/${result.slug}`);
              }}
              onCloseAndRefresh={() => handleClose(false)}
 />
          ) : phase === 'error' ? (
            <ErrorPanel
              message={errorMsg ?? '上传失败'}
              detail={errorDetail}
              onRetry={() => {
                setPhase('idle');
                setErrorMsg(null);
                setErrorDetail(null);
              }}
              onOpenGuide={() => setGuideOpen(true)}
 />
          ) : (
            <>
              {/* 来源切换:本地文件 / 从 URL 导入(货架对接) */}
              <Tabs
                value={source}
                onValueChange={(v) => setSource(v as Source)}
                className="mb-4"
              >
                <TabsList className="grid w-full grid-cols-2">
                  <TabsTrigger value="file" className="gap-1.5 text-xs">
                    <FolderUp className="size-3.5" />
                    本地文件
                  </TabsTrigger>
                  <TabsTrigger value="url" className="gap-1.5 text-xs">
                    <Link2 className="size-3.5" />
                    从 URL 导入
                  </TabsTrigger>
                </TabsList>
              </Tabs>

              {source === 'file' ? (
              <>
              {/* 工具栏:下载模板 + 开发指南 */}
              <div className="mb-3 flex flex-wrap items-center gap-2 rounded-md border border-border bg-surface-2/60 px-3 py-2">
                <p className="mr-auto text-xs text-muted-foreground">
                  第一次写脚本?先下载模板项目,改改 manifest + main.py 即可
                </p>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="h-8 gap-1.5 px-2 text-xs"
                  onClick={handleDownloadTemplate}
                  disabled={downloadingTemplate}
                >
                  {downloadingTemplate ? (
                    <Loader2 className="size-3.5 animate-spin" />
                  ) : (
                    <Download className="size-3.5" />
                  )}
                  下载模板项目
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="h-8 gap-1.5 px-2 text-xs"
                  onClick={() => setGuideOpen(true)}
                >
                  <BookOpen className="size-3.5" />
                  脚本开发指南
                </Button>
              </div>

              {/* 拖拽区 */}
              <div
                {...getRootProps()}
                className={cn(
                  'mb-4 flex flex-col items-center justify-center gap-3 rounded-lg border-2 border-dashed px-6 py-8 text-center transition-colors',
                  isDragActive
                    ? 'border-primary bg-primary/5'
                    : 'border-border bg-muted/20 hover:bg-surface-2/60',
                )}
              >
                <input {...getInputProps()} />
                <FolderUp
                  className={cn(
                    'size-10',
                    isDragActive ? 'text-primary' : 'text-muted-foreground/60',
                  )}
                  strokeWidth={1.5}
 />
                <div className="space-y-1">
                  <p className="text-sm font-medium text-foreground">
                    {isDragActive ? '松开以选择' : '拖一个文件夹或 .zip 文件到这里'}
                  </p>
                  <p className="text-xs text-muted-foreground">
                    单文件 ≤ {formatBytes(MAX_FILE_BYTES)}，整包 ≤ {formatBytes(MAX_ZIP_TOTAL_BYTES)}，最多 {MAX_ZIP_ENTRIES} 个文件
                  </p>
                </div>
                <div className="flex gap-2">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={(e) => {
                      e.stopPropagation();
                      onPickFolder();
                    }}
                    disabled={busy}
                  >
                    <FolderUp className="mr-1.5 size-3.5" />
                    选择文件夹
                  </Button>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={(e) => {
                      e.stopPropagation();
                      openFilePicker();
                    }}
                    disabled={busy}
                  >
                    <Package className="mr-1.5 size-3.5" />
                    选 .zip
                  </Button>
                </div>
              </div>

              {/* 文件清单分析(拖入后立即解析) */}
              {files.length > 0 ? (
                <FileChecklist
                  analysis={analysis}
                  analyzing={analyzing}
                  error={analyzeError}
                  missingRequired={missingRequired}
 />
              ) : null}

              {/* 文件预览 */}
              {files.length > 0 ? (
                <div className="mb-4 rounded-md border border-border bg-card/50 p-3">
                  <div className="mb-2 flex items-center justify-between text-xs text-muted-foreground">
                    <span className="flex items-center gap-1.5">
                      <Files className="size-3.5" />
                      即将上传 {files.length} 个文件,共 {formatBytes(totalSize)}
                    </span>
                    {!isUploading ? (
                      <button
                        type="button"
                        className="flex items-center gap-1 text-muted-foreground hover:text-foreground"
                        onClick={() => setFiles([])}
                      >
                        <X className="size-3" />
                        清空
                      </button>
                    ) : null}
                  </div>
                  <ul className="max-h-32 space-y-0.5 overflow-y-auto text-xs">
                    {files.slice(0, 30).map((f, i) => {
                      const rel =
                        (f as File & { webkitRelativePath?: string }).webkitRelativePath ||
                        f.name;
                      return (
                        <li key={`${rel}-${i}`} className="flex items-center justify-between gap-2 font-mono">
                          <span className="truncate text-muted-foreground">{rel}</span>
                          <span className="shrink-0 tabular-nums text-muted-foreground/70">
                            {formatBytes(f.size)}
                          </span>
                        </li>
                      );
                    })}
                    {files.length > 30 ? (
                      <li className="font-mono text-muted-foreground/60">
                        ... 还有 {files.length - 30} 个文件未展示
                      </li>
                    ) : null}
                  </ul>
                </div>
              ) : null}
              </>
              ) : (
                /* 从 URL 导入(货架对接):服务端下载远端 zip 入库,无需本地文件 */
                <div className="mb-4 space-y-1.5">
                  <Label htmlFor="import-url" className="text-xs">
                    脚本 zip 的 URL
                  </Label>
                  <Input
                    id="import-url"
                    value={urlValue}
                    onChange={(e) => setUrlValue(e.target.value)}
                    placeholder="https://hub.aijiaxia.cc/api/scripts/<slug>/bundle.zip"
                    className={cn(
                      'h-9 font-mono text-sm',
                      urlError && 'border-danger focus-visible:ring-danger',
                    )}
                    disabled={busy}
 />
                  {urlError ? (
                    <p className="text-xs text-danger">{urlError}</p>
                  ) : (
                    <p className="text-xs text-muted-foreground">
                      后端会下载该 zip → 校验 manifest + dry-run → 入库(slug 取自 manifest)。
                      通常来自「脚本市场」一键安装或货架「导入到管家」。
                    </p>
                  )}
                </div>
              )}

              {/* 表单(dry-run / force / 节点同步;slug 仅本地文件) */}
              <div className="space-y-3">
                {source === 'file' ? (
                <div className="space-y-1.5">
                  <Label htmlFor="upload-slug" className="text-xs">
                    Slug(URL 标识,英文小写)
                  </Label>
                  <Input
                    id="upload-slug"
                    value={slug}
                    onChange={(e) => setSlug(e.target.value)}
                    placeholder="留空 → 使用 manifest.yaml 里的 slug"
                    className={cn(
                      'h-9 font-mono text-sm',
                      slugError && 'border-danger focus-visible:ring-danger',
                    )}
                    disabled={busy}
 />
                  {slugError ? (
                    <p className="text-xs text-danger">{slugError}</p>
                  ) : (
                    <p className="text-xs text-muted-foreground">
                      规则:小写字母开头,可含小写字母 / 数字 / _ / -,长度 2-41
                    </p>
                  )}
                </div>
                ) : null}

                <label className="flex items-center gap-2 text-sm">
                  <Checkbox
                    id="upload-dryrun"
                    checked={dryRun}
                    onCheckedChange={(v) => setDryRun(!!v)}
                    disabled={busy}
 />
                  <span className="cursor-pointer">
                    上传前自动 dry-run(推荐)
                    <span className="ml-1 text-xs text-muted-foreground">
                      用 sandbox 跑一次,失败不入库
                    </span>
                  </span>
                </label>

                <label className="flex items-center gap-2 text-sm">
                  <Checkbox
                    id="upload-force"
                    checked={force}
                    onCheckedChange={(v) => setForce(!!v)}
                    disabled={busy}
 />
                  <span className="cursor-pointer">
                    slug 已存在则覆盖(force)
                    <span className="ml-1 text-xs text-muted-foreground">
                      旧文件会被替换,但 DB 实例配置保留
                    </span>
                  </span>
                </label>

                {/* 同步到节点(可选,可多选) — MVP 仅 UI 标记 */}
                <div className="space-y-1.5 rounded-md border border-border bg-muted/20 p-2.5">
                  <div className="flex items-center gap-1.5 text-xs font-medium text-foreground">
                    <Server className="size-3.5" />
                    同步到节点(可选,可多选)
                  </div>
                  {enabledNodes.length === 0 ? (
                    <p className="text-xs text-muted-foreground">
                      暂无可用节点。可去 /nodes 创建,创建后此处自动出现。
                    </p>
                  ) : (
                    <ul className="space-y-1">
                      {enabledNodes.map((n) => (
                        <li
                          key={n.id}
                          className="flex items-center gap-2 text-xs"
                        >
                          <Checkbox
                            id={`upload-node-${n.id}`}
                            checked={selectedNodeIds.includes(n.id)}
                            onCheckedChange={(v) => toggleNodeId(n.id, !!v)}
                            disabled={busy}
 />
                          <label
                            htmlFor={`upload-node-${n.id}`}
                            className="flex flex-1 cursor-pointer items-center gap-2"
                          >
                            <code className="font-mono text-foreground">
                              {n.slug}
                            </code>
                            {n.name ? (
                              <span className="text-muted-foreground">
                                · {n.name}
                              </span>
                            ) : null}
                            <span className="ml-auto flex items-center gap-1.5 text-xs">
                              {n.is_local ? (
                                <span className="rounded bg-primary/10 px-1 py-0.5 text-primary">
                                  本地
                                </span>
                              ) : n.online ? (
                                <span className="rounded bg-success/10 px-1 py-0.5 text-success">
                                  在线
                                </span>
                              ) : (
                                <span className="rounded bg-warning/10 px-1 py-0.5 text-warning">
                                  离线
                                </span>
                              )}
                            </span>
                          </label>
                        </li>
                      ))}
                    </ul>
                  )}
                  <p className="text-xs text-muted-foreground">
                    勾选后,上传成功立即把 slug 加入对应节点的待办队列,agent 长轮询(最长 30 秒)自动 Pull 同步。
                  </p>
                </div>
              </div>

              {/* 提交中:file 显上传进度条;url 显下载 spinner */}
              {busy ? (
                <div className="mt-5 space-y-2">
                  <div className="flex items-center justify-between text-xs text-muted-foreground">
                    <span className="flex items-center gap-1.5">
                      <Loader2 className="size-3.5 animate-spin" />
                      {source === 'url' ? '正在下载并入库...' : '正在上传...'}
                    </span>
                    {source === 'file' ? (
                      <span className="tabular-nums">{progress}%</span>
                    ) : null}
                  </div>
                  {source === 'file' ? (
                    <Progress value={progress} className="h-2" />
                  ) : null}
                </div>
              ) : null}
            </>
          )}
        </div>

        {/* Footer 仅在 idle / uploading 显示;success/error 自带按钮 */}
        {phase !== 'success' && phase !== 'error' ? (
          <DialogFooter className="gap-2 border-t border-border px-6 py-4">
            <Button
              variant="outline"
              size="sm"
              onClick={() => handleClose(false)}
              disabled={false /* 取消随时可用 */}
            >
              {isUploading ? '取消上传' : '取消'}
            </Button>
            <Button
              size="sm"
              onClick={startUpload}
              disabled={!canSubmit}
            >
              {busy ? (
                <>
                  <Loader2 className="mr-1.5 size-4 animate-spin" />
                  {source === 'url' ? '导入中' : '上传中'}
                </>
              ) : (
                <>
                  <UploadIcon className="mr-1.5 size-4" />
                  {source === 'url' ? '导入入库' : '开始上传'}
                </>
              )}
            </Button>
          </DialogFooter>
        ) : null}
      </DialogContent>
    </Dialog>
    <ScriptDevGuideSheet open={guideOpen} onOpenChange={setGuideOpen} />
    </>
  );
}

// ============ 子面板 ============

function FileChecklist({
  analysis,
  analyzing,
  error,
  missingRequired,
}: {
  analysis: FileAnalysis | null;
  analyzing: boolean;
  error: string | null;
  missingRequired: { filename: string; hint: string }[];
}) {
  if (analyzing) {
    return (
      <div className="mb-4 flex items-center gap-2 rounded-md border border-border bg-card/50 px-3 py-2 text-xs text-muted-foreground">
        <Loader2 className="size-3.5 animate-spin" />
        正在解析文件清单...
      </div>
    );
  }

  if (error) {
    return (
      <div className="mb-4 rounded-md border border-danger/30 bg-danger/10 p-3 text-xs">
        <p className="font-medium text-foreground">解析失败</p>
        <p className="mt-1 text-muted-foreground">{error}</p>
      </div>
    );
  }

  if (!analysis) return null;

  const { checklist, manifestSummary, yamlError, extraPyCount, limitErrors } = analysis;
  return (
    <div className="mb-4 space-y-3 rounded-md border border-border bg-card/50 p-3">
      {/* 清单 */}
      <div>
        <p className="mb-1.5 text-xs font-semibold text-muted-foreground/70">
          <span className="inline-flex items-center gap-1.5 text-xs font-medium">
            文件清单
            {missingRequired.length === 0 ? (
              <span className="inline-flex items-center gap-1 text-success">
                <CheckCircle2 className="size-3.5 shrink-0" strokeWidth={2} />
                齐全
              </span>
            ) : (
              <span className="inline-flex items-center gap-1 text-danger">
                <AlertCircle className="size-3.5 shrink-0" strokeWidth={2} />
                缺 {missingRequired.length} 个必填
              </span>
            )}
          </span>
        </p>
        <ul className="space-y-1">
          {SCRIPT_REQUIRED_FILES.map((r) => {
            const present = checklist[r.filename] === 'present';
            const Icon = present
              ? CheckCircle2
              : r.required
                ? XCircle
                : Circle;
            const color = present
              ? 'text-success'
              : r.required
                ? 'text-danger'
                : 'text-muted-foreground/40';
            return (
              <li
                key={r.filename}
                className="flex items-start gap-2 text-[11.5px]"
              >
                <Icon className={cn('mt-0.5 size-3.5 shrink-0', color)} />
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-baseline gap-1.5">
                    <code
                      className={cn(
                        'font-mono text-[11.5px]',
                        present
                          ? 'text-foreground'
                          : r.required
                            ? 'text-danger'
                            : 'text-muted-foreground/70',
                      )}
                    >
                      {r.filename}
                    </code>
                    <span className="text-xs text-muted-foreground/80">
                      {r.required ? '必填' : '可选'}
                    </span>
                  </div>
                  <p className="text-xs text-muted-foreground/80">
                    {r.hint}
                  </p>
                </div>
              </li>
            );
          })}
        </ul>
        {extraPyCount > 0 ? (
          <p className="mt-2 text-xs text-muted-foreground">
            另检测到 {extraPyCount} 个其他 .py 文件(模块拆分,无需操作)
          </p>
        ) : null}
      </div>

      {/* manifest 摘要 / yaml 错误 */}
      {manifestSummary ? (
        <div className="rounded-md border border-success/20 bg-success/5 px-2.5 py-2 text-xs">
          <p className="mb-1 font-semibold text-success">manifest.yaml 解析成功</p>
          <div className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-muted-foreground">
            <span>slug</span>
            <code className="font-mono text-foreground">{manifestSummary.slug || '(空)'}</code>
            <span>name</span>
            <span className="truncate text-foreground">{manifestSummary.name || '(空)'}</span>
            <span>version</span>
            <code className="font-mono text-foreground">{manifestSummary.version || '(空)'}</code>
            <span>fields</span>
            <span className="text-foreground">{manifestSummary.fieldCount} 个配置项</span>
          </div>
        </div>
      ) : yamlError ? (
        <div className="rounded-md border border-danger/30 bg-danger/10 px-2.5 py-2 text-xs">
          <p className="mb-1 font-semibold text-danger">manifest.yaml 解析失败</p>
          <pre className="overflow-x-auto whitespace-pre-wrap font-mono text-xs text-muted-foreground">
            {yamlError}
          </pre>
        </div>
      ) : null}

      {/* 必填提示 */}
      {missingRequired.length > 0 ? (
        <div className="rounded-md border border-danger/30 bg-danger/10 px-2.5 py-2 text-xs">
          <p className="font-semibold text-danger">
            缺 {missingRequired.length} 个必填文件,请先补齐再上传:
          </p>
          <ul className="mt-1 space-y-0.5">
            {missingRequired.map((f) => (
              <li key={f.filename} className="text-muted-foreground">
                <code className="font-mono text-foreground">{f.filename}</code> · {f.hint}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {/* 体积与条目上限告警 */}
      {limitErrors.length > 0 ? (
        <div role="alert" className="rounded-md border border-danger/30 bg-danger/10 px-2.5 py-2 text-xs">
          <p className="font-semibold text-danger">脚本包超出体积或数量限制：</p>
          <ul className="mt-1 space-y-0.5">
            {limitErrors.map((msg) => (
              <li key={msg} className="text-muted-foreground">
                {msg}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}

function SuccessPanel({
  result,
  onJump,
  onCloseAndRefresh,
}: {
  result: UploadResponse;
  onJump: () => void;
  onCloseAndRefresh: () => void;
}) {
  return (
    <div className="space-y-4">
      <div className="flex items-center gap-3 rounded-lg border border-success/30 bg-success/10 p-3">
        <CheckCircle2 className="size-6 shrink-0 text-success" />
        <div className="min-w-0">
          <p className="text-sm font-medium text-foreground">上传成功</p>
          <p className="truncate font-mono text-xs text-muted-foreground">
            {result.saved_path}
          </p>
        </div>
      </div>

      <div className="space-y-2">
        <p className="text-xs font-semibold text-muted-foreground/70">
          写入文件({result.files_written.length})
        </p>
        <ul className="max-h-48 space-y-1 overflow-y-auto rounded-md border border-border bg-card/40 p-2 font-mono text-xs">
          {result.files_written.map((p) => (
            <li key={p} className="flex items-center gap-1.5">
              <CheckCircle2 className="size-3 shrink-0 text-success" />
              <span className="truncate text-foreground">{p}</span>
            </li>
          ))}
        </ul>
        <p className="text-xs text-muted-foreground">
          共 {formatBytes(result.total_bytes)}
        </p>
      </div>

      {result.dry_run ? (
        <div
          className={cn(
            'rounded-md border p-3 text-xs',
            result.dry_run.passed
              ? 'border-success/30 bg-success/5'
              : 'border-warning/30 bg-warning/5',
          )}
        >
          <p className="mb-1 font-medium">
            Dry-run:{' '}
            {result.dry_run.passed ? (
              <span className="text-success">通过</span>
            ) : (
              <span className="text-warning">未通过(exit={result.dry_run.exit_code})</span>
            )}
            <span className="ml-2 font-mono text-muted-foreground tabular-nums">
              {result.dry_run.duration_ms}ms
            </span>
          </p>
          {result.dry_run.stderr_excerpt ? (
            <pre className="mt-2 max-h-32 overflow-auto whitespace-pre-wrap rounded bg-background/50 p-2 font-mono text-xs text-muted-foreground">
              {result.dry_run.stderr_excerpt}
            </pre>
          ) : null}
        </div>
      ) : null}

      <div className="flex justify-end gap-2 pt-2">
        <Button variant="outline" size="sm" onClick={onCloseAndRefresh}>
          关闭并刷新列表
        </Button>
        <Button size="sm" onClick={onJump}>
          跳转到脚本详情
        </Button>
      </div>
    </div>
  );
}

function ErrorPanel({
  message,
  detail,
  onRetry,
  onOpenGuide,
}: {
  message: string;
  detail: unknown;
  onRetry: () => void;
  onOpenGuide?: () => void;
}) {
  // 探测 dry-run 失败(最常见上传 422 原因)
  const dryRunFailure = (() => {
    if (!detail || typeof detail !== 'object') return null;
    const d = detail as Record<string, unknown>;
    if (d.dry_run && typeof d.dry_run === 'object') {
      const dr = d.dry_run as {
        passed?: boolean;
        exit_code?: number;
        timed_out?: boolean;
        stderr_excerpt?: string;
      };
      // dry_run.passed=false 或 exit_code != 0 都算失败
      if (dr.passed === false || (dr.exit_code !== undefined && dr.exit_code !== 0)) {
        return dr;
      }
    }
    return null;
  })();

  // 把 detail 里可能藏的 dry-run stderr / pydantic 校验列表抽出来
  const renderDetail = (): string | null => {
    if (!detail || typeof detail !== 'object') return null;
    const d = detail as Record<string, unknown>;
    // dry-run 错:detail = { dry_run: {...} }
    if (d.dry_run && typeof d.dry_run === 'object') {
      const dr = d.dry_run as { stderr_excerpt?: string; stdout_excerpt?: string };
      return dr.stderr_excerpt || dr.stdout_excerpt || null;
    }
    // pydantic 错:detail = [...]
    if (Array.isArray(d.detail)) {
      return d.detail
        .map((e) => {
          const x = e as { loc?: unknown[]; msg?: string };
          const loc = Array.isArray(x.loc) ? x.loc.join('.') : '';
          return loc ? `${loc}: ${x.msg ?? ''}` : (x.msg ?? '');
        })
        .filter(Boolean)
        .join('\n');
    }
    return null;
  };
  const detailText = renderDetail();

  return (
    <div className="space-y-4">
      <div className="flex items-start gap-3 rounded-lg border border-danger/30 bg-danger/10 p-3">
        <AlertCircle className="mt-0.5 size-5 shrink-0 text-danger" />
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium text-foreground">上传失败</p>
          <p className="mt-0.5 text-xs text-muted-foreground">{message}</p>
        </div>
      </div>

      {/* dry-run 失败的智能提示(最常见 422 原因) */}
      {dryRunFailure ? (
        <div className="rounded-md border border-warning/40 bg-warning/10 p-3 text-xs">
          <div className="flex items-start gap-2">
            <BookOpen className="mt-0.5 size-4 shrink-0 text-warning" />
            <div className="min-w-0 flex-1 space-y-2">
              <p className="font-semibold text-foreground">
                最常见原因:<code className="font-mono">run()</code> 在 dry-run 时返了 success=False
              </p>
              <p className="text-muted-foreground">
                平台上传时用 <strong>空 config + run_id=0 + instance_id=0</strong> 跑一次{' '}
                <code className="font-mono">run()</code> 验证脚本结构。sandbox_runner 把{' '}
                <code className="font-mono">success=False</code> 转成进程退出码 1 → 上传被拒。
              </p>
              <p className="text-muted-foreground">
                解决:在 <code className="font-mono">run()</code> 第一行加 dry-run 短路:
              </p>
              <pre className="overflow-x-auto rounded border border-border bg-card/60 p-2 font-mono text-xs text-foreground">
{`if context.run_id == 0 and context.instance_id == 0:
    return RunResult(success=True, message="dry-run OK")`}
              </pre>
              {onOpenGuide ? (
                <button
                  type="button"
                  onClick={onOpenGuide}
                  className="text-xs font-medium text-primary hover:underline"
                >
                  <BookOpen className="size-3.5 shrink-0" />
              查看完整说明(脚本开发指南 · dry-run 短路)
                </button>
              ) : null}
              {dryRunFailure.timed_out ? (
                <p className="text-muted-foreground">
                  <strong>注意:</strong>本次还 timed_out。脚本可能在 run() 里 sleep 太久,
                  dry-run 默认 30 秒超时。把耗时操作放进 dry-run 短路之外。
                </p>
              ) : null}
            </div>
          </div>
        </div>
      ) : null}

      {detailText ? (
        <div>
          <p className="mb-1.5 text-xs font-semibold text-muted-foreground/70">
            {dryRunFailure ? '脚本 stderr' : '详细信息'}
          </p>
          <pre className="max-h-48 overflow-auto whitespace-pre-wrap rounded-md border border-border bg-card/40 p-3 font-mono text-xs text-muted-foreground">
            {detailText}
          </pre>
        </div>
      ) : null}

      <div className="flex justify-end gap-2 pt-2">
        <Button variant="outline" size="sm" onClick={onRetry}>
          重新选择文件
        </Button>
      </div>
    </div>
  );
}

export default UploadScriptDialog;
