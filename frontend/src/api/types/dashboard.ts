/** Presentation contracts. Production types must not depend on test fixtures. */
export interface DashboardOverview {
  scripts: { total: number; enabled: number };
  instances: { total: number; enabled: number; paused: number };
  runs_24h: { total: number; success: number; failure: number; running: number };
  success_rate_24h: number;
  success_rate_7d: number;
  sparkline_7d_success: number[];
  sparkline_7d_runs: number[];
  notifications_24h: number;
  next_run_at: string | null;
}
export interface UpcomingItem {
  instance_id: number;
  instance_name: string;
  script_slug: string;
  script_name: string;
  next_run_at: string;
  cron_expr: string;
}
export interface RecentFailureItem {
  run_id: number;
  instance_id: number;
  instance_name: string;
  script_slug: string;
  script_name: string;
  status: 'failure' | 'error' | 'timeout';
  result_message: string | null;
  finished_at: string;
  duration_ms: number;
}
export interface TimelineRow {
  run_id: number;
  timestamp: string;
  script_slug: string;
  script_name: string;
  instance_id: number;
  instance_name: string;
  status: 'pending' | 'running' | 'success' | 'failure' | 'error' | 'timeout' | 'cancelled';
  duration_ms: number | null;
  trigger_type: 'manual' | 'scheduled' | 'retry' | 'api' | 'relay';
  stdout_preview?: string;
  result_message?: string | null;
}
