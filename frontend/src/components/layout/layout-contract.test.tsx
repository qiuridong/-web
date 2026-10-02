/** Layout invariants, not the former implementation's hardcoded 1440px class string. */
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import postcss, { type Document, type Rule } from 'postcss';
import ts from 'typescript';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { PageShell } from './PageShell';
import { FilterRail } from '@/components/common/FilterRail';
import { descendants, runtimeText, SOURCE_ROOT, sourceFile } from '@/test/source-contract';

const css = postcss.parse(readFileSync(join(SOURCE_ROOT, 'app/layout.css'), 'utf8'));
const foundation = postcss.parse(readFileSync(join(SOURCE_ROOT, 'app/index.css'), 'utf8'));

function propertiesAt(selector: string, viewport: number): Record<string, string> {
  const properties: Record<string, string> = {};
  css.walkRules((rule: Rule) => {
    if (!rule.selector.split(',').map((value) => value.trim()).includes(selector)) return;
    let parent: Rule['parent'] | Document = rule.parent;
    while (parent) {
      if (parent.type === 'atrule' && parent.name === 'media') {
        const min = parent.params.match(/min-width\s*:\s*(\d+)px/);
        const max = parent.params.match(/max-width\s*:\s*(\d+)px/);
        if ((min && viewport < Number(min[1])) || (max && viewport > Number(max[1]))) return;
      }
      parent = parent.parent;
    }
    rule.walkDecls((declaration) => { properties[declaration.prop] = declaration.value; });
  });
  return properties;
}
function horizontalPadding(value: string): [number, number] {
  const parts = value.split(/\s+/).map((item) => Number.parseFloat(item));
  const right = parts[1] ?? parts[0] ?? 0;
  const left = parts[3] ?? right;
  return [left, right];
}
function className(opening: ts.JsxOpeningLikeElement): string {
  const attr = opening.attributes.properties.find((item): item is ts.JsxAttribute => ts.isJsxAttribute(item) && item.name.getText() === 'className');
  return attr?.initializer && ts.isStringLiteral(attr.initializer) ? attr.initializer.text : '';
}

describe('Aurora 布局：唯一水平内边距与移动端空间', () => {
  it('真实AppLayout将Outlet放在唯一app-page，外层main负责滚动和跳转焦点', () => {
    const file = sourceFile('components/layout/AppLayout.tsx');
    const elements = descendants(file, ts.isJsxElement);
    const shells = elements.filter((element) => className(element.openingElement).split(/\s+/).includes('app-page'));
    expect(shells).toHaveLength(1);
    const shell = shells[0]!;
    const outlets = descendants(shell, ts.isJsxSelfClosingElement).filter((element) => element.tagName.getText(file) === 'Outlet');
    expect(outlets).toHaveLength(1);
    expect(ts.isJsxElement(shell.parent)).toBe(true);
    const main = shell.parent as ts.JsxElement;
    expect(main.openingElement.tagName.getText(file)).toBe('main');
    expect(className(main.openingElement)).toContain('app-scroll');
    expect(main.openingElement.getText(file)).toContain('id="workspace-content"');
    expect(main.openingElement.getText(file)).toContain('tabIndex={-1}');
  });
  it('手机与桌面都有有效边距，手机不沿用桌面宽边距且内容宽度有保障', () => {
    const mobile = propertiesAt('.app-page', 360);
    const desktop = propertiesAt('.app-page', 1440);
    const [mobileLeft, mobileRight] = horizontalPadding(mobile.padding ?? '0');
    const [desktopLeft, desktopRight] = horizontalPadding(desktop.padding ?? '0');
    expect(mobileLeft).toBeGreaterThanOrEqual(12);
    expect(mobileRight).toBeGreaterThanOrEqual(12);
    expect(mobileLeft).toBeLessThanOrEqual(24);
    expect(mobileRight).toBeLessThanOrEqual(24);
    expect(desktopLeft).toBeGreaterThan(mobileLeft);
    expect(desktopRight).toBeGreaterThan(mobileRight);
    expect(360 - mobileLeft - mobileRight).toBeGreaterThanOrEqual(312);
    expect(mobile.width).toBe('100%');
    expect(desktop.margin).toContain('auto');
    expect(Number.parseFloat(desktop['max-width'] ?? '0')).toBeGreaterThan(1000);
  });
  it('app-scroll只承担滚动，不与app-page叠加水平padding', () => {
    const props = propertiesAt('.app-scroll', 360);
    expect(props.overflow).toBe('auto');
    expect(props['min-height']).toBe('0');
    expect(props.padding).toBeUndefined();
    expect(props['padding-left']).toBeUndefined();
    expect(props['padding-right']).toBeUndefined();
  });
  it('PageShell仅保留安全区，不再添加固定水平padding或扩大页面宽度', () => {
    const { container } = render(<PageShell><span>页面内容</span></PageShell>);
    const shell = container.firstElementChild!;
    expect(shell).toHaveClass('px-safe');
    expect(shell.className).not.toMatch(/(?:^|\s)(?:\w+:)?(?:px|pl|pr)-\d/);
    expect(shell.className).not.toMatch(/max-w-/);
    const strings = runtimeText(sourceFile('components/layout/PageShell.tsx')).map((item) => item.text);
    expect(strings.filter((text) => /(?:^|\s)(?:\w+:)?(?:px|pl|pr)-\d/.test(text))).toEqual([]);
    const rules: string[] = [];
    foundation.walkRules('.px-safe', (rule) => { rules.push(rule.toString()); });
    expect(rules.join('\n')).toContain('safe-area-inset-left');
    expect(rules.join('\n')).toContain('safe-area-inset-right');
  });
  it.each([
    'pages/dashboard/Dashboard.tsx', 'pages/runs/RunList.tsx', 'pages/instances/InstanceList.tsx',
    'pages/nodes/NodeList.tsx', 'pages/monitor/NodeMonitor.tsx', 'pages/scripts/ScriptList.tsx',
    'pages/scripts/ScriptDetail.tsx', 'pages/scripts/ScriptMarketplace.tsx',
    'pages/notifications/NotificationHub.tsx', 'pages/settings/Settings.tsx',
  ])('%s不再叠加有固定水平padding的页面外壳', (relative) => {
    const file = sourceFile(relative);
    const bad = runtimeText(file).filter(({ text }) => /\bmx-auto\b/.test(text) && /\bmax-w-/.test(text) && /(?:^|\s)(?:\w+:)?(?:px|pl|pr)-\d/.test(text));
    expect(bad).toEqual([]);
  });
  it('手机侧栏不挤占内容列，而且抽屉具备无障碍标题与描述', () => {
    expect(propertiesAt('.app-shell', 390).display).toBe('flex');
    expect(propertiesAt('.app-desktop-nav', 390).display).toBe('none');
    expect(propertiesAt('.app-main', 390).width).toBe('100%');
    const file = sourceFile('components/layout/AppLayout.tsx');
    const tags = descendants(file, ts.isJsxOpeningElement).map((element) => element.tagName.getText(file));
    expect(tags).toContain('SheetTitle');
    expect(tags).toContain('SheetDescription');
  });
});

