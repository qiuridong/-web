import { render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { RunDetailSheet } from './RunDetailSheet';
import type { RunDetail } from '@/api/hooks/runs';

let currentRun: RunDetail | undefined;

vi.mock('@/api/hooks/runs', () => ({
  useRun: () => ({
    data: currentRun,
    isLoading: false,
    isError: false,
    error: null,
    refetch: vi.fn(),
  }),
  useCancelRun: () => ({ isPending: false, mutate: vi.fn() }),
}));

vi.mock('@/api/hooks/scripts', () => ({
  useScriptLookup: () => new Map(),
}));

describe('RunDetailSheet 故障诊断与日志优先级', () => {
  it('失败态渲染结构化故障诊断卡片，并将非空 stderr 置顶展开', () => {
    currentRun = {
      id: 101,
      instance_id: 7,
      instance_name: '主力账号',
      script_slug: 'jmcomic',
      script_name: 'JM 每日签到',
      trigger_type: 'scheduled',
      status: 'failure',
      exit_code: 1,
      started_at: '2026-12-11T08:00:00Z',
      finished_at: '2026-12-11T08:00:12Z',
      duration_ms: 12000,
      host: 'hk-node-1',
      result_message: '[签到失败] 签到按钮未响应',
      stdout: 'step 1: open homepage',
      stderr: 'ElementClickInterceptedException: button obscured',
      result_data: {
        stage: 'click_sign',
        error_class: 'ElementClickInterceptedException',
        file_location: 'main.py:42 in do_sign',
        suggestion: '请更新站点弹窗遮罩选择器或开启失败重试。',
        endpoint: 'https://example.test/daily-sign',
        status_code: 403,
        screenshot: 'fail_101.png',
        burned_outlets: ['main-line', 'mirror-a'],
      },
    };

    render(<RunDetailSheet open onOpenChange={() => {}} runId={101} />);

    const card = screen.getByRole('region', { name: '故障诊断' });
    expect(within(card).getByText(/签到按钮交互/)).toBeVisible();
    expect(within(card).getByText('ElementClickInterceptedException')).toBeVisible();
    expect(within(card).getByText('main.py:42 in do_sign')).toBeVisible();
    expect(within(card).getByText('请更新站点弹窗遮罩选择器或开启失败重试。')).toBeVisible();
    expect(within(card).getByText('https://example.test/daily-sign')).toBeVisible();
    expect(within(card).getByText('403')).toBeVisible();
    expect(within(card).getByText('fail_101.png')).toBeVisible();
    expect(within(card).getByText('main-line / mirror-a')).toBeVisible();

    const stderrLabel = screen.getByText('错误输出 stderr');
    const stdoutLabel = screen.getByText('标准输出 stdout');
    expect(
      stderrLabel.compareDocumentPosition(stdoutLabel) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(screen.getByText(/ElementClickInterceptedException: button obscured/)).toBeVisible();
  });

  it('无结构化 result_data 时可从遵循规范的 result_message 提取阶段与修复建议', () => {
    currentRun = {
      id: 102,
      instance_id: 8,
      script_slug: 'ptfans',
      trigger_type: 'manual',
      status: 'error',
      exit_code: 1,
      started_at: '2026-12-11T09:00:00Z',
      finished_at: '2026-12-11T09:00:02Z',
      duration_ms: 2000,
      result_message:
        "[脚本加载失败] main.py:3 缺少依赖 ModuleNotFoundError: No module named 'httpx_socks' —— 请在 requirements.txt 中声明或安装该包",
      result_data: null,
      stdout: '',
      stderr: '',
    };

    render(<RunDetailSheet open onOpenChange={() => {}} runId={102} />);

    const card = screen.getByRole('region', { name: '故障诊断' });
    expect(within(card).getByText('脚本加载失败')).toBeVisible();
    expect(within(card).getByText('请在 requirements.txt 中声明或安装该包')).toBeVisible();
  });

  it('成功态不渲染故障诊断卡片且保持 stdout 在前', () => {
    currentRun = {
      id: 103,
      instance_id: 9,
      script_slug: 'coklw',
      trigger_type: 'manual',
      status: 'success',
      exit_code: 0,
      started_at: '2026-12-11T10:00:00Z',
      finished_at: '2026-12-11T10:00:01Z',
      duration_ms: 1000,
      result_message: '签到成功 +10 积分',
      stdout: 'sign ok',
      stderr: 'minor deprecation notice',
    };

    render(<RunDetailSheet open onOpenChange={() => {}} runId={103} />);

    expect(screen.queryByRole('region', { name: '故障诊断' })).toBeNull();
    const stdoutLabel = screen.getByText('标准输出 stdout');
    const stderrLabel = screen.getByText('错误输出 stderr');
    expect(
      stdoutLabel.compareDocumentPosition(stderrLabel) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });
});
