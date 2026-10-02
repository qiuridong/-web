/**
 * 统一的运行状态语义：一处定义标签、色调与图标，状态点 / 状态胶囊 / 运行条共用。
 * 颜色只走语义 token(success / danger / warning / info)，不随品牌色变化。
 */
import {
  Ban,
  CheckCircle2,
  CircleDashed,
  Clock,
  Loader2,
  PauseCircle,
  PlugZap,
  Shuffle,
  TriangleAlert,
  XCircle,
  type LucideIcon,
} from 'lucide-react';

export type RunState =
  | 'success'
  | 'failure'
  | 'error'
  | 'timeout'
  | 'running'
  | 'pending'
  | 'cancelled'
  | 'disabled'
  | 'paused'
  | 'never_run'
  | 'node_offline'
  | 'relay'
  | 'unknown';

interface StateMeta {
  label: string;
  /** 文字/图标色 */
  tone: string;
  /** 胶囊浅底 */
  soft: string;
  icon: LucideIcon;
  pulse: boolean;
}

export const STATE_META: Record<RunState, StateMeta> = {
  success: { label: '成功', tone: 'text-success', soft: 'bg-success/12', icon: CheckCircle2, pulse: false },
  failure: { label: '失败', tone: 'text-danger', soft: 'bg-danger/12', icon: XCircle, pulse: false },
  error: { label: '错误', tone: 'text-danger', soft: 'bg-danger/12', icon: TriangleAlert, pulse: false },
  timeout: { label: '超时', tone: 'text-warning', soft: 'bg-warning/14', icon: Clock, pulse: false },
  running: { label: '运行中', tone: 'text-info', soft: 'bg-info/12', icon: Loader2, pulse: true },
  pending: { label: '等待中', tone: 'text-warning', soft: 'bg-warning/14', icon: CircleDashed, pulse: true },
  cancelled: { label: '已取消', tone: 'text-muted-foreground', soft: 'bg-muted', icon: Ban, pulse: false },
  disabled: { label: '已禁用', tone: 'text-muted-foreground', soft: 'bg-muted', icon: Ban, pulse: false },
  paused: { label: '暂停中', tone: 'text-warning', soft: 'bg-warning/14', icon: PauseCircle, pulse: false },
  never_run: { label: '待运行', tone: 'text-muted-foreground', soft: 'bg-muted', icon: CircleDashed, pulse: false },
  node_offline: { label: '节点掉线', tone: 'text-danger', soft: 'bg-danger/12', icon: PlugZap, pulse: false },
  relay: { label: '接力', tone: 'text-accent-2', soft: 'bg-accent-2/12', icon: Shuffle, pulse: false },
  unknown: { label: '未知', tone: 'text-muted-foreground', soft: 'bg-muted', icon: CircleDashed, pulse: false },
};

/** 后端 run / last_run_status 字符串 → 统一状态；空值视为从未运行。 */
export function toRunState(status?: string | null, emptyAs: RunState = 'never_run'): RunState {
  if (!status) return emptyAs;
  return status in STATE_META ? (status as RunState) : 'unknown';
}

export function isFailureState(state: RunState): boolean {
  return state === 'failure' || state === 'error' || state === 'timeout';
}
