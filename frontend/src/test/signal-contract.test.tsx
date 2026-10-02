import { act, fireEvent, render, renderHook, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { load } from 'js-yaml';
import { QueryFeedback } from '@/components/common/QueryFeedback';
import { Sparkline } from '@/components/common/Sparkline';
import { buildSparklinePaths } from '@/lib/sparkline';
import { displayText } from '@/lib/display-text';
import { minutesUntil, parseApiDate } from '@/lib/format';
import { formatError, isUnauthorized } from '@/lib/error';
import { useClock } from '@/hooks/use-clock';
import { MANIFEST_TEMPLATE } from '@/lib/script-template';
import { EMOJI, parseSource, productionSourceFiles, runtimeText, sourceFile } from './source-contract';

afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); });

describe('UTC与倒计时统一契约', () => {
  it('SQLite无时区UTC、Z后缀、显式+08:00代表同一时刻', () => {
    const epoch = Date.UTC(2026, 8, 10, 1, 0, 0);
    expect(parseApiDate('2026-09-10T01:00:00').getTime()).toBe(epoch);
    expect(parseApiDate('2026-09-10T01:00:00Z').getTime()).toBe(epoch);
    expect(parseApiDate('2026-09-10T09:00:00+08:00').getTime()).toBe(epoch);
  });
  it('同一clock得出相同631分钟，不能在列表中变为151分钟', () => {
    const now = Date.parse('2026-09-09T22:29:00+08:00');
    expect(minutesUntil('2026-09-10T01:00:00', now)).toBe(631);
    expect(minutesUntil('2026-09-10T01:00:00Z', now)).toBe(631);
    expect(minutesUntil('2026-09-10T09:00:00+08:00', now)).toBe(631);
    expect(minutesUntil('2026-09-10T01:00:00', now + 60_000)).toBe(630);
  });
  it('不到1分钟仍显示1分钟；过期为0；缺失或非法时间不是0', () => {
    const now = Date.UTC(2026, 8, 10, 1);
    expect(minutesUntil('2026-09-10T01:00:59Z', now)).toBe(1);
    expect(minutesUntil('2026-09-10T00:59:00Z', now)).toBe(0);
    expect(minutesUntil(null, now)).toBeNull();
    expect(minutesUntil(undefined, now)).toBeNull();
    expect(minutesUntil('not-a-date', now)).toBeNull();
  });
  it('next_run_at不变化时，时钟仍使剩余分钟递减', () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-09-09T14:29:00Z'));
    vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
    const view = renderHook(() => minutesUntil('2026-09-10T01:00:00', useClock()));
    expect(view.result.current).toBe(631);
    act(() => { vi.advanceTimersByTime(60_000); });
    expect(view.result.current).toBe(630);
    view.unmount();
  });
});

describe('QueryFeedback：首次失败与缓存过期不是同一种状态', () => {
  it('后端共享error信封保留原始消息，403不误判为会话失效', () => {
    expect(formatError({ error: { code: 'node_missing', message: '节点不存在' } })).toBe('节点不存在');
    expect(formatError({ status: 500, detail: { error: { message: '指标服务异常' } } })).toBe('指标服务异常');
    expect(formatError({ detail: '参数有误' })).toBe('参数有误');
    expect(isUnauthorized({ status: 401 })).toBe(true);
    expect(isUnauthorized({ status: 403 })).toBe(false);
    expect(isUnauthorized({ response: { status: 403 } })).toBe(false);
  });
  it('首次错误提供可重试错误，不冒充空结果或展示上次数据', () => {
    const retry = vi.fn();
    render(<QueryFeedback error={new Error('接口暂不可用')} onRetry={retry} />);
    expect(screen.getByRole('alert')).toHaveTextContent('数据加载失败');
    expect(screen.getByText('接口暂不可用')).toBeVisible();
    expect(screen.queryByText(/上次更新|正在展示上次数据/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '重试' }));
    expect(retry).toHaveBeenCalledTimes(1);
  });
  it('后台更新失败标记旧数据及准确更新时间，重试中按钮禁用', () => {
    const updated = new Date(2026, 8, 9, 12, 34, 56).getTime();
    const retry = vi.fn();
    const view = render(<QueryFeedback error={new Error('连接中断')} hasData updatedAt={updated} onRetry={retry} fetching />);
    expect(screen.getByRole('alert')).toHaveTextContent('更新暂时中断，正在展示上次数据');
    expect(screen.getByText('上次更新 09-09 12:34:56')).toBeVisible();
    expect(screen.getByRole('button', { name: '重试' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: '重试' }));
    expect(retry).not.toHaveBeenCalled();
    view.rerender(<QueryFeedback error={new Error('连接中断')} hasData updatedAt={updated} onRetry={retry} />);
    expect(screen.getByRole('button', { name: '重试' })).toBeEnabled();
  });
});

