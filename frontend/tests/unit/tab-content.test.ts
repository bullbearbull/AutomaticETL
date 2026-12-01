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
  assert.match(source, /<TabErrorBoundary[^>]*onError=\{reportReset\}/);
  assert.match(source, /const reportNoHolds = \(\) => onHoldsChange\?\.\(false\);/);
  assert.match(source, /onActivityChange\?\.\('idle'\)/);
  assert.equal((source.match(/onHoldsChange\?\.?\(false\)/g) ?? []).length, 1, 'the boundary report; the unmount reads the callback through the ref');
});

test('a screen that unmounts reports that it holds nothing, once it has rendered', () => {
  // The effect body is an arrow with no block, so the generic body finder
  // would stop at the first `}` after the parameters.
  const start = source.indexOf('function ReportingScreen(');
  assert.notEqual(start, -1, 'TabContent.tsx has no function ReportingScreen(');
  const open = source.indexOf('{', source.indexOf(') {', start));
  const close = source.indexOf('\n}', open);
  assert.ok(close > open, 'ReportingScreen does not close at the start of a line');
  const screen = source.slice(open, close + 2);
  assert.match(screen, /const latest = useRef\(onHoldsChange\);/);
  assert.match(screen, /useEffect\(\(\) => \{\s*latest\.current = onHoldsChange;\s*\}\);/);
  assert.match(screen, /useEffect\(\(\) => \(\) => latest\.current\?\.\(false\), \[\]\);/);
  assert.match(screen, /useEffect\(\(\) => \(\) => latestActivity\.current\?\.\('idle'\), \[\]\);/);
  // A new callback identity every render must not make the cleanup re-run.
  assert.doesNotMatch(screen, /\[\s*onHoldsChange\s*\]/);
  assert.doesNotMatch(screen, /\[\s*onActivityChange\s*\]/);
  assert.match(source, /<ReportingScreen[\s\S]*Screen=\{Screen\}[\s\S]*onHoldsChange=\{onHoldsChange\}/);
});

test('a retry replaces the screen, so the failed one unmounts', () => {
  const retry = bodyOf('const retry = () =>');
  assert.match(retry, /setGeneration\(\(current\) => current \+ 1\);/);
});
