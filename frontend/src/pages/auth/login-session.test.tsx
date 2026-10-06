/**
 * 登录 → 工作台的真实链路：真实 apiClient 中间件、query hooks、AppLayout 会话守卫与登录页，
 * 只在网络边界替换 fetch。
 *
 * 回归(2026-10-06 修复):Aurora 重构给 AppLayout 加了「me 查询 401 即跳登录」的守卫。标签页打开期间
 * 会话过期后,['auth','me'] 缓存同时保留旧用户数据与 401 错误;重新登录只把它标记为失效,进入 /dashboard
 * 时守卫首帧仍读到旧 401 并跳回 /login,卸载又中止了本会成功的 /me 重取——于是每次登录都回到登录页,
 * 只有整页刷新才能进入工作台。
 */
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { QueryClientProvider } from '@tanstack/react-query';
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

type FetchInput = Parameters<typeof fetch>[0];
type FetchInit = Parameters<typeof fetch>[1];

const net = vi.hoisted(() => {
  const state = { session: true };
  const user = {
    id: 1,
    username: 'admin2',
    display_name: null,
    is_admin: true,
    last_login_at: null,
    created_at: null,
  };
  const json = (body: unknown, status = 200) =>
    new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
  const transport = vi.fn(async (input: FetchInput) => {
    const request = input instanceof Request ? input : new Request(String(input));
    const { pathname } = new URL(request.url);
    if (pathname === '/api/v1/auth/setup-status') return json({ needs_setup: false });
    if (pathname === '/api/v1/settings/appearance') return json({ key: 'appearance', value: {} });
    if (pathname === '/api/v1/auth/me') {
      return state.session
        ? json(user)
        : json({ error: { code: 'SESSION_EXPIRED', message: '会话已过期,请重新登录', details: {} } }, 401);
    }
    if (pathname === '/api/v1/auth/login' && request.method === 'POST') {
      const body = (await request.json()) as { username?: string; password?: string };
      if (body.username === 'admin2' && body.password === 'Synthetic-Login-1') {
        state.session = true;
        return json({ user });
      }
      return json({ error: { code: 'INVALID_CREDENTIALS', message: '用户名或密码错误', details: {} } }, 401);
    }
    return json({ error: { code: 'NOT_FOUND', message: `unstubbed ${pathname}`, details: {} } }, 404);
  });
  // jsdom 的 AbortSignal 与 Node 的 Request 属于不同实现；真实客户端默认使用全局 Request,
  // 这里去掉 signal 并补上绝对地址。取消仍由 TanStack Query 自身完成。
  const BaseRequest = globalThis.Request;
  class WireRequest extends BaseRequest {
    constructor(input: FetchInput, init?: FetchInit) {
      const options = { ...init };
      delete options.signal;
      super(input instanceof BaseRequest ? input : new URL(String(input), 'http://panel.test'), options);
    }
  }
  // 必须早于 '@/api/client' 求值：openapi-fetch 在 createClient 时捕获全局 fetch / Request。
  vi.stubGlobal('fetch', transport);
  vi.stubGlobal('Request', WireRequest);
  return { state, transport };
});

// 与会话守卫无关、且依赖浏览器布局 API 的外壳部件。
vi.mock('@/components/layout/Navigation', () => ({ Navigation: () => null }));
vi.mock('@/components/layout/MobileTabBar', () => ({ MobileTabBar: () => null }));
vi.mock('@/components/layout/AccountMenu', () => ({ AccountMenu: () => null }));
vi.mock('@/components/layout/ThemeControl', () => ({ ThemeControl: () => null }));
vi.mock('@/components/common/CommandPalette', () => ({ CommandPalette: () => null }));
vi.mock('@/hooks/use-branding', () => ({ useBranding: () => undefined }));

import { queryClient } from '@/api/query-client';
import { authKeys } from '@/api/hooks/auth';
import { AppLayout } from '@/components/layout/AppLayout';
import { LoginPage } from './Login';

beforeAll(() => {
  if (!window.matchMedia) {
    window.matchMedia = ((query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })) as unknown as typeof window.matchMedia;
  }
  if (!Element.prototype.scrollTo) Element.prototype.scrollTo = () => undefined;
});
afterEach(() => {
  queryClient.clear();
  net.state.session = true;
  net.transport.mockClear();
});
afterAll(() => vi.unstubAllGlobals());

function showApp(entry: string) {
  const router = createMemoryRouter(
    [
      { path: '/login', element: <LoginPage /> },
      {
        path: '/',
        element: <AppLayout />,
        children: [{ path: 'dashboard', element: <p>工作台首页</p> }],
      },
    ],
    { initialEntries: [entry] },
  );
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

async function signIn() {
  const user = userEvent.setup();
  await user.type(await screen.findByLabelText('用户名'), 'admin2');
  await user.type(screen.getByLabelText('密码'), 'Synthetic-Login-1');
  await user.click(screen.getByRole('button', { name: '进入工作台' }));
}

describe('登录后进入工作台', () => {
  it('首次打开未登录：登录后进入来源页', async () => {
    net.state.session = false;
    const router = showApp('/dashboard');
    await waitFor(() => expect(router.state.location.pathname).toBe('/login'));
    expect(router.state.location.search).toBe('?from=%2Fdashboard');

    await signIn();

    expect(await screen.findByText('工作台首页')).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/dashboard');
  });

  it('标签页内会话过期后重新登录，不会被旧的 401 缓存弹回登录页', async () => {
    const router = showApp('/dashboard');
    expect(await screen.findByText('工作台首页')).toBeInTheDocument();

    // 会话在后台过期：下一次 /me 重取得到 401,缓存保留旧用户数据与错误。
    net.state.session = false;
    await queryClient.invalidateQueries({ queryKey: authKeys.me() });
    await waitFor(() => expect(router.state.location.pathname).toBe('/login'));
    const stale = queryClient.getQueryState(authKeys.me());
    expect(stale?.status).toBe('error');
    expect(stale?.data).toBeDefined();

    await signIn();

    expect(await screen.findByText('工作台首页')).toBeInTheDocument();
    await waitFor(() => expect(queryClient.isFetching()).toBe(0));
    expect(router.state.location.pathname).toBe('/dashboard');
    expect(screen.getByText('工作台首页')).toBeInTheDocument();
  });
});
