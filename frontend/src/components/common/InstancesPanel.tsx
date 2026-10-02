/**
 * <InstancesPanel> — 脚本详情页"实例"Tab 主体
 *
 * 设计契约:`进度/设计/前端UI设计.md` § 3.5。
 *
 * 渲染:
 *   - 顶部:总数 + 启用数 + "新建实例" 按钮
 *   - 卡片网格(每张:name / cron / 上次/下次 / 状态 / 操作菜单)
 *   - 操作:立即运行(跳转到日志 tab + 设置 runId)/ 编辑(打开 Sheet)/ 启用-禁用 / 暂停 / 恢复 / 删除
 *
 * 数据:useInstances({script_slug}) / useInstance(id)
 */
import { useEffect, useState } from 'react';
import { Layers, Loader2, Plus, RefreshCw, TriangleAlert } from 'lucide-react';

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
import { Skeleton } from '@/components/ui/skeleton';
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet';

import EmptyState from '@/components/common/EmptyState';
import InstanceFormSheet from '@/components/common/InstanceFormSheet';
import { InstanceCard } from '@/components/common/InstanceCard';

import {
  useDeleteInstance,
  useDisableInstance,
  useEnableInstance,
  useInstance,
  useInstances,
  usePauseInstance,
  useResumeInstance,
  useTriggerInstance,
  type InstanceListItem,
} from '@/api/hooks/instances';
import type { ScriptDetail } from '@/api/hooks/scripts';
import { cn } from '@/lib/utils';
import { QueryFeedback } from '@/components/common/QueryFeedback';
import { useClock } from '@/hooks/use-clock';

export interface InstancesPanelProps {
  focusInstanceId?: number;
  onFocusHandled?: ()=>void;
  script: ScriptDetail;
  /** 点击"立即运行"成功后回调,父组件可切到"实时日志"Tab 并 setRunId */
  onTriggered?: (instanceId: number, runId: number) => void;
}

