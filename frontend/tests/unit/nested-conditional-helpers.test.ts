import assert from 'node:assert/strict';
import { test } from 'node:test';
import { activityBadge, activityStatus } from '../../src/components/AppTabs/appTabStatus.ts';
import { resultCopy } from '../../src/features/database/copy.ts';
import { docFormatFor } from '../../src/features/search/formats.ts';

test('activityStatus keeps busy and error ahead of a finished tab', () => {
  assert.equal(activityStatus(true, true, true), 'busy');
  assert.equal(activityStatus(false, true, true), 'error');
  assert.equal(activityStatus(false, false, true), 'done');
  assert.equal(activityStatus(false, false, false), 'idle');
});

test('activityBadge names every non-idle status', () => {
  assert.equal(activityBadge('busy'), '◐');
  assert.equal(activityBadge('done'), '✓');
  assert.equal(activityBadge('error'), '!');
  assert.equal(activityBadge('idle'), '!');
});

test('docFormatFor reads bare, dotted and file-name forms alike', () => {
  assert.equal(docFormatFor('pdf'), 'pdf');
  assert.equal(docFormatFor('report.DOCX'), 'word');
  assert.equal(docFormatFor('.hwp'), 'hwp');
  assert.equal(docFormatFor('deck.pptx'), 'powerpoint');
  assert.equal(docFormatFor('sheet.xlsx'), 'excel');
  assert.equal(docFormatFor('notes.txt'), 'pdf');
  assert.equal(docFormatFor('word'), 'pdf');
});

test('pkRow copy keeps every surrogate sentence unchanged', () => {
  const { pkRow } = resultCopy.relations;
  assert.equal(pkRow('표', ['a', 'b'], null), '표: a, b');
  assert.equal(
    pkRow('표', ['a', 'b'], '일련번호'),
    '표: 자동 일련번호를 새로 만들어요 (후보: a, b)',
  );
  assert.equal(
    pkRow('표', ['a'], 'id'),
    '표: 자동 일련번호(id)를 새로 만들어요 (후보: a)',
  );
});
