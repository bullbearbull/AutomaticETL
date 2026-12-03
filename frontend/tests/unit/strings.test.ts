import assert from 'node:assert/strict';
import { test } from 'node:test';
import { displayText } from '../../src/lib/strings.ts';

test('displayText keeps strings, numbers and booleans as String() shows them', () => {
  assert.equal(displayText('보고서.pdf'), '보고서.pdf');
  assert.equal(displayText(''), '');
  assert.equal(displayText(42), '42');
  assert.equal(displayText(0), '0');
  assert.equal(displayText(-1.5), '-1.5');
  assert.equal(displayText(true), 'true');
  assert.equal(displayText(false), 'false');
});

test('displayText shows an Error by its message', () => {
  assert.equal(displayText(new Error('파일을 읽지 못했어요.')), '파일을 읽지 못했어요.');
  assert.equal(displayText(new DOMException('A requested file could not be found.', 'NotFoundError')), 'A requested file could not be found.');
});

test('displayText shows a plain object as JSON', () => {
  assert.equal(displayText({ code: 3, detail: '없다' }), '{"code":3,"detail":"없다"}');
  assert.equal(displayText([1, 'two']), '[1,"two"]');
});

test('displayText uses the fallback when the object has no JSON form', () => {
  const circular: Record<string, unknown> = { name: 'loop' };
  circular.self = circular;
  assert.equal(displayText(circular), '');
  assert.equal(displayText(circular, 'unknown'), 'unknown');
  assert.equal(displayText(1n), '');
  assert.equal(displayText(1n, 'big'), 'big');
});

test('displayText uses the fallback for null, undefined and symbols', () => {
  assert.equal(displayText(null), '');
  assert.equal(displayText(undefined), '');
  assert.equal(displayText(null, '없음'), '없음');
  assert.equal(displayText(undefined, '없음'), '없음');
  assert.equal(displayText(Symbol('s')), '');
});
