import { useEffect, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router';
import { useForm } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';
import { z } from 'zod';
import {
  AlertCircle,
  ArrowRight,
  Eye,
  EyeOff,
  KeyRound,
  Loader2,
  LockKeyhole,
  UserRound,
} from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Alert, AlertDescription } from '@/components/ui/alert';
import {
  Form,
  FormControl,
  FormField,
  FormItem,
  FormLabel,
  FormMessage,
} from '@/components/ui/form';
import { useLogin, useSetupStatus, meToAuthUser } from '@/api/hooks/auth';
import { useAuthStore } from '@/stores/auth.store';
import { formatError } from '@/lib/error';
import { greetingFor } from '@/lib/format';

const loginSchema = z.object({
  username: z.string().min(1, '请输入用户名').max(64, '用户名过长'),
  password: z.string().min(1, '请输入密码').max(256, '密码过长'),
});
type LoginForm = z.infer<typeof loginSchema>;

export function LoginPage() {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const [formError, setFormError] = useState<string | null>(null);
  const [visible, setVisible] = useState(false);
  const setup = useSetupStatus();
  const login = useLogin();
  const setUser = useAuthStore((s) => s.setUser);
  useEffect(() => {
    if (setup.data?.needs_setup) navigate('/setup', { replace: true });
  }, [setup.data, navigate]);
  const form = useForm<LoginForm>({
    resolver: zodResolver(loginSchema),
    defaultValues: { username: '', password: '' },
  });
  const submit = async (values: LoginForm) => {
    setFormError(null);
    try {
      const response = await login.mutateAsync(values);
      setUser(meToAuthUser(response.user));
      toast.success('欢迎回来');
      const from = params.get('from') || '/dashboard';
      navigate(
        from.startsWith('/') && !from.startsWith('//') && !from.includes('\\')
          ? from
          : '/dashboard',
        { replace: true },
      );
    } catch (error) {
      setFormError(formatError(error));
    }
  };
  return (
    <section className="auth-card">
      <div className="mb-8">
        <p className="eyebrow">{greetingFor(new Date().getHours())}</p>
        <h1 className="mt-2 text-[28px] font-bold leading-tight">登录签到管家</h1>
        <p className="mt-2 text-sm leading-6 text-muted-foreground">
          使用管理员账户进入工作台，查看今天的签到进展。
        </p>
      </div>
      <div className="rounded-3xl border border-border bg-card p-6 shadow-lg sm:p-7">
        <Form {...form}>
          <form onSubmit={form.handleSubmit(submit)} className="space-y-5">
            <FormField
              control={form.control}
              name="username"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>用户名</FormLabel>
                  <div className="relative">
                    <UserRound className="pointer-events-none absolute left-3.5 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
                    <FormControl>
                      <Input
                        {...field}
                        autoComplete="username"
                        autoFocus
                        placeholder="输入用户名"
                        disabled={login.isPending}
                        className="h-11 pl-10"
                      />
                    </FormControl>
                  </div>
                  <FormMessage />
                </FormItem>
              )}
            />
            <FormField
              control={form.control}
              name="password"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>密码</FormLabel>
                  <div className="relative">
                    <KeyRound className="pointer-events-none absolute left-3.5 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
                    <FormControl>
                      <Input
                        {...field}
                        type={visible ? 'text' : 'password'}
                        autoComplete="current-password"
                        placeholder="输入密码"
                        disabled={login.isPending}
                        className="h-11 px-10"
                      />
                    </FormControl>
                    <button
                      type="button"
                      onClick={() => setVisible((v) => !v)}
                      aria-label={visible ? '隐藏密码' : '显示密码'}
                      aria-pressed={visible}
                      className="absolute right-1 top-1/2 grid size-9 -translate-y-1/2 place-items-center rounded-lg text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
                    >
                      {visible ? <EyeOff size={16} /> : <Eye size={16} />}
                    </button>
                  </div>
                  <FormMessage />
                </FormItem>
              )}
            />
            {formError && (
              <Alert variant="destructive">
                <AlertCircle size={16} />
                <AlertDescription>{formError}</AlertDescription>
              </Alert>
            )}
            {setup.isError && (
              <p role="status" className="text-xs text-warning">
                暂时未能获取初始化状态，你仍可尝试登录。
              </p>
            )}
            <Button type="submit" size="lg" disabled={login.isPending} className="w-full">
              {login.isPending ? (
                <Loader2 className="animate-spin" />
              ) : null}
              <span>{login.isPending ? '正在登录' : '进入工作台'}</span>
              {login.isPending ? null : <ArrowRight />}
            </Button>
          </form>
        </Form>
      </div>
      <div className="mt-6 flex items-center justify-between text-xs text-muted-foreground">
        <span className="flex items-center gap-1.5">
          <LockKeyhole size={13} aria-hidden />
          加密配置 · 服务端会话
        </span>
        <Link to="/setup" className="font-medium text-primary hover:underline">
          首次安装
        </Link>
      </div>
    </section>
  );
}
export default LoginPage;
