/**
 * /setup — 首次安装向导
 *
 * 视觉:与登录页一致的表单卡片(Aurora)。
 * 只有明确确认 needs_setup=true 后才允许创建管理员。
 * 关键提示:数据库备份不包含主密钥,需按实际部署配置另行备份。
 * 字段:username / password / display_name(可选) / "我已了解" checkbox(必勾才能提交)。
 *
 * 行为:
 *   - useSetupStatus:needs_setup=false → 立即 redirect /login(防 setup 重复触发)
 *   - useSetup 成功 → 后端自动登录返回 user → setUser → navigate /dashboard
 */
import { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router';
import { useForm } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';
import { z } from 'zod';
import {
  Loader2,
  AlertCircle,
  KeyRound,
  CheckCircle2,
  RefreshCw,
} from 'lucide-react';
import { toast } from 'sonner';

import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Checkbox } from '@/components/ui/checkbox';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import {
  Form,
  FormControl,
  FormField,
  FormItem,
  FormLabel,
  FormMessage,
} from '@/components/ui/form';
import { useSetup, useSetupStatus, meToAuthUser } from '@/api/hooks/auth';
import { useAuthStore } from '@/stores/auth.store';
import { formatError } from '@/lib/error';
import { cn } from '@/lib/utils';

const setupSchema = z
  .object({
    username: z
      .string()
      .min(3, { message: '用户名至少 3 个字符' })
      .max(64, { message: '用户名过长' })
      .regex(/^[A-Za-z0-9_.-]+$/, {
        message: '只允许字母、数字、下划线、点、横线',
      }),
    password: z
      .string()
      .min(8, { message: '密码至少 8 个字符' })
      .max(256, { message: '密码过长' }),
    confirmPassword: z.string(),
    displayName: z
      .string()
      .max(64, { message: '显示名过长' })
      .optional()
      .or(z.literal('')),
    acknowledged: z.literal(true, {
      errorMap: () => ({ message: '请先勾选确认' }),
    }),
  })
  .refine((data) => data.password === data.confirmPassword, {
    message: '两次密码不一致',
    path: ['confirmPassword'],
  });

type SetupForm = z.infer<typeof setupSchema>;

/** 密码强度粗评:返回 0..4(0 弱 → 4 强) */
function gradePassword(pw: string): number {
  if (!pw) return 0;
  let s = 0;
  if (pw.length >= 8) s += 1;
  if (pw.length >= 12) s += 1;
  if (/[A-Z]/.test(pw) && /[a-z]/.test(pw)) s += 1;
  if (/\d/.test(pw)) s += 1;
  if (/[^A-Za-z0-9]/.test(pw)) s += 1;
  return Math.min(s, 4);
}

const STRENGTH_LABELS = ['', '太弱', '一般', '良好', '强'];
const STRENGTH_COLORS = [
  'bg-muted',
  'bg-danger',
  'bg-warning',
  'bg-info',
  'bg-success',
];

