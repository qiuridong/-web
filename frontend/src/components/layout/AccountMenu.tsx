import { useNavigate } from 'react-router';
import { ChevronDown, LogOut, Palette, Settings, UserRound } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { useCurrentUser, useLogout } from '@/api/hooks/auth';
import { useAuthStore } from '@/stores/auth.store';
import { cn } from '@/lib/utils';

export function UserAvatar({ name, className }: { name: string; className?: string }) {
  const initial = Array.from(name.trim())[0]?.toUpperCase() ?? '?';
  return (
    <span
      className={cn(
        'grid size-8 shrink-0 place-items-center rounded-full bg-gradient-to-br from-primary to-brand-2 text-[13px] font-semibold text-white shadow-sm ring-2 ring-card dark:text-[#0c0e1a]',
        className,
      )}
      aria-hidden
    >
      {initial}
    </span>
  );
}

export function AccountMenu() {
  const navigate = useNavigate();
  const { data: user } = useCurrentUser();
  const logout = useLogout();
  const clearUser = useAuthStore((s) => s.clearUser);
  const name = user?.display_name || user?.username || '账户';
  const leave = async () => {
    try {
      await logout.mutateAsync();
      clearUser();
      toast.success('已退出登录');
      navigate('/login', { replace: true });
    } catch {
      /* Error reported by mutation handler. */
    }
  };
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" className="h-10 gap-2 rounded-xl px-1.5 sm:pr-2.5" aria-label="用户菜单">
          <UserAvatar name={name} />
          <span className="hidden max-w-[9rem] truncate text-sm font-medium lg:inline">{name}</span>
          <ChevronDown className="hidden !size-3.5 text-muted-foreground lg:block" aria-hidden />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-56">
        <DropdownMenuLabel className="flex items-center gap-3 py-2 text-foreground">
          <UserAvatar name={name} className="size-9" />
          <span className="min-w-0">
            <span className="block truncate text-sm font-semibold">{name}</span>
            {user?.username ? (
              <span className="block truncate text-xs font-normal text-muted-foreground">@{user.username}</span>
            ) : null}
          </span>
        </DropdownMenuLabel>
        <DropdownMenuSeparator />
        <DropdownMenuItem onClick={() => navigate('/settings/account')}>
          <UserRound />
          账户与安全
        </DropdownMenuItem>
        <DropdownMenuItem onClick={() => navigate('/settings/appearance')}>
          <Palette />
          外观与主题
        </DropdownMenuItem>
        <DropdownMenuItem onClick={() => navigate('/settings/runtime')}>
          <Settings />
          运行设置
        </DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuItem
          onClick={() => void leave()}
          disabled={logout.isPending}
          className="text-danger focus:text-danger [&_svg]:!text-danger"
        >
          <LogOut />
          {logout.isPending ? '退出中…' : '退出登录'}
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