describe('筛选滑轨：依据真实溢出渐隐，不盖异色背景', () => {
  it('宽度未溢出时无mask；右溢出、滚到底、收窄内容后准确更新', () => {
    render(<FilterRail label="布局筛选"><FilterRail.Item><button>筛选内容</button></FilterRail.Item></FilterRail>);
    const group = screen.getByRole('group', { name: '布局筛选' });
    const rail = group.firstElementChild as HTMLElement;
    let width = 300;
    let content = 300;
    let left = 0;
    Object.defineProperties(rail, { clientWidth: { get: () => width }, scrollWidth: { get: () => content }, scrollLeft: { get: () => left } });
    act(() => { fireEvent(window, new Event('resize')); });
    expect(rail.style.maskImage).toBe('');
    content = 600;
    act(() => { fireEvent(window, new Event('resize')); });
    expect(rail.style.maskImage).toContain('transparent 100%');
    expect(rail.style.backgroundImage).toBe('');
    const file = sourceFile('components/common/FilterRail.tsx');
    const propertyNames = descendants(file, ts.isPropertyAssignment).map((property) => property.name.getText(file));
    expect(propertyNames, 'iOS Safari仍需要WebkitMaskImage，不只支持标准maskImage').toContain('WebkitMaskImage');
    left = 300;
    act(() => { fireEvent.scroll(rail); });
    expect(rail.style.maskImage).toContain('transparent 0');
    expect(rail.style.maskImage).not.toContain('transparent 100%');
    width = 700;
    act(() => { fireEvent(window, new Event('resize')); });
    expect(rail.style.maskImage).toBe('');
  });
  it.each(['components/common/FilterRail.tsx', 'components/common/PageHeader.tsx', 'pages/dashboard/Dashboard.tsx'])('%s不使用背景色盖层伪造边缘渐隐', (relative) => {
    const bad = runtimeText(sourceFile(relative)).filter(({ text }) => /\babsolute\b/.test(text) && /\bbg-gradient-to-[lr]\b/.test(text) && /from-\[var\(--(surface|background|card)/.test(text));
    expect(bad).toEqual([]);
  });
});
