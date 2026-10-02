import { Outlet } from 'react-router';
import { BellRing, CalendarClock, Network, ShieldCheck } from 'lucide-react';
import { ThemeControl } from './ThemeControl';

const FEATURES = [
  { icon: CalendarClock, title: '定时调度', text: '按 cron 自动签到，暂停、重试与补跑一目了然。' },
  { icon: Network, title: '多节点执行', text: '本地与远程节点协同，掉线时自动接力。' },
  { icon: BellRing, title: '结果推送', text: '成功或失败即时通知到你常用的渠道。' },
];

/** 装饰性插画：只画抽象的界面轮廓，不展示任何虚构数据。 */
function Illustration() {
  return (
    <div className="relative mx-auto mt-10 hidden h-[230px] w-full max-w-[460px] lg:block" aria-hidden>
      <div className="absolute inset-x-6 top-6 h-[180px] rounded-3xl border border-white/15 bg-white/[0.06] shadow-2xl backdrop-blur-md" />
      <div className="absolute inset-x-0 top-0 rounded-3xl border border-white/20 bg-white/10 p-5 shadow-2xl backdrop-blur-xl">
        <div className="flex items-center gap-3">
          <span className="size-9 rounded-xl bg-gradient-to-br from-indigo-400 to-violet-500" />
          <div className="flex-1 space-y-2">
            <span className="block h-2.5 w-32 rounded-full bg-white/60" />
            <span className="block h-2 w-20 rounded-full bg-white/30" />
          </div>
          <span className="h-6 w-14 rounded-full bg-emerald-400/80" />
        </div>
        <div className="mt-5 grid grid-cols-3 gap-3">
          {[0, 1, 2].map((i) => (
            <div key={i} className="rounded-2xl border border-white/10 bg-white/[0.07] p-3">
              <span className="block h-2 w-10 rounded-full bg-white/35" />
              <span className="mt-3 block h-4 w-14 rounded-full bg-white/70" />
            </div>
          ))}
        </div>
        <div className="mt-4 flex h-14 items-end gap-1.5">
          {[38, 62, 48, 80, 56, 92, 70, 88, 64, 96, 76, 100].map((h, i) => (
            <span
              key={i}
              className="flex-1 rounded-t-md bg-gradient-to-t from-indigo-400/40 to-sky-300/80"
              style={{ height: `${h}%` }}
            />
          ))}
        </div>
      </div>
    </div>
  );
}

export function PublicLayout() {
  return (
    <div className="auth-shell">
      <section className="auth-art" aria-label="签到管家">
        <div className="flex items-center gap-3">
          <span className="grid size-10 place-items-center rounded-2xl bg-white/15 text-lg font-bold shadow-lg ring-1 ring-white/25 backdrop-blur">
            签
          </span>
          <div>
            <p className="text-[15px] font-semibold">签到管家</p>
            <p className="text-xs text-white/65">自动签到控制台</p>
          </div>
        </div>
        <div className="relative my-8 lg:my-0">
          <h2 className="auth-display">
            让每一次签到，
            <br />
            <span className="bg-gradient-to-r from-indigo-200 via-fuchsia-200 to-sky-200 bg-clip-text text-transparent">
              准时发生。
            </span>
          </h2>
          <p className="mt-4 max-w-md text-sm leading-7 text-white/72 max-md:hidden">
            把分散的签到脚本集中到一个控制台：调度、执行、日志与通知，在一处完成。
          </p>
          <ul className="mt-8 grid max-w-lg gap-3 max-md:hidden">
            {FEATURES.map(({ icon: Icon, title, text }) => (
              <li key={title} className="flex items-start gap-3 rounded-2xl border border-white/10 bg-white/[0.06] p-3.5 backdrop-blur">
                <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-white/12 ring-1 ring-white/15">
                  <Icon size={18} aria-hidden />
                </span>
                <span>
                  <span className="block text-sm font-semibold">{title}</span>
                  <span className="mt-0.5 block text-[13px] leading-6 text-white/65">{text}</span>
                </span>
              </li>
            ))}
          </ul>
          <Illustration />
        </div>
        <p className="flex items-center gap-2 text-xs text-white/55 max-md:hidden">
          <ShieldCheck size={14} aria-hidden />
          配置加密存储 · 会话仅保存在服务端
        </p>
      </section>
      <main className="auth-panel">
        <div className="absolute right-4 top-4">
          <ThemeControl />
        </div>
        <Outlet />
      </main>
    </div>
  );
}
export default PublicLayout;
