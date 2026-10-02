import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ReactNode } from 'react';
import { monitorPayload, historyPayload, MONITOR_TIME } from './monitor-fixtures';
import { NodeMonitor } from './NodeMonitor';
import { apiClient } from '@/api/client';

const capture = vi.hoisted(() => ({ areas: [] as Array<Record<string, unknown>>, data: [] as Array<Record<string, unknown>> }));
// jsdom没有布局引擎；只替换图形库的几何渲染，真实query/选择/状态/数值转换继续执行。
vi.mock('recharts', () => ({
  ResponsiveContainer: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  AreaChart: ({ children, data }: { children: ReactNode; data: Array<Record<string, unknown>> }) => { capture.data = data; return <div>{children}</div>; },
  Area: (props: Record<string, unknown>) => { capture.areas.push(props); return null; },
  CartesianGrid: () => null, XAxis: () => null, YAxis: () => null, Tooltip: () => null,
}));
vi.mock('@/api/client', () => ({ apiClient: { GET: vi.fn(), POST: vi.fn(), PATCH: vi.fn(), DELETE: vi.fn() } }));

let failMonitor = false;
let failHistory = false;
let noNodes = false;
let failAlerts = false;
type GetOptions = { params?: { path?: { node_id: number }; query?: { hours?: number } } };
let requests: Array<[string, GetOptions | undefined]> = [];

beforeEach(() => {
  failMonitor = false; failHistory = false; noNodes = false; failAlerts = false;
  capture.areas = []; capture.data = [];
  requests = [];
  vi.mocked(apiClient.GET).mockReset();
  vi.mocked(apiClient.GET).mockImplementation((async (path: string, options?: GetOptions) => {
    requests.push([path, options]);
    if (path === '/api/v1/nodes/monitor') {
      if (failMonitor) return { error: { message: '连接中断' }, response: { status: 503 } };
      const payload = monitorPayload();
      return { data: noNodes ? { ...payload, items: [], total: 0 } : payload };
    }
    if (path.endsWith('/metrics')) return failHistory ? { error: { message: '历史服务错误' }, response: { status: 500 } } : { data: historyPayload(options?.params?.path?.node_id, options?.params?.query?.hours) };
    if (path.endsWith('/alerts')) return failAlerts ? { error: { message: '事件服务错误' }, response: { status: 500 } } : { data: { total: 1, server_time: MONITOR_TIME, items: [{ id: 9, node_id: options?.params?.path?.node_id, kind: 'offline', title: '节点连接恢复', severity: 'warning', status: 'resolved', started_at: '2026-09-09T12:00:00Z', resolved_at: '2026-09-09T12:10:00Z', duration_sec: 600, value: null, threshold: null, notification_status: 'sent' }] } };
    throw new Error(`Unexpected API ${path}`);
  }) as typeof apiClient.GET);
});

function show(entry = '/monitor?node=1') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  const view = render(<QueryClientProvider client={client}><MemoryRouter initialEntries={[entry]}><NodeMonitor /></MemoryRouter></QueryClientProvider>);
  return { ...view, client };
}

