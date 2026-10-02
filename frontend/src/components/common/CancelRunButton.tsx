/**
 * CancelRunButton — 取消一个 pending / running 的 run
 *
 * 复用于:实时日志 tab(ScriptLogConsole)、运行详情抽屉(RunDetailSheet)。
 * 仅当 run 状态是 pending / running 时渲染;其它状态返回 null。
 *
 * 取消语义(后端 `POST /runs/{id}/cancel` + `run_service.cancel_run` 已有):
 *   - pending            → 任务还没派给节点,取消后永不执行(干净取消)
 *   - running · 本地节点  → executor 直接 SIGTERM → SIGKILL 子进程(真终止)
 *   - running → 持久化取消请求，执行端确认终止后才显示 cancelled。
 */
import { useState } from 'react';
import { Ban, Loader2 } from 'lucide-react';

import { Button } from '@/components/ui/button';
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
import { useCancelRun, type RunStatus } from '@/api/hooks/runs';
import { cn } from '@/lib/utils';

interface CancelRunButtonProps {
  runId: number;
  status: RunStatus | undefined;
  cancelRequested?: boolean;
  /** 按钮尺寸(默认 sm) */
  size?: 'sm' | 'default' | 'icon';
  /** 额外 class */
  className?: string;
  /** 紧凑模式:只显示图标(列表行内用) */
  iconOnly?: boolean;
  /** 取消成功回调(如关闭抽屉 / 刷新) */
  onCancelled?: () => void;
}

const CANCELLABLE: RunStatus[] = ['pending', 'running'];

export function CancelRunButton({
  runId,
  status,
  cancelRequested = false,
  size = 'sm',
  className,
  iconOnly = false,
  onCancelled,
}: CancelRunButtonProps) {
  const [open, setOpen] = useState(false);
  const cancel = useCancelRun();

  // 只有 pending / running 才能取消
  if (!status || !CANCELLABLE.includes(status)) return null;

  return (
    <>
      <Button
        variant="outline"
        size={size}
        className={cn(
          'border-danger/30 text-danger hover:bg-danger/10 hover:text-danger',
          className,
        )}
        onClick={(e) => {
          e.stopPropagation();
          setOpen(true);
        }}
        aria-label={`取消运行 #${runId}`}
        disabled={cancelRequested || cancel.isPending}
      >
        <Ban className="size-4" strokeWidth={1.75} />
        {!iconOnly && <span className="ml-1.5">{cancelRequested ? '等待终止确认' : '取消运行'}</span>}
      </Button>

      <AlertDialog open={open} onOpenChange={setOpen}>
        <AlertDialogContent onClick={(e) => e.stopPropagation()}>
          <AlertDialogHeader>
            <AlertDialogTitle className="flex items-center gap-2">
              <Ban className="size-5 text-danger" strokeWidth={1.75} />
              取消运行 #{runId}?
            </AlertDialogTitle>
            <AlertDialogDescription>
              {status === 'pending'
                ? '该任务还在排队、尚未派发到节点,取消后将不会执行。'
                : '将保存取消请求；执行端确认进程已终止后，才会显示「已取消」。'}
            </AlertDialogDescription>
          </AlertDialogHeader>

          {status === 'running' ? (
            <div className="rounded-md border border-warning/30 bg-warning/10 px-3 py-2 text-xs leading-relaxed text-foreground">
              远程节点需运行 Agent 1.4.0 或更新版本。节点离线或版本过旧时，
              请求会保持待确认；已经发生的签到等操作无法撤销。
            </div>
          ) : null}

          <AlertDialogFooter>
            <AlertDialogCancel disabled={cancel.isPending}>返回</AlertDialogCancel>
            <AlertDialogAction
              className="bg-danger text-danger-foreground hover:bg-danger/90"
              disabled={cancel.isPending}
              onClick={(e) => {
                e.preventDefault();
                cancel.mutate(runId, {
                  onSuccess: () => {
                    setOpen(false);
                    onCancelled?.();
                  },
                });
              }}
            >
              {cancel.isPending ? (
                <Loader2 className="mr-1.5 size-4 animate-spin" strokeWidth={1.75} />
              ) : (
                <Ban className="mr-1.5 size-4" strokeWidth={1.75} />
              )}
              确认取消
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}

export default CancelRunButton;