export function InstancesPanel({ script, onTriggered, focusInstanceId, onFocusHandled }: InstancesPanelProps) {
  const now = useClock();
  const { data: instances, isLoading, isFetching, refetch, isError, error, dataUpdatedAt } = useInstances({
    script_slug: script.slug,
  });

  const [sheetOpen, setSheetOpen] = useState(false);
  const [editingId, setEditingId] = useState<number | undefined>(undefined);
  useEffect(()=>{
    if(focusInstanceId && instances?.some(instance=>instance.id===focusInstanceId)) {
      setEditingId(focusInstanceId); setSheetOpen(true); onFocusHandled?.();
    }
  },[focusInstanceId,instances,onFocusHandled]);
  const [deleteTarget, setDeleteTarget] = useState<InstanceListItem | null>(null);
  const [pauseTarget, setPauseTarget] = useState<InstanceListItem | null>(null);

  // 加载 detail(供编辑模式用)
  const editingQuery = useInstance(editingId);
  const editingInstance = editingQuery.data;
  const validEditingDetail = editingInstance?.id === editingId
    && !!editingInstance?.config && typeof editingInstance.config === 'object';
  const editingBlocked = editingId !== undefined && (editingQuery.isError || !validEditingDetail);
  const editingFailed = editingQuery.isError || (editingQuery.isSuccess && !validEditingDetail);

  const enable = useEnableInstance();
  const disable = useDisableInstance();
  const pause = usePauseInstance();
  const resume = useResumeInstance();
  const trigger = useTriggerInstance();
  const remove = useDeleteInstance();

  const total = instances?.length ?? 0;
  const enabledCount = (instances ?? []).filter((i) => i.enabled).length;

  function openCreate() {
    setEditingId(undefined);
    setSheetOpen(true);
  }

  function openEdit(id: number) {
    setEditingId(id);
    setSheetOpen(true);
  }

  function handleSheetChange(open: boolean) {
    setSheetOpen(open);
    if (!open) setEditingId(undefined);
  }

  async function handleTrigger(instanceId: number) {
    const res = await trigger.mutateAsync({ id: instanceId, scriptSlug: script.slug });
    onTriggered?.(instanceId, res.run_id);
  }

  async function handlePauseConfirm() {
    if (!pauseTarget) return;
    // 默认暂停 1 小时
    const until = new Date(Date.now() + 60 * 60 * 1000).toISOString();
    await pause.mutateAsync({
      id: pauseTarget.id,
      payload: { until },
      scriptSlug: script.slug,
    });
    setPauseTarget(null);
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="text-sm text-muted-foreground">
          {!instances ? (
            <>{isError ? '实例数量暂时不可用' : '正在读取实例…'}</>
          ) : total > 0 ? (
            <>
              共 <span className="font-semibold text-foreground num">{total}</span> 个实例，已启用{' '}
              <span className="font-semibold text-foreground num">{enabledCount}</span> 个
            </>
          ) : (
            <>暂未创建任何实例</>
          )}
        </div>
        <div className="flex items-center gap-2">
          <Button variant="outline" size="sm" onClick={() => refetch()} disabled={isFetching} aria-label="刷新实例">
            <RefreshCw className={cn(isFetching && 'animate-spin')} />
            <span className="max-sm:hidden">刷新</span>
          </Button>
          <Button size="sm" onClick={openCreate}>
            <Plus />
            新建实例
          </Button>
        </div>
      </div>

      {isError && <QueryFeedback error={error} hasData={!!instances} updatedAt={dataUpdatedAt} onRetry={() => refetch()} fetching={isFetching} />}
      {isError && !instances ? null : isLoading ? (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {Array.from({ length: 3 }).map((_, i) => (
            <Skeleton key={i} className="h-[220px] rounded-2xl" />
          ))}
        </div>
      ) : !instances || instances.length === 0 ? (
        <div className="panel">
          <EmptyState
            icon={Layers}
            title="尚未创建实例"
            description="实例是脚本的具体配置（账号 / Cookie / 计划 / 超时），真正执行签到任务。"
            action={
              <Button onClick={openCreate}>
                <Plus />
                新建实例
              </Button>
            }
          />
        </div>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {instances.map((inst) => (
            <InstanceCard
              key={inst.id}
              instance={inst}
              now={now}
              onEdit={() => openEdit(inst.id)}
              onTrigger={() => void handleTrigger(inst.id)}
              onToggle={() => {
                if (inst.enabled) {
                  disable.mutate({ id: inst.id, scriptSlug: script.slug });
                } else {
                  enable.mutate({ id: inst.id, scriptSlug: script.slug });
                }
              }}
              onPause={() => setPauseTarget(inst)}
              onResume={() => resume.mutate({ id: inst.id, scriptSlug: script.slug })}
              onDelete={() => setDeleteTarget(inst)}
              triggerPending={trigger.isPending}
            />
          ))}
        </div>
      )}

      {/* 创建/编辑 Sheet */}
      {editingBlocked ? (
        <Sheet open={sheetOpen} onOpenChange={handleSheetChange}>
          <SheetContent className="w-full sm:max-w-2xl">
            <SheetHeader>
              <SheetTitle>编辑实例</SheetTitle>
              <SheetDescription>先读取完整配置，再进行修改；不会用空配置替代请求失败的结果。</SheetDescription>
            </SheetHeader>
            <div className="mt-5">
              {editingFailed ? (
                <QueryFeedback
                  title="无法读取实例配置"
                  error={editingQuery.error ?? new Error('实例详情不完整，请重新读取后编辑')}
                  fetching={editingQuery.isFetching}
                  onRetry={() => editingQuery.refetch()}
                />
              ) : (
                <p role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
                  <Loader2 className="size-4 animate-spin" aria-hidden />正在读取实例配置…
                </p>
              )}
            </div>
          </SheetContent>
        </Sheet>
      ) : <InstanceFormSheet
        open={sheetOpen}
        onOpenChange={handleSheetChange}
        mode={editingId ? 'edit' : 'create'}
        script={script}
        instance={editingId ? editingInstance : undefined}
      />}

      {/* 删除确认 */}
      <AlertDialog
        open={!!deleteTarget}
        onOpenChange={(open) => {
          if (!open) setDeleteTarget(null);
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle className="flex items-center gap-2.5">
              <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-danger/10 text-danger">
                <TriangleAlert className="size-[18px]" aria-hidden />
              </span>
              确认删除实例「{deleteTarget?.name}」？
            </AlertDialogTitle>
            <AlertDialogDescription>
              <strong className="text-foreground">将级联删除该实例的所有执行记录</strong>
              ，该操作不可恢复。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={remove.isPending}>取消</AlertDialogCancel>
            <AlertDialogAction
              className="bg-danger text-danger-foreground hover:bg-danger/90"
              disabled={remove.isPending}
              onClick={(e) => {
                e.preventDefault();
                if (!deleteTarget) return;
                remove.mutate(
                  { id: deleteTarget.id, scriptSlug: script.slug },
                  { onSuccess: () => setDeleteTarget(null) },
                );
              }}
            >
              {remove.isPending ? <Loader2 className="animate-spin" /> : null}
              确认删除
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {/* 暂停确认(默认 1 小时) */}
      <AlertDialog open={!!pauseTarget} onOpenChange={(open) => !open && setPauseTarget(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>暂停实例「{pauseTarget?.name}」？</AlertDialogTitle>
            <AlertDialogDescription>
              将临时暂停调度，1 小时后自动恢复，期间不会触发计划任务。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>取消</AlertDialogCancel>
            <AlertDialogAction
              onClick={(e) => {
                e.preventDefault();
                void handlePauseConfirm();
              }}
            >
              确认暂停
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}

export default InstancesPanel;
