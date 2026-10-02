import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { toast } from 'sonner';
import { apiClient } from '@/api/client';
import type { NodeListItem } from '@/api/hooks/nodes';
import { NodeList } from './NodeList';

vi.mock('@/api/client', () => ({ apiClient: { GET: vi.fn(), POST: vi.fn(), PATCH: vi.fn(), DELETE: vi.fn() } }));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() } }));

const BASE: NodeListItem = { id: 1, slug: 'edge-one', name: '执行节点一', description: '浏览器运行环境', is_local: false, enabled: true, online: true, last_seen_at: '2026-09-09T14:00:00Z', version: '1.3.0', metadata: { hostname: 'worker-one' }, created_at: '2026-09-01T00:00:00Z', updated_at: '2026-09-09T14:00:00Z' };
let nodes: NodeListItem[];
let failList = false;
let failDetails = false;
let failDelete = false;
let deletedScript = false;

beforeEach(() => {
  nodes = [{ ...BASE }, { ...BASE, id: 2, slug: 'local', name: '面板本机', is_local: true, version: null }, { ...BASE, id: 3, slug: 'parked', name: '备用节点', enabled: false, online: false }];
  failList = false; failDetails = false; failDelete = false; deletedScript = false;
  vi.clearAllMocks();
  vi.mocked(apiClient.GET).mockImplementation((async (path: string, options?: { params?: { path?: { node_id: number } } }) => {
    if (path === '/api/v1/nodes') return failList ? { error: { message: '节点服务失败' }, response: { status: 500 } } : { data: { items: nodes, total: nodes.length } };
    if (path === '/api/v1/nodes/{node_id}') return failDetails ? { error: { message: '部署回报失败' }, response: { status: 500 } } : { data: { ...nodes.find((node) => node.id === options?.params?.path?.node_id), deployed_scripts: { alpha: { sha256: '1234567890abcdef', deployed_at: '2026-09-08T12:00:00Z' } }, pending_actions: { sync: ['beta'], delete: deletedScript ? ['alpha'] : [] } } };
    throw new Error(`Unexpected GET ${path}`);
  }) as typeof apiClient.GET);
  vi.mocked(apiClient.POST).mockImplementation((async (path: string, options?: { body?: { slug: string; name: string; description: string } }) => {
    if (path === '/api/v1/nodes') { const node = { ...BASE, ...options?.body, id: 4 }; nodes.push(node); return { data: { node, token: 'TEST_TOKEN_NOT_A_REAL_CREDENTIAL' } }; }
    if (path.endsWith('/regenerate-token')) return { data: { token: 'REGENERATED_TEST_TOKEN' } };
    if (path.endsWith('/uninstall')) { deletedScript = true; return {}; }
    throw new Error(`Unexpected POST ${path}`);
  }) as typeof apiClient.POST);
  vi.mocked(apiClient.PATCH).mockImplementation((async (_path: string, options: { params: { path: { node_id: number } }; body: Partial<NodeListItem> }) => {
    const id = options.params.path.node_id;
    nodes = nodes.map((node) => node.id === id ? { ...node, ...options.body } : node);
    return { data: nodes.find((node) => node.id === id) };
  }) as typeof apiClient.PATCH);
  vi.mocked(apiClient.DELETE).mockImplementation((async (_path: string, options: { params: { path: { node_id: number } } }) => {
    if (failDelete) return { error: { message: '仍有关联实例，请先迁移' }, response: { status: 409 } };
    nodes = nodes.filter((node) => node.id !== options.params.path.node_id);
    return {};
  }) as typeof apiClient.DELETE);
});

function show(entry = '/nodes?node=1') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(<QueryClientProvider client={client}><MemoryRouter initialEntries={[entry]}><NodeList /></MemoryRouter></QueryClientProvider>);
}

