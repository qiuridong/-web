import { useState } from 'react';
import { Copy, KeyRound, Terminal } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Textarea } from '@/components/ui/textarea';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';

function quote(value: string): string { return `'${value.replace(/'/g, `'"'"'`)}'`; }

export function NodeInstallDialog({ open, onOpenChange, token, nodeSlug }: {
  open: boolean; onOpenChange: (open: boolean) => void; token: string | null; nodeSlug: string;
}) {
  const [copying, setCopying] = useState(false);
  const origin = typeof window === 'undefined' ? 'https://HOST' : window.location.origin;
  const command = token
    ? `curl -fsSL ${quote(`${origin}/agent-dl/install.sh`)} | sudo bash -s -- \\\n  --master ${quote(origin)} \\\n  --token ${quote(token)} \\\n  --node-slug ${quote(nodeSlug)}`
    : `curl -fsSL ${quote(`${origin}/agent-dl/install.sh`)} | sudo bash`;

  async function copy(text: string, what: string) {
    setCopying(true);
    try {
      await navigator.clipboard.writeText(text);
      toast.success(`${what}已复制`);
    } catch {
      toast.error('剪贴板访问失败，请选中文本手动复制');
    } finally { setCopying(false); }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2.5"><span className="grid size-9 shrink-0 place-items-center rounded-xl bg-primary/10 text-primary">{token ? <KeyRound size={18} aria-hidden /> : <Terminal size={18} aria-hidden />}</span>{token ? '保存节点凭据' : '安装与升级'} · {nodeSlug}</DialogTitle>
          <DialogDescription>{token ? 'Token 仅在此时显示，关闭后不可再次取回。请保存后再继续；重新生成会让旧 Token 立即失效。' : '已安装节点可直接重跑脚本，安装器会沿用 /etc/signin-agent/config.yaml 的配置。新机器需要使用创建时保存的 Token，或在节点管理重新生成。'}</DialogDescription>
        </DialogHeader>
        {token ? <div className="space-y-2"><Label htmlFor="node-token">一次性 Token</Label><div className="flex gap-2"><Input id="node-token" value={token} readOnly className="font-mono text-xs" onFocus={(event) => event.currentTarget.select()} /><Button variant="outline" size="icon" aria-label="复制节点 Token" disabled={copying} onClick={() => void copy(token, 'Token ')}><Copy size={15} aria-hidden /></Button></div></div> : null}
        <div className="space-y-2"><Label htmlFor="node-install-command">在目标节点执行</Label><Textarea id="node-install-command" value={command} readOnly rows={token ? 5 : 3} className="border-white/10 bg-[#0d1017] font-mono text-[12.5px] leading-relaxed text-[#d7dcea] focus-visible:border-primary/60" onFocus={(event) => event.currentTarget.select()} /><Button variant="outline" size="sm" disabled={copying} onClick={() => void copy(command, '安装命令')}><Copy size={14} aria-hidden />复制安装命令</Button></div>
        <ol className="grid gap-2.5 rounded-2xl border border-border bg-surface-2/60 p-4 text-[13px] leading-6 text-muted-foreground">
          {['通过 SSH 登录目标节点，确认具有 sudo 或 root 权限。', '执行安装命令。安装器配置 Agent 与系统服务；已有配置会保留。', '等待节点上线，再到节点监控查看采样时间。脚本在首次运行时自动同步。'].map((step, index) => (
            <li key={step} className="flex items-start gap-3">
              <span className="grid size-6 shrink-0 place-items-center rounded-full bg-primary/12 text-xs font-semibold text-primary">{index + 1}</span>
              <p>{step}</p>
            </li>
          ))}
        </ol>
        <p className="text-xs text-muted-foreground">排查服务：<code className="break-all rounded-md bg-muted px-1.5 py-0.5 font-mono">journalctl -u signin-agent -f</code></p>
        <DialogFooter><Button onClick={() => onOpenChange(false)}>{token ? '已保存，关闭' : '关闭'}</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
