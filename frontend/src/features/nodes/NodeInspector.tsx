import { useState, type FormEvent, type ReactNode } from 'react';
import { Link } from 'react-router';
import {
  ArrowUpRight,
  Boxes,
  CalendarDays,
  Gauge,
  HeartPulse,
  History,
  KeyRound,
  Monitor,
  Power,
  PowerOff,
  Save,
  ScrollText,
  Server,
  Terminal,
  Trash2,
} from 'lucide-react';
import { useUpdateNode, useDeleteNode, useRegenerateNodeToken, type NodeListItem } from '@/api/hooks/nodes';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Textarea } from '@/components/ui/textarea';
import {
  AlertDialog,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogCancel,
  AlertDialogAction,
} from '@/components/ui/alert-dialog';
import { formatDate, formatRelative } from '@/lib/format';
import { cn } from '@/lib/utils';
import { NodeInstallDialog } from './NodeInstallDialog';
import { NodeScriptsDialog } from './NodeScriptsDialog';
import { nodeConnection, NODE_CONNECTION_TONE } from './connection';

function InfoRow({ icon: Icon, label, children }: { icon: typeof Server; label: string; children: ReactNode }) {
  return (
    <div className="flex items-center gap-3 rounded-xl border border-border bg-surface-2/60 px-3.5 py-2.5">
      <Icon size={16} className="shrink-0 text-muted-foreground" aria-hidden />
      <dt className="shrink-0 text-[13px] text-muted-foreground">{label}</dt>
      <dd className="ml-auto min-w-0 truncate text-right text-[13px] font-medium num">{children}</dd>
    </div>
  );
}

