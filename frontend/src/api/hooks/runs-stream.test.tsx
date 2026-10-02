import type { PropsWithChildren } from 'react';
import { act, renderHook, waitFor } from '@testing-library/react';
import { focusManager, QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fetchEventSource, type FetchEventSourceInit } from '@microsoft/fetch-event-source';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { apiClient } from '@/api/client';
import { runsQueryKeys, useLogStream, useRun, useRuns, type RunDetail } from './runs';

vi.mock('@/api/client', () => ({ apiClient: { GET: vi.fn(), POST: vi.fn(), DELETE: vi.fn() } }));
vi.mock('@microsoft/fetch-event-source', () => ({ fetchEventSource: vi.fn() }));

const RUN: RunDetail = { id: 55, instance_id: 1, script_slug: 'synthetic', trigger_type: 'manual', status: 'running', started_at: '2026-09-09T16:00:00Z' };
let sessions: FetchEventSourceInit[];
const clients: QueryClient[] = [];

function harness() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity }, mutations: { retry: false } } });
  clients.push(client);
  function Wrapper({ children }: PropsWithChildren) { return <QueryClientProvider client={client}>{children}</QueryClientProvider>; }
  return { client, wrapper: Wrapper };
}

function send(index: number, event: string, data = '') {
  act(() => { sessions[index]?.onmessage?.({ event, data, id: '' }); });
}

beforeEach(() => {
  sessions = [];
  vi.clearAllMocks();
  focusManager.setFocused(true);
  vi.mocked(fetchEventSource).mockImplementation((_url, options) => {
    sessions.push(options);
    return new Promise<void>((resolve) => { options.signal?.addEventListener('abort', () => resolve(), { once: true }); });
  });
});

