import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { RuntimePanel } from './RuntimePanel';

const updateMutateAsync = vi.fn();
const cleanupMutate = vi.fn();

vi.mock('@/api/hooks/settings', () => ({
  useSettings: () => ({
    isPending: false,
    isError: false,
    data: {
      timezone: { key: 'timezone', value: 'Asia/Shanghai', is_secret: false, applies: 'immediate' },
      runs_autoclean_enabled: {
        key: 'runs_autoclean_enabled',
        value: true,
        is_secret: false,
        applies: 'immediate',
      },
      retention_days: {
        key: 'retention_days',
        value: 30,
        is_secret: false,
        applies: 'immediate',
      },
    },
  }),
  useUpdateSetting: () => ({
    isPending: false,
    isError: false,
    error: null,
    mutateAsync: updateMutateAsync,
  }),
}));

vi.mock('@/api/hooks/runs', () => ({
  useCleanupRuns: () => ({
    isPending: false,
    isError: false,
    error: null,
    mutate: cleanupMutate,
  }),
}));

describe('RuntimePanel 日志保留与定时清理', () => {
  beforeEach(() => {
    updateMutateAsync.mockReset();
    cleanupMutate.mockReset();
  });

  it('展示定时清理开关、保留天数校验与带二次确认的立即清理动作', async () => {
    cleanupMutate.mockImplementation(
      (
        _payload: { keep_days?: number },
        options?: { onSuccess?: (res: { deleted: number }) => void },
      ) => {
        options?.onSuccess?.({ deleted: 18 });
      },
    );

    render(<RuntimePanel />);

    expect(screen.getByRole('heading', { name: '日志保留与定时清理' })).toBeVisible();
    expect(screen.getByText(/error\.log/)).toBeVisible();

    const retentionInput = screen.getByLabelText('日志与执行记录保留天数');
    expect(retentionInput).toHaveValue(30);

    // 超出 1 ~ 3650 天范围时拦截保存
    fireEvent.change(retentionInput, { target: { value: '4000' } });
    fireEvent.click(screen.getByRole('button', { name: '保存日志与执行记录保留天数' }));
    expect(screen.getByRole('alert')).toHaveTextContent('请输入 1 至 3650 的整数');
    expect(updateMutateAsync).not.toHaveBeenCalled();

    // 二次确认后才调用 DELETE /api/v1/runs/cleanup
    fireEvent.click(screen.getByRole('button', { name: '立即清理过期日志' }));
    expect(cleanupMutate).not.toHaveBeenCalled();
    expect(screen.getByText('确认立即清理过期日志？')).toBeVisible();

    fireEvent.click(screen.getByRole('button', { name: '确认清理' }));
    expect(cleanupMutate).toHaveBeenCalledWith(
      { keep_days: 30 },
      expect.objectContaining({ onSuccess: expect.any(Function) }),
    );
    expect(screen.getByRole('status')).toHaveTextContent('共移除 18 条过期执行记录');
  });
});
