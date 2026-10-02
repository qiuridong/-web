/**
 * /nodes — 节点管理
 *
 * 左:节点目录(搜索 + 状态筛选 + 选择);右:选中节点的检查器(信息、诊断入口、运维操作)。
 * 状态来自最后一次心跳;资源采集是否正常在节点监控里看。读取失败不等于「没有节点」。
 */
import { useState } from 'react';
import { Link, useSearchParams } from 'react-router';
import { ArrowUpRight, CircleAlert, Gauge, Plus, RefreshCw, Search, Server, ServerOff } from 'lucide-react';
import { useNodes } from '@/api/hooks/nodes';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { EmptyState } from '@/components/common/EmptyState';
import PageHeader from '@/components/common/PageHeader';
import { PageShell } from '@/components/layout/PageShell';
import { AddNodeDialog } from '@/features/nodes/AddNodeDialog';
import { NodeInstallDialog } from '@/features/nodes/NodeInstallDialog';
import { NodeInspector } from '@/features/nodes/NodeInspector';
import { nodeConnection, NODE_CONNECTION_TONE } from '@/features/nodes/connection';
import { formatRelative } from '@/lib/format';
import { cn } from '@/lib/utils';

type Filter = 'all' | 'online' | 'offline' | 'disabled' | 'pending';
const FILTERS: [Filter, string][] = [
  ['all', '全部'],
  ['online', '在线'],
  ['offline', '离线'],
  ['pending', '待接入'],
  ['disabled', '停用'],
];