export function SetupPage() {
  const navigate = useNavigate();
  const [formError, setFormError] = useState<string | null>(null);

  // 已经初始化过 → 不该在 setup 页;静默跳 /login
  const {
    data: setupStatus,
    isLoading: statusLoading,
    isError: statusError,
    isFetching: statusFetching,
    refetch: retryStatus,
  } = useSetupStatus();
  useEffect(() => {
    if (setupStatus?.needs_setup === false) {
      navigate('/login', { replace: true });
    }
  }, [setupStatus, navigate]);

  const { mutateAsync: setup, isPending } = useSetup();
  const setUser = useAuthStore((s) => s.setUser);

  const form = useForm<SetupForm>({
    resolver: zodResolver(setupSchema),
    defaultValues: {
      username: 'admin',
      password: '',
      confirmPassword: '',
      displayName: '',
      acknowledged: false as unknown as true,
    },
  });

  const pwValue = form.watch('password');
  const strength = gradePassword(pwValue);
  const canSetup = setupStatus?.needs_setup === true && !statusError && !statusFetching;

  async function onSubmit(values: SetupForm) {
    if (!canSetup || isPending) return;
    setFormError(null);
    try {
      const res = await setup({
        username: values.username.trim(),
        password: values.password,
        ...(values.displayName
          ? { display_name: values.displayName.trim() }
          : {}),
      });
      setUser(meToAuthUser(res.user));
      toast.success('已创建管理员并登录');
      navigate('/dashboard', { replace: true });
    } catch (err) {
      const msg = formatError(err);
      setFormError(msg);
    }
  }

  // 初始化状态未确认时不展示可提交表单,避免请求失败后误开放创建。
  if (statusLoading || setupStatus?.needs_setup === false) {
    return (
      <section className="auth-card min-w-0" aria-busy="true">
        <p className="eyebrow">首次安装</p>
        <h1 className="mt-2 text-[28px] font-bold leading-tight">准备工作台</h1>
        <p role="status" className="mt-6 flex items-center gap-2 rounded-2xl border border-border bg-card p-5 text-sm text-muted-foreground shadow-sm">
          <Loader2 size={16} className="shrink-0 animate-spin" strokeWidth={1.75} />
          {statusLoading ? '正在检测初始化状态…' : '已完成初始化，正在前往登录…'}
        </p>
      </section>
    );
  }

  if (statusError || setupStatus?.needs_setup !== true) {
    return (
      <section className="auth-card min-w-0">
        <p className="eyebrow">首次安装</p>
        <h1 className="mt-2 text-[28px] font-bold leading-tight">暂时无法确认初始化状态</h1>
        <Alert variant="destructive" className="mt-6">
          <AlertCircle size={16} />
          <AlertDescription className="leading-6">
            尚未确认是否需要创建管理员。请检查服务连接后重试，现有账户和配置不会被更改。
          </AlertDescription>
        </Alert>
        <Button
          type="button"
          disabled={statusFetching}
          onClick={() => { void retryStatus(); }}
          size="lg"
          className="mt-6 w-full"
        >
          {statusFetching ? <Loader2 className="animate-spin" /> : <RefreshCw />}
          <span>{statusFetching ? '正在重新检测' : '重新检测状态'}</span>
        </Button>
        <Link to="/login" className="mt-6 inline-flex text-sm font-medium text-primary hover:underline">
          已有账户？前往登录
        </Link>
      </section>
    );
  }

  return (
    <section className="auth-card min-w-0">
      <header className="mb-6">
        <p className="eyebrow">首次安装</p>
        <h1 className="mt-2 text-[28px] font-bold leading-tight">创建管理员账户</h1>
        <p className="mt-2 text-sm leading-6 text-muted-foreground">
          为签到管家设置第一个账户，创建完成后将自动登录并进入工作台。
        </p>
      </header>

      <div className="rounded-3xl border border-border bg-card p-6 shadow-lg sm:p-7">
        <Alert
          role="note"
          className="mb-6 border-warning/30 bg-warning/8 [&>svg]:text-warning"
        >
          <KeyRound size={16} strokeWidth={1.75} />
          <AlertTitle className="text-sm font-semibold leading-5 text-foreground">
            妥善保管加密主密钥
          </AlertTitle>
          <AlertDescription className="text-xs leading-6 text-muted-foreground">
            主密钥用于解密保存的凭据。请按实际部署配置找到密钥文件，单独备份并离线保管。
            <strong className="font-medium text-foreground">设置中的数据库备份默认不包含主密钥。</strong>
            缺少原主密钥，备份中的加密配置也无法解密。
          </AlertDescription>
        </Alert>

        <Form {...form}>
          <form onSubmit={form.handleSubmit(onSubmit)} className="space-y-5">
            <FormField
              control={form.control}
              name="username"
              render={({ field }) => (
                <FormItem>
                  <FormLabel className="text-sm font-medium">
                    用户名
                  </FormLabel>
                  <FormControl>
                    <Input
                      autoComplete="username"
                      autoFocus
                      placeholder="admin"
                      className="h-11"
                      disabled={isPending}
                      {...field}
                    />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />

            <FormField
              control={form.control}
              name="displayName"
              render={({ field }) => (
                <FormItem>
                  <FormLabel className="text-sm font-medium">
                    显示名
                    <span className="ml-1 text-xs font-normal text-muted-foreground">
                      (可选)
                    </span>
                  </FormLabel>
                  <FormControl>
                    <Input
                      placeholder="例如:管理员"
                      className="h-11"
                      disabled={isPending}
                      {...field}
                    />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />

            <FormField
              control={form.control}
              name="password"
              render={({ field }) => (
                <FormItem>
                  <FormLabel className="text-sm font-medium">密码</FormLabel>
                  <FormControl>
                    <Input
                      type="password"
                      autoComplete="new-password"
                      placeholder="至少 8 位"
                      className="h-11"
                      disabled={isPending}
                      {...field}
                    />
                  </FormControl>
                  {/* 强度指示(4 段) */}
                  <div className="mt-2 flex items-center gap-2">
                    <div className="flex flex-1 gap-1">
                      {[1, 2, 3, 4].map((i) => (
                        <span
                          key={i}
                          className={cn(
                            'h-1.5 flex-1 rounded-full transition-colors',
                            i <= strength
                              ? STRENGTH_COLORS[strength]
                              : 'bg-muted',
                          )}
                        />
                      ))}
                    </div>
                    <span role="status" aria-live="polite" className="shrink-0 text-right text-xs text-muted-foreground">
                      {pwValue ? `密码强度：${STRENGTH_LABELS[strength] || '太弱'}` : '等待输入'}
                    </span>
                  </div>
                  <FormMessage />
                </FormItem>
              )}
            />

            <FormField
              control={form.control}
              name="confirmPassword"
              render={({ field }) => (
                <FormItem>
                  <FormLabel className="text-sm font-medium">
                    确认密码
                  </FormLabel>
                  <FormControl>
                    <Input
                      type="password"
                      autoComplete="new-password"
                      placeholder="再次输入密码"
                      className="h-11"
                      disabled={isPending}
                      {...field}
                    />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />

            <FormField
              control={form.control}
              name="acknowledged"
              render={({ field }) => (
                <FormItem className="rounded-xl border border-border bg-surface-2 p-4">
                  <div className="flex items-start gap-2">
                    <FormControl>
                      <Checkbox
                        checked={field.value === true}
                        onCheckedChange={(v) =>
                          field.onChange(v === true ? true : false)
                        }
                        disabled={isPending}
                        id="acknowledged"
                        className="mt-0.5 shrink-0"
                      />
                    </FormControl>
                    <Label
                      htmlFor="acknowledged"
                      className="min-w-0 cursor-pointer text-xs font-normal leading-6 text-foreground"
                    >
                      我已了解：丢失主密钥会导致加密配置无法解密，泄露主密钥会危及凭据安全。
                      创建后，我会单独备份并妥善保管主密钥。
                    </Label>
                  </div>
                  <FormMessage className="mt-1.5" />
                </FormItem>
              )}
            />

            {formError ? (
              <Alert variant="destructive" className="py-3">
                <AlertCircle size={14} strokeWidth={1.75} />
                <AlertDescription className="break-words text-xs">
                  {formError}
                </AlertDescription>
              </Alert>
            ) : null}

            <Button
              type="submit"
              size="lg"
              disabled={isPending || !canSetup}
              className="w-full"
            >
              {isPending ? (
                <>
                  <Loader2 size={16} strokeWidth={1.75} className="animate-spin" />
                  <span>创建中…</span>
                </>
              ) : (
                <>
                  <CheckCircle2 size={16} strokeWidth={1.75} />
                  <span>创建管理员</span>
                </>
              )}
            </Button>
          </form>
        </Form>

      </div>
      <div className="mt-6 flex flex-wrap items-center justify-between gap-3 text-xs text-muted-foreground">
        <span>账户信息仅保存在你的服务器</span>
        <Link to="/login" className="font-medium text-primary hover:underline">
          已有账户，去登录
        </Link>
      </div>
    </section>
  );
}

export default SetupPage;