describe('展示文字与原始数据边界', () => {
  it('只变更显示副本，原始日志、换行、复制源与序列化结果完全保留', () => {
    const source = Object.freeze({ text: '✅ 成功\r\n⚠️ 保留证据 ❌ 失败 👩🏽‍💻 🇨🇳\n数量 123，Ctrl+K → 下一页' });
    const serialized = JSON.stringify(source);
    const display = displayText(source.text);
    expect(display).toContain('[成功] 成功\r\n[注意] 保留证据 [失败] 失败');
    expect(display).toContain('数量 123，Ctrl+K → 下一页');
    expect(EMOJI.test(display)).toBe(false);
    expect(JSON.stringify(source)).toBe(serialized);
    expect(source.text).toContain('✅');
    render(<pre aria-label="日志展示">{display}</pre>);
    expect(screen.getByLabelText('日志展示').textContent).toBe(display);
    expect(source.text).not.toBe(display);
  });
  it('没有emoji的文本字节保持不变，包括代码符号和日期', () => {
    const text = 'if (ready) { return "2026-09-09 09:00"; }\n# route /api/v1/nodes → local';
    expect(displayText(text)).toBe(text);
  });
});

describe('轻量SVG趋势图保持缺样而不画虚假连续线', () => {
  it('缺样切成两个path，零值仍是真数据', () => {
    const points = [0, 2, Number.NaN, 4, 6];
    const original = [...points];
    const paths = buildSparklinePaths(points);
    expect(paths).toHaveLength(2);
    expect(paths[0]).toMatch(/^M0\.00,/);
    expect(paths[0]).toContain('L25.00,');
    expect(paths[1]).toMatch(/^M75\.00,/);
    expect(paths[1]).toContain('L100.00,');
    expect(points).toEqual(original);
    const { container } = render(<Sparkline data={points} />);
    expect(container.querySelectorAll('svg')).toHaveLength(1);
    expect(container.querySelectorAll('path')).toHaveLength(2);
    expect([...container.querySelectorAll('path')].map((path) => path.getAttribute('d'))).toEqual(paths);
  });
  it('空数据不伪造曲线，恒定序列仍可见且没有NaN路径', () => {
    expect(buildSparklinePaths([])).toEqual([]);
    expect(buildSparklinePaths([Number.NaN, Number.POSITIVE_INFINITY])).toEqual([]);
    const paths = buildSparklinePaths([3, 3, 3]);
    expect(paths).toHaveLength(1);
    expect(paths[0]).not.toMatch(/NaN|Infinity/);
    expect(paths[0]?.match(/,25\.00/g)).toHaveLength(3);
  });
});

describe('全站内置文案与模板：AST零emoji契约', () => {
  it('移除模板emoji后YAML仍有效，不能破坏多行description缩进', () => {
    const manifest = load(MANIFEST_TEMPLATE) as { description?: string; slug?: string };
    expect(manifest.slug).toBe('my-script');
    expect(manifest.description).toContain('提交前 checklist:');
    expect(manifest.description).toContain('main.py');
  });
  it('扫描器排除源码注释，但能识别URL、unicode转义、JSX实体与模板分段中的emoji', () => {
    const file = parseSource('fixture.tsx', '// ✅ comment only\n/* ❌ comment only */\nconst url="https://example.test/🔌";\nconst escaped="\\u2705";\nconst template=`before ${name}⚠️`;\nconst el=<span>&#x1f600;</span>;');
    const hits = runtimeText(file).filter((item) => EMOJI.test(item.text));
    expect(hits).toHaveLength(4);
    expect(hits.every((hit) => hit.line >= 3)).toBe(true);
    expect(runtimeText(parseSource('comments.ts', '// ✅\n/* ❌ */\nconst ok = "Ctrl+K → 下一页";')).some((item) => EMOJI.test(item.text))).toBe(false);
  });
  it('覆盖全部生产源文件和通知/脚本模板，而不是八个文件白名单', () => {
    const files = productionSourceFiles();
    expect(files.length).toBeGreaterThan(50);
    expect(files).toContain('lib/notification-presets.ts');
    expect(files).toContain('lib/script-template.ts');
    expect(files).toContain('features/notifications/RulesPanel.tsx');
    expect(files.some((file) => /\/mocks\/|\/test\/|\.test\./.test(file))).toBe(false);
    const offenders = files.flatMap((file) => runtimeText(sourceFile(file)).filter((item) => EMOJI.test(item.text)).map((item) => `${file}:${item.line} ${item.text.slice(0, 120)}`));
    expect(offenders, '内置文案使用Lucide图标；日志等外部原文只在展示副本处理').toEqual([]);
  });
});
