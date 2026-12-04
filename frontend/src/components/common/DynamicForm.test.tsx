import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import DynamicForm from './DynamicForm';
import type { ScriptField } from '@/api/hooks/scripts';

const fields: ScriptField[] = [
  { key: 'username', label: '用户名', type: 'string', required: false },
  { key: 'password', label: '密码', type: 'secret', required: false },
  { key: 'proxy', label: '出口代理', type: 'string', required: false },
  { key: 'note', label: '备注', type: 'string', required: false },
];

describe('DynamicForm 编辑模式清空可选字符串字段', () => {
  it('清空原本填过值的 proxy 后显式提交空串，不丢弃 key；未修改的 secret 仍不提交', async () => {
    const onSubmit = vi.fn();
    render(
      <DynamicForm
        mode="edit"
        fields={fields}
        initialValues={{
          username: 'alice',
          password: null,
          proxy: 'socks5://127.0.0.1:41080',
        }}
        secretsSet={{ password: true }}
        onSubmit={onSubmit}
        submitLabel="保存修改"
      />,
    );

    const proxyInput = screen.getByLabelText('出口代理') as HTMLInputElement;
    expect(proxyInput.value).toBe('socks5://127.0.0.1:41080');

    fireEvent.change(proxyInput, { target: { value: '' } });
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }));

    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    const submitted = onSubmit.mock.calls[0]?.[0] as Record<string, unknown>;
    expect(submitted).toBeDefined();
    expect(submitted.proxy).toBe('');
    expect(submitted.username).toBe('alice');
    expect('password' in submitted).toBe(false);
    // 原本就未填过的可选字段仍不冗余提交
    expect('note' in submitted).toBe(false);
  });
});
