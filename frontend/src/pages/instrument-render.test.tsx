/**
 * 页面契约：组件可以挂载，失败路径必须明确报错且不能伪造业务数据。
 *
 * 为什么需要:`tsc` 只保证类型对,**不保证运行时不崩**。
 * 这个项目踩过同类坑(2026-08-19 JM v1.7.4 的 NameError:py_compile 与单测都过,
 * 真机一跑就炸,因为没有测试覆盖那条路径)。前端等价物就是:
 * 组件引用了不存在的导出 / 解构了 undefined,tsc 侧因 any 逃逸而放过,一挂载就白屏。
 *
 * 网络仅在测试边界替换，真实页面与query hooks继续执行。
 */
import { render, screen, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router';
import { describe, expect, it, vi, beforeAll, afterAll } from 'vitest';
import type { ReactNode } from 'react';
// 在收集阶段加载真实模块，避免首次转译占用测试超时并在超时清理后迟到挂载。
import { StatCard } from '@/components/common/StatCard';
import { PageHeader } from '@/components/common/PageHeader';
import { StatusDot, StatusPill } from '@/components/common/StatusIndicator';
import { FilterRail } from '@/components/common/FilterRail';
import { Dashboard } from '@/pages/dashboard/Dashboard';
import { RunList } from '@/pages/runs/RunList';
import { ScriptList } from '@/pages/scripts/ScriptList';
import { ScriptMarketplace } from '@/pages/scripts/ScriptMarketplace';
import { InstanceList } from '@/pages/instances/InstanceList';
import { NodeList } from '@/pages/nodes/NodeList';
import { NotificationHub } from '@/pages/notifications/NotificationHub';
import { Settings } from '@/pages/settings/Settings';
import { NodeMonitor } from '@/pages/monitor/NodeMonitor';
import { ScriptDetail } from '@/pages/scripts/ScriptDetail';

/* ============ 环境垫片 ============ */

beforeAll(() => {
  // Radix / framer-motion 在 jsdom 里需要 matchMedia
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
  // 仅为会测量容器的交互组件提供环境，不替换页面或业务数据。
  if (!window.ResizeObserver) {
    window.ResizeObserver = class {
      observe() {}
      unobserve() {}
      disconnect() {}
    } as unknown as typeof ResizeObserver;
  }
  // /ready和脚本货架直接使用fetch；禁止它们在测试里接触真实网络。
  vi.stubGlobal('fetch', vi.fn(async (input: string | Request | URL) => {
    const path = input instanceof Request ? input.url : String(input);
    const data = path.endsWith('/ready')
      ? { status: 'not_ready', checks: { database: false, scheduler: false } }
      : { error: { message: 'offline' } };
    return new Response(JSON.stringify(data), { status: 503, headers: { 'Content-Type': 'application/json' } });
  }));
});
afterAll(() => { vi.unstubAllGlobals(); });

/* ============ 网络层 mock:不打真实后端 ============ */

vi.mock('@/api/client', () => ({
  apiClient: {
    GET: vi.fn(async () => ({ data: undefined, error: { error: { message: 'offline' } }, response: { status: 503 } })),
    POST: vi.fn(async () => ({ data: undefined, error: undefined, response: undefined })),
    PATCH: vi.fn(async () => ({ data: undefined, error: undefined, response: undefined })),
    DELETE: vi.fn(async () => ({ data: undefined, error: undefined, response: undefined })),
  },
  API_BASE: '',
}));

function Harness({ children }: { children: ReactNode }) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false, retryDelay: 0 }, mutations: { retry: false } },
  });
  return (
    <QueryClientProvider client={qc}>
      <MemoryRouter>{children}</MemoryRouter>
    </QueryClientProvider>
  );
}

/* ============ Instrument 组件 ============ */

