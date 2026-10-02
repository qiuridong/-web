import { useState } from 'react';
import { Link } from 'react-router';
import { CircleAlert, Loader2, RefreshCw, Trash2 } from 'lucide-react';
import { useNode, useUninstallNodeScript, type NodeListItem } from '@/api/hooks/nodes';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { AlertDialog, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle, AlertDialogCancel, AlertDialogAction } from '@/components/ui/alert-dialog';
import { formatRelative } from '@/lib/format';

export function NodeScriptsDialog({ open, onOpenChange, node }: { open: boolean; onOpenChange: (open: boolean) => void; node: NodeListItem }) {
  const query = useNode(open ? node.id : undefined);
  const uninstall = useUninstallNodeScript();
  const [target, setTarget] = useState<string | null>(null);
  const [error, setError] = useState('');
  const deployed = query.data?.deployed_scripts ?? {};
  const pendingDelete = query.data?.pending_actions?.delete ?? [];
  const pendingSync = query.data?.pending_actions?.sync ?? [];
  const slugs = Object.keys(deployed).sort();
  async function remove() {
    if (!target) return;
    setError('');
    try { await uninstall.mutateAsync({ nodeId: node.id, slug: target }); setTarget(null); }
    catch (cause) { setError(cause instanceof Error ? cause.message : '删除指令发送失败'); }
  }

  return <>
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-xl">
        <DialogHeader><DialogTitle>{node.name || node.slug} · 已部署脚本</DialogTitle><DialogDescription>列表来自 agent 上报。首次执行自动同步；删除指令下发后，需要等待 agent 回报确认。</DialogDescription></DialogHeader>
        <div className="flex justify-end"><Button size="sm" variant="outline" onClick={() => void query.refetch()} disabled={query.isFetching}><RefreshCw size={14} className={query.isFetching ? 'animate-spin' : undefined} aria-hidden />刷新回报</Button></div>
        {query.isError ? <p role="alert" className="flex items-start gap-2 text-sm text-danger"><CircleAlert size={16} className="shrink-0" aria-hidden />读取部署信息失败：{query.error.message}。{query.data ? '保留上次回报。' : '不能据此判断节点没有脚本。'}</p> : null}
        {query.isPending ? <div className="flex items-center justify-center gap-2 py-8 text-[13px] text-muted-foreground" role="status"><Loader2 size={18} className="animate-spin" aria-hidden />正在读取 Agent 回报…</div> : slugs.length ? <ul className="max-h-[45vh] divide-y divide-border overflow-y-auto rounded-2xl border border-border">
          {slugs.map((slug) => <li key={slug} className="flex items-center justify-between gap-3 px-4 py-3"><div className="min-w-0"><Link to={`/scripts/${encodeURIComponent(slug)}`} className="font-mono text-sm font-medium hover:text-primary hover:underline">{slug}</Link><p className="mt-0.5 truncate font-mono text-xs text-muted-foreground">{deployed[slug]?.sha256 ? `SHA ${deployed[slug]?.sha256?.slice(0, 12)} · ` : ''}{deployed[slug]?.deployed_at ? formatRelative(deployed[slug]?.deployed_at) : '未报告部署时间'}</p></div>{pendingDelete.includes(slug) ? <span className="text-xs text-warning">等待删除回报</span> : <Button size="sm" variant="outline" aria-label={`删除节点上的脚本 ${slug}`} onClick={() => { setTarget(slug); setError(''); }} disabled={uninstall.isPending}><Trash2 size={14} aria-hidden />删除</Button>}</li>)}
        </ul> : !query.isError ? <div className="rounded-2xl border border-dashed border-border py-8 text-center text-[13px] text-muted-foreground">Agent 尚未上报已部署脚本。</div> : null}
        {pendingSync.length > 0 ? <p className="text-xs text-muted-foreground">等待同步：{pendingSync.join('、')}</p> : null}
        {pendingDelete.length > 0 ? <p className="text-xs text-warning">等待删除：{pendingDelete.join('、')}</p> : null}
        <DialogFooter><Button variant="outline" onClick={() => onOpenChange(false)}>关闭</Button></DialogFooter>
      </DialogContent>
    </Dialog>
    <AlertDialog open={target !== null} onOpenChange={(value) => { if (!value && !uninstall.isPending) setTarget(null); }}>
      <AlertDialogContent><AlertDialogHeader><AlertDialogTitle>删除节点上的 {target}？</AlertDialogTitle><AlertDialogDescription>仅删除此节点的脚本文件，不删除面板登记。关联实例下次运行时可能重新同步。</AlertDialogDescription></AlertDialogHeader>{error ? <p role="alert" className="text-sm text-danger">{error}</p> : null}<AlertDialogFooter><AlertDialogCancel disabled={uninstall.isPending}>取消</AlertDialogCancel><AlertDialogAction disabled={uninstall.isPending} onClick={(event) => { event.preventDefault(); void remove(); }}>{uninstall.isPending ? '发送中' : '下发删除指令'}</AlertDialogAction></AlertDialogFooter></AlertDialogContent>
    </AlertDialog>
  </>;
}
