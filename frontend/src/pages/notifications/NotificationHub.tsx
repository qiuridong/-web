/**
 * /notifications — 通知中心
 *
 * 渠道(推送到哪里)与规则(什么事件推送)两个分段标签;
 * /notifications/channels/:id 深链默认停在渠道标签。
 */
import { useState } from 'react';
import { Bell, BellRing, Workflow } from 'lucide-react';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import PageHeader from '@/components/common/PageHeader';
import { PageShell } from '@/components/layout/PageShell';
import { ChannelsPanel } from '@/features/notifications/ChannelsPanel';
import { RulesPanel } from '@/features/notifications/RulesPanel';

type Tab = 'channels' | 'rules';

export function NotificationHub() {
  const [tab, setTab] = useState<Tab>('channels');

  return (
    <PageShell>
      <PageHeader
        title="通知"
        icon={Bell}
        description="签到成功、失败或节点异常时，把结果推送到你常用的渠道。渠道负责送达，规则决定何时推送。"
      />

      <Tabs value={tab} onValueChange={(v) => setTab(v as Tab)} className="w-full">
        <TabsList className="h-11">
          <TabsTrigger value="channels" className="px-4">
            <BellRing aria-hidden />
            推送渠道
          </TabsTrigger>
          <TabsTrigger value="rules" className="px-4">
            <Workflow aria-hidden />
            通知规则
          </TabsTrigger>
        </TabsList>

        <TabsContent value="channels" className="mt-5">
          <ChannelsPanel />
        </TabsContent>

        <TabsContent value="rules" className="mt-5">
          <RulesPanel />
        </TabsContent>
      </Tabs>
    </PageShell>
  );
}

export default NotificationHub;
