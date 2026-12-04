/**
 * <InstanceFormSheet> — 创建 / 编辑实例的右抽屉表单
 *
 * 设计契约:`进度/设计/前端UI设计.md` § 3.5、§ 3.6。
 *
 * 用法:
 *   <InstanceFormSheet
 *     open={open}
 *     onOpenChange={setOpen}
 *     mode="create" | "edit"
 *     script={script}                   // 提供 fields_schema / slug / default_cron / default_timeout_sec
 *     instance={instance | undefined}    // edit 时提供
 * />
 *
 * 行为:
 *   - 顶部:实例元信息(name / description / cron_expr / timeout_sec / max_retries / retry_interval_sec)
 *   - 下方:DynamicForm 渲染 script.fields_schema(用户配置 dict)
 *   - 提交:create → POST /instances;edit → PATCH /instances/{id}
 *   - 关闭:无 dirty 直接关;有 dirty 弹 confirm(简化:暂用 confirm 原生)
 */
import { useEffect, useMemo, useState } from 'react';
import { useNodes } from '@/api/hooks/nodes';
import { useInstances } from '@/api/hooks/instances';

import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Textarea } from '@/components/ui/textarea';

import CronInput from '@/components/common/CronInput';
import DynamicForm from '@/components/common/DynamicForm';

import {
  useCreateInstance,
  useUpdateInstance,
  type InstanceDetail,
  type InstanceCreatePayload,
  type InstanceUpdatePayload,
} from '@/api/hooks/instances';
import type { ScriptDetail } from '@/api/hooks/scripts';
import { cn } from '@/lib/utils';

export interface InstanceFormSheetProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  mode: 'create' | 'edit';
  script: ScriptDetail;
  /** edit 模式必填 */
  instance?: InstanceDetail;
}

interface MetaFields {
  name: string;
  description?: string;
  cron_expr?: string;
  timeout_sec?: string;
  max_retries?: string;
  retry_interval_sec?: string;
  /** MVP-1:节点 ID(form 用 string 方便 Select,提交时转 number) */
  node_id?: string;
  /** 接力:开关 */
  relay_enabled?: boolean;
  /** 接力:备用实例 ID(''= 未选) */
  relay_target_instance_id?: string;
}

