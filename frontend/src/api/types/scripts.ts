export interface ScriptListItem {
  id?: number;
  slug: string;
  name: string;
  description: string | null;
  version: string;
  author: string | null;
  homepage: string | null;
  default_cron: string | null;
  enabled: boolean;
  requires_secret: boolean;
  instance_count: number;
  instance_enabled_count: number;
  last_run_status: 'success' | 'failure' | 'error' | 'timeout' | 'pending' | 'running' | 'cancelled' | null;
  last_run_at: string | null;
  next_run_at: string | null;
  /** 近 7 个自然日终态成功率(0~1);没有终态执行为 null */
  success_rate_7d: number | null;
  /** 脚本自带 SVG 图标(后端扫描时校验);前端以 CSS mask 着色 */
  icon_svg?: string | null;
  /** 近 14 天每日执行计数,末位是今天 */
  daily_14d?: ScriptDailyStat[];
  total_runs?: number;
  total_successes?: number;
}

export interface ScriptDailyStat {
  date: string;
  success: number;
  failure: number;
}
