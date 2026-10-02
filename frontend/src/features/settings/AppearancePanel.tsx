/**
 * 设置 → 外观
 *
 * 三块:
 *   - 主题模式:浅色 / 深色 / 跟随系统(next-themes,只存在当前浏览器)
 *   - 主题色:预设 + 自定义取色。选色立即通过 `palette:changed` 事件全站预览,
 *     并保存到服务器 `appearance.accent_color`(多设备一致)。
 *     本机首屏缓存由 `use-branding` 根据服务器值自动维护,这里不直接写 localStorage。
 *   - 品牌与背景:草稿 → 保存;保存时始终带上服务器最新的主题色,避免互相覆盖。
 */
import { useCallback, useEffect, useRef, useState, type ChangeEvent, type CSSProperties } from 'react';
import { useTheme } from 'next-themes';
import { HexColorPicker, HexColorInput } from 'react-colorful';
import * as RadioGroupPrimitive from '@radix-ui/react-radio-group';
import {
  Check,
  Image as ImageIcon,
  ImagePlus,
  Loader2,
  Monitor,
  Moon,
  Palette,
  RotateCcw,
  Save,
  Sparkles,
  Sun,
  SunMoon,
  Trash2,
  TriangleAlert,
  Undo2,
  Upload,
} from 'lucide-react';
import { toast } from 'sonner';
import { Badge } from '@/components/ui/badge';
import { Button, buttonVariants } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Skeleton } from '@/components/ui/skeleton';
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog';
import {
  BACKGROUND_PRESETS,
  DEFAULT_APPEARANCE,
  fileToDataUrl,
  useAppearance,
  useUpdateAppearance,
  type AppearanceData,
} from '@/api/hooks/appearance';
import { Slider } from '@/components/ui/slider';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { cn } from '@/lib/utils';
import {
  ACCENT_PRESETS,
  DEFAULT_ACCENT,
  isHexColor,
  readableOn,
  readBrandPalette,
} from '@/lib/brand-palette';
import { QueryFeedback } from '@/components/common/QueryFeedback';
import { SectionCard } from '@/components/common/SectionCard';
import { BrandMark } from '@/components/layout/BrandMark';

function sameHex(a: string | null | undefined, b: string | null | undefined): boolean {
  if (!a || !b) return false;
  return a.toLowerCase() === b.toLowerCase();
}

/** 通知 use-branding 重绘主题色:带 hex 为预览,不带则回到服务器/缓存值。 */
function dispatchPalette(hex: string | null) {
  window.dispatchEvent(
    hex ? new CustomEvent('palette:changed', { detail: hex }) : new CustomEvent('palette:changed'),
  );
}

export function AppearancePanel() {
  return (
    <div className="flex flex-col gap-4 sm:gap-5">
      <ThemeModeCard />
      <AccentCard />
      <BrandingCard />
    </div>
  );
}

/* ============================== 主题模式 ============================== */

type ThemeMode = 'light' | 'dark' | 'system';

const THEME_OPTIONS: { value: ThemeMode; label: string; Icon: typeof Sun }[] = [
  { value: 'light', label: '浅色', Icon: Sun },
  { value: 'dark', label: '深色', Icon: Moon },
  { value: 'system', label: '跟随系统', Icon: Monitor },
];

/** 预览色板是主题本身的示意图,固定取值;强调色跟随当前主题色。 */
const PREVIEW_PALETTE = {
  light: { bg: '#f4f5f9', side: '#fbfbfe', card: '#ffffff', line: '#e4e7ef', ink: '#c9cedb' },
  dark: { bg: '#0a0c13', side: '#0d1018', card: '#161a26', line: '#232838', ink: '#3a4157' },
} as const;

function MiniWindow({ tone, style }: { tone: 'light' | 'dark'; style?: CSSProperties }) {
  const c = PREVIEW_PALETTE[tone];
  return (
    <span className="absolute inset-0 flex" style={{ background: c.bg, ...style }} aria-hidden>
      <span className="flex w-[26%] flex-col gap-[7%] p-[6%]" style={{ background: c.side, borderRight: `1px solid ${c.line}` }}>
        <span className="h-[9%] w-full rounded-full bg-primary" />
        <span className="h-[7%] w-4/5 rounded-full" style={{ background: c.ink }} />
        <span className="h-[7%] w-3/5 rounded-full" style={{ background: c.ink }} />
        <span className="h-[7%] w-4/5 rounded-full" style={{ background: c.ink }} />
      </span>
      <span className="flex flex-1 flex-col gap-[7%] p-[7%]">
        <span className="h-[10%] w-1/2 rounded-full" style={{ background: c.ink }} />
        <span className="flex flex-1 gap-[7%]">
          <span className="flex-1 rounded-[5px] p-[8%]" style={{ background: c.card, border: `1px solid ${c.line}` }}>
            <span className="block h-1/4 w-3/4 rounded-full bg-primary/80" />
          </span>
          <span className="flex-1 rounded-[5px]" style={{ background: c.card, border: `1px solid ${c.line}` }} />
        </span>
      </span>
    </span>
  );
}

