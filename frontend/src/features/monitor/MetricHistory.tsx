import { useMemo, useState } from 'react';
import { Activity, LineChart, RefreshCw, TriangleAlert } from 'lucide-react';
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { useNodeMetrics } from '@/api/hooks/nodes';
import { Button } from '@/components/ui/button';
import { formatBytes } from '@/lib/format';
import { cn } from '@/lib/utils';
import { historyPoints, type HistoryPoint } from './model';

const GROUPS = {
  resource: { label: '资源占用', keys: ['cpu', 'mem', 'disk'], names: ['CPU', '内存', '磁盘'] },
  network: { label: '网络速率', keys: ['rx', 'tx'], names: ['下行', '上行'] },
  load: { label: '系统负载', keys: ['load'], names: ['1 分钟负载'] },
} as const;
type Group = keyof typeof GROUPS;
type SeriesKey = (typeof GROUPS)[Group]['keys'][number];
const COLORS = ['var(--chart-1)', 'var(--chart-3)', 'var(--chart-2)'];

/**
 * 断线策略下,前后都是空桶的孤立样本画不出线段;只给这些点画一个圆点,
 * 既不连线伪造连续性,也不让真实采样在图上消失。
 */
function isolatedDot(points: HistoryPoint[], key: SeriesKey, color: string) {
  return function IsolatedDot(props: { key?: string; index?: number; cx?: number; cy?: number }) {
    const i = props.index ?? -1;
    const isolated = points[i]?.[key] != null && points[i - 1]?.[key] == null && points[i + 1]?.[key] == null;
    if (!isolated || props.cx == null || props.cy == null) return <g key={props.key} />;
    return <circle key={props.key} cx={props.cx} cy={props.cy} r={2.5} fill={color} stroke="var(--card)" strokeWidth={1} />;
  };
}