export function InstanceFormSheet({
  open,
  onOpenChange,
  mode,
  script,
  instance,
}: InstanceFormSheetProps) {
  const create = useCreateInstance();
  const update = useUpdateInstance();

  const isEdit = mode === 'edit';
  const submitting = create.isPending || update.isPending;

  // 元信息(实例自身字段,与 fields_schema 分开)
  const initialMeta: MetaFields = useMemo(
    () => ({
      name: instance?.name ?? '',
      description: instance?.description ?? '',
      cron_expr: instance?.cron_expr ?? script.default_cron ?? '',
      timeout_sec:
        instance?.timeout_sec !== undefined && instance?.timeout_sec !== null
          ? String(instance.timeout_sec)
          : script.default_timeout_sec
            ? String(script.default_timeout_sec)
            : '',
      max_retries:
        instance?.max_retries !== undefined ? String(instance.max_retries) : '0',
      retry_interval_sec:
        instance?.retry_interval_sec !== undefined
          ? String(instance.retry_interval_sec)
          : '60',
      node_id: String(instance?.node_id ?? 1),
      relay_enabled: instance?.relay_enabled ?? false,
      relay_target_instance_id:
        instance?.relay_target_instance_id != null
          ? String(instance.relay_target_instance_id)
          : '',
    }),
    [instance, script.default_cron, script.default_timeout_sec],
  );

  const [meta, setMeta] = useState<MetaFields>(initialMeta);

  useEffect(() => {
    // 开抽屉时重置元信息(切换 instance 也重置)
    if (open) setMeta(initialMeta);
  }, [open, initialMeta]);

  function patchMeta(p: Partial<MetaFields>) {
    setMeta((s) => ({ ...s, ...p }));
  }

  async function handleSubmit(config: Record<string, unknown>) {
    // 拼装实例 payload
    const timeoutNum = meta.timeout_sec ? Number(meta.timeout_sec) : undefined;
    const maxRetriesNum = meta.max_retries ? Number(meta.max_retries) : 0;
    const retryIntervalNum = meta.retry_interval_sec
      ? Number(meta.retry_interval_sec)
      : 60;

    const nodeIdNum = meta.node_id ? Number(meta.node_id) : 1;

    // 接力:开关关掉时一并清空备用实例,避免留下"关了但仍指着某实例"的半配置
    const relayEnabled = Boolean(meta.relay_enabled);
    const relayTargetNum =
      relayEnabled && meta.relay_target_instance_id
        ? Number(meta.relay_target_instance_id)
        : null;

    if (isEdit && instance) {
      const payload: InstanceUpdatePayload = {
        name: meta.name,
        description: meta.description || undefined,
        cron_expr: meta.cron_expr || undefined,
        timeout_sec: timeoutNum && !Number.isNaN(timeoutNum) ? timeoutNum : undefined,
        max_retries: Number.isFinite(maxRetriesNum) ? maxRetriesNum : 0,
        retry_interval_sec: Number.isFinite(retryIntervalNum) ? retryIntervalNum : 60,
        config,
        node_id: Number.isFinite(nodeIdNum) ? nodeIdNum : 1,
        relay_enabled: relayEnabled,
        // 显式传 null 让后端清空(后端用 model_fields_set 区分未提交/清空)
        relay_target_instance_id: relayTargetNum,
      };
      await update.mutateAsync({ id: instance.id, payload, scriptSlug: script.slug });
    } else {
      const payload: InstanceCreatePayload = {
        script_slug: script.slug,
        name: meta.name,
        description: meta.description || undefined,
        cron_expr: meta.cron_expr || undefined,
        timeout_sec: timeoutNum && !Number.isNaN(timeoutNum) ? timeoutNum : undefined,
        max_retries: Number.isFinite(maxRetriesNum) ? maxRetriesNum : 0,
        retry_interval_sec: Number.isFinite(retryIntervalNum) ? retryIntervalNum : 60,
        config,
        node_id: Number.isFinite(nodeIdNum) ? nodeIdNum : 1,
        relay_enabled: relayEnabled,
        ...(relayTargetNum != null
          ? { relay_target_instance_id: relayTargetNum }
          : {}),
      };
      await create.mutateAsync(payload);
    }
    onOpenChange(false);
  }

  const initialValues = useMemo(() => instance?.config ?? {}, [instance]);
  const secretsSet = useMemo(() => instance?._secret_set ?? {}, [instance]);

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent
        side="right"
        className={cn(
          'flex w-full flex-col gap-0 overflow-hidden p-0',
          'sm:max-w-2xl',
        )}
      >
        <SheetHeader className="border-b border-border px-6 py-4">
          <SheetTitle>
            {isEdit ? `编辑实例 - ${instance?.name ?? ''}` : '新建实例'}
          </SheetTitle>
          <SheetDescription>
            脚本:{script.name} ({script.slug}) · v{script.version}
          </SheetDescription>
        </SheetHeader>

        <div className="flex-1 overflow-y-auto px-6 py-5">
          <DynamicForm
            key={
              isEdit && instance
                ? `edit-${instance.id}-${instance.updated_at ?? ''}-${JSON.stringify(initialValues)}`
                : `create-${script.slug}`
            }
            fields={script.fields_schema}
            initialValues={initialValues}
            secretsSet={secretsSet}
            mode={mode}
            isPending={submitting}
            submitLabel={isEdit ? '保存修改' : '创建实例'}
            onCancel={() => onOpenChange(false)}
            onSubmit={handleSubmit}
            prefix={
              <div className="space-y-5 border-b border-border pb-6">
                <h3 className="text-sm font-semibold text-foreground">实例元信息</h3>
                <div className="space-y-1.5">
                  <Label htmlFor="meta-name">
                    实例名
                    <span className="ml-0.5 text-danger">*</span>
                  </Label>
                  <Input
                    id="meta-name"
                    value={meta.name}
                    onChange={(e) => patchMeta({ name: e.target.value })}
                    placeholder="如 B站-主号"
                    required
                    className="h-10"
 />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="meta-desc">备注</Label>
                  <Textarea
                    id="meta-desc"
                    rows={2}
                    value={meta.description ?? ''}
                    onChange={(e) => patchMeta({ description: e.target.value })}
                    placeholder="可选,自己看的备注"
 />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="meta-cron">cron 表达式</Label>
                  <CronInput
                    id="meta-cron"
                    value={meta.cron_expr ?? ''}
                    onChange={(v) => patchMeta({ cron_expr: v })}
                    placeholder={script.default_cron ?? '例如 0 9 * * *'}
 />
                </div>
                <NodeSelect
                  value={meta.node_id ?? '1'}
                  onChange={(v) => patchMeta({ node_id: v })}
 />
                <RelaySection
                  scriptSlug={script.slug}
                  currentInstanceId={instance?.id}
                  currentNodeId={Number(meta.node_id ?? '1')}
                  enabled={Boolean(meta.relay_enabled)}
                  targetId={meta.relay_target_instance_id ?? ''}
                  onEnabledChange={(v) => patchMeta({ relay_enabled: v })}
                  onTargetChange={(v) => patchMeta({ relay_target_instance_id: v })}
 />
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                  <div className="space-y-1.5">
                    <Label htmlFor="meta-timeout">超时(秒)</Label>
                    <Input
                      id="meta-timeout"
                      type="number"
                      min={1}
                      max={3600}
                      value={meta.timeout_sec ?? ''}
                      onChange={(e) => patchMeta({ timeout_sec: e.target.value })}
                      placeholder={
                        script.default_timeout_sec
                          ? String(script.default_timeout_sec)
                          : '300'
                      }
                      className="h-10 tabular-nums"
 />
                  </div>
                  <div className="space-y-1.5">
                    <Label htmlFor="meta-retries">失败重试次数</Label>
                    <Input
                      id="meta-retries"
                      type="number"
                      min={0}
                      max={10}
                      value={meta.max_retries ?? '0'}
                      onChange={(e) => patchMeta({ max_retries: e.target.value })}
                      className="h-10 tabular-nums"
 />
                  </div>
                  <div className="space-y-1.5">
                    <Label htmlFor="meta-retry-interval">首次重试等待(秒)</Label>
                    <Input
                      id="meta-retry-interval"
                      type="number"
                      min={5}
                      max={3600}
                      value={meta.retry_interval_sec ?? '60'}
                      onChange={(e) =>
                        patchMeta({ retry_interval_sec: e.target.value })
                      }
                      className="h-10 tabular-nums"
 />
                  </div>
                </div>
                <p className="text-xs text-muted-foreground">
                  以下为脚本声明字段,按 manifest 渲染。secret 字段在编辑模式留空则保持原值。
                </p>
              </div>
            }
 />
        </div>
      </SheetContent>
    </Sheet>
  );
}