function ThemePreview({ mode }: { mode: ThemeMode }) {
  return (
    <span className="relative block aspect-[16/10] w-full overflow-hidden rounded-[10px] ring-1 ring-border">
      {mode === 'system' ? (
        <>
          <MiniWindow tone="light" />
          <MiniWindow tone="dark" style={{ clipPath: 'polygon(58% 0, 100% 0, 100% 100%, 42% 100%)' }} />
        </>
      ) : (
        <MiniWindow tone={mode} />
      )}
    </span>
  );
}

function ThemeModeCard() {
  const { theme, setTheme, resolvedTheme } = useTheme();
  const value: ThemeMode = theme === 'light' || theme === 'dark' ? theme : 'system';
  return (
    <SectionCard
      title="主题模式"
      icon={SunMoon}
      description="选择界面的明暗风格，只对当前浏览器生效。"
    >
      <RadioGroupPrimitive.Root
        value={value}
        onValueChange={(next) => setTheme(next)}
        aria-label="主题模式"
        className="grid grid-cols-3 gap-2.5 sm:gap-4"
      >
        {THEME_OPTIONS.map(({ value: option, label, Icon }) => (
          <RadioGroupPrimitive.Item
            key={option}
            value={option}
            className="group flex min-w-0 flex-col gap-2.5 rounded-2xl border border-border bg-card p-1.5 text-left shadow-xs transition-[border-color,box-shadow] duration-200 hover:border-hairline-strong focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/70 focus-visible:ring-offset-2 focus-visible:ring-offset-background data-[state=checked]:border-primary data-[state=checked]:shadow-[0_0_0_3px_color-mix(in_oklab,var(--primary)_18%,transparent)] sm:p-2"
          >
            <ThemePreview mode={option} />
            <span className="flex min-w-0 items-center gap-2 px-1 pb-1">
              <Icon
                className="hidden size-4 shrink-0 text-muted-foreground transition-colors group-data-[state=checked]:text-primary sm:block"
                aria-hidden
              />
              <span className="min-w-0 truncate text-[13px] font-medium text-foreground">{label}</span>
              <span
                aria-hidden
                className="ml-auto grid size-[18px] shrink-0 place-items-center rounded-full border border-hairline-strong bg-card text-primary-foreground transition-colors group-data-[state=checked]:border-primary group-data-[state=checked]:bg-primary"
              >
                <Check className="size-3 opacity-0 group-data-[state=checked]:opacity-100" strokeWidth={3} />
              </span>
            </span>
          </RadioGroupPrimitive.Item>
        ))}
      </RadioGroupPrimitive.Root>
      {value === 'system' && resolvedTheme ? (
        <p className="mt-3 text-[13px] text-muted-foreground">
          系统当前为{resolvedTheme === 'dark' ? '深色' : '浅色'}模式，切换系统设置后会自动跟随。
        </p>
      ) : null}
    </SectionCard>
  );
}

/* ============================== 主题色 ============================== */

function AccentSwatch({
  name,
  hex,
  selected,
  pending,
  disabled,
  onSelect,
}: {
  name: string;
  hex: string;
  selected: boolean;
  pending: boolean;
  disabled: boolean;
  onSelect: () => void;
}) {
  const ink = readableOn(hex);
  return (
    <button
      type="button"
      onClick={onSelect}
      aria-pressed={selected}
      aria-disabled={disabled || undefined}
      aria-label={`${name} ${hex.toUpperCase()}`}
      title={`${name} ${hex.toUpperCase()}`}
      className={cn(
        'group flex min-h-[4.75rem] min-w-0 flex-col items-center justify-center gap-2 rounded-xl px-1 py-2.5 transition-colors hover:bg-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/70',
        disabled && 'cursor-not-allowed opacity-60 hover:bg-transparent',
      )}
    >
      <span
        className="relative grid size-9 place-items-center rounded-full ring-1 ring-black/10 transition-transform duration-200 group-hover:scale-105"
        style={{
          background: hex,
          boxShadow: selected ? `0 0 0 2px var(--card), 0 0 0 4px ${hex}` : 'var(--elev-xs)',
        }}
      >
        {pending ? (
          <Loader2 className="size-4 animate-spin" style={{ color: ink }} aria-hidden />
        ) : selected ? (
          <Check className="size-4" strokeWidth={3} style={{ color: ink }} aria-hidden />
        ) : null}
      </span>
      <span className={cn('text-xs', selected ? 'font-semibold text-foreground' : 'text-muted-foreground')}>
        {name}
      </span>
    </button>
  );
}

