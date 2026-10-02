import { useState, type FormEvent } from 'react';
import { Loader2, Plus, Server } from 'lucide-react';
import { useCreateNode } from '@/api/hooks/nodes';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Textarea } from '@/components/ui/textarea';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';

export function AddNodeDialog({ open, onOpenChange, onCreated }: {
  open: boolean; onOpenChange: (open: boolean) => void; onCreated: (token: string, slug: string, id: number) => void;
}) {
  const [slug, setSlug] = useState('');
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [error, setError] = useState('');
  const create = useCreateNode();

  async function submit(event: FormEvent) {
    event.preventDefault();
    const normalized = slug.trim();
    if (!/^[a-z0-9][a-z0-9-]{0,62}$/.test(normalized)) {
      setError('节点标识限 1–63 位，以小写字母或数字开头，只能含小写字母、数字和连字符。');
      return;
    }
    setError('');
    try {
      const result = await create.mutateAsync({ slug: normalized, name: name.trim() || null, description: description.trim() || null });
      onCreated(result.token, result.node.slug, result.node.id);
      onOpenChange(false);
      setSlug(''); setName(''); setDescription('');
    } catch (cause) { setError(cause instanceof Error ? cause.message : '节点创建失败，请重试'); }
  }

  return <Dialog open={open} onOpenChange={(value) => { if (!create.isPending) onOpenChange(value); }}>
    <DialogContent className="max-w-md">
      <DialogHeader><span className="mb-1 grid size-11 place-items-center rounded-2xl bg-primary/10 text-primary"><Server size={21} aria-hidden /></span><DialogTitle>接入执行节点</DialogTitle><DialogDescription>先注册身份，再用一次性 Token 安装 agent。无需预先填写 IP 地址。</DialogDescription></DialogHeader>
      <form onSubmit={(event) => void submit(event)} className="space-y-5">
        <div className="space-y-2"><Label htmlFor="add-node-slug">节点标识 <span className="text-danger">*</span></Label><Input id="add-node-slug" autoComplete="off" value={slug} onChange={(event) => setSlug(event.target.value)} placeholder="例如 edge-01" required maxLength={63} className="font-mono" aria-describedby="node-slug-help" /><p id="node-slug-help" className="text-xs leading-5 text-muted-foreground">注册后不可更改。小写字母、数字与连字符。</p></div>
        <div className="space-y-2"><Label htmlFor="add-node-name">显示名称</Label><Input id="add-node-name" value={name} onChange={(event) => setName(event.target.value)} placeholder="例如 浏览器执行节点" maxLength={128} /></div>
        <div className="space-y-2"><Label htmlFor="add-node-description">备注</Label><Textarea id="add-node-description" value={description} onChange={(event) => setDescription(event.target.value)} placeholder="运行环境、用途或维护信息" rows={3} /></div>
        {error ? <p role="alert" className="text-sm text-danger">{error}</p> : null}
        <DialogFooter><Button type="button" variant="outline" disabled={create.isPending} onClick={() => onOpenChange(false)}>取消</Button><Button type="submit" disabled={create.isPending}>{create.isPending ? <Loader2 size={15} className="animate-spin" aria-hidden /> : <Plus size={15} aria-hidden />}{create.isPending ? '注册中' : '注册并生成 Token'}</Button></DialogFooter>
      </form>
    </DialogContent>
  </Dialog>;
}