describe('观测台关键使用路径', () => {
  it('四个节点全部可选择，只画选中节点的读数，未选节点不触发历史请求', async () => {
    show();
    const roster = await screen.findByRole('group', { name: '选择观测节点' });
    expect(within(roster).getAllByRole('button')).toHaveLength(4);
    expect(screen.getAllByRole('progressbar', { name: 'CPU' })).toHaveLength(1);
    expect(screen.getByRole('progressbar', { name: 'CPU' })).toHaveAttribute('aria-valuenow', '6.15');
    await screen.findByRole('heading', { name: /历史采样/ });
    const historyCalls = requests.filter(([path]) => path.endsWith('/metrics'));
    expect(historyCalls).toHaveLength(1);
    expect(historyCalls[0]?.[1]).toMatchObject({ params: { path: { node_id: 1 }, query: { hours: 24 } } });
    expect(screen.getByRole('link', { name: '关联实例' })).toHaveAttribute('href', '/instances?node=1');
  });
  it('列表选择同步当前读数、钻取链接与历史API；旧样本不显示旧时速率', async () => {
    const user = userEvent.setup(); show();
    const roster = await screen.findByRole('group', { name: '选择观测节点' });
    await user.click(within(roster).getByRole('button', { name: /边缘节点二/ }));
    expect(screen.getByRole('region', { name: '边缘节点二 资源读数' })).toBeVisible();
    expect(screen.getByText(/以下不是实时读数/)).toBeVisible();
    expect(screen.getByRole('progressbar', { name: 'CPU' })).toHaveAttribute('aria-valuenow', '18.2');
    expect(screen.queryByText('69.2 KiB')).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: '执行记录' })).toHaveAttribute('href', '/runs?node=2');
    await waitFor(() => expect(requests.some(([path, options]) => path.endsWith('/metrics') && options?.params?.path?.node_id === 2)).toBe(true));
  });
  it('新agent没有首样本显示等待采样，而不是要求升级或0%', async () => {
    show('/monitor?node=4');
    await screen.findByRole('region', { name: '新接入节点 资源读数' });
    expect(screen.getByRole('progressbar', { name: 'CPU' })).not.toHaveAttribute('aria-valuenow');
    expect(screen.getByRole('progressbar', { name: 'CPU' })).toHaveAttribute('aria-valuetext', '暂无采样数据');
    expect(screen.getByText(/还没有收到有效采样/)).toBeVisible();
    expect(screen.queryByText(/重跑安装脚本|1\.2\.0 以下/)).not.toBeInTheDocument();
  });
  it('停用节点不混入待关注列表；搜索清空恢复完整目录', async () => {
    const user = userEvent.setup(); show();
    const roster = await screen.findByRole('group', { name: '选择观测节点' });
    await user.click(screen.getByRole('button', { name: /仅待关注/ }));
    expect(within(roster).getAllByRole('button')).toHaveLength(2);
    expect(within(roster).queryByRole('button', { name: /停用节点/ })).not.toBeInTheDocument();
    await user.type(screen.getByRole('textbox', { name: '搜索观测节点' }), 'missing');
    expect(screen.getByText('没有符合条件的节点。')).toBeVisible();
    await user.click(screen.getByRole('button', { name: '清空筛选' }));
    expect(within(roster).getAllByRole('button')).toHaveLength(4);
  });
  it('后台刷新失败保留最后快照，同时显示同步中断而非无节点', async () => {
    const user = userEvent.setup(); show();
    await screen.findByRole('region', { name: '边缘节点一 资源读数' });
    failMonitor = true;
    await user.click(screen.getByRole('button', { name: '刷新快照' }));
    expect(await screen.findByText('快照同步中断')).toBeVisible();
    expect(screen.getByRole('region', { name: '边缘节点一 资源读数' })).toBeVisible();
    expect(screen.getByText(/保留上次快照/)).toBeVisible();
    expect(screen.queryByText('还没有注册节点')).not.toBeInTheDocument();
  });
  it('首次API错误的计数为未知，不显示0或虚构节点', async () => {
    failMonitor = true; show();
    expect(await screen.findByText('暂时无法读取观测数据')).toBeVisible();
    expect(screen.queryByText('还没有注册节点')).not.toBeInTheDocument();
    const summary = screen.getByLabelText('节点健康汇总');
    expect(summary.querySelectorAll('dd')).toHaveLength(3);
    summary.querySelectorAll('dd').forEach((value) => expect(value).toHaveTextContent('—'));
  });
  it('真正空列表提供添加节点入口', async () => {
    noNodes = true; show();
    expect(await screen.findByText('还没有注册节点')).toBeVisible();
    expect(screen.getByRole('link', { name: '添加节点' })).toHaveAttribute('href', '/nodes');
  });
  it('历史500是错误不是无采样，重试后可恢复并保留null断点', async () => {
    const user = userEvent.setup(); failHistory = true; show();
    expect(await screen.findByText(/曲线加载失败/)).toBeVisible();
    expect(screen.queryByText(/近 24 小时没有资源占用采样/)).not.toBeInTheDocument();
    failHistory = false;
    await user.click(screen.getByRole('button', { name: '刷新历史采样' }));
    expect(await screen.findByLabelText('历史采样数值摘要')).toBeVisible();
    expect(capture.data.map((point) => point.cpu)).toEqual([10, null, 20]);
    expect(capture.areas.length).toBeGreaterThan(0);
    capture.areas.forEach((area) => { expect(area.connectNulls).toBe(false); expect(area.isAnimationActive).toBe(false); });
  });
  it('共享时窗与指标类型选择真正改变API与数值，不只换标题', async () => {
    const user = userEvent.setup(); show();
    const hours = await screen.findByRole('group', { name: '历史时间范围' });
    await user.click(within(hours).getByRole('button', { name: '6 小时' }));
    await waitFor(() => expect(requests.some(([path, options]) => path.endsWith('/metrics') && options?.params?.query?.hours === 6)).toBe(true));
    await user.click(screen.getByRole('button', { name: '网络速率' }));
    expect(screen.getByLabelText('历史采样数值摘要')).toHaveTextContent('2.0 KiB/s');
  });
  it('恢复时间线来自真实API，事件错误不能显示没有告警', async () => {
    const user = userEvent.setup(); const view = show();
    expect(await screen.findByText('节点连接恢复')).toBeVisible();
    expect(screen.getByText('通知已发送')).toBeVisible();
    failAlerts = true;
    await view.client.invalidateQueries({ queryKey: ['nodes', 'alerts'] });
    expect(await screen.findByText(/事件服务错误/)).toBeVisible();
    expect(screen.getByText('节点连接恢复')).toBeVisible();
    failAlerts = false;
    await user.click(screen.getByRole('button', { name: '重试' }));
    await waitFor(() => expect(screen.queryByText(/事件服务错误/)).not.toBeInTheDocument());
  });
});
