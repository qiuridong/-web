import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { SetupPage } from './Setup';
import { useAuthStore } from '@/stores/auth.store';

const mocks = vi.hoisted(() => ({
  status: vi.fn(),
  setup: vi.fn(),
  retry: vi.fn(),
  navigate: vi.fn(),
  success: vi.fn(),
}));

vi.mock('@/api/hooks/auth', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/hooks/auth')>()),
  useSetupStatus: () => mocks.status(),
  useSetup: () => ({ mutateAsync: mocks.setup, isPending: false }),
}));
vi.mock('react-router', async (importOriginal) => ({
  ...(await importOriginal<typeof import('react-router')>()),
  useNavigate: () => mocks.navigate,
}));
vi.mock('sonner', () => ({ toast: { success: mocks.success } }));

const ready = () => ({
  data: { needs_setup: true },
  isLoading: false,
  isFetching: false,
  isError: false,
  refetch: mocks.retry,
});

beforeEach(() => {
  vi.clearAllMocks();
  // jsdom 没有布局观察器；保留真实 Radix checkbox 的交互实现。
  vi.stubGlobal('ResizeObserver', class {
    observe = vi.fn();
    unobserve = vi.fn();
    disconnect = vi.fn();
  });
  mocks.status.mockReturnValue(ready());
  mocks.setup.mockResolvedValue({ user: { id: 1, username: 'admin', display_name: '管理员', is_admin: true } });
  useAuthStore.getState().setUser(null);
});

afterEach(() => vi.unstubAllGlobals());

function show() {
  return render(<MemoryRouter initialEntries={['/setup']}><SetupPage /></MemoryRouter>);
}

async function fillPasswords(password = 'Test-Only-Password1') {
  const user = userEvent.setup();
  await user.type(screen.getByLabelText('密码', { exact: true }), password);
  await user.type(screen.getByLabelText('确认密码', { exact: true }), password);
  return user;
}

