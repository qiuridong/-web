import { Link } from 'react-router';
import { ArrowUpRight, Server, X } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { useNodes } from '@/api/hooks/nodes';

function ScopeBanner({ nodeId, onClear }: { nodeId: number; onClear: () => void }) {
  const nodes = useNodes();
  const node = nodes.data?.items.find((item) => item.id === nodeId);
  const name = node ? node.name || node.slug : `节点 #${nodeId}`;
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-2xl border border-primary/20 bg-primary/[0.06] px-4 py-2.5 text-[13px]">
      <span className="grid size-7 place-items-center rounded-lg bg-primary/12 text-primary">
        <Server size={15} aria-hidden />
      </span>
      <span>
        当前只显示 <strong className="font-semibold">{name}</strong> 的数据
      </span>
      <Link
        to={`/monitor?node=${nodeId}`}
        className="ml-auto flex items-center gap-1 font-medium text-primary hover:underline"
      >
        查看节点
        <ArrowUpRight size={14} aria-hidden />
      </Link>
      <Button variant="ghost" size="sm" onClick={onClear}>
        <X aria-hidden />
        清除范围
      </Button>
    </div>
  );
}

/** 页面被「节点范围」筛选时的提示条；未限定节点时不渲染、也不发请求。 */
export function NodeScopeBanner({
  nodeId,
  onClear,
}: {
  nodeId: number | undefined;
  onClear: () => void;
}) {
  return nodeId === undefined ? null : <ScopeBanner nodeId={nodeId} onClear={onClear} />;
}
