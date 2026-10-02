import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { apiClient } from '@/api/client';
import type { InstanceDetail, InstanceListItem } from '@/api/hooks/instances';
import type { ScriptDetail } from '@/api/hooks/scripts';
import { InstancesPanel } from '@/components/common/InstancesPanel';
import { InstanceList } from './InstanceList';

vi.mock('@/api/client', () => ({ apiClient: { GET: vi.fn(), POST: vi.fn(), PATCH: vi.fn(), DELETE: vi.fn() } }));

const script: ScriptDetail = {
  slug: 'clock-script', name: '时钟脚本', description: null, version: '1.0.0', author: null,
  homepage: null, default_cron: '0 9 * * *', enabled: true, requires_secret: false,
  instance_count: 4, instance_enabled_count: 2, last_run_status: null, last_run_at: null,
  next_run_at: null, success_rate_7d: null, fields_schema: [], requirements_present: false,
};
const base: InstanceListItem = {
  id: 1, name: '正常调度', script: { slug: script.slug, name: script.name }, enabled: true,
  cron_expr: '0 9 * * *', next_run_at: '2026-09-10T01:00:00', total_runs: 4, total_successes: 1,
};
let now: number;
let instances: InstanceListItem[];
let failList: boolean;
let detailMode: 'ready' | 'error' | 'pending' | 'malformed';
const detail: InstanceDetail = { ...base, name: '服务端真实配置', config: {} };

beforeEach(() => {
  now = Date.parse('2026-09-09T14:29:00Z');
  vi.spyOn(Date, 'now').mockImplementation(() => now);
  vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
  vi.stubGlobal('matchMedia', vi.fn((query: string) => ({ matches: false, media: query, onchange: null, addListener: vi.fn(), removeListener: vi.fn(), addEventListener: vi.fn(), removeEventListener: vi.fn(), dispatchEvent: vi.fn() })));
  instances = [
    { ...base, last_run_status: 'timeout' },
    { ...base, id: 2, name: '禁用实例', enabled: false, last_run_status: 'cancelled' },
    { ...base, id: 3, name: '暂停实例', paused_until: '2026-09-09T14:30:00', last_run_status: 'error' },
    { ...base, id: 4, name: '接力实例', enabled: false, relay_active: true },
  ];
  failList = false;
  detailMode = 'ready';
  vi.mocked(apiClient.GET).mockImplementation((async (path: string) => {
    if (path === '/api/v1/instances') return failList ? { error: { error: { message: '实例服务中断' } }, response: { status: 503 } } : { data: { items: instances } };
    if (path === '/api/v1/instances/{instance_id}') {
      if (detailMode === 'pending') return new Promise(() => {});
      if (detailMode === 'error') return { error: { error: { message: '读取配置失败' } }, response: { status: 500 } };
      return { data: detailMode === 'malformed' ? {} : detail };
    }
    if (path === '/api/v1/scripts') return { data: { items: [script] } };
    if (path === '/api/v1/nodes') return { data: { items: [] } };
    throw new Error(`Unexpected GET ${path}`);
  }) as typeof apiClient.GET);
});

afterEach(() => { vi.restoreAllMocks(); vi.clearAllMocks(); vi.unstubAllGlobals(); });

function show(view: 'panel' | 'list') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>{view === 'panel' ? <InstancesPanel script={script} /> : <InstanceList />}</MemoryRouter>
    </QueryClientProvider>,
  );
}

describe.each(['panel', 'list'] as const)('%s实例真实状态', (view) => {
  it('禁用不显示计划，暂停显示到期，代班允许调度，执行结果保留区别', async () => {
    show(view);
    expect(await screen.findByText('下次 631 分钟内')).toBeVisible();
    expect(screen.getByText('已禁用，不参与定时调度')).toBeVisible();
    expect(screen.getByText(/^暂停至 /)).toBeVisible();
    expect(screen.getByText('代班下次 631 分钟内')).toBeVisible();
    expect(screen.getByRole('status', { name: '超时' })).toBeInTheDocument();
    expect(screen.getByRole('status', { name: '已取消' })).toBeInTheDocument();
    expect(screen.getByRole('status', { name: '错误' })).toBeInTheDocument();
    expect(screen.queryByRole('status', { name: '失败' })).not.toBeInTheDocument();
  });
  it('不改接口时间也会倒数；暂停到期等待服务端确认而不是显示残留next', async () => {
    show(view);
    await screen.findByText('下次 631 分钟内');
    act(() => { now += 60_000; fireEvent(document, new Event('visibilitychange')); });
    expect(screen.getByText('下次 630 分钟内')).toBeVisible();
    expect(screen.getByText('代班下次 630 分钟内')).toBeVisible();
    expect(screen.getByText('暂停已到期，等待调度同步')).toBeVisible();
    expect(screen.queryByText(/^暂停至 /)).not.toBeInTheDocument();
  });
  it('首请求失败既不显示空列表也不显示零实例，重试可以恢复', async () => {
    failList = true; show(view);
    expect(await screen.findByText('数据加载失败')).toBeVisible();
    expect(screen.getByText(/实例数量暂时不可用/)).toBeVisible();
    expect(screen.queryByText(/暂未创建任何实例|尚未创建任何实例|尚未创建实例/)).not.toBeInTheDocument();
    failList = false; fireEvent.click(screen.getByRole('button', { name: '重试' }));
    expect(await screen.findByText('下次 631 分钟内')).toBeVisible();
  });
});

describe('实例编辑先读取真实配置', () => {
  it('等待详情期间不呈现可提交的空表单', async () => {
    detailMode = 'pending'; show('panel');
    await screen.findByText('正常调度');
    fireEvent.click(screen.getAllByRole('button', { name: '编辑' })[0]!);
    expect(screen.getByRole('dialog', { name: '编辑实例' })).toHaveTextContent('正在读取实例配置');
    expect(screen.queryByRole('button', { name: '保存修改' })).not.toBeInTheDocument();
    expect(screen.queryByLabelText('实例名')).not.toBeInTheDocument();
  });
  it('详情失败有重试且不能保存，重试成功后才打开填有真实配置的表单', async () => {
    detailMode = 'error'; show('panel');
    await screen.findByText('正常调度');
    fireEvent.click(screen.getAllByRole('button', { name: '编辑' })[0]!);
    expect(await screen.findByText('无法读取实例配置')).toBeVisible();
    expect(screen.queryByRole('button', { name: '保存修改' })).not.toBeInTheDocument();
    expect(apiClient.POST).not.toHaveBeenCalled();
    expect(apiClient.PATCH).not.toHaveBeenCalled();
    detailMode = 'ready'; fireEvent.click(screen.getByRole('button', { name: '重试' }));
    const editor = await screen.findByRole('dialog', { name: '编辑实例 - 服务端真实配置' });
    expect(within(editor).getByDisplayValue('服务端真实配置')).toBeVisible();
    expect(within(editor).getByRole('button', { name: '保存修改' })).toBeEnabled();
  });
  it('成功状态但空详情也不能降级成新建操作', async () => {
    detailMode = 'malformed'; show('panel');
    await screen.findByText('正常调度');
    fireEvent.click(screen.getAllByRole('button', { name: '编辑' })[0]!);
    expect(await screen.findByText('实例详情不完整，请重新读取后编辑')).toBeVisible();
    expect(screen.queryByRole('button', { name: '保存修改' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '创建实例' })).not.toBeInTheDocument();
  });
});
