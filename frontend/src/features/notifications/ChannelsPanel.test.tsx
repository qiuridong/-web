import type { ReactNode } from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router';
import { beforeAll, describe, expect, it, vi } from 'vitest';
import { ChannelsPanel } from './ChannelsPanel';

beforeAll(() => {
  // 编辑表单里的开关会测量自身尺寸;jsdom 没有 ResizeObserver。
  if (!window.ResizeObserver) {
    window.ResizeObserver = class {
      observe() {}
      unobserve() {}
      disconnect() {}
    } as unknown as typeof ResizeObserver;
  }
});

const mocks = vi.hoisted(() => ({
  channel: {
    id: 1,
    name: '手机推送',
    type: 'apprise',
    apprise_url_masked: 'tgram://***/***',
    enabled: true,
    description: null,
    last_test_at: null,
    last_test_ok: null,
  },
}));

// 列表接口只返回 apprise_url_masked,明文字段不存在;卡片和编辑表单都必须认这个字段。
vi.mock('@/api/hooks/notifications', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/hooks/notifications')>();
  const idle = () => ({ mutate: vi.fn(), mutateAsync: vi.fn(), isPending: false, variables: undefined });
  return {
    ...actual,
    useNotificationChannels: () => ({
      data: [mocks.channel],
      isLoading: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
      dataUpdatedAt: 0,
    }),
    useCreateChannel: idle,
    useUpdateChannel: idle,
    useDeleteChannel: idle,
    useTestChannel: idle,
  };
});

function Harness({ children }: { children: ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return (
    <QueryClientProvider client={qc}>
      <MemoryRouter>{children}</MemoryRouter>
    </QueryClientProvider>
  );
}

describe('ChannelsPanel', () => {
  it('卡片显示脱敏地址,编辑时视为已配置', async () => {
    const user = userEvent.setup();
    render(
      <Harness>
        <ChannelsPanel />
      </Harness>,
    );
    expect(screen.getByText('tgram://***/***')).toBeVisible();
    expect(screen.queryByText('未配置推送地址')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '编辑' }));
    expect(await screen.findByPlaceholderText(/已配置,留空保持不变/)).toBeInTheDocument();
  });
});