export function NodeList() {
  const query = useNodes();
  const [params, setParams] = useSearchParams();
  const [search, setSearch] = useState('');
  const [filter, setFilter] = useState<Filter>('all');
  const [addOpen, setAddOpen] = useState(false);
  const [newToken, setNewToken] = useState<{ token: string; slug: string } | null>(null);
  const nodes = query.data?.items ?? [];
  const selected = nodes.find((node) => node.id === Number(params.get('node'))) ?? nodes[0];
  const needle = search.trim().toLocaleLowerCase();
  const visible = nodes.filter((node) => {
    if (filter !== 'all' && nodeConnection(node).key !== filter) return false;
    return !needle || [node.name, node.slug, node.description].some((text) => text?.toLocaleLowerCase().includes(needle));
  });
  const choose = (id: number) =>
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.set('node', String(id));
        return next;
      },
      { replace: true },
    );
  const online = nodes.filter((node) => node.enabled && node.online).length;
  const disabledCount = nodes.filter((node) => !node.enabled).length;

  return (
    <PageShell>
      <PageHeader
        title="节点管理"
        icon={Server}
        description="为每一个执行环境建立清晰的身份与边界：注册、安装 Agent、维护 Token 与脚本部署。"
        actions={
          <>
            <Button asChild variant="outline">
              <Link to="/monitor">
                <Gauge aria-hidden />
                节点监控
              </Link>
            </Button>
            <Button onClick={() => setAddOpen(true)}>
              <Plus aria-hidden />
              添加节点
            </Button>
          </>
        }
      />

      <div className="flex flex-wrap items-center gap-2 text-[13px]">
        {[
          { label: '注册节点', value: nodes.length, tone: 'bg-primary/10 text-primary' },
          { label: '在线', value: online, tone: 'bg-success/12 text-success' },
          { label: '已停用', value: disabledCount, tone: 'bg-muted text-muted-foreground' },
        ].map((item) => (
          <span key={item.label} className={cn('inline-flex h-8 items-center gap-1.5 rounded-full px-3 font-medium', item.tone)}>
            {item.label}
            <strong className="num">{query.data ? item.value : '—'}</strong>
          </span>
        ))}
        <Button size="sm" variant="ghost" className="ml-auto" onClick={() => void query.refetch()} disabled={query.isFetching}>
          <RefreshCw className={cn(query.isFetching && 'animate-spin')} aria-hidden />
          {query.isFetching ? '刷新中' : '刷新节点'}
        </Button>
      </div>

      {query.isError ? (
        <div role="alert" className="flex items-start gap-2.5 rounded-2xl border border-danger/25 bg-danger/[0.05] px-4 py-3 text-sm">
          <CircleAlert size={17} className="mt-0.5 shrink-0 text-danger" aria-hidden />
          <span>
            读取节点失败：{query.error.message}。{query.data ? '保留上次快照，请刷新后确认最新状态。' : '请求失败不代表没有注册节点。'}
          </span>
        </div>
      ) : null}

      {query.isPending ? (
        <div className="grid gap-4 lg:grid-cols-[minmax(18rem,0.85fr)_minmax(0,1.45fr)]" role="status" aria-label="正在加载节点">
          <div className="panel skeleton-shimmer h-[26rem]" />
          <div className="panel skeleton-shimmer h-[26rem]" />
        </div>
      ) : !query.data && query.isError ? (
        <div className="panel">
          <EmptyState
            icon={CircleAlert}
            title="节点信息暂时不可用"
            description="请检查服务连接，然后重新读取。"
            action={
              <Button variant="outline" onClick={() => void query.refetch()}>
                <RefreshCw aria-hidden />
                重试
              </Button>
            }
          />
        </div>
      ) : nodes.length === 0 ? (
        <div className="panel">
          <EmptyState
            icon={Server}
            title="还没有注册节点"
            description="添加远程节点并安装 Agent，脚本即可在对应环境执行。"
            action={
              <Button onClick={() => setAddOpen(true)}>
                <Plus aria-hidden />
                添加第一个节点
              </Button>
            }
          />
        </div>
      ) : (
        <div className="grid items-start gap-4 lg:grid-cols-[minmax(18rem,0.85fr)_minmax(0,1.45fr)] lg:gap-5">
          <section className="panel flex flex-col overflow-hidden" aria-labelledby="node-directory-heading">
            <div className="flex flex-col gap-3 p-4 pb-3">
              <h2 id="node-directory-heading" className="text-[15px] font-semibold">
                执行环境
              </h2>
              <div className="relative">
                <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
                <Input
                  aria-label="搜索执行节点"
                  value={search}
                  onChange={(event) => setSearch(event.target.value)}
                  placeholder="搜索节点、标识或备注"
                  className="pl-9"
                />
              </div>
              <div className="no-scrollbar -mx-1 flex gap-1.5 overflow-x-auto px-1" role="group" aria-label="节点状态筛选">
                {FILTERS.map(([value, label]) => (
                  <button
                    key={value}
                    type="button"
                    aria-pressed={value === filter}
                    onClick={() => setFilter(value)}
                    className={cn(
                      'h-8 shrink-0 rounded-full border px-3 text-[13px] font-medium transition-colors',
                      value === filter
                        ? 'border-primary/30 bg-primary text-primary-foreground'
                        : 'border-border bg-card text-muted-foreground hover:text-foreground',
                    )}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>
            <div className="max-h-[36rem] overflow-y-auto px-2 pb-2 max-lg:max-h-[20rem]" role="group" aria-label="选择管理节点">
              {visible.map((node) => {
                const connection = nodeConnection(node);
                const active = node.id === selected?.id;
                const Icon = connection.key === 'offline' ? ServerOff : Server;
                return (
                  <button
                    key={node.id}
                    type="button"
                    className={cn(
                      'flex w-full items-center gap-3 rounded-xl px-2.5 py-2.5 text-left transition-colors',
                      active ? 'bg-primary/[0.08] ring-1 ring-primary/20' : 'hover:bg-accent',
                    )}
                    onClick={() => choose(node.id)}
                    aria-pressed={active}
                  >
                    <span
                      className={cn(
                        'grid size-9 shrink-0 place-items-center rounded-[10px]',
                        active ? 'bg-primary text-primary-foreground' : 'bg-muted text-muted-foreground',
                      )}
                    >
                      <Icon size={17} aria-hidden />
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-sm font-medium">{node.name || node.slug}</span>
                      <span className="block truncate text-xs text-muted-foreground">
                        {node.name ? node.slug : node.is_local ? '本地采集与执行' : '远程执行节点'}
                        {!node.is_local && node.last_seen_at ? ` · ${formatRelative(node.last_seen_at)}` : ''}
                      </span>
                    </span>
                    <span className={cn('shrink-0 rounded-full px-2 py-0.5 text-xs font-medium', NODE_CONNECTION_TONE[connection.key])}>
                      {connection.label}
                    </span>
                  </button>
                );
              })}
            </div>
            {visible.length === 0 ? (
              <div className="flex flex-col items-center gap-2 px-4 pb-6 pt-2 text-[13px] text-muted-foreground">
                <p>没有匹配的节点。</p>
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => {
                    setSearch('');
                    setFilter('all');
                  }}
                >
                  清空筛选
                </Button>
              </div>
            ) : null}
            <p className="flex items-center gap-1.5 border-t border-border px-4 py-3 text-xs text-muted-foreground">
              状态来自最后一次心跳；资源采集情况请看
              <Link to="/monitor" className="inline-flex items-center font-medium text-primary hover:underline">
                节点监控
                <ArrowUpRight size={12} aria-hidden />
              </Link>
            </p>
          </section>
          {selected ? <NodeInspector key={selected.id} node={selected} /> : null}
        </div>
      )}
      <AddNodeDialog
        open={addOpen}
        onOpenChange={setAddOpen}
        onCreated={(token, slug, id) => {
          setNewToken({ token, slug });
          choose(id);
        }}
      />
      {newToken ? (
        <NodeInstallDialog
          open
          onOpenChange={(value) => {
            if (!value) setNewToken(null);
          }}
          token={newToken.token}
          nodeSlug={newToken.slug}
        />
      ) : null}
    </PageShell>
  );
}

export default NodeList;