describe('节点管理完整操作路径', () => {
  it('目录选择同步详情与监控入口，本地节点不提供破坏性agent操作', async () => {
    const user = userEvent.setup(); show();
    const roster = await screen.findByRole('group', { name: '选择管理节点' });
    expect(within(roster).getAllByRole('button')).toHaveLength(3);
    expect(screen.getByRole('link', { name: '资源监控' })).toHaveAttribute('href', '/monitor?node=1');
    await user.click(within(roster).getByRole('button', { name: /面板本机/ }));
    expect(screen.getByRole('link', { name: '资源监控' })).toHaveAttribute('href', '/monitor?node=2');
    expect(screen.queryByRole('button', { name: '删除节点' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '重新生成 Token' })).not.toBeInTheDocument();
  });
  it('初始请求失败不伪装成无节点，重新读取可恢复', async () => {
    const user = userEvent.setup(); failList = true; show();
    expect(await screen.findByText('节点信息暂时不可用')).toBeVisible();
    expect(screen.queryByText('还没有注册节点')).not.toBeInTheDocument();
    failList = false; await user.click(screen.getByRole('button', { name: '重试' }));
    expect(await screen.findByRole('group', { name: '选择管理节点' })).toBeVisible();
  });
  it('注册节点携带正确字段，完成后给出一次性Token和可复制安装命令', async () => {
    const user = userEvent.setup(); show();
    await screen.findByRole('group', { name: '选择管理节点' });
    await user.click(screen.getByRole('button', { name: '添加节点' }));
    await user.type(screen.getByRole('textbox', { name: /节点标识/ }), 'edge-new');
    await user.type(screen.getByRole('textbox', { name: '显示名称' }), '新执行环境');
    await user.click(screen.getByRole('button', { name: '注册并生成 Token' }));
    expect(await screen.findByRole('dialog', { name: /保存节点凭据/ })).toBeVisible();
    expect(vi.mocked(apiClient.POST)).toHaveBeenCalledWith('/api/v1/nodes', { body: { slug: 'edge-new', name: '新执行环境', description: null } });
    const command = screen.getByRole('textbox', { name: '在目标节点执行' }) as HTMLTextAreaElement;
    expect(command.value).toContain("--node-slug 'edge-new'");
    expect(command.value).toContain("--token 'TEST_TOKEN_NOT_A_REAL_CREDENTIAL'");
    expect(command.value).toContain(' \\\n');
    await user.click(screen.getByRole('button', { name: '已保存，关闭' }));
    expect(screen.queryByDisplayValue('TEST_TOKEN_NOT_A_REAL_CREDENTIAL')).not.toBeInTheDocument();
  });
  it('剪贴板失败不会虚报已复制，给出手动复制提示', async () => {
    const user = userEvent.setup(); show();
    await screen.findByRole('group', { name: '选择管理节点' });
    await user.click(screen.getByRole('button', { name: '安装与升级' }));
    Object.defineProperty(navigator.clipboard, 'writeText', { configurable: true, value: vi.fn().mockRejectedValue(new Error('denied')) });
    await user.click(screen.getByRole('button', { name: '复制安装命令' }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('剪贴板访问失败，请选中文本手动复制'));
    expect(toast.success).not.toHaveBeenCalledWith('安装命令已复制');
  });
  it('编辑节点信息通过PATCH保存，刷新后显示服务端结果', async () => {
    const user = userEvent.setup(); show();
    await screen.findByRole('group', { name: '选择管理节点' });
    await user.click(screen.getByRole('button', { name: '编辑信息' }));
    await user.clear(screen.getByRole('textbox', { name: '显示名称' }));
    await user.type(screen.getByRole('textbox', { name: '显示名称' }), '重命名的节点');
    await user.click(screen.getByRole('button', { name: '保存信息' }));
    expect(vi.mocked(apiClient.PATCH)).toHaveBeenCalledWith('/api/v1/nodes/{node_id}', { params: { path: { node_id: 1 } }, body: { name: '重命名的节点', description: '浏览器运行环境' } });
    expect(await screen.findByRole('heading', { name: '重命名的节点' })).toBeVisible();
  });
  it('启停使用正确节点ID并等待服务端回报', async () => {
    const user = userEvent.setup(); show();
    await screen.findByRole('group', { name: '选择管理节点' });
    await user.click(screen.getByRole('button', { name: '停用节点' }));
    expect(await screen.findByRole('button', { name: '启用节点' })).toBeEnabled();
    expect(vi.mocked(apiClient.PATCH)).toHaveBeenCalledWith('/api/v1/nodes/{node_id}', { params: { path: { node_id: 1 } }, body: { enabled: false } });
  });
  it('删除须确认，409关联错误保留对话框而非假成功', async () => {
    const user = userEvent.setup(); failDelete = true; show();
    await screen.findByRole('group', { name: '选择管理节点' });
    await user.click(screen.getByRole('button', { name: '删除节点' }));
    expect(apiClient.DELETE).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: '确认删除' }));
    expect(await screen.findByText('仍有关联实例，请先迁移')).toBeVisible();
    expect(screen.getByRole('alertdialog')).toBeVisible();
    expect(screen.getByRole('button', { name: '确认删除' })).toBeEnabled();
  });
  it('重置Token先确认再一次性展示新值，旧值失效有明确告知', async () => {
    const user = userEvent.setup(); show();
    await screen.findByRole('group', { name: '选择管理节点' });
    await user.click(screen.getByRole('button', { name: '重新生成 Token' }));
    expect(screen.getByText(/旧 Token 会立即失效/)).toBeVisible();
    expect(apiClient.POST).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: '生成新 Token' }));
    expect(await screen.findByDisplayValue('REGENERATED_TEST_TOKEN')).toBeVisible();
    expect(apiClient.POST).toHaveBeenCalledWith('/api/v1/nodes/{node_id}/regenerate-token', { params: { path: { node_id: 1 } } });
  });
  it('部署信息失败有重试；卸载确认后显示等待agent回报', async () => {
    const user = userEvent.setup(); failDetails = true; show();
    await screen.findByRole('group', { name: '选择管理节点' });
    await user.click(screen.getByRole('button', { name: '已部署脚本' }));
    expect(await screen.findByText(/读取部署信息失败/)).toBeVisible();
    expect(screen.queryByText('agent 尚未上报已部署脚本。')).not.toBeInTheDocument();
    failDetails = false; await user.click(screen.getByRole('button', { name: '刷新回报' }));
    await user.click(await screen.findByRole('button', { name: '删除节点上的脚本 alpha' }));
    expect(apiClient.POST).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: '下发删除指令' }));
    expect(await screen.findByText('等待删除回报')).toBeVisible();
    expect(apiClient.POST).toHaveBeenCalledWith('/api/v1/nodes/{node_id}/deployed-scripts/{slug}/uninstall', { params: { path: { node_id: 1, slug: 'alpha' } } });
  });
  it('窄屏使用的节点列表筛选可完整操作，按钮具备名称', async () => {
    const user = userEvent.setup(); show();
    const roster = await screen.findByRole('group', { name: '选择管理节点' });
    await user.click(within(screen.getByRole('group', { name: '节点状态筛选' })).getByRole('button', { name: '停用' }));
    expect(within(roster).getAllByRole('button')).toHaveLength(1);
    expect(within(roster).getByRole('button', { name: /备用节点/ })).toBeVisible();
    await user.type(screen.getByRole('textbox', { name: '搜索执行节点' }), 'none');
    await user.click(screen.getByRole('button', { name: '清空筛选' }));
    expect(within(roster).getAllByRole('button')).toHaveLength(3);
    screen.getAllByRole('button').forEach((button) => expect(button).toHaveAccessibleName());
  });
});
