/**
 * /scripts/marketplace — 脚本市场(脚本货架对接 · M3)
 *
 * 直读「脚本货架」(Script Hub)的公开列表 `GET ${VITE_HUB_URL}/api/scripts`,
 * 卡片网格展示;点「安装」→ 调管家后端 `POST /api/v1/scripts/upload-from-url`
 * (zip_url = ${VITE_HUB_URL}/api/scripts/{slug}/bundle.zip),后端服务端下载入库。
 *
 * 跨域:浏览器直接 GET 货架(货架需 CORS 放行管家 origin);安装是管家后端→货架的
 * 服务端下载(无 CORS 问题)。VITE_HUB_URL 默认 https://hub.aijiaxia.cc。
 */
import { useMemo, useState } from 'react';
import { useNavigate } from 'react-router';
import { useQuery } from '@tanstack/react-query';
import { toast } from 'sonner';
import {
  AlertCircle,
  ArrowLeft,
  ArrowUpCircle,
  CheckCircle2,
  Download,
  ExternalLink,
  FileCode2,
  HardDrive,
  Loader2,
  PackageOpen,
  RefreshCw,
  Search,
  Store,
  UserRound,
} from 'lucide-react';

import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Badge } from '@/components/ui/badge';
import PageHeader from '@/components/common/PageHeader';
import EmptyState from '@/components/common/EmptyState';
import { EntityIcon } from '@/components/common/EntityIcon';
import { PageShell } from '@/components/layout/PageShell';
import { useUploadScriptFromUrl } from '@/api/hooks/useUploadScriptFromUrl';
import { useScripts } from '@/api/hooks/scripts';
import type { UploadError } from '@/api/hooks/useScriptUpload';
import { useDebounce } from '@/hooks/useDebounce';
import { formatBytes } from '@/lib/format';
import { cn } from '@/lib/utils';

// ====================== 货架 API 契约(见 进度/协作-脚本货架对接.md §3) ======================

interface HubScriptItem {
  slug: string;
  name: string;
  description: string | null;
  version: string;
  author: string | null;
  homepage: string | null;
  tags: string[];
  field_count: number;
  file_count: number;
  size_bytes: number;
  download_count: number;
  has_icon: boolean;
  updated_at: string | null;
}

/** 货架基地址,默认生产货架;末尾斜杠归一化。 */
const HUB_URL: string = (
  import.meta.env.VITE_HUB_URL || 'https://hub.aijiaxia.cc'
).replace(/\/+$/, '');

async function fetchHubScripts(signal?: AbortSignal): Promise<HubScriptItem[]> {
  const resp = await fetch(`${HUB_URL}/api/scripts`, {
    signal,
    headers: { Accept: 'application/json' },
  });
  if (!resp.ok) {
    throw new Error(`货架返回 HTTP ${resp.status}`);
  }
  const data = (await resp.json()) as unknown;
  if (Array.isArray(data)) return data as HubScriptItem[];
  if (data && typeof data === 'object' && Array.isArray((data as { items?: unknown[] }).items)) {
    return (data as { items: HubScriptItem[] }).items;
  }
  return [];
}

// ====================== 安装态 ======================

type InstallStatus = 'idle' | 'installing' | 'done' | 'conflict' | 'error';

interface InstallState {
  status: InstallStatus;
  message?: string;
}

// ====================== 主页面 ======================