describe('共享组件可挂载', () => {
  it('StatCard 渲染标签与数字', () => {
    render(
      <Harness>
        <StatCard label="今日执行" value={23} unit="次" />
      </Harness>,
    );
    expect(screen.getByText('今日执行')).toBeInTheDocument();
  });

  it('StatCard loading 态不崩', () => {
    const { container } = render(
      <Harness>
        <StatCard label="加载中" value={0} loading />
      </Harness>,
    );
    expect(container.querySelector('.skeleton-shimmer')).toBeTruthy();
  });

  /**
   * 数字宽度稳定性(2026-08-25 真机反馈:网页端成功率块宽度抖动)。
   *
   * 旧实现有三处位数不一致:动画帧 `toFixed(2)`、目标值 `toFixed(1)`、
   * `Number()` 吃掉尾随零。于是同一块砖会先显示 `45.95`(5 字符)再缩成 `45.5`(4 字符),
   * 整数值更是被压成 `46`(2 字符)。
   *
   * 这里断言的是**字符数**而不是外观 —— 配合 `.metric-figure` 的 tabular-nums
   * (等宽数字),字符数相同即宽度相同。用不可见占位元素取终值,
   * 不受 count-up 动画进行到哪一帧影响。
   */
  it('StatCard 固定精度下整数与小数等长(宽度不抖)', () => {
    function settledFigure(value: number) {
      const { container, unmount } = render(
        <Harness>
          <StatCard label="今日成功率" value={value} unit="%" precision={1} />
        </Harness>,
      );
      // 不可见占位元素渲染的是终值,与动画帧无关
      const text = container.querySelector('.invisible')?.textContent ?? '';
      unmount();
      return text;
    }

    expect(settledFigure(46)).toBe('46.0');
    expect(settledFigure(45.5)).toBe('45.5');
    expect(settledFigure(45.94594)).toBe('45.9');

    // 真正要保的不变量:整数位数相同的取值,字符数必须一致
    // (7.x 这类个位数天然更短,不属于本 bug 范畴,故不混进来比)
    const widths = new Set(
      [46, 45.5, 45.94594, 12.3].map((v) => settledFigure(v).length),
    );
    expect(
      widths,
      `不同取值渲染出了不同字符数(${[...widths].join('/')}),宽度会抖`,
    ).toEqual(new Set([4]));
  });

  it('PageHeader 渲染 h1 标题(语义正确)', () => {
    render(
      <Harness>
        <PageHeader title="仪表盘" description="说明文字" />
      </Harness>,
    );
    const h1 = screen.getByRole('heading', { level: 1 });
    expect(h1).toHaveTextContent('仪表盘');
  });

  it('StatusDot / StatusPill 带无障碍状态语义', () => {
    render(
      <Harness>
        <div>
          <StatusDot state="success" />
          <StatusPill state="running" />
        </div>
      </Harness>,
    );
    const statuses = screen.getAllByRole('status');
    expect(statuses.length).toBe(2);
    expect(screen.getByLabelText('成功')).toBeInTheDocument();
    expect(screen.getByLabelText('运行中')).toBeInTheDocument();
  });

  it('FilterRail 作为 group 暴露 aria-label', () => {
    render(
      <Harness>
        <FilterRail label="测试筛选">
          <FilterRail.Item>
            <button type="button">状态</button>
          </FilterRail.Item>
        </FilterRail>
      </Harness>,
    );
    const group = screen.getByRole('group', { name: '测试筛选' });
    expect(within(group).getByRole('button', { name: '状态' })).toBeInTheDocument();
  });
});

/* ============ 两个样板页 ============ */

describe('核心页面离线时显示事实边界，不使用演示数据补位', () => {
  it('Dashboard各数据区显示错误，KPI保留未知且不出现模拟脚本与统计', async () => {
    render(
      <Harness>
        <Dashboard />
      </Harness>,
    );
    expect(screen.getByRole('heading', { level: 1, name: '仪表盘' })).toBeInTheDocument();
    expect(screen.getByLabelText('关键指标')).toBeInTheDocument();
    expect((await screen.findAllByText('数据加载失败')).length).toBeGreaterThanOrEqual(5);
    expect(await screen.findByText('平台就绪状态需要关注')).toBeVisible();
    const kpis = screen.getByLabelText('关键指标');
    expect(kpis).toHaveTextContent('等待真实数据');
    expect(kpis).not.toHaveTextContent('96.4');
    expect(kpis).not.toHaveTextContent('148');
    const values = kpis.querySelectorAll('[data-stat-value]');
    expect(values.length).toBeGreaterThanOrEqual(4);
    values.forEach((node) => expect(node).toHaveTextContent('—'));
    expect(screen.queryByText('coklw 主号')).not.toBeInTheDocument();
    expect(screen.queryByText('B 站每日签到')).not.toBeInTheDocument();
    expect(screen.queryByText('近期没有失败记录')).not.toBeInTheDocument();
  });

  it('RunList 不崩,且渲染标题与筛选区', async () => {
    render(
      <Harness>
        <RunList />
      </Harness>,
    );
    expect(screen.getByRole('heading', { level: 1, name: '执行历史' })).toBeInTheDocument();
    expect(await screen.findByText('数据加载失败')).toBeVisible();
    expect(screen.queryByText('尚无执行历史')).not.toBeInTheDocument();
    expect(screen.queryByText('没有匹配的记录')).not.toBeInTheDocument();
  });
});

/* ============ 其余 7 个页面:全部必须能挂载 ============ */