/** 仅作示意的控件样本,不可交互。 */
function AccentSample() {
  return (
    <div aria-hidden className="pointer-events-none select-none rounded-xl border border-dashed border-border bg-surface-2/60 p-3.5">
      <p className="mb-2.5 text-xs text-muted-foreground">效果预览</p>
      <div className="flex flex-wrap items-center gap-2.5">
        <span className={buttonVariants({ size: 'sm' })}>主要操作</span>
        <span className={buttonVariants({ size: 'sm', variant: 'soft' })}>次要操作</span>
        <span className="inline-flex h-6 items-center rounded-full bg-primary/10 px-2.5 text-xs font-medium text-primary">
          已选中
        </span>
        <span className="text-[13px] font-medium text-primary underline underline-offset-4">链接文字</span>
        <span className="relative h-2 w-20 overflow-hidden rounded-full bg-muted">
          <span className="absolute inset-y-0 left-0 w-2/3 rounded-full bg-primary" />
        </span>
      </div>
    </div>
  );
}

function AccentCard() {
  const { data: remote, isPending: loading, isError, error, refetch, isFetching } = useAppearance();
  const update = useUpdateAppearance();

  const serverAccent = remote && isHexColor(remote.accent_color) ? remote.accent_color.toLowerCase() : null;
  const cachedAccent = serverAccent ? null : readBrandPalette()?.toLowerCase() ?? null;
  const effective = serverAccent ?? cachedAccent ?? DEFAULT_ACCENT;
  const source: 'server' | 'cache' | 'default' = serverAccent ? 'server' : cachedAccent ? 'cache' : 'default';

  // 自定义取色草稿;null 表示跟随当前生效色。
  const [draft, setDraft] = useState<string | null>(null);
  const shown = draft ?? effective;
  const draftDirty = draft !== null && !sameHex(draft, effective);
  const saving = update.isPending;
  const canSave = !!remote && !saving;
  const effectivePreset = ACCENT_PRESETS.find((p) => sameHex(p.hex, effective));

  // 预览按帧合并:拖动取色器时每帧最多重绘一次全站主题色。
  const frame = useRef<number | null>(null);
  const queued = useRef<string | null>(null);
  // 是否存在「没有任何保存流程会收尾」的预览;离开页面时据此撤回。
  const loosePreview = useRef(false);
  const preview = useCallback((hex: string | null) => {
    queued.current = hex;
    if (frame.current !== null) return;
    frame.current = window.requestAnimationFrame(() => {
      frame.current = null;
      dispatchPalette(queued.current);
    });
  }, []);

  useEffect(
    () => () => {
      if (frame.current !== null) window.cancelAnimationFrame(frame.current);
      if (loosePreviewRef(loosePreview)) dispatchPalette(null);
    },
    [],
  );

  async function persist(hex: string) {
    if (!remote || saving) return;
    const value = hex.toLowerCase();
    setDraft(value);
    preview(value);
    loosePreview.current = false;
    try {
      await update.mutateAsync({ ...remote, accent_color: value });
    } catch {
      // useUpdateAppearance 已提示错误;撤回预览,回到服务器当前值。
      preview(null);
    } finally {
      setDraft(null);
    }
  }

  function changeCustom(hex: string) {
    if (!isHexColor(hex)) {
      setDraft(hex);
      return;
    }
    const value = hex.toLowerCase();
    setDraft(value);
    loosePreview.current = !sameHex(value, effective);
    preview(value);
  }

  function revertCustom() {
    setDraft(null);
    loosePreview.current = false;
    preview(null);
  }

  return (
    <SectionCard
      title="主题色"
      icon={Palette}
      description="用于按钮、链接、选中态与装饰；成功、失败等状态颜色不受影响。保存在服务器，所有设备一致。"
      actions={
        <Button
          variant="ghost"
          size="sm"
          onClick={() => void persist(DEFAULT_ACCENT)}
          disabled={!canSave || (sameHex(effective, DEFAULT_ACCENT) && source === 'server')}
        >
          <RotateCcw aria-hidden />
          恢复默认
        </Button>
      }
    >
      {isError ? (
        <QueryFeedback
          className="mb-4"
          error={error}
          hasData={!!remote}
          onRetry={() => refetch()}
          fetching={isFetching}
        />
      ) : null}
      <div className="grid gap-5 md:grid-cols-[minmax(0,1fr)_minmax(0,16.5rem)] md:gap-6">
        <div className="flex min-w-0 flex-col gap-4">
          <div>
            <p className="mb-1.5 text-[13px] font-medium text-foreground">预设颜色</p>
            <div role="group" aria-label="预设主题色" className="-mx-1 grid grid-cols-4 gap-1">
              {ACCENT_PRESETS.map((preset) => (
                <AccentSwatch
                  key={preset.hex}
                  name={preset.name}
                  hex={preset.hex}
                  selected={sameHex(shown, preset.hex)}
                  pending={saving && sameHex(draft, preset.hex)}
                  disabled={!remote}
                  onSelect={() => void persist(preset.hex)}
                />
              ))}
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-3 rounded-xl border border-border px-3.5 py-3">
            <span
              className="size-10 shrink-0 rounded-[10px] ring-1 ring-black/10"
              style={{ background: effective }}
              aria-hidden
            />
            <div className="min-w-0 flex-1">
              <p className="text-[13px] font-medium text-foreground">
                当前主题色 · {effectivePreset?.name ?? '自定义'}
              </p>
              <p className="mt-0.5 text-xs text-muted-foreground">
                <span className="font-mono uppercase">{effective}</span>
                <span className="mx-1.5" aria-hidden>
                  ·
                </span>
                {loading
                  ? '正在读取服务器设置'
                  : source === 'server'
                    ? '已保存到服务器'
                    : source === 'cache'
                      ? '仅保存在本机浏览器'
                      : '内置默认'}
              </p>
            </div>
            {source === 'cache' && remote ? (
              <Button variant="soft" size="sm" onClick={() => void persist(effective)} disabled={!canSave}>
                <Save aria-hidden />
                保存到服务器
              </Button>
            ) : null}
          </div>

          <AccentSample />
        </div>

        <div className="panel-muted min-w-0 p-4">
          <p className="text-[13px] font-medium text-foreground">自定义颜色</p>
          <p className="mt-0.5 text-xs text-muted-foreground">拖动取色时全站即时预览，点「应用」后保存。</p>
          <HexColorPicker
            color={isHexColor(shown) ? shown : effective}
            onChange={changeCustom}
            className="mt-3"
            style={{ width: '100%', height: 168 }}
          />
          <div className="mt-3 flex items-center gap-2">
            <span
              className="size-10 shrink-0 rounded-[10px] ring-1 ring-black/10"
              style={{ background: isHexColor(shown) ? shown : effective }}
              aria-hidden
            />
            <HexColorInput
              color={isHexColor(shown) ? shown : effective}
              onChange={changeCustom}
              prefixed
              aria-label="自定义颜色值"
              className="flex h-10 w-full min-w-0 rounded-[10px] border border-input bg-card px-3 font-mono text-sm uppercase text-foreground shadow-xs transition-[border-color,box-shadow] duration-150 hover:border-hairline-strong focus-visible:border-primary/60 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-primary/15 focus-visible:ring-offset-0"
            />
          </div>
          <div className="mt-3 flex gap-2">
            <Button
              className="flex-1"
              onClick={() => draft && void persist(draft)}
              disabled={!draftDirty || !canSave || !isHexColor(draft)}
            >
              {saving && draftDirty ? <Loader2 className="animate-spin" aria-hidden /> : <Check aria-hidden />}
              应用
            </Button>
            <Button variant="outline" onClick={revertCustom} disabled={!draftDirty || saving}>
              <Undo2 aria-hidden />
              撤销
            </Button>
          </div>
          {draftDirty ? (
            <p className="mt-2.5 text-xs text-muted-foreground">
              正在预览 <span className="font-mono uppercase text-foreground">{draft}</span>，尚未保存。
            </p>
          ) : null}
        </div>
      </div>
    </SectionCard>
  );
}

