import { StrictMode } from 'react';
import { act, cleanup, render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { UseLogStreamOptions } from '@/api/hooks/runs';
import { LogViewer } from './LogViewer';

interface TerminalStub {
  open: ReturnType<typeof vi.fn>;
  write: ReturnType<typeof vi.fn>;
  clear: ReturnType<typeof vi.fn>;
  dispose: ReturnType<typeof vi.fn>;
  scrollDispose: ReturnType<typeof vi.fn>;
  scrollCallback?: () => void;
}

const capture = vi.hoisted(() => ({
  terminals: [] as TerminalStub[],
  fit: vi.fn(),
  lateViewportRead: vi.fn(),
  streamStarted: vi.fn(),
  streamClosed: vi.fn(),
  writesBeforeStream: [] as unknown[][],
}));

vi.mock('@xterm/xterm', () => ({
  Terminal: class {
    options = {};
    buffer = { active: { viewportY: 0, baseY: 0 } };
    disposed = false;
    scrollCallback?: () => void;
    constructor() { capture.terminals.push(this); }
    loadAddon = vi.fn();
    open = vi.fn(() => {
      // 模拟 xterm 5 Viewport 的未取消初始化 timer，追踪是否读到已销毁终端。
      setTimeout(() => { if (this.disposed) capture.lateViewportRead(); }, 0);
    });
    clear = vi.fn();
    write = vi.fn();
    scrollToBottom = vi.fn();
    scrollDispose = vi.fn();
    onScroll = vi.fn((callback: () => void) => {
      this.scrollCallback = callback;
      return { dispose: this.scrollDispose };
    });
    dispose = vi.fn(() => { this.disposed = true; });
  },
}));
vi.mock('@xterm/addon-fit', () => ({ FitAddon: class { fit = capture.fit; } }));
vi.mock('@xterm/addon-search', () => ({ SearchAddon: class {} }));
vi.mock('@xterm/addon-web-links', () => ({ WebLinksAddon: class {} }));
vi.mock('next-themes', () => ({ useTheme: () => ({ resolvedTheme: 'light' }) }));
vi.mock('@/api/hooks/runs', async () => {
  const { useEffect, useRef } = await import('react');
  return {
    useLogStream: (runId: number | undefined, options: UseLogStreamOptions) => {
      const callbacks = useRef(options);
      callbacks.current = options;
      const auto = options.auto;
      useEffect(() => {
        if (!auto || runId === undefined) return;
        capture.streamStarted(runId);
        capture.writesBeforeStream = capture.terminals[0]?.write.mock.calls.map((call) => [...call]) ?? [];
        callbacks.current.onStdout?.('first live line');
        return () => { capture.streamClosed(runId); };
      }, [runId, auto]);
      return {
        lines: [], status: null, state: auto ? 'open' : 'paused',
        pause: vi.fn(), resume: vi.fn(), close: vi.fn(), clear: vi.fn(),
      };
    },
  };
});

type FrameCallback = Parameters<typeof requestAnimationFrame>[0];
type ResizeCallback = ConstructorParameters<typeof ResizeObserver>[0];
let frameId = 0;
let frames: Map<number, FrameCallback>;
let observers: Array<{ callback: ResizeCallback; observe: ReturnType<typeof vi.fn>; disconnect: ReturnType<typeof vi.fn> }>;

beforeEach(() => {
  vi.useFakeTimers();
  vi.clearAllMocks();
  capture.terminals = [];
  capture.writesBeforeStream = [];
  frames = new Map();
  observers = [];
  frameId = 0;
  vi.stubGlobal('requestAnimationFrame', vi.fn((callback: FrameCallback) => {
    frames.set(++frameId, callback);
    return frameId;
  }));
  vi.stubGlobal('cancelAnimationFrame', vi.fn((id: number) => { frames.delete(id); }));
  vi.stubGlobal('ResizeObserver', class {
    observe = vi.fn();
    disconnect = vi.fn();
    constructor(public callback: ResizeCallback) { observers.push(this); }
  });
});

afterEach(() => {
  cleanup();
  vi.runOnlyPendingTimers();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function flushFrame() {
  act(() => {
    const callbacks = [...frames.values()];
    frames.clear();
    for (const callback of callbacks) callback(16);
  });
}

describe('LogViewer 可取消初始化生命周期', () => {
  it('StrictMode 探测不创建终端，下一帧只 open 一次，不留下已销毁 Viewport timer', () => {
    const view = render(<StrictMode><LogViewer runId={12} /></StrictMode>);
    expect(capture.terminals).toHaveLength(0);
    expect(frames.size).toBe(1);
    expect(cancelAnimationFrame).toHaveBeenCalledOnce();
    expect(capture.streamStarted).not.toHaveBeenCalled();

    flushFrame();
    expect(capture.terminals).toHaveLength(1);
    expect(capture.terminals[0]?.open).toHaveBeenCalledOnce();
    act(() => vi.runOnlyPendingTimers());
    expect(capture.lateViewportRead).not.toHaveBeenCalled();
    expect(capture.streamStarted).toHaveBeenCalledExactlyOnceWith(12);
    view.unmount();
    expect(capture.terminals[0]?.dispose).toHaveBeenCalledOnce();
  });

  it('挂载后立即卸载会取消创建帧，已排队回调即使被调用也不开终端或 SSE', () => {
    const view = render(<LogViewer runId={12} />);
    const queued = [...frames.values()];
    view.unmount();
    expect(frames.size).toBe(0);
    act(() => { queued.forEach((callback) => callback(16)); });
    expect(capture.terminals).toHaveLength(0);
    expect(capture.streamStarted).not.toHaveBeenCalled();
  });

  it('终端 ready 后先写初始 stdout/stderr，再启动 SSE，首条实时日志不会丢失', () => {
    const view = render(<LogViewer runId={12} initialStdout="initial stdout" initialStderr="initial stderr" />);
    expect(capture.streamStarted).not.toHaveBeenCalled();
    flushFrame();
    const terminal = capture.terminals[0]!;
    expect(terminal.clear).toHaveBeenCalledOnce();
    expect(capture.writesBeforeStream).toEqual([
      ['initial stdout\r\n'],
      ['\x1b[31minitial stderr\x1b[0m\r\n'],
    ]);
    expect(terminal.write.mock.calls).toEqual([
      ...capture.writesBeforeStream,
      ['first live line\r\n'],
    ]);
    act(() => vi.runOnlyPendingTimers());
    view.rerender(<LogViewer runId={12} initialStdout="initial stdout" initialStderr="initial stderr" />);
    expect(terminal.clear).toHaveBeenCalledOnce();
    expect(capture.streamStarted).toHaveBeenCalledOnce();
  });

  it('正常卸载断开 observer、释放滚动订阅/终端、取消主题帧，迟到 resize 不再 fit', () => {
    const view = render(<LogViewer runId={12} />);
    flushFrame();
    act(() => vi.runOnlyPendingTimers());
    const terminal = capture.terminals[0]!;
    const observer = observers[0]!;
    expect(observer.observe).toHaveBeenCalledOnce();
    expect(capture.fit).toHaveBeenCalledOnce();
    view.unmount();
    expect(observer.disconnect).toHaveBeenCalledOnce();
    expect(terminal.scrollDispose).toHaveBeenCalledOnce();
    expect(terminal.dispose).toHaveBeenCalledOnce();
    expect(capture.streamClosed).toHaveBeenCalledExactlyOnceWith(12);
    expect(frames.size).toBe(0);
    act(() => {
      observer.callback([], observer as unknown as ResizeObserver);
      terminal.scrollCallback?.();
    });
    expect(capture.fit).toHaveBeenCalledOnce();
    expect(capture.lateViewportRead).not.toHaveBeenCalled();
  });
});