export function NodeInspector({ node }: { node: NodeListItem }) {
  const update = useUpdateNode();
  const remove = useDeleteNode();
  const regenerate = useRegenerateNodeToken();
  const [name, setName] = useState(node.name ?? '');
  const [description, setDescription] = useState(node.description ?? '');
  const [editing, setEditing] = useState(false);
  const [error, setError] = useState('');
  const [action, setAction] = useState<'delete' | 'regenerate' | null>(null);
  const [installOpen, setInstallOpen] = useState(false);
  const [scriptsOpen, setScriptsOpen] = useState(false);
  const [token, setToken] = useState<string | null>(null);
  const pending = update.isPending || remove.isPending || regenerate.isPending;
  const connection = nodeConnection(node);
  const hostname = typeof node.metadata.hostname === 'string' ? node.metadata.hostname : '未报告';

  async function save(event: FormEvent) {
    event.preventDefault();
    setError('');
    try {
      await update.mutateAsync({ id: node.id, payload: { name: name.trim() || null, description: description.trim() || null } });
      setEditing(false);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '节点信息保存失败');
    }
  }
  async function toggle() {
    setError('');
    try {
      await update.mutateAsync({ id: node.id, payload: { enabled: !node.enabled } });
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '节点状态更新失败');
    }
  }
  async function confirm() {
    setError('');
    try {
      if (action === 'delete') await remove.mutateAsync(node.id);
      else {
        const result = await regenerate.mutateAsync(node.id);
        setToken(result.token);
        setInstallOpen(true);
      }
      setAction(null);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '操作失败，请重试');
    }
  }

  return (
    <>
      <section className="panel overflow-hidden" aria-labelledby="node-inspector-title">
        <div className="relative isolate border-b border-border bg-gradient-to-br from-primary/[0.09] via-transparent to-brand-2/[0.07] px-5 py-5 sm:px-6">
          <div className="flex items-start gap-4">
            <span className="grid size-14 shrink-0 place-items-center rounded-2xl bg-card text-primary shadow-sm ring-1 ring-border">
              {node.is_local ? <Monitor size={26} strokeWidth={1.6} aria-hidden /> : <Server size={26} strokeWidth={1.6} aria-hidden />}
            </span>
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2">
                <h2 id="node-inspector-title" className="truncate text-xl font-bold">
                  {node.name || node.slug}
                </h2>
                <span className={cn('rounded-full px-2 py-0.5 text-xs font-medium', NODE_CONNECTION_TONE[connection.key])}>
                  {connection.label}
                </span>
              </div>
              <p className="mt-1 flex flex-wrap items-center gap-2 text-[13px] text-muted-foreground">
                <code className="font-mono">{node.slug}</code>
                <Badge variant="muted">{node.is_local ? '面板本地节点' : node.version ? `Agent ${node.version}` : '尚未报告版本'}</Badge>
              </p>
            </div>
          </div>
          {node.description ? <p className="mt-3 text-[13px] leading-6 text-muted-foreground [overflow-wrap:anywhere]">{node.description}</p> : null}
        </div>

        <div className="flex flex-col gap-5 p-5 sm:p-6">
          <dl className="grid gap-2 sm:grid-cols-3">
            <InfoRow icon={CalendarDays} label="注册">
              {formatDate(node.created_at, 'yyyy-MM-dd')}
            </InfoRow>
            <InfoRow icon={HeartPulse} label="心跳">
              {node.is_local ? '本地无需心跳' : node.last_seen_at ? formatRelative(node.last_seen_at) : '尚未收到'}
            </InfoRow>
            <InfoRow icon={Server} label="主机">
              {hostname}
            </InfoRow>
          </dl>

          <nav className="grid gap-2 sm:grid-cols-3" aria-label="节点相关页面">
            {[
              { to: `/monitor?node=${node.id}`, label: '资源监控', icon: Gauge },
              { to: `/instances?node=${node.id}`, label: '关联实例', icon: Boxes },
              { to: `/runs?node=${node.id}`, label: '执行记录', icon: History },
            ].map(({ to, label, icon: Icon }) => (
              <Link
                key={label}
                to={to}
                className="flex h-11 items-center gap-2.5 rounded-xl border border-border px-3.5 text-[13px] font-medium transition-colors hover:border-primary/30 hover:bg-accent"
              >
                <Icon size={16} className="text-primary" aria-hidden />
                {label}
                <ArrowUpRight size={14} className="ml-auto text-muted-foreground" aria-hidden />
              </Link>
            ))}
          </nav>

          {error && !action ? (
            <p role="alert" className="rounded-xl bg-danger/[0.07] px-3.5 py-2.5 text-[13px] text-danger">
              {error}
            </p>
          ) : null}

          <section className="rounded-2xl border border-border p-4">
            <div className="flex items-center justify-between gap-3">
              <div>
                <h3 className="text-sm font-semibold">节点信息</h3>
                {!editing ? (
                  <p className="mt-0.5 text-[13px] text-muted-foreground">用名称和备注标记运行环境，不影响节点标识与已有实例。</p>
                ) : null}
              </div>
              <Button
                variant={editing ? 'ghost' : 'outline'}
                size="sm"
                disabled={pending}
                onClick={() => {
                  setEditing(!editing);
                  setName(node.name ?? '');
                  setDescription(node.description ?? '');
                  setError('');
                }}
              >
                {editing ? '取消编辑' : '编辑信息'}
              </Button>
            </div>
            {editing ? (
              <form onSubmit={(event) => void save(event)} className="mt-4 flex flex-col gap-4">
                <div className="space-y-1.5">
                  <Label htmlFor="edit-node-name">显示名称</Label>
                  <Input id="edit-node-name" value={name} onChange={(event) => setName(event.target.value)} maxLength={128} />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="edit-node-description">备注</Label>
                  <Textarea
                    id="edit-node-description"
                    value={description}
                    onChange={(event) => setDescription(event.target.value)}
                    rows={3}
                  />
                </div>
                <Button type="submit" disabled={pending} className="self-start">
                  <Save aria-hidden />
                  {update.isPending ? '保存中' : '保存信息'}
                </Button>
              </form>
            ) : null}
          </section>

          {!node.is_local ? (
            <>
              <section>
                <h3 className="mb-2.5 text-sm font-semibold">运维操作</h3>
                <div className="grid grid-cols-2 gap-2">
                  <Button
                    variant="outline"
                    className="h-11 justify-start"
                    disabled={pending}
                    onClick={() => {
                      setToken(null);
                      setInstallOpen(true);
                    }}
                  >
                    <Terminal aria-hidden />
                    安装与升级
                  </Button>
                  <Button variant="outline" className="h-11 justify-start" disabled={pending} onClick={() => setScriptsOpen(true)}>
                    <ScrollText aria-hidden />
                    已部署脚本
                  </Button>
                  <Button variant="outline" className="h-11 justify-start" disabled={pending} onClick={() => void toggle()}>
                    {node.enabled ? <PowerOff aria-hidden /> : <Power aria-hidden />}
                    {node.enabled ? '停用节点' : '启用节点'}
                  </Button>
                  <Button
                    variant="outline"
                    className="h-11 justify-start"
                    disabled={pending}
                    onClick={() => {
                      setAction('regenerate');
                      setError('');
                    }}
                  >
                    <KeyRound aria-hidden />
                    重新生成 Token
                  </Button>
                </div>
                <p className="mt-2.5 text-xs leading-5 text-muted-foreground">
                  停用后 Agent 暂停接入、节点不接收任务，也不参与故障判断；重新启用后等待下次心跳。
                </p>
              </section>
              <section className="flex flex-col gap-3 rounded-2xl border border-danger/25 bg-danger/[0.04] p-4 sm:flex-row sm:items-center sm:justify-between">
                <div>
                  <h3 className="text-sm font-semibold text-danger">移除节点</h3>
                  <p className="mt-0.5 text-[13px] text-muted-foreground">先迁移关联实例；不会卸载远程主机上的 Agent。</p>
                </div>
                <Button
                  variant="outline"
                  className="shrink-0 border-danger/30 text-danger hover:bg-danger/10 hover:text-danger"
                  disabled={pending}
                  onClick={() => {
                    setAction('delete');
                    setError('');
                  }}
                >
                  <Trash2 aria-hidden />
                  删除节点
                </Button>
              </section>
            </>
          ) : (
            <p className="rounded-xl bg-surface-2 px-4 py-3 text-[13px] leading-6 text-muted-foreground">
              本地节点由主面板维护，不需要安装或 Token。脚本文件在「脚本」页面中维护。
            </p>
          )}
        </div>
      </section>
      <AlertDialog
        open={action !== null}
        onOpenChange={(value) => {
          if (!value && !pending) {
            setAction(null);
            setError('');
          }
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{action === 'delete' ? `删除节点 ${node.name || node.slug}？` : '重新生成节点 Token？'}</AlertDialogTitle>
            <AlertDialogDescription>
              {action === 'delete'
                ? '此操作会移除节点登记，不会删除远程主机数据。有实例仍绑定此节点时，删除会被阻止；请先迁移实例。'
                : '旧 Token 会立即失效，Agent 将暂时失联。生成后请保存新 Token，并更新节点配置、重启 Agent。'}
            </AlertDialogDescription>
          </AlertDialogHeader>
          {error ? (
            <p role="alert" className="text-sm text-danger">
              {error}
            </p>
          ) : null}
          <AlertDialogFooter>
            <AlertDialogCancel disabled={pending}>取消</AlertDialogCancel>
            <AlertDialogAction
              className={action === 'delete' ? 'bg-danger text-danger-foreground hover:bg-danger/90' : undefined}
              disabled={pending}
              onClick={(event) => {
                event.preventDefault();
                void confirm();
              }}
            >
              {pending ? '处理中' : action === 'delete' ? '确认删除' : '生成新 Token'}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      <NodeInstallDialog
        open={installOpen}
        onOpenChange={(value) => {
          setInstallOpen(value);
          if (!value) setToken(null);
        }}
        token={token}
        nodeSlug={node.slug}
      />
      <NodeScriptsDialog open={scriptsOpen} onOpenChange={setScriptsOpen} node={node} />
    </>
  );
}
