import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

/*
 * There is no DOM in this test run, so DataTable is checked as source text:
 * an HTML figure may only have its figcaption as the first or last child.
 * A figcaption nested inside a wrapper element breaks that rule.
 */
const source = readFileSync(new URL('../../src/components/DataTable/DataTable.tsx', import.meta.url), 'utf8');

test('DataTable keeps figcaption as the first child of figure', () => {
  const figure = /<figure\b[^>]*>[\s\S]*?(<[A-Za-z][\w.]*)/.exec(source);
  assert.ok(figure, 'a <figure> element is still rendered');
  assert.equal(figure[1], '<figcaption', 'figcaption must directly follow <figure>');

  const open = source.indexOf('<figcaption');
  const close = source.indexOf('</figcaption>');
  assert.ok(open !== -1 && close > open, 'figcaption has an opening and a closing tag');

  // No other element may wrap the figcaption: the header is the figcaption.
  const between = source.slice(0, open);
  const lastOpenTag = /<([A-Za-z][\w.]*)\b[^>]*>\s*$/.exec(between);
  assert.notEqual(lastOpenTag?.[1], 'div', 'figcaption is not nested in a wrapper div');
});

test('DataTable shows the name and the copy button inside the figcaption', () => {
  const caption = source.slice(source.indexOf('<figcaption'), source.indexOf('</figcaption>'));
  assert.match(caption, /\{name\}/, 'the name text is in the figcaption');
  assert.match(caption, /buttonCopy\.copyForExcel/, 'the copy button is in the figcaption');
});
