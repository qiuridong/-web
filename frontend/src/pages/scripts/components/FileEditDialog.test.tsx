import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { FileEditDialog, MAX_FILE_BYTES } from './FileEditDialog';
import { MAX_FILE_BYTES as UPLOAD_MAX_FILE_BYTES, MAX_ZIP_ENTRIES, MAX_ZIP_TOTAL_BYTES } from './UploadScriptDialog';

let mockContent: string | undefined = '你好世界';

vi.mock('@/api/hooks/useScriptFiles', () => ({
  useScriptFile: () => ({
    data: mockContent,
    isLoading: false,
    isError: false,
    error: null,
  }),
  useScriptFileSave: () => ({
    isPending: false,
    mutateAsync: vi.fn(),
    reset: vi.fn(),
  }),
}));

vi.mock('./CodeMirrorLazy', () => ({
  default: ({
    value,
    onChange,
  }: {
    value: string;
    onChange?: (next: string) => void;
  }) => (
    <textarea
      aria-label="mock-editor"
      value={value}
      onChange={(e) => onChange?.(e.target.value)}
    />
  ),
}));

describe('脚本编辑器与上传体积四端统一契约', () => {
  it('同步四端统一的脚本包与单文件体积上限常量', () => {
    expect(MAX_FILE_BYTES).toBe(2 * 1024 * 1024);
    expect(UPLOAD_MAX_FILE_BYTES).toBe(2 * 1024 * 1024);
    expect(MAX_ZIP_TOTAL_BYTES).toBe(5 * 1024 * 1024);
    expect(MAX_ZIP_ENTRIES).toBe(500);
  });

  it('按 UTF-8 真实字节计算多字节中文大小，且清空文本时显示 0 B 而非回退旧 meta.size', async () => {
    mockContent = '你好世界'; // 4 个汉字 = 12 UTF-8 字节（而非 string.length 的 4）
    render(
      <FileEditDialog
        open
        onOpenChange={() => {}}
        slug="demo"
        path="main.py"
        meta={{ path: 'main.py', size: 512, mtime: '2026-12-11T00:00:00Z', editable: true }}
      />,
    );

    expect(screen.getByText('12 B / 2.0 MiB')).toBeVisible();

    const editor = await screen.findByLabelText('mock-editor');
    fireEvent.change(editor, { target: { value: '' } });

    expect(screen.getByText('0 B / 2.0 MiB')).toBeVisible();
  });
});