export function ScriptMarketplace() {
  const navigate = useNavigate();
  const install = useUploadScriptFromUrl();
  // 本地已装脚本:标出「已安装 / 可更新」;读取失败时只是不标注,不影响浏览货架
  const local = useScripts();
  const installed = useMemo(() => new Map((local.data ?? []).map((script) => [script.slug, script.version])), [local.data]);

  const [searchRaw, setSearchRaw] = useState('');
  const search = useDebounce(searchRaw, 200);

  // 每个 slug 的安装态 + 当前正在安装的 slug(mutation 全局 isPending,这里细化到卡片)
  const [installState, setInstallState] = useState<Record<string, InstallState>>({});
  const [busySlug, setBusySlug] = useState<string | null>(null);

  const {
    data: scripts,
    isLoading,
    isFetching,
    isError,
    error,
    refetch,
  } = useQuery({
    queryKey: ['hub-scripts', HUB_URL],
    queryFn: ({ signal }) => fetchHubScripts(signal),
    staleTime: 60_000,
    retry: 1,
  });

  const filtered = useMemo(() => {
    const list = scripts ?? [];
    const q = search.trim().toLowerCase();
    if (!q) return list;
    return list.filter(
      (s) =>
        s.slug.toLowerCase().includes(q) ||
        s.name.toLowerCase().includes(q) ||
        (s.description ?? '').toLowerCase().includes(q) ||
        s.tags.some((t) => t.toLowerCase().includes(q)),
    );
  }, [scripts, search]);

  async function handleInstall(item: HubScriptItem, force = false) {
    setBusySlug(item.slug);
    setInstallState((m) => ({ ...m, [item.slug]: { status: 'installing' } }));
    try {
      await install.mutateAsync({
        zip_url: `${HUB_URL}/api/scripts/${item.slug}/bundle.zip`,
        force,
        // 货架 bundle 已由货架做过结构校验(zip 安全 + manifest schema + slug);
        // 此处仍会再跑一遍结构校验,但**跳过 sandbox dry-run**:成品脚本多需真实凭证
        // 才能跑通,用空 config dry-run 必然失败(与「扫描入库」同级,不做 dry-run 门禁)。
        dry_run: false,
      });
      setInstallState((m) => ({ ...m, [item.slug]: { status: 'done' } }));
      toast.success(`已安装「${item.name}」到管家`, {
        action: {
          label: '查看',
          onClick: () => navigate(`/scripts/${item.slug}`),
        },
      });
    } catch (err) {
      const e = err as UploadError | Error;
      const status = (e as UploadError).status;
      if (status === 409) {
        // 已存在 → 提供覆盖安装
        setInstallState((m) => ({
          ...m,
          [item.slug]: { status: 'conflict', message: '管家已有同名脚本' },
        }));
      } else {
        setInstallState((m) => ({
          ...m,
          [item.slug]: { status: 'error', message: e.message || '安装失败' },
        }));
        toast.error(`安装「${item.name}」失败:${e.message || '未知错误'}`);
      }
    } finally {
      setBusySlug(null);
    }
  }

  return (
    <PageShell>
      <PageHeader
        title="脚本市场"
        icon={Store}
        description={
          <>
            从脚本货架一键安装到管家，安装后在「脚本」页创建实例即可签到。
            <span className="ml-1 font-mono text-xs">{HUB_URL}</span>
          </>
        }
        actions={
          <>
            <Button variant="outline" onClick={() => navigate('/scripts')}>
              <ArrowLeft />
              返回脚本
            </Button>
            <Button variant="outline" onClick={() => refetch()} disabled={isFetching}>
              <RefreshCw className={cn(isFetching && 'animate-spin')} />
              刷新
            </Button>
          </>
        }
      />

      <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
        <div className="relative w-full sm:max-w-sm">
          <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
          <Input
            value={searchRaw}
            onChange={(e) => setSearchRaw(e.target.value)}
            placeholder="搜索脚本名、标识或标签"
            aria-label="搜索货架脚本"
            className="pl-9"
          />
        </div>
        {scripts && scripts.length > 0 ? (
          <span className="shrink-0 text-[13px] text-muted-foreground">
            货架共 <strong className="font-semibold text-foreground num">{scripts.length}</strong> 个脚本
          </span>
        ) : null}
      </div>

      {isLoading ? (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {Array.from({ length: 6 }).map((_, i) => (
            <div key={`sk-${i}`} className="panel skeleton-shimmer h-[248px]" />
          ))}
        </div>
      ) : isError ? (
        <div className="panel border-danger/25">
          <EmptyState
            icon={AlertCircle}
            title="无法连接脚本货架"
            description={
              `${(error as Error)?.message ?? '请求失败'} · 货架地址 ${HUB_URL}` + '。请确认货架在线，且已对本站点放行 CORS。'
            }
            action={
              <Button variant="outline" onClick={() => refetch()}>
                <RefreshCw />
                重试
              </Button>
            }
          />
        </div>
      ) : filtered.length === 0 ? (
        <div className="panel">
          <EmptyState
            icon={search ? Search : PackageOpen}
            title={search ? '没有匹配的脚本' : '货架暂无脚本'}
            description={search ? '试试清空搜索词。' : '货架还没有发布任何脚本。'}
          />
        </div>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {filtered.map((item) => (
            <MarketplaceCard
              key={item.slug}
              item={item}
              localVersion={installed.get(item.slug)}
              state={installState[item.slug] ?? { status: 'idle' }}
              busy={busySlug === item.slug}
              anyBusy={busySlug !== null}
              onInstall={(force) => handleInstall(item, force)}
              onView={() => navigate(`/scripts/${item.slug}`)}
            />
          ))}
        </div>
      )}
    </PageShell>
  );
}

// ====================== 卡片 ======================

