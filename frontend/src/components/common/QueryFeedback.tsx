import { AlertCircle, RefreshCw, Clock3 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { formatDate } from '@/lib/format';
import { formatError } from '@/lib/error';
import { cn } from '@/lib/utils';

interface QueryFeedbackProps {
  error: unknown;
  onRetry?: () => unknown;
  fetching?: boolean;
  hasData?: boolean;
  updatedAt?: number;
  title?: string;
  className?: string;
}

/** An error is never an empty result. Cached data stays visible, explicitly dated. */
export function QueryFeedback({
  error,
  onRetry,
  fetching,
  hasData,
  updatedAt,
  title,
  className,
}: QueryFeedbackProps) {
  return (
    <div
      className={cn(
        'flex items-start gap-3 rounded-2xl border border-warning/30 bg-warning/[0.07] px-4 py-3.5',
        className,
      )}
      role="alert"
    >
      <span className="mt-0.5 grid size-7 shrink-0 place-items-center rounded-lg bg-warning/15 text-warning">
        <AlertCircle className="size-4" aria-hidden />
      </span>
      <div className="min-w-0 flex-1">
        <p className="text-sm font-semibold text-foreground">
          {title ??
            (hasData ? '更新暂时中断，正在展示上次数据' : '数据加载失败')}
        </p>
        <p className="mt-0.5 break-words text-[13px] leading-5 text-muted-foreground">
          {formatError(error)}
        </p>
        {hasData && !!updatedAt && (
          <p className="mt-1 flex items-center gap-1 text-xs text-muted-foreground">
            <Clock3 size={12} aria-hidden />
            上次更新 {formatDate(updatedAt, 'MM-dd HH:mm:ss')}
          </p>
        )}
      </div>
      {onRetry && (
        <Button
          variant="outline"
          size="sm"
          onClick={() => void onRetry()}
          disabled={fetching}
          className="shrink-0"
        >
          <RefreshCw className={fetching ? 'animate-spin' : ''} aria-hidden />
          重试
        </Button>
      )}
    </div>
  );
}