/** ============ 节点选择 ============
 * MVP-1:从 /api/v1/nodes 拉列表,只显 enabled 节点
 * 默认 1 = local;选远程节点意味着实例 run 派发到该节点
 */
function NodeSelect({
  value,
  onChange,
}: {
  value: string;
  onChange: (v: string) => void;
}) {
  const { data, isLoading, isError } = useNodes();
  const nodes = (data?.items ?? []).filter((n) => n.enabled);

  return (
    <div className="space-y-1.5">
      <Label htmlFor="meta-node">执行节点</Label>
      <select
        id="meta-node"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="flex h-10 w-full rounded-md border border-input bg-background px-3 py-2 text-sm ring-offset-background focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50"
        disabled={isLoading}
      >
        {isLoading && <option value="1">加载节点中…</option>}
        {!isLoading &&
          nodes.map((n) => (
            <option key={n.id} value={String(n.id)}>
              {n.is_local
                ? `${n.name || n.slug} (本地)`
                : `${n.name || n.slug} ${n.online ? '· 在线' : '· 离线'}`}
            </option>
          ))}
        {!isLoading && nodes.length === 0 && <option value="1">local</option>}
      </select>
      {isError && (
        <p className="text-xs text-danger">节点列表加载失败,默认走 local</p>
      )}
      <p className="text-xs text-muted-foreground">
        本地节点(local)= 主面板自身,无 Chrome 等 selenium 环境;远程节点(如 vps-jm)需在 /nodes 页注册 + 部署 agent。
      </p>
    </div>
  );
}

