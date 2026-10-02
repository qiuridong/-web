import type { ReactNode } from 'react';
import { useNavigate } from 'react-router';
import {
  CalendarDays,
  KeyRound,
  Loader2,
  LogIn,
  Save,
  ShieldAlert,
  ShieldCheck,
  UserRound,
  type LucideIcon,
} from 'lucide-react';
import { useForm } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';
import { z } from 'zod';
import { Avatar, AvatarFallback } from '@/components/ui/avatar';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Skeleton } from '@/components/ui/skeleton';
import { useCurrentUser, useLogout } from '@/api/hooks/auth';
import { useChangePassword } from '@/api/hooks/settings';
import { useAuthStore } from '@/stores/auth.store';
import { QueryFeedback } from '@/components/common/QueryFeedback';
import { SectionCard } from '@/components/common/SectionCard';
import { formatDate } from '@/lib/format';

const pwdSchema = z
  .object({
    old_password: z.string().min(1, '请输入当前密码'),
    new_password: z.string().min(8, '新密码至少 8 位'),
    confirm: z.string().min(1, '请确认新密码'),
  })
  .refine((d) => d.new_password === d.confirm, {
    path: ['confirm'],
    message: '两次密码不一致',
  });

type PwdValues = z.infer<typeof pwdSchema>;

function InfoTile({ icon: Icon, label, value }: { icon: LucideIcon; label: string; value: string }) {
  return (
    <div className="flex items-center gap-3 rounded-xl border border-border bg-surface-2/70 px-3.5 py-3">
      <span className="grid size-9 shrink-0 place-items-center rounded-[10px] bg-card text-muted-foreground shadow-xs">
        <Icon className="size-4" aria-hidden />
      </span>
      <div className="min-w-0">
        <dt className="text-xs text-muted-foreground">{label}</dt>
        <dd className="num truncate text-sm font-medium text-foreground">{value}</dd>
      </div>
    </div>
  );
}

function FormField({
  id,
  label,
  hint,
  error,
  className,
  children,
}: {
  id: string;
  label: string;
  hint?: string;
  error?: string;
  className?: string;
  children: ReactNode;
}) {
  return (
    <div className={className}>
      <Label htmlFor={id}>{label}</Label>
      <div className="mt-1.5">{children}</div>
      {error ? (
        <p id={`${id}-error`} className="mt-1.5 text-xs text-danger">
          {error}
        </p>
      ) : hint ? (
        <p className="mt-1.5 text-xs text-muted-foreground">{hint}</p>
      ) : null}
    </div>
  );
}

function AccountSkeleton() {
  return (
    <div className="flex flex-col gap-4 sm:gap-5" aria-busy="true" aria-label="正在加载账户资料">
      <Skeleton className="h-52 w-full rounded-2xl" />
      <Skeleton className="h-80 w-full rounded-2xl" />
    </div>
  );
}