describe('首次初始化：真实状态门槛与管理员表单', () => {
  it('加载期间只展示进度，不开放创建表单', () => {
    mocks.status.mockReturnValue({ ...ready(), data: undefined, isLoading: true, isFetching: true });
    show();
    expect(screen.getByRole('status')).toHaveTextContent('正在检测初始化状态');
    expect(screen.queryByRole('button', { name: '创建管理员' })).not.toBeInTheDocument();
    expect(screen.queryByLabelText('用户名')).not.toBeInTheDocument();
  });

  it('状态失败即使留有旧缓存也不开放表单，可以重新检测', async () => {
    mocks.status.mockReturnValue({ ...ready(), isError: true });
    const user = userEvent.setup();
    const view = show();
    expect(screen.getByRole('alert')).toHaveTextContent('尚未确认是否需要创建管理员');
    expect(screen.queryByRole('button', { name: '创建管理员' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '重新检测状态' }));
    expect(mocks.retry).toHaveBeenCalledOnce();
    expect(mocks.setup).not.toHaveBeenCalled();

    mocks.status.mockReturnValue(ready());
    view.rerender(<MemoryRouter initialEntries={['/setup']}><SetupPage /></MemoryRouter>);
    expect(screen.getByRole('button', { name: '创建管理员' })).toBeEnabled();
  });

  it('没有明确 needs_setup=true 的响应也保持关闭，而不是把未知视作首次安装', () => {
    mocks.status.mockReturnValue({ ...ready(), data: {} });
    show();
    expect(screen.getByRole('button', { name: '重新检测状态' })).toBeEnabled();
    expect(screen.queryByLabelText('用户名')).not.toBeInTheDocument();
  });

  it('已初始化时使用 replace 跳转登录，不短暂展示管理员表单', () => {
    mocks.status.mockReturnValue({ ...ready(), data: { needs_setup: false } });
    show();
    expect(mocks.navigate).toHaveBeenCalledWith('/login', { replace: true });
    expect(screen.queryByLabelText('用户名')).not.toBeInTheDocument();
  });

  it('复用 SIGNAL 表面，保留所有字段，准确区分数据库与密钥备份', () => {
    const { container } = show();
    expect(container.firstElementChild).toHaveClass('auth-card', 'min-w-0');
    expect(container.querySelector('.glass')).not.toBeInTheDocument();
    expect(screen.getByLabelText('用户名')).toHaveValue('admin');
    expect(screen.getByLabelText(/显示名/)).toBeInTheDocument();
    expect(screen.getByLabelText('密码', { exact: true })).toHaveAttribute('autocomplete', 'new-password');
    expect(screen.getByLabelText('确认密码')).toHaveAttribute('autocomplete', 'new-password');
    expect(screen.getByRole('checkbox')).not.toBeChecked();
    expect(screen.getByRole('note')).toHaveTextContent('设置中的数据库备份默认不包含主密钥');
    expect(screen.getByRole('note')).toHaveTextContent('实际部署配置');
    expect(container.textContent).not.toContain('data/encryption.key');
    expect(container.textContent).not.toContain('**');
    expect(container.textContent).not.toContain('需重置数据库');
  });

  it('密码强度可读，未确认备份责任或密码不一致时不能提交', async () => {
    show();
    const user = await fillPasswords();
    expect(screen.getByRole('status')).toHaveTextContent('密码强度：强');
    await user.click(screen.getByRole('button', { name: '创建管理员' }));
    expect(await screen.findByText('请先勾选确认')).toBeVisible();
    expect(mocks.setup).not.toHaveBeenCalled();
    await user.click(screen.getByRole('checkbox'));
    await user.type(screen.getByLabelText('确认密码'), '-different');
    await user.click(screen.getByRole('button', { name: '创建管理员' }));
    expect(await screen.findByText('两次密码不一致')).toBeVisible();
    expect(mocks.setup).not.toHaveBeenCalled();
  });

  it('重新检查状态期间禁用提交，直接触发表单事件也不能绕过状态门槛', async () => {
    const view = show();
    const user = await fillPasswords();
    await user.click(screen.getByRole('checkbox'));
    mocks.status.mockReturnValue({ ...ready(), isFetching: true });
    view.rerender(<MemoryRouter initialEntries={['/setup']}><SetupPage /></MemoryRouter>);
    expect(screen.getByRole('button', { name: '创建管理员' })).toBeDisabled();
    fireEvent.submit(screen.getByLabelText('用户名').closest('form')!);
    await waitFor(() => expect(screen.getByRole('button', { name: '创建管理员' })).toBeDisabled());
    expect(mocks.setup).not.toHaveBeenCalled();
  });

  it('成功时只发送后端所需字段、写入登录用户并进入工作台', async () => {
    show();
    const user = await fillPasswords();
    await user.type(screen.getByLabelText(/显示名/), '  管理员  ');
    await user.click(screen.getByRole('checkbox'));
    await user.click(screen.getByRole('button', { name: '创建管理员' }));
    await waitFor(() => expect(mocks.setup).toHaveBeenCalledWith({
      username: 'admin', password: 'Test-Only-Password1', display_name: '管理员',
    }));
    expect(useAuthStore.getState().user).toMatchObject({ username: 'admin', role: 'admin', displayName: '管理员' });
    expect(mocks.success).toHaveBeenCalledWith('已创建管理员并登录');
    expect(mocks.navigate).toHaveBeenCalledWith('/dashboard', { replace: true });
  });

  it('创建失败保留输入和可重试表单，不显示成功或跳转', async () => {
    mocks.setup.mockRejectedValueOnce(new Error('服务器暂时不可用'));
    show();
    const user = await fillPasswords();
    await user.click(screen.getByRole('checkbox'));
    await user.click(screen.getByRole('button', { name: '创建管理员' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('服务器暂时不可用');
    expect(screen.getByLabelText('用户名')).toHaveValue('admin');
    expect(screen.getByRole('button', { name: '创建管理员' })).toBeEnabled();
    expect(mocks.success).not.toHaveBeenCalled();
    expect(mocks.navigate).not.toHaveBeenCalled();
  });
});