afterEach(() => {
  for (const client of clients.splice(0)) client.clear();
  focusManager.setFocused(undefined);
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('SSE最终事件同步真实查询缓存', () => {
  it('慢消费者断开是可见错误，不伪装成任务完成', () => {
    const { client, wrapper } = harness();
    const invalidate = vi.spyOn(client, 'invalidateQueries');
    const onEnd = vi.fn();
    const onError = vi.fn();
    const hook = renderHook(() => useLogStream(55, { onEnd, onError }), { wrapper });
    send(0, 'end', 'slow_consumer');
    expect(hook.result.current.state).toBe('error');
    expect(onError).toHaveBeenCalledTimes(1);
    expect(onEnd).not.toHaveBeenCalled();
    expect(invalidate).not.toHaveBeenCalled();
    expect(sessions[0]?.signal?.aborted).toBe(true);
  });
  it('最终status立即刷新运行列表、实例、仪表盘，随后的end不重复刷新或重连', async () => {
    const { client, wrapper } = harness();
    const invalidate = vi.spyOn(client, 'invalidateQueries');
    let current = { ...RUN };
    vi.mocked(apiClient.GET).mockImplementation((async () => ({ data: { items: [current] }, response: new Response(null) })) as typeof apiClient.GET);
    const onEnd = vi.fn();
    const hook = renderHook(() => ({ runs: useRuns(), stream: useLogStream(55, { onEnd }) }), { wrapper });
    await waitFor(() => expect(hook.result.current.runs.data?.[0]?.status).toBe('running'));
    send(0, 'stdout', 'original ✅ line');
    send(0, 'ping');
    send(0, 'status', JSON.stringify({ status: 'running' }));
    expect(invalidate).not.toHaveBeenCalled();
    current = { ...RUN, status: 'success', duration_ms: 218 };
    send(0, 'status', JSON.stringify({ status: 'success', duration_ms: 218 }));
    await waitFor(() => expect(hook.result.current.runs.data?.[0]?.status).toBe('success'));
    expect(invalidate.mock.calls.map(([options]) => options?.queryKey)).toEqual([['runs'], ['instances'], ['dashboard']]);
    send(0, 'end');
    send(0, 'end');
    expect(invalidate).toHaveBeenCalledTimes(3);
    expect(onEnd).toHaveBeenCalledTimes(1);
    expect(sessions[0]?.signal?.aborted).toBe(true);
    expect(hook.result.current.stream.state).toBe('closed');
    expect(hook.result.current.stream.lines[0]?.line).toBe('original ✅ line');
    expect(fetchEventSource).toHaveBeenCalledTimes(1);
  });
  it.each(['failure', 'error', 'timeout', 'cancelled'])('%s也是最终状态', (status) => {
    const { client, wrapper } = harness();
    const invalidate = vi.spyOn(client, 'invalidateQueries');
    renderHook(() => useLogStream(55), { wrapper });
    send(0, 'status', JSON.stringify({ status }));
    expect(invalidate).toHaveBeenCalledTimes(3);
    send(0, 'status', JSON.stringify({ status }));
    expect(invalidate).toHaveBeenCalledTimes(3);
  });
  it('没有最终status的end仍刷新；无效状态和断网关闭不伪造完成', () => {
    const { client, wrapper } = harness();
    const invalidate = vi.spyOn(client, 'invalidateQueries');
    const hook = renderHook(() => useLogStream(55), { wrapper });
    for (const data of ['invalid', 'null', '{}', '{"status":"unrecognized"}']) send(0, 'status', data);
    expect(hook.result.current.status).toBeNull();
    expect(invalidate).not.toHaveBeenCalled();
    send(0, 'end');
    expect(invalidate).toHaveBeenCalledTimes(3);
  });
});

describe('切换运行记录不能混入前一份原文', () => {
  it('换runId清空已显示/暂停缓存及状态，旧连接的全部迟到回调都被忽略', async () => {
    const { client, wrapper } = harness();
    const invalidate = vi.spyOn(client, 'invalidateQueries');
    const onStdout = vi.fn();
    const onEnd = vi.fn();
    const onError = vi.fn();
    const hook = renderHook(({ id }) => useLogStream(id, { onStdout, onEnd, onError }), { initialProps: { id: 55 }, wrapper });
    send(0, 'stdout', 'old displayed');
    send(0, 'status', '{"status":"running"}');
    act(() => hook.result.current.pause());
    send(0, 'stdout', 'old queued');
    expect(hook.result.current.lines.map((line) => line.line)).toEqual(['old displayed']);
    hook.rerender({ id: 56 });
    expect(sessions[0]?.signal?.aborted).toBe(true);
    expect(hook.result.current.lines).toEqual([]);
    expect(hook.result.current.status).toBeNull();
    expect(hook.result.current.state).toBe('connecting');
    await act(async () => { await sessions[0]?.onopen?.(new Response(null)); });
    send(0, 'stdout', 'late old line');
    send(0, 'status', '{"status":"success"}');
    send(0, 'end');
    act(() => sessions[0]?.onclose?.());
    expect(invalidate).not.toHaveBeenCalled();
    expect(onStdout.mock.calls).toEqual([['old displayed']]);
    expect(onEnd).not.toHaveBeenCalled();
    expect(onError).not.toHaveBeenCalled();
    expect(hook.result.current.state).toBe('connecting');
    act(() => hook.result.current.resume());
    expect(hook.result.current.lines).toEqual([]);
    send(1, 'stderr', 'new original ❌ line');
    expect(hook.result.current.lines.map((line) => line.line)).toEqual(['new original ❌ line']);
    expect(fetchEventSource).toHaveBeenNthCalledWith(2, '/api/v1/runs/56/logs/stream', expect.any(Object));
    hook.unmount();
    expect(sessions[1]?.signal?.aborted).toBe(true);
    send(1, 'end');
    expect(invalidate).not.toHaveBeenCalled();
  });
  it('换成无runId也立即清空，不保留可导出的前次日志', () => {
    const { wrapper } = harness();
    const hook = renderHook(({ id }: { id: number | undefined }) => useLogStream(id), { initialProps: { id: 55 as number | undefined }, wrapper });
    send(0, 'stdout', 'previous original');
    hook.rerender({ id: undefined });
    expect(hook.result.current.lines).toEqual([]);
    expect(hook.result.current.status).toBeNull();
    expect(hook.result.current.state).toBe('closed');
    expect(fetchEventSource).toHaveBeenCalledTimes(1);
  });
  it('新callback只更新接收者不重连；暂停缓冲遵守限额', () => {
    const { wrapper } = harness();
    const first = vi.fn();
    const second = vi.fn();
    const hook = renderHook(({ callback }) => useLogStream(55, { onStdout: callback, maxBufferLines: 2 }), { initialProps: { callback: first }, wrapper });
    hook.rerender({ callback: second });
    send(0, 'stdout', 'live');
    expect(first).not.toHaveBeenCalled();
    expect(second).toHaveBeenCalledWith('live');
    expect(fetchEventSource).toHaveBeenCalledTimes(1);
    act(() => hook.result.current.pause());
    send(0, 'stdout', 'queued one'); send(0, 'stdout', 'queued two'); send(0, 'stdout', 'queued three');
    act(() => hook.result.current.resume());
    expect(hook.result.current.lines.map((line) => line.line)).toEqual(['queued two', 'queued three']);
    expect(second).not.toHaveBeenCalledWith('queued one');
  });
  it('网络错误终止连接，不无限重试，也不把错误当作执行完成', async () => {
    const { client, wrapper } = harness();
    const invalidate = vi.spyOn(client, 'invalidateQueries');
    const onError = vi.fn();
    const hook = renderHook(() => useLogStream(55, { onError }), { wrapper });
    const error = new Error('offline');
    act(() => { expect(() => sessions[0]?.onerror?.(error)).toThrow(error); });
    expect(hook.result.current.state).toBe('error');
    expect(onError).toHaveBeenCalledTimes(1);
    expect(sessions[0]?.signal?.aborted).toBe(true);
    send(0, 'end');
    expect(invalidate).not.toHaveBeenCalled();
    expect(fetchEventSource).toHaveBeenCalledTimes(1);
  });
});

describe.each(['list', 'detail'] as const)('%s只轮询活跃记录', (kind) => {
  function showActive(status: 'pending' | 'running' = 'running') {
    vi.useFakeTimers();
    const { client, wrapper } = harness();
    let current = { ...RUN, status } as RunDetail;
    client.setQueryData(kind === 'list' ? runsQueryKeys.list() : runsQueryKeys.detail(55), kind === 'list' ? [current] : current);
    vi.mocked(apiClient.GET).mockImplementation((async () => ({ data: kind === 'list' ? { items: [current] } : current, response: new Response(null) })) as typeof apiClient.GET);
    const hook = renderHook(() => kind === 'list' ? useRuns() : useRun(55), { wrapper });
    return { hook, finish: () => { current = { ...RUN, status: 'success' }; } };
  }
  it.each(['pending', 'running'] as const)('%s每3秒读取，最终状态后停止轮询历史', async (status) => {
    const { finish } = showActive(status);
    expect(apiClient.GET).not.toHaveBeenCalled();
    await act(async () => { await vi.advanceTimersByTimeAsync(3_000); });
    expect(apiClient.GET).toHaveBeenCalledTimes(1);
    finish();
    await act(async () => { await vi.advanceTimersByTimeAsync(3_000); });
    expect(apiClient.GET).toHaveBeenCalledTimes(2);
    await act(async () => { await vi.advanceTimersByTimeAsync(12_000); });
    expect(apiClient.GET).toHaveBeenCalledTimes(2);
  });
  it('页面隐藏时暂停轮询，重新聚焦才继续', async () => {
    const { finish } = showActive();
    act(() => focusManager.setFocused(false));
    await act(async () => { await vi.advanceTimersByTimeAsync(9_000); });
    expect(apiClient.GET).not.toHaveBeenCalled();
    finish();
    act(() => focusManager.setFocused(true));
    await act(async () => { await vi.advanceTimersByTimeAsync(3_000); });
    expect(apiClient.GET).toHaveBeenCalledTimes(1);
    await act(async () => { await vi.advanceTimersByTimeAsync(9_000); });
    expect(apiClient.GET).toHaveBeenCalledTimes(1);
  });
});