/** ============ 接力(故障转移)============
 * 2026-08-08:本实例所在节点掉线 / 被禁用时,把执行交给**另一个节点上的备用实例**。
 * 备用实例是完全独立的实例(自己的 cookie / 账密),平时可保持禁用 —— 接力时被临时
 * 唤醒,主节点恢复后自动回到禁用态。
 *
 * 只列同脚本、不同节点、非自身的实例(与后端校验规则一致)。
 */
function RelaySection({
  scriptSlug,
  currentInstanceId,
  currentNodeId,
  enabled,
  targetId,
  onEnabledChange,
  onTargetChange,
}: {
  scriptSlug: string;
  currentInstanceId?: number;
  currentNodeId: number;
  enabled: boolean;
  targetId: string;
  onEnabledChange: (v: boolean) => void;
  onTargetChange: (v: string) => void;
}) {
  const { data, isLoading } = useInstances({ script_slug: scriptSlug });
  const { data: nodesData } = useNodes();

  const nodeLabel = useMemo(() => {
    const map = new Map<number, string>();
    (nodesData?.items ?? []).forEach((n) => {
      map.set(n.id, n.is_local ? `${n.name || n.slug} (本地)` : n.name || n.slug);
    });
    return map;
  }, [nodesData]);

  // 候选:同脚本 + 不是自己 + 不在同一节点(与后端 validate_relay_target 同规则)
  const candidates = useMemo(
    () =>
      (data ?? []).filter(
        (i) =>
          i.id !== currentInstanceId &&
          (i.node_id ?? 1) !== (currentNodeId || 1) &&
          // 备用实例自己不能再指备用(后端禁止接力链)
          i.relay_target_instance_id == null,
      ),
    [data, currentInstanceId, currentNodeId],
  );

  const selectedMissing =
    enabled && targetId !== '' && !candidates.some((c) => String(c.id) === targetId);

  return (
    <div className="space-y-2.5 rounded-lg border border-border bg-surface-2/60 p-3.5">
      <label className="flex cursor-pointer items-start gap-2.5">
        <input
          type="checkbox"
          checked={enabled}
          onChange={(e) => onEnabledChange(e.target.checked)}
          className="mt-0.5 h-4 w-4 shrink-0 cursor-pointer rounded border-input accent-primary"
 />
        <span className="min-w-0 space-y-0.5">
          <span className="block text-sm font-medium text-foreground">
            节点掉线时接力到备用实例
          </span>
          <span className="block text-xs text-muted-foreground">
            本实例所在节点掉线或被禁用时,自动改由另一节点上的备用实例执行(备用实例跑
            它自己的配置)。主节点恢复后自动交还。
          </span>
        </span>
      </label>

      {enabled && (
        <div className="space-y-1.5 pl-6">
          <Label htmlFor="meta-relay-target">
            备用实例
            <span className="ml-0.5 text-danger">*</span>
          </Label>
          <select
            id="meta-relay-target"
            value={targetId}
            onChange={(e) => onTargetChange(e.target.value)}
            className="flex h-10 w-full rounded-md border border-input bg-background px-3 py-2 text-sm ring-offset-background focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50"
            disabled={isLoading}
          >
            <option value="">{isLoading ? '加载实例中…' : '请选择…'}</option>
            {candidates.map((i) => (
              <option key={i.id} value={String(i.id)}>
                {i.name} · {nodeLabel.get(i.node_id ?? 1) ?? `节点 ${i.node_id ?? 1}`}
                {i.enabled ? '' : '(禁用中)'}
              </option>
            ))}
          </select>
          {!isLoading && candidates.length === 0 && (
            <p className="text-xs text-warning">
              没有可用的备用实例 —— 请先在**另一个节点**上为本脚本创建一个实例
              (填该节点上抓到的凭证),它可以保持禁用状态。
            </p>
          )}
          {selectedMissing && (
            <p className="text-xs text-warning">
              当前选中的备用实例已不在候选列表(可能被删除,或与本实例改到了同一节点),
              请重新选择。
            </p>
          )}
          <p className="text-xs text-muted-foreground">
            备用实例必须与本实例**同脚本、不同节点**。签到站点的 cookie 常与出口 IP
            绑定,所以备用实例的凭证要用它自己那台机器抓的。
          </p>
        </div>
      )}
    </div>
  );
}

export default InstanceFormSheet;