interface MarketplaceCardProps {
  item: HubScriptItem;
  /** 管家里已安装的版本;undefined = 未安装 */
  localVersion?: string;
  state: InstallState;
  busy: boolean;
  anyBusy: boolean;
  onInstall: (force: boolean) => void;
  onView: () => void;
}

function MarketplaceCard({ item, localVersion, state, busy, anyBusy, onInstall, onView }: MarketplaceCardProps) {
  const hasUpdate = !!localVersion && localVersion !== item.version;
  return (
    <article className="panel card-hover flex min-w-0 flex-col gap-3 p-4 sm:p-5">
      <div className="flex items-start gap-3">
        <EntityIcon seed={item.slug} name={item.name} size="lg" />
        <div className="min-w-0 flex-1">
          <h3 className="truncate text-[15px] font-semibold text-foreground">{item.name}</h3>
          <p className="truncate text-xs text-muted-foreground">
            <span className="font-mono">{item.slug}</span>
            <span className="ml-1.5">v{item.version}</span>
          </p>
        </div>
        {localVersion ? (
          hasUpdate ? (
            <Badge variant="warning" title={`已安装 v${localVersion}`}>
              <ArrowUpCircle />
              可更新
            </Badge>
          ) : (
            <Badge variant="success">
              <CheckCircle2 />
              已安装
            </Badge>
          )
        ) : null}
      </div>

      <p className="line-clamp-2 min-h-[2.75rem] text-[13px] leading-[1.375rem] text-muted-foreground">
        {item.description || '暂无描述'}
      </p>

      {item.tags.length > 0 ? (
        <div className="flex flex-wrap gap-1">
          {item.tags.slice(0, 4).map((t) => (
            <span key={t} className="rounded-full bg-primary/[0.08] px-2 py-0.5 text-xs text-primary">
              {t}
            </span>
          ))}
        </div>
      ) : null}

      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
        <span className="flex items-center gap-1">
          <FileCode2 className="size-3.5" aria-hidden />
          {item.file_count} 个文件
        </span>
        <span className="flex items-center gap-1">
          <HardDrive className="size-3.5" aria-hidden />
          {formatBytes(item.size_bytes)}
        </span>
        <span className="flex items-center gap-1">
          <Download className="size-3.5" aria-hidden />
          {item.download_count} 次
        </span>
        {item.author ? (
          <span className="flex items-center gap-1">
            <UserRound className="size-3.5" aria-hidden />
            {item.author}
          </span>
        ) : null}
      </div>

      <div className="mt-auto flex items-center gap-2 border-t border-border pt-3">
        <InstallButton state={state} busy={busy} disabled={anyBusy} installed={!!localVersion} onInstall={onInstall} />
        {state.status === 'done' || localVersion ? (
          <Button variant="ghost" size="sm" onClick={onView}>
            查看
          </Button>
        ) : null}
        {item.homepage ? (
          <Button
            variant="ghost"
            size="icon-sm"
            className="shrink-0"
            aria-label="主页"
            onClick={() => window.open(item.homepage!, '_blank', 'noopener,noreferrer')}
          >
            <ExternalLink />
          </Button>
        ) : null}
      </div>

      {state.status === 'conflict' ? (
        <p className="text-xs text-warning">{state.message}，可点「覆盖安装」替换。</p>
      ) : state.status === 'error' ? (
        <p className="line-clamp-2 text-xs text-danger">{state.message}</p>
      ) : null}
    </article>
  );
}

function InstallButton({
  state,
  busy,
  disabled,
  installed,
  onInstall,
}: {
  state: InstallState;
  busy: boolean;
  disabled: boolean;
  installed: boolean;
  onInstall: (force: boolean) => void;
}) {
  if (busy) {
    return (
      <Button size="sm" className="flex-1" disabled>
        <Loader2 className="animate-spin" />
        安装中
      </Button>
    );
  }
  if (state.status === 'done') {
    return (
      <Button size="sm" variant="outline" className="flex-1 border-success/30 text-success" disabled>
        <CheckCircle2 />
        已安装
      </Button>
    );
  }
  if (state.status === 'conflict' || installed) {
    return (
      <Button
        size="sm"
        variant="outline"
        className="flex-1 border-warning/40 text-warning hover:text-warning"
        disabled={disabled}
        onClick={() => onInstall(true)}
      >
        <Download />
        覆盖安装
      </Button>
    );
  }
  return (
    <Button size="sm" className="flex-1" disabled={disabled} onClick={() => onInstall(false)}>
      <Download />
      {state.status === 'error' ? '重试安装' : '安装'}
    </Button>
  );
}

export default ScriptMarketplace;
