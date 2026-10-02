/** Test-only source inspection. TypeScript's AST distinguishes real strings from comments. */
import { readFileSync, readdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import ts from 'typescript';

export const SOURCE_ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
export function sourceFile(relative: string): ts.SourceFile {
  return parseSource(relative, readFileSync(join(SOURCE_ROOT, relative), 'utf8'));
}
export function parseSource(name: string, text: string): ts.SourceFile {
  return ts.createSourceFile(name, text, ts.ScriptTarget.Latest, true, name.endsWith('.tsx') ? ts.ScriptKind.TSX : ts.ScriptKind.TS);
}
export function descendants<T extends ts.Node>(root: ts.Node, predicate: (node: ts.Node) => node is T): T[] {
  const result: T[] = [];
  function visit(node: ts.Node) {
    if (predicate(node)) result.push(node);
    ts.forEachChild(node, visit);
  }
  visit(root);
  return result;
}
export function runtimeText(file: ts.SourceFile): Array<{ text: string; line: number }> {
  const nodes = descendants(file, (node): node is ts.StringLiteralLike | ts.TemplateHead | ts.TemplateMiddle | ts.TemplateTail | ts.JsxText =>
    ts.isStringLiteralLike(node) || ts.isTemplateHead(node) || ts.isTemplateMiddle(node) || ts.isTemplateTail(node) || ts.isJsxText(node));
  return nodes.map((node) => ({
    // JSX numeric entities also become rendered characters, not harmless source spelling.
    text: node.text.replace(/&#(x[\da-f]+|\d+);/gi, (_match, encoded: string) => {
      const value = encoded.toLowerCase().startsWith('x') ? Number.parseInt(encoded.slice(1), 16) : Number.parseInt(encoded, 10);
      return value >= 0 && value <= 0x10ffff ? String.fromCodePoint(value) : '';
    }),
    line: file.getLineAndCharacterOfPosition(node.getStart(file)).line + 1,
  }));
}
export const EMOJI = /\p{Extended_Pictographic}|\p{Regional_Indicator}|\p{Emoji_Modifier}|\uFE0F|\u200D|\u20E3/u;

export function productionSourceFiles(): string[] {
  const files: string[] = [];
  function walk(directory: string, prefix = '') {
    for (const entry of readdirSync(directory, { withFileTypes: true })) {
      const relative = prefix ? `${prefix}/${entry.name}` : entry.name;
      if (entry.isDirectory()) {
        if (!['test', 'tests', '__tests__', 'mocks', '__mocks__'].includes(entry.name)) walk(join(directory, entry.name), relative);
      } else if (/\.(ts|tsx)$/.test(entry.name)
        && !/\.d\.ts$|\.(test|spec)\.tsx?$|(?:^|[-.])fixtures\.tsx?$/.test(entry.name)) files.push(relative);
    }
  }
  walk(SOURCE_ROOT);
  return files.sort();
}
