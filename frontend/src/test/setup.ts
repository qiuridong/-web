import '@testing-library/jest-dom/vitest';

import { cleanup } from '@testing-library/react';
import { afterEach } from 'vitest';

/**
 * 每个测试后卸载已挂载的组件树。
 *
 * ⚠️ 为什么必须显式写(2026-08-24):
 * `@testing-library/react` 只在检测到全局 `afterEach`(即 vitest `globals: true`)
 * 时才自动注册 cleanup。本项目 `vitest.config.ts` **没有**开 globals,
 * 所以自动 cleanup 从未生效 —— 同一文件内多个 `render()` 的 DOM 会累积,
 * 导致 `getByRole` 报 "found multiple elements"(看起来像组件 bug,实则测试环境问题)。
 *
 * 之前只有 2 个测试文件、每文件 1 个 render,所以一直没暴露。
 */
afterEach(() => {
  cleanup();
});
