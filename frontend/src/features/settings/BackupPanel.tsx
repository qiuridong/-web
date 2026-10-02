import { useRef, useState, type ChangeEvent } from 'react';
import {
  Download,
  FolderCheck,
  Loader2,
  Upload,
  ShieldAlert,
} from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { SectionCard } from '@/components/common/SectionCard';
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
import { useBackupExport, useBackupImport } from '@/api/hooks/settings';
import { QueryFeedback } from '@/components/common/QueryFeedback';
export function BackupPanel() {
  const exportMut = useBackupExport(),
    importMut = useBackupImport();
  const inputRef = useRef<HTMLInputElement>(null);
  const [pendingFile, setPendingFile] = useState<File | null>(null);
  function pickFile(event: ChangeEvent<HTMLInputElement>) {
    setPendingFile(event.target.files?.[0] ?? null);
  }
  async function confirm() {
    if (!pendingFile) return;
    try {
      await importMut.mutateAsync({ file: pendingFile, overwrite: false });
      setPendingFile(null);
      if (inputRef.current) inputRef.current.value = '';
    } catch {
      /* Keep selection so the user can retry. */
    }
  }
  return (
    <div className="flex flex-col gap-4 sm:gap-5">
      <Alert className="border-warning/30 bg-warning/[0.06] [&>svg]:text-warning">
        <ShieldAlert size={17} />
        <AlertTitle>备份与恢复是两个不同阶段</AlertTitle>
        <AlertDescription className="text-[13px] leading-6 text-muted-foreground">
          此处导出数据库与备份元信息，不包含加密主密钥或脚本文件。请按部署配置单独离线备份主密钥，并保留脚本源码；上传仅检查并暂存，不会替换数据库、重启服务或完成恢复。
        </AlertDescription>
      </Alert>
      <div className="grid gap-4 sm:gap-5 lg:grid-cols-2">
        <SectionCard title="导出数据库快照" description="当前数据库与备份元信息" icon={Download}>
          <p className="text-[13px] leading-6 text-muted-foreground">
            导出的文件不含主密钥；没有原主密钥，加密配置（Cookie、密码等）无法恢复。
          </p>
          <Button className="mt-5" onClick={() => exportMut.mutate()} disabled={exportMut.isPending}>
            {exportMut.isPending ? <Loader2 className="animate-spin" /> : <Download />}
            下载备份
          </Button>
          {exportMut.isError && (
            <div className="mt-4">
              <QueryFeedback error={exportMut.error} />
            </div>
          )}
        </SectionCard>
        <SectionCard title="暂存恢复资料" description="上传既有备份包，检查后保存到服务器暂存目录" icon={Upload}>
          <label className="flex min-h-32 cursor-pointer flex-col items-center justify-center gap-2.5 rounded-2xl border-2 border-dashed border-border bg-surface-2/60 p-5 text-center transition-colors hover:border-primary/40 hover:bg-primary/[0.04]">
            <span className="grid size-10 place-items-center rounded-xl bg-primary/10 text-primary">
              <Upload size={19} aria-hidden />
            </span>
            <span className="text-sm font-medium">{pendingFile?.name ?? '选择 .zip 备份文件'}</span>
            <span className="text-xs text-muted-foreground">后续恢复仍需在维护窗口单独执行</span>
            <input
              ref={inputRef}
              aria-label="选择备份文件"
              className="sr-only"
              type="file"
              accept=".zip,application/zip"
              onChange={pickFile}
            />
          </label>
          {importMut.isError && (
            <div className="mt-4">
              <QueryFeedback error={importMut.error} />
            </div>
          )}
        </SectionCard>
      </div>
      {importMut.data && (
        <Alert className="border-success/30 bg-success/[0.06] [&>svg]:text-success">
          <FolderCheck size={17} />
          <AlertTitle>文件已暂存，当前数据未改变</AlertTitle>
          <AlertDescription>
            <p>暂存目录：</p>
            <code className="mt-2 block break-all text-xs">
              {importMut.data.staging_dir}
            </code>
            <p className="mt-3 whitespace-pre-wrap text-xs leading-6">
              {importMut.data.message}
            </p>
          </AlertDescription>
        </Alert>
      )}
      <AlertDialog
        open={!!pendingFile}
        onOpenChange={(open) => {
          if (!open && !importMut.isPending) setPendingFile(null);
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              上传并暂存「{pendingFile?.name}」？
            </AlertDialogTitle>
            <AlertDialogDescription>
              此步骤不会恢复或覆盖现有数据。服务端检查包结构后返回暂存位置；真正恢复应先备份当前状态，并在维护窗口完成。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={importMut.isPending}>
              取消
            </AlertDialogCancel>
            <AlertDialogAction
              disabled={importMut.isPending}
              onClick={(event) => {
                event.preventDefault();
                void confirm();
              }}
            >
              {importMut.isPending ? <Loader2 className="animate-spin" /> : <Upload />}
              {importMut.isPending ? '上传中' : '确认暂存'}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