describe('其余页面的离线状态不冒充空数据', () => {
  it('ScriptList显示请求错误而不展示mock脚本', async () => {
    render(
      <Harness>
        <ScriptList />
      </Harness>,
    );
    expect(screen.getByRole('heading', { level: 1, name: '脚本' })).toBeInTheDocument();
    expect(await screen.findByText('数据加载失败')).toBeVisible();
    expect(screen.queryByText('还没有脚本')).not.toBeInTheDocument();
    expect(screen.queryByText('coklw 每日签到')).not.toBeInTheDocument();
    expect(screen.queryByText('B 站每日签到')).not.toBeInTheDocument();
  });

  it('ScriptMarketplace 渲染 h1「脚本市场」', async () => {
    render(
      <Harness>
        <ScriptMarketplace />
      </Harness>,
    );
    expect(
      screen.getByRole('heading', { level: 1, name: '脚本市场' }),
    ).toBeInTheDocument();
    expect(await screen.findByText('无法连接脚本货架')).toBeVisible();
    expect(screen.queryByText('货架暂无脚本')).not.toBeInTheDocument();
  });

  it('InstanceList 渲染 h1「实例」', async () => {
    render(
      <Harness>
        <InstanceList />
      </Harness>,
    );
    expect(screen.getByRole('heading', { level: 1, name: '实例' })).toBeInTheDocument();
    expect(await screen.findByText('数据加载失败')).toBeVisible();
    expect(screen.queryByText('尚未创建实例')).not.toBeInTheDocument();
    expect(screen.queryByText('没有匹配的实例')).not.toBeInTheDocument();
  });

  it('NodeList 渲染 h1「节点管理」', async () => {
    render(
      <Harness>
        <NodeList />
      </Harness>,
    );
    expect(
      screen.getByRole('heading', { level: 1, name: '节点管理' }),
    ).toBeInTheDocument();
    expect(await screen.findByText('节点信息暂时不可用')).toBeVisible();
    expect(screen.queryByText('还没有注册节点')).not.toBeInTheDocument();
  });

  it('NotificationHub 渲染 h1「通知」', async () => {
    render(
      <Harness>
        <NotificationHub />
      </Harness>,
    );
    expect(screen.getByRole('heading', { level: 1, name: '通知' })).toBeInTheDocument();
    expect(await screen.findByText('数据加载失败')).toBeVisible();
    expect(screen.getByText('渠道状态未获取')).toBeVisible();
    expect(screen.queryByText('还没有通知渠道')).not.toBeInTheDocument();
    expect(screen.queryByText('尚未配置任何渠道')).not.toBeInTheDocument();
  });

  it('Settings 渲染 h1「设置」', async () => {
    render(
      <Harness>
        <Settings />
      </Harness>,
    );
    expect(screen.getByRole('heading', { level: 1, name: '设置' })).toBeInTheDocument();
    expect(await screen.findByText('账户资料加载失败')).toBeVisible();
    expect(screen.queryByText('当前账户')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '修改并重新登录' })).not.toBeInTheDocument();
  });

  /**
   * ⚠️ 这个测试必须是**异步等待**的(2026-08-24 修正)。
   *
   * 初版写的是同步 `expect(document.body.textContent).toBeTruthy()`,恒定失败:
   * 首次渲染时 query 还是 pending,ScriptDetail 走 `if (isLoading)` 分支返回
   * `<DetailSkeleton />` —— 里面全是 `<Skeleton>` 灰条,**一个字都没有**,
   * 所以 textContent 就是空串。断言在数据落定之前就跑了。
   *
   * 而且 "textContent 非空" 本身也太弱:骨架屏里随便有个字它就过。
   * 真正要保的是测试名说的那件事:离线态最终落到**错误面板**,而不是白屏或抛异常。
   */
  it('NodeMonitor 渲染 h1「节点监控」', async () => {
    render(
      <Harness>
        <NodeMonitor />
      </Harness>,
    );
    expect(
      screen.getByRole('heading', { level: 1, name: '节点监控' }),
    ).toBeInTheDocument();
    expect(await screen.findByText('暂时无法读取观测数据')).toBeVisible();
    expect(screen.queryByText('还没有注册节点')).not.toBeInTheDocument();
  });

  it('ScriptDetail 在离线态渲染错误面板而不白屏', async () => {
    // ScriptDetail 依赖 :slug 路由参数
    render(
      <QueryClientProvider
        client={
          new QueryClient({
            defaultOptions: { queries: { retry: false, retryDelay: 0 }, mutations: { retry: false } },
          })
        }
      >
        <MemoryRouter initialEntries={['/scripts/coklw']}>
          <Routes>
            <Route path="/scripts/:slug" element={<ScriptDetail />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    // 等 query 落定后应出现错误面板(而不是白屏),且提供「重试」出口
    expect(await screen.findByText('无法加载脚本详情')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /重试/ })).toBeInTheDocument();
  });
});
