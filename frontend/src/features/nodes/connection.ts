import type { NodeListItem } from '@/api/hooks/nodes';

export type NodeConnectionKey = 'online' | 'offline' | 'disabled' | 'pending';

/** 心跳口径的连接状态:停用优先,其次在线;从未心跳过的远程节点是「待接入」而不是离线。 */
export function nodeConnection(node: Pick<NodeListItem, 'enabled' | 'online' | 'last_seen_at'>): {
  key: NodeConnectionKey;
  label: string;
} {
  if (!node.enabled) return { key: 'disabled', label: '已停用' };
  if (node.online) return { key: 'online', label: '在线' };
  return node.last_seen_at ? { key: 'offline', label: '离线' } : { key: 'pending', label: '等待接入' };
}

export const NODE_CONNECTION_TONE: Record<NodeConnectionKey, string> = {
  online: 'bg-success/12 text-success',
  offline: 'bg-danger/12 text-danger',
  disabled: 'bg-muted text-muted-foreground',
  pending: 'bg-warning/14 text-warning',
};