export function AccountPanel() {
  const { data: user, isError, error, isPending, refetch } = useCurrentUser();
  const change = useChangePassword();
  const logout = useLogout();
  const navigate = useNavigate();
  const clearUser = useAuthStore((s) => s.clearUser);

  const form = useForm<PwdValues>({
    resolver: zodResolver(pwdSchema),
    defaultValues: { old_password: '', new_password: '', confirm: '' },
  });

  async function handlePwdSubmit(values: PwdValues) {
    await change.mutateAsync({
      old_password: values.old_password,
      new_password: values.new_password,
    });
    // 后端文档说明:修改后会话失效;主动登出 + 跳登录
    try {
      await logout.mutateAsync();
    } catch {
      // 即便接口报错也强制清本地态
    }
    clearUser();
    navigate('/login', { replace: true });
  }

  const displayName = user?.display_name || user?.username || '用户';
  const initials = (user?.display_name ?? user?.username ?? 'U')
    .slice(0, 1)
    .toUpperCase();
  const errors = form.formState.errors;

  if (isError && !user)
    return (
      <QueryFeedback
        error={error}
        title="账户资料加载失败"
        onRetry={() => refetch()}
      />
    );
  if (isPending) return <AccountSkeleton />;

  return (
    <div className="flex flex-col gap-4 sm:gap-5">
      {isError && (
        <QueryFeedback error={error} hasData={!!user} onRetry={() => refetch()} />
      )}

      <SectionCard
        title="当前账户"
        icon={UserRound}
        description="登录面板所使用的身份信息。"
      >
        <div className="flex min-w-0 items-center gap-4">
          <Avatar className="size-14 rounded-2xl shadow-brand">
            <AvatarFallback className="brand-gradient rounded-2xl text-xl font-semibold text-primary-foreground">
              {initials}
            </AvatarFallback>
          </Avatar>
          <div className="min-w-0 flex-1">
            <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
              <p className="truncate text-[17px] font-semibold leading-snug text-foreground">
                {displayName}
              </p>
              {user?.is_admin ? (
                <Badge variant="soft">
                  <ShieldCheck aria-hidden />
                  管理员
                </Badge>
              ) : null}
            </div>
            <p className="mt-0.5 truncate text-[13px] text-muted-foreground">
              @{user?.username}
            </p>
          </div>
        </div>
        <dl className="mt-5 grid gap-3 sm:grid-cols-2">
          <InfoTile icon={LogIn} label="上次登录" value={formatDate(user?.last_login_at)} />
          <InfoTile icon={CalendarDays} label="创建时间" value={formatDate(user?.created_at)} />
        </dl>
      </SectionCard>

      <SectionCard
        title="修改密码"
        icon={KeyRound}
        description="定期更换密码，保护面板与脚本凭据的安全。"
      >
        <div className="mb-5 flex items-start gap-3 rounded-xl border border-warning/30 bg-warning/[0.07] px-3.5 py-3">
          <ShieldAlert className="mt-0.5 size-4 shrink-0 text-warning" aria-hidden />
          <p className="text-[13px] leading-5 text-foreground">
            <span className="font-semibold">注意：</span>
            修改后所有会话被撤销，需要使用新密码重新登录。
          </p>
        </div>
        <form onSubmit={form.handleSubmit(handlePwdSubmit)} noValidate>
          <div className="grid gap-4 sm:grid-cols-2">
            <FormField
              id="pwd-old"
              label="当前密码"
              error={errors.old_password?.message}
              className="sm:col-span-2 sm:max-w-[calc(50%-0.5rem)]"
            >
              <Input
                id="pwd-old"
                type="password"
                autoComplete="current-password"
                aria-invalid={!!errors.old_password}
                aria-describedby={errors.old_password ? 'pwd-old-error' : undefined}
                {...form.register('old_password')}
              />
            </FormField>
            <FormField
              id="pwd-new"
              label="新密码"
              hint="至少 8 位"
              error={errors.new_password?.message}
            >
              <Input
                id="pwd-new"
                type="password"
                autoComplete="new-password"
                aria-invalid={!!errors.new_password}
                aria-describedby={errors.new_password ? 'pwd-new-error' : undefined}
                {...form.register('new_password')}
              />
            </FormField>
            <FormField
              id="pwd-confirm"
              label="确认新密码"
              hint="再次输入新密码"
              error={errors.confirm?.message}
            >
              <Input
                id="pwd-confirm"
                type="password"
                autoComplete="new-password"
                aria-invalid={!!errors.confirm}
                aria-describedby={errors.confirm ? 'pwd-confirm-error' : undefined}
                {...form.register('confirm')}
              />
            </FormField>
          </div>
          <div className="mt-6 flex flex-col-reverse gap-3 border-t border-border pt-4 sm:flex-row sm:items-center sm:justify-between">
            <p className="text-xs text-muted-foreground">
              提交后会立即退出当前登录并返回登录页。
            </p>
            <Button type="submit" disabled={change.isPending} className="w-full sm:w-auto">
              {change.isPending ? (
                <Loader2 className="animate-spin" aria-hidden />
              ) : (
                <Save aria-hidden />
              )}
              修改并重新登录
            </Button>
          </div>
        </form>
      </SectionCard>
    </div>
  );
}