/** 在 effect 清理函数里读取 ref 的最新值。 */
function loosePreviewRef(ref: { current: boolean }): boolean {
  return ref.current;
}

/* ============================== 品牌与背景 ============================== */

const BLEND_MODE_OPTIONS: { value: string; label: string }[] = [
  { value: 'normal', label: '默认 (Normal)' },
  { value: 'multiply', label: '正片叠底 (Multiply)' },
  { value: 'screen', label: '滤色 (Screen)' },
  { value: 'overlay', label: '叠加 (Overlay)' },
  { value: 'darken', label: '变暗 (Darken)' },
  { value: 'lighten', label: '变亮 (Lighten)' },
  { value: 'soft-light', label: '柔光 (Soft Light)' },
  { value: 'hard-light', label: '强光 (Hard Light)' },
];

// 🟢 LOW · code-review #14 修一并:dirty 比较用 deepEqual 思路代替 JSON.stringify
// 浮点 slider step 0.05 累积误差 (0.3000000004) 会误报 dirty。
// 主题色由「主题色」卡片独立保存,不参与这里的比较。
function appearanceEqual(a: AppearanceData, b: AppearanceData): boolean {
  if (a.site_title !== b.site_title) return false;
  if (a.site_subtitle !== b.site_subtitle) return false;
  if (a.sidebar_logo_text !== b.sidebar_logo_text) return false;
  if (a.logo_image_data_url !== b.logo_image_data_url) return false;
  if (a.background_image_data_url !== b.background_image_data_url) return false;
  if (a.background_blend_mode !== b.background_blend_mode) return false;
  // 数值字段用 abs diff 防浮点累积
  if (Math.abs(a.background_blur - b.background_blur) > 0.5) return false;
  if (Math.abs(a.background_opacity - b.background_opacity) > 0.005) return false;
  return true;
}

