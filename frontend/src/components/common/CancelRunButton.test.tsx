import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { CancelRunButton } from './CancelRunButton';

vi.mock('@/api/hooks/runs', () => ({ useCancelRun: () => ({ isPending: false, mutate: vi.fn() }) }));

describe('取消请求不等于进程已停止', () => {
  it('待确认期间禁用重复取消并明确提示', () => {
    render(<CancelRunButton runId={1} status="running" cancelRequested />);
    expect(screen.getByRole('button', { name: '取消运行 #1' })).toBeDisabled();
    expect(screen.getByText('等待终止确认')).toBeVisible();
  });
  it('执行中的确认弹窗不承诺立即停止，也不声称远程结果会被丢弃', () => {
    render(<CancelRunButton runId={2} status="running" />);
    fireEvent.click(screen.getByRole('button', { name: '取消运行 #2' }));
    expect(screen.getByText(/执行端确认进程已终止后/)).toBeVisible();
    expect(screen.getByText(/Agent 1.4.0/)).toBeVisible();
    expect(screen.queryByText(/运行结果会被丢弃/)).toBeNull();
  });
  it('终态不显示取消按钮', () => {
    render(<CancelRunButton runId={3} status="cancelled" />);
    expect(screen.queryByRole('button')).toBeNull();
  });
});