function Segment<T extends string | number>({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: T;
  options: { value: T; label: string }[];
  onChange: (value: T) => void;
}) {
  return (
    <div className="inline-flex items-center gap-1 rounded-xl bg-muted p-1" role="group" aria-label={label}>
      {options.map((option) => (
        <button
          key={String(option.value)}
          type="button"
          aria-pressed={value === option.value}
          onClick={() => onChange(option.value)}
          className={cn(
            'h-8 rounded-[9px] px-3 text-[13px] font-medium text-muted-foreground transition-colors hover:text-foreground',
            value === option.value && 'bg-card text-foreground shadow-sm',
          )}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}

export default function MetricHistory({ nodeId, nodeName, hours, onHoursChange }: {
  nodeId: number; nodeName: string; hours: number; onHoursChange: (hours: number) => void;
}) {
  const query = useNodeMetrics(nodeId, hours);
  const [group, setGroup] = useState<Group>('resource');
  const points = useMemo(() => historyPoints(query.data), [query.data]);
  const selected = GROUPS[group];
  const hasData = points.some((point) => selected.keys.some((key) => point[key] !== null));
  const formatValue = (value: number) =>
    group === 'network' ? `${formatBytes(value, 1)}/s` : `${value.toFixed(group === 'load' ? 2 : 1)}${group === 'resource' ? '%' : ''}`;
  const populated = points.filter((point) => selected.keys.some((key) => point[key] !== null)).length;
  const sampled = points.length ? Math.round((populated / points.length) * 100) : null;

  return (
    <section className="panel flex flex-col gap-4 p-5 sm:p-6" aria-labelledby="history-heading">
      <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
        <div className="flex min-w-0 items-center gap-3">
          <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-primary/10 text-primary">
            <LineChart size={18} aria-hidden />
          </span>
          <div className="min-w-0">
            <h2 id="history-heading" className="truncate text-[15px] font-semibold">
              历史采样 · {nodeName}
            </h2>
            <p className="text-[13px] text-muted-foreground">时间桶聚合值；缺失采样断开，不以 0 或平滑曲线填充</p>
          </div>
        </div>
        <Segment
          label="历史时间范围"
          value={hours}
          onChange={onHoursChange}
          options={[1, 6, 24].map((h) => ({ value: h, label: `${h} 小时` }))}
        />
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Segment
          label="指标类型"
          value={group}
          onChange={setGroup}
          options={(Object.keys(GROUPS) as Group[]).map((key) => ({ value: key, label: GROUPS[key].label }))}
        />
        <Button variant="ghost" size="sm" onClick={() => void query.refetch()} disabled={query.isFetching} aria-label="刷新历史采样">
          <RefreshCw className={cn(query.isFetching && 'animate-spin')} aria-hidden />
          刷新
        </Button>
      </div>
      {query.isError ? (
        <div className="flex items-start gap-2.5 rounded-xl border border-warning/30 bg-warning/8 px-4 py-3 text-[13px]" role="alert">
          <TriangleAlert size={16} className="mt-0.5 shrink-0 text-warning" aria-hidden />
          <span>
            曲线加载失败：{query.error.message}。{query.data ? '保留上次采样结果。' : '这不代表节点没有数据。'}
          </span>
        </div>
      ) : null}
      {query.isPending ? (
        <div className="skeleton-shimmer h-[260px] rounded-xl" role="status" aria-label="正在加载历史采样" />
      ) : !hasData ? (
        <div className="flex min-h-[220px] flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-border px-6 text-center">
          <Activity size={26} strokeWidth={1.5} className="text-muted-foreground" aria-hidden />
          <strong className="text-sm font-semibold">
            {query.isError ? '暂时无法读取历史采样' : `近 ${hours} 小时没有${selected.label}采样`}
          </strong>
          <p className="text-[13px] text-muted-foreground">
            {query.isError ? '请重试或检查监控服务。' : '缺失采样保留为空，不以 0 或平滑曲线填充。'}
          </p>
        </div>
      ) : (
        <>
          <div
            className="h-[260px] w-full"
            role="img"
            aria-label={`${nodeName} 近 ${hours} 小时${selected.label}曲线；缺失采样处断线，下方提供数值摘要`}
          >
            <ResponsiveContainer width="100%" height="100%" minWidth={0}>
              <AreaChart data={points} margin={{ top: 8, right: 8, left: 0, bottom: 0 }} accessibilityLayer>
                <CartesianGrid vertical={false} stroke="var(--border)" strokeDasharray="4 6" />
                <XAxis
                  dataKey="t"
                  type="number"
                  domain={['dataMin', 'dataMax']}
                  tickLine={false}
                  axisLine={false}
                  minTickGap={54}
                  tick={{ fontSize: 11, fill: 'var(--muted-foreground)' }}
                  tickFormatter={(v) => new Date(Number(v)).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })}
                />
                <YAxis
                  domain={group === 'resource' ? [0, 100] : [0, 'auto']}
                  axisLine={false}
                  tickLine={false}
                  width={group === 'network' ? 68 : 42}
                  tick={{ fontSize: 11, fill: 'var(--muted-foreground)' }}
                  tickFormatter={(v) => (group === 'network' ? formatBytes(Number(v), 0) : `${v}${group === 'resource' ? '%' : ''}`)}
                />
                <Tooltip
                  contentStyle={{
                    background: 'var(--popover)',
                    color: 'var(--foreground)',
                    border: '1px solid var(--border)',
                    borderRadius: 12,
                    fontSize: 12,
                    boxShadow: 'var(--elev-lg)',
                  }}
                  labelFormatter={(v) => new Date(Number(v)).toLocaleString('zh-CN')}
                  formatter={(value, name) => [formatValue(Number(value)), name]}
                />
                {selected.keys.map((key, i) => (
                  <Area
                    key={key}
                    name={selected.names[i]}
                    type="monotone"
                    dataKey={key}
                    stroke={COLORS[i]}
                    fill={COLORS[i]}
                    fillOpacity={i === 0 ? 0.14 : 0.05}
                    strokeWidth={2}
                    dot={isolatedDot(points, key, COLORS[i]!)}
                    activeDot={{ r: 3.5, strokeWidth: 0 }}
                    connectNulls={false}
                    isAnimationActive={false}
                  />
                ))}
              </AreaChart>
            </ResponsiveContainer>
          </div>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4" aria-label="历史采样数值摘要">
            {selected.keys.map((key, i) => {
              const values = points.map((point: HistoryPoint) => point[key]).filter((v): v is number => v !== null);
              return (
                <div key={key} className="rounded-xl border border-border bg-surface-2/60 px-3.5 py-2.5">
                  <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
                    <i className="size-2 rounded-full" style={{ background: COLORS[i] }} aria-hidden />
                    {selected.names[i]} 峰值
                  </span>
                  <strong className="mt-1 block text-base font-semibold num">{values.length ? formatValue(Math.max(...values)) : '—'}</strong>
                </div>
              );
            })}
            <div className="rounded-xl border border-border bg-surface-2/60 px-3.5 py-2.5">
              <span className="text-xs text-muted-foreground">有样本的时间桶</span>
              <strong className="mt-1 block text-base font-semibold num">{sampled === null ? '—' : `${sampled}%`}</strong>
              <small className="text-[11.5px] text-muted-foreground">不是在线率</small>
            </div>
          </div>
        </>
      )}
      <p className="text-xs text-muted-foreground">共享时间轴 · 近 {hours} 小时 · 最多保留 24 小时；数值为时间桶聚合值，不代表瞬时峰值。</p>
    </section>
  );
}