function SubHeading({ title, description }: { title: string; description?: string }) {
  return (
    <div className="mb-4">
      <h3 className="text-sm font-semibold text-foreground">{title}</h3>
      {description ? <p className="mt-0.5 text-[13px] text-muted-foreground">{description}</p> : null}
    </div>
  );
}

function FieldHint({ children }: { children: string }) {
  return <p className="mt-1.5 text-xs text-muted-foreground">{children}</p>;
}

function BrandingCard() {
  const { data: remote, isLoading, isError, error, refetch } = useAppearance();
  const update = useUpdateAppearance();

  // 本地编辑态(用户改后还没保存的草稿)
  const [draft, setDraft] = useState<AppearanceData>(DEFAULT_APPEARANCE);
  const [logoUploading, setLogoUploading] = useState(false);
  const [bgUploading, setBgUploading] = useState(false);

  // 🔴 HIGH · code-review #1:dirty 守卫防止 remote 更新覆盖用户未保存改动
  // 之前 `if (remote) setDraft(remote)`,任何 remote 引用变化(setQueryData /
  // refetch / 其他 component 触发 mutation 后 cache 更新)都会冲掉 draft,
  // 用户已上传的几 MB 图 + 输入瞬间丢失。
  // 用 ref 哨兵只在首次 mount + remote 到达时同步。
  const remoteInitedRef = useRef(false);
  useEffect(() => {
    if (remote && !remoteInitedRef.current) {
      setDraft(remote);
      remoteInitedRef.current = true;
    }
  }, [remote]);

  const logoFileRef = useRef<HTMLInputElement | null>(null);
  const bgFileRef = useRef<HTMLInputElement | null>(null);

  async function handleLogoPick(e: ChangeEvent<HTMLInputElement>) {
    const f = e.target.files?.[0];
    e.target.value = ''; // 允许重选同一文件
    if (!f) return;
    setLogoUploading(true);
    try {
      const dataUrl = await fileToDataUrl(f, 1 * 1024 * 1024); // logo 上限 1 MB
      setDraft((d) => ({ ...d, logo_image_data_url: dataUrl }));
      toast.success(`Logo 已加载(${(f.size / 1024).toFixed(0)} KB),记得点保存`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '加载失败');
    } finally {
      setLogoUploading(false);
    }
  }

  async function handleBgPick(e: ChangeEvent<HTMLInputElement>) {
    const f = e.target.files?.[0];
    e.target.value = '';
    if (!f) return;
    setBgUploading(true);
    try {
      const dataUrl = await fileToDataUrl(f, 2 * 1024 * 1024); // 背景图 2 MB
      setDraft((d) => ({ ...d, background_image_data_url: dataUrl }));
      toast.success(`背景图已加载(${(f.size / 1024).toFixed(0)} KB),记得点保存`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '加载失败');
    } finally {
      setBgUploading(false);
    }
  }

  function clearLogo() {
    setDraft((d) => ({ ...d, logo_image_data_url: '' }));
  }
  function clearBackground() {
    setDraft((d) => ({ ...d, background_image_data_url: '' }));
  }

  // 主题色由「主题色」卡片独立保存:这里永远带上服务器最新值,不用草稿里的旧值覆盖。
  const latestAccent = remote?.accent_color ?? draft.accent_color;

  function handleSave() {
    update.mutate({ ...draft, accent_color: latestAccent });
  }

  // 🟡 MED · code-review #10:加 AlertDialog 二确,防止误点清空用户几 MB 数据
  const [resetConfirmOpen, setResetConfirmOpen] = useState(false);

  function handleReset() {
    setResetConfirmOpen(true);
  }

  function confirmReset() {
    const next = { ...DEFAULT_APPEARANCE, accent_color: latestAccent };
    setDraft(next);
    update.mutate(next);
    setResetConfirmOpen(false);
  }

  const dirty = !!remote && !appearanceEqual(draft, remote);
  const hasBackground = !!draft.background_image_data_url;

  return (
    <SectionCard
      title="品牌与背景"
      icon={Sparkles}
      description="网站标题、侧栏 Logo 与全局背景图。图片以内联方式保存（Logo 小于 1 MB，背景图小于 2 MB）。"
      actions={dirty ? <Badge variant="warning">未保存</Badge> : null}
    >
      {isError && (
        <QueryFeedback
          className="mb-4"
          error={error}
          hasData={!!remote}
          onRetry={() => refetch()}
        />
      )}
      {isError && !remote ? null : isLoading ? (
        <div className="grid gap-4 md:grid-cols-2" aria-busy="true" aria-label="正在加载外观设置">
          <Skeleton className="h-10 w-full" />
          <Skeleton className="h-10 w-full" />
          <Skeleton className="h-24 w-full md:col-span-2" />
        </div>
      ) : (
        <div className="flex flex-col gap-7">
          {/* 品牌标识 */}
          <section aria-label="品牌标识">
            <SubHeading title="品牌标识" description="显示在浏览器标签页与侧栏顶部。" />
            <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_15rem]">
              <div className="grid gap-4 sm:grid-cols-2">
                <div>
                  <Label htmlFor="appearance-title">网站标题</Label>
                  <Input
                    id="appearance-title"
                    className="mt-1.5"
                    value={draft.site_title}
                    onChange={(e) => setDraft((d) => ({ ...d, site_title: e.target.value }))}
                    placeholder="签到管家"
                    maxLength={128}
                  />
                  <FieldHint>浏览器标签页与侧栏品牌名</FieldHint>
                </div>
                <div>
                  <Label htmlFor="appearance-subtitle">副标题</Label>
                  <Input
                    id="appearance-subtitle"
                    className="mt-1.5"
                    value={draft.site_subtitle}
                    onChange={(e) => setDraft((d) => ({ ...d, site_subtitle: e.target.value }))}
                    placeholder="例如 v0.1.0 / Beta"
                    maxLength={128}
                  />
                  <FieldHint>侧栏品牌名下方的小字，可留空</FieldHint>
                </div>
                <div>
                  <Label htmlFor="appearance-logo-text">Logo 文本</Label>
                  <Input
                    id="appearance-logo-text"
                    className="mt-1.5 max-w-28 text-center font-semibold"
                    value={draft.sidebar_logo_text}
                    onChange={(e) => setDraft((d) => ({ ...d, sidebar_logo_text: e.target.value }))}
                    placeholder="签"
                    maxLength={8}
                  />
                  <FieldHint>没有 Logo 图片时显示，建议 1–2 个字</FieldHint>
                </div>
                <div>
                  <Label>Logo 图片</Label>
                  <div className="mt-1.5 flex items-center gap-3">
                    <div className="grid size-12 shrink-0 place-items-center overflow-hidden rounded-xl border border-border bg-muted">
                      {draft.logo_image_data_url ? (
                        <img src={draft.logo_image_data_url} alt="Logo 预览" className="size-full object-cover" />
                      ) : (
                        <ImageIcon className="size-5 text-muted-foreground" aria-hidden />
                      )}
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <input
                        ref={logoFileRef}
                        type="file"
                        accept="image/*"
                        className="hidden"
                        onChange={handleLogoPick}
                      />
                      <Button
                        type="button"
                        variant="outline"
                        onClick={() => logoFileRef.current?.click()}
                        disabled={logoUploading}
                      >
                        {logoUploading ? <Loader2 className="animate-spin" aria-hidden /> : <Upload aria-hidden />}
                        {draft.logo_image_data_url ? '更换' : '上传'}
                      </Button>
                      {draft.logo_image_data_url ? (
                        <Button
                          type="button"
                          variant="ghost"
                          className="text-danger hover:bg-danger/10 hover:text-danger"
                          onClick={clearLogo}
                        >
                          <Trash2 aria-hidden />
                          清除
                        </Button>
                      ) : null}
                    </div>
                  </div>
                  <FieldHint>可选，设置后覆盖 Logo 文本</FieldHint>
                </div>
              </div>

              {/* 侧栏品牌预览 */}
              <div className="self-start rounded-2xl border border-border bg-sidebar p-3">
                <p className="mb-2.5 px-1 text-xs text-muted-foreground">侧栏预览</p>
                <div className="flex min-w-0 items-center gap-3 rounded-xl bg-card px-2.5 py-2 shadow-xs">
                  <BrandMark appearance={draft} />
                  <div className="min-w-0">
                    <p className="app-brand-title truncate">{draft.site_title || '签到管家'}</p>
                    {draft.site_subtitle ? (
                      <p className="app-brand-subtitle truncate">{draft.site_subtitle}</p>
                    ) : null}
                  </div>
                </div>
              </div>
            </div>
          </section>

          <div className="h-px bg-border" aria-hidden />

          {/* 背景 */}
          <section aria-label="全局背景">
            <SubHeading title="全局背景" description="一键套用内置背景，或上传自己的图片。" />
            <div role="group" aria-label="内置背景" className="grid grid-cols-4 gap-x-2.5 gap-y-3 sm:grid-cols-7">
              {BACKGROUND_PRESETS.map((p) => {
                const selected = draft.background_image_data_url === p.dataUrl;
                return (
                  <button
                    key={p.id}
                    type="button"
                    onClick={() => setDraft((d) => ({ ...d, background_image_data_url: p.dataUrl }))}
                    aria-pressed={selected}
                    title={p.name}
                    className="group flex min-w-0 flex-col gap-1.5 rounded-xl text-left focus-visible:outline-none"
                  >
                    <span
                      className={cn(
                        'relative block aspect-[4/3] w-full overflow-hidden rounded-xl ring-1 ring-black/10 transition-[box-shadow,transform] duration-200 group-hover:-translate-y-0.5 group-focus-visible:ring-2 group-focus-visible:ring-ring',
                        selected && 'ring-2 ring-primary ring-offset-2 ring-offset-card',
                      )}
                      style={{ background: p.thumb }}
                    >
                      {selected ? (
                        <span className="absolute right-1.5 top-1.5 grid size-5 place-items-center rounded-full bg-primary text-primary-foreground shadow-sm">
                          <Check className="size-3" strokeWidth={3} aria-hidden />
                        </span>
                      ) : null}
                    </span>
                    <span
                      className={cn(
                        'truncate px-0.5 text-xs',
                        selected ? 'font-medium text-foreground' : 'text-muted-foreground',
                      )}
                    >
                      {p.name}
                    </span>
                  </button>
                );
              })}
            </div>

            <div className="mt-6 grid gap-6 lg:grid-cols-2">
              <div>
                <Label>自定义背景图</Label>
                <div className="mt-1.5 flex items-center gap-3">
                  <div className="grid h-[4.5rem] w-28 shrink-0 place-items-center overflow-hidden rounded-xl border border-border bg-muted">
                    {draft.background_image_data_url ? (
                      <img src={draft.background_image_data_url} alt="背景预览" className="size-full object-cover" />
                    ) : (
                      <ImagePlus className="size-5 text-muted-foreground" aria-hidden />
                    )}
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <input
                      ref={bgFileRef}
                      type="file"
                      accept="image/*"
                      className="hidden"
                      onChange={handleBgPick}
                    />
                    <Button
                      type="button"
                      variant="outline"
                      onClick={() => bgFileRef.current?.click()}
                      disabled={bgUploading}
                    >
                      {bgUploading ? <Loader2 className="animate-spin" aria-hidden /> : <Upload aria-hidden />}
                      {draft.background_image_data_url ? '更换' : '上传'}
                    </Button>
                    {draft.background_image_data_url ? (
                      <Button
                        type="button"
                        variant="ghost"
                        className="text-danger hover:bg-danger/10 hover:text-danger"
                        onClick={clearBackground}
                      >
                        <Trash2 aria-hidden />
                        清除
                      </Button>
                    ) : null}
                  </div>
                </div>
                <FieldHint>支持常见图片格式，大小不超过 2 MB</FieldHint>
              </div>

              {/* 背景图调节(只在有背景图时显示) */}
              {hasBackground ? (
                <div className="flex flex-col gap-5">
                  <div>
                    <div className="flex items-center justify-between">
                      <Label>透明度（图片可见度）</Label>
                      <span className="num text-xs font-medium text-muted-foreground">
                        {Math.round(draft.background_opacity * 100)}%
                      </span>
                    </div>
                    <Slider
                      className="mt-3"
                      aria-label="背景透明度"
                      value={[draft.background_opacity]}
                      min={0}
                      max={1}
                      step={0.05}
                      onValueChange={(v) => setDraft((d) => ({ ...d, background_opacity: v[0] ?? 0.3 }))}
                    />
                    <FieldHint>0% = 全黑遮罩(看不见图);100% = 完全可见(无遮罩)</FieldHint>
                  </div>
                  <div>
                    <div className="flex items-center justify-between">
                      <Label>模糊度</Label>
                      <span className="num text-xs font-medium text-muted-foreground">{draft.background_blur} px</span>
                    </div>
                    <Slider
                      className="mt-3"
                      aria-label="背景模糊度"
                      value={[draft.background_blur]}
                      min={0}
                      max={40}
                      step={1}
                      onValueChange={(v) => setDraft((d) => ({ ...d, background_blur: v[0] ?? 0 }))}
                    />
                    <FieldHint>0 = 不模糊;高斯模糊增强后内容可读性</FieldHint>
                  </div>
                  <div>
                    <Label htmlFor="appearance-blend">混合模式</Label>
                    <Select
                      value={draft.background_blend_mode}
                      onValueChange={(v) => setDraft((d) => ({ ...d, background_blend_mode: v }))}
                    >
                      <SelectTrigger id="appearance-blend" className="mt-1.5">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent className="max-h-[260px]">
                        {BLEND_MODE_OPTIONS.map((o) => (
                          <SelectItem key={o.value} value={o.value}>
                            {o.label}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                </div>
              ) : (
                <div className="grid place-items-center rounded-xl border border-dashed border-border bg-surface-2/60 px-4 py-6 text-center text-[13px] text-muted-foreground">
                  选择或上传背景图后，可调节透明度、模糊与混合模式
                </div>
              )}
            </div>
          </section>
        </div>
      )}

      {/* 保存 */}
      <div className="mt-7 flex flex-col-reverse gap-3 border-t border-border pt-4 sm:flex-row sm:items-center sm:justify-between">
        {dirty ? (
          <p className="flex items-center gap-1.5 text-[13px] text-warning">
            <TriangleAlert className="size-4 shrink-0" aria-hidden />
            有未保存改动，点保存才生效
          </p>
        ) : (
          <p className="text-[13px] text-muted-foreground">设置对全站生效</p>
        )}
        <Button onClick={handleSave} disabled={!dirty || update.isPending} className="w-full sm:w-auto">
          {update.isPending ? <Loader2 className="animate-spin" aria-hidden /> : <Save aria-hidden />}
          保存外观设置
        </Button>
      </div>

      {/* 危险操作 */}
      <div className="mt-5 flex flex-col gap-3 rounded-xl border border-danger/25 bg-danger/[0.04] p-4 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex min-w-0 items-start gap-3">
          <span className="grid size-8 shrink-0 place-items-center rounded-lg bg-danger/12 text-danger">
            <TriangleAlert className="size-4" aria-hidden />
          </span>
          <div className="min-w-0">
            <p className="text-[13px] font-semibold text-foreground">危险操作 · 恢复默认外观</p>
            <p className="mt-0.5 text-xs leading-5 text-muted-foreground">
              清空网站标题、Logo 与背景图设置，已上传的图片无法找回。主题色不受影响。
            </p>
          </div>
        </div>
        <Button
          variant="outline"
          className="shrink-0 border-danger/35 text-danger hover:border-danger/50 hover:bg-danger/10 hover:text-danger"
          onClick={handleReset}
          disabled={update.isPending || !remote}
        >
          <RotateCcw aria-hidden />
          恢复默认外观
        </Button>
      </div>

      {/* 🟡 MED · code-review #10:Reset 二确,防止误点丢用户几 MB 图 */}
      <AlertDialog open={resetConfirmOpen} onOpenChange={(o) => !o && setResetConfirmOpen(false)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle className="flex items-center gap-2">
              <TriangleAlert className="size-5 text-danger" aria-hidden />
              确认恢复外观默认?
            </AlertDialogTitle>
            <AlertDialogDescription>
              将清空当前所有外观设置(网站标题、Logo 文本、Logo 图、背景图、
              透明度/模糊/混合模式),恢复到系统默认值，主题色保持不变。
              <strong className="ml-1 text-danger">
                已上传的 Logo / 背景图(可能几 MB)会立即丢失,无法恢复
              </strong>
              。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={update.isPending}>取消</AlertDialogCancel>
            <AlertDialogAction
              className="bg-danger text-danger-foreground hover:bg-danger/90"
              disabled={update.isPending}
              onClick={(e) => {
                e.preventDefault();
                confirmReset();
              }}
            >
              {update.isPending ? <Loader2 className="animate-spin" aria-hidden /> : <RotateCcw aria-hidden />}
              确认恢复
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </SectionCard>
  );
}
