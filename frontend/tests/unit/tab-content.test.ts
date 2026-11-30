/**
 * TabContent needs a browser to render, and the unit tests run in Node, so
 * these tests read its source and check the two paths that report a tab as
 * holding nothing: the error boundary, and a screen that unmounts.
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

const source = readFileSync(fileURLToPath(new URL('../../src/app/TabContent.tsx', import.meta.url)), 'utf8');

/** The body of a class or function declaration, from its first `{` to the matching `}`. */
function bodyOf(header: string): string {
  const start = source.indexOf(header);
  assert.notEqual(start, -1, `TabContent.tsx has no ${header}`);
  const afterParams = source.indexOf(') {', start);
  const afterAssignment = source.indexOf('= {', start);
  const afterArrow = source.indexOf('=> {', start);
  const afterExtends = source.indexOf('extends', start);
  const opening = [afterParams, afterAssignment, afterArrow, afterExtends].filter((index) => index !== -1);
  assert.notEqual(opening.length, 0, `${header} has no body`);
  const open = source.indexOf('{', Math.min(...opening));
  let depth = 0;
  for (let i = open; i < source.length; i++) {
    if (source[i] === '{') depth += 1;
    else if (source[i] === '}') {
      depth -= 1;
      if (depth === 0) return source.slice(open, i + 1);
    }
  }
  throw new Error(`${header} does not close`);
}

test('the error boundary reports that the tab holds nothing when it shows its notice', () => {
  const boundary = bodyOf('class TabErrorBoundary extends Component');
  assert.match(boundary, /getDerivedStateFromError\(/);
  assert.match(boundary, /componentDidCatch\(\)[^{]*\{\s*this\.props\.onError\(\);\s*\}/);
});

test('the boundary gets the clear from TabContent, which sends it for this tab only', () => {
  assert.match(source, /<TabErrorBoundary[^>]*onError=\{reportNoHolds\}/);
  assert.match(source, /const reportNoHolds = \(\) => onHoldsChange\?\.\(false\);/);
  assert.equal((source.match(/onHoldsChange\?\.?\(false\)/g) ?? []).length, 2, 'both the unmount and the boundary report');
});

test('a screen that unmounts reports that it holds nothing, once it has rendered', () => {
  const screen = bodyOf('function ReportingScreen(');
  assert.match(screen, /useEffect\(\(\) => \{\s*shown\.current = true;\s*return \(\) => \{\s*if \(shown\.current\) onHoldsChange\?\.\(false\);/);
  assert.match(source, /<ReportingScreen key=\{generation\} Screen=\{Screen\} onHoldsChange=\{onHoldsChange\} \/>/);
});

test('a retry replaces the screen, so the failed one unmounts', () => {
  const retry = bodyOf('const retry = () =>');
  assert.match(retry, /setGeneration\(\(current\) => current \+ 1\);/);
});
