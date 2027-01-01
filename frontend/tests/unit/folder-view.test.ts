import assert from 'node:assert/strict';
import { test } from 'node:test';
import type { FolderQuestion, FolderReport, FolderView } from '../../src/features/folder/api.ts';
import { folderStatusCopy, questionCopy } from '../../src/features/folder/copy.ts';
import { isEmpty, questionItems, questionText, statusLine, tableLines } from '../../src/features/folder/view.ts';

function view(changes: Partial<FolderView> = {}): FolderView {
  return {
    folder: '/예시/자료',
    is_default: true,
    state: 'ready',
    reading: null,
    notice: '',
    changing: [],
    report: null,
    ...changes,
  };
}

function report(changes: Partial<FolderReport> = {}): FolderReport {
  return {
    data_db: '/예시/data.sqlite',
    documents_db: '/예시/documents.sqlite',
    tables: [],
    documents: [],
    questions: [],
    not_loaded: [],
    waiting: [],
    copies: [],
    kept: [],
    answers: [],
    ...changes,
  };
}

function question(changes: Partial<FolderQuestion>): FolderQuestion {
  return { id: 'q', kind: 'join', subject: '', title: '서버 문장', items: [], choices: [], suggested_name: '', ...changes };
}

test('the status line says which file is being read', () => {
  const one = statusLine(view({ state: 'reading', reading: { path: '매출.csv', number: 1, total: 1 } }));
  assert.deepEqual(one, { message: '"매출.csv"를 정리하는 중이에요', tone: 'busy' });
  const many = statusLine(view({ state: 'reading', reading: { path: '보고.zip', number: 2, total: 12 } }));
  assert.equal(many.message, '"보고.zip"을 정리하는 중이에요 · 파일 12개 중 2번째');
  const asked = statusLine(view({ state: 'reading', reading: { path: '보고.zip', number: 2, total: 12 } }), true);
  assert.equal(asked.message, '"보고.zip"을 다 읽으면 바로 할게요');
});

test('the status line has a sentence for every state', () => {
  assert.deepEqual(statusLine(view()), { message: folderStatusCopy.ready, tone: 'idle' });
  assert.equal(statusLine(view({ changing: ['가.csv', '나.csv'] })).message, folderStatusCopy.changing(2));
  assert.deepEqual(statusLine(view({ state: 'starting' })), { message: folderStatusCopy.starting, tone: 'busy' });
  // The last file was finished between the two questions to the server.
  assert.equal(statusLine(view({ state: 'reading' })).message, folderStatusCopy.starting);
  assert.deepEqual(statusLine(view({ state: 'busy' })), { message: folderStatusCopy.busy, tone: 'idle' });
  assert.deepEqual(statusLine(view({ state: 'missing' })), { message: folderStatusCopy.missing, tone: 'warning' });
  assert.deepEqual(statusLine(view({ state: 'stopped' })), { message: folderStatusCopy.stopped, tone: 'warning' });
});

test('a folder is empty until a file shows up anywhere the user should look', () => {
  const file = { path: '가.pdf', note: '', can_retry: false };
  assert.equal(isEmpty(report()), true);
  assert.equal(isEmpty(report({ copies: [file], kept: [file] })), true);
  assert.equal(isEmpty(report({ not_loaded: [file] })), false);
  assert.equal(isEmpty(report({ documents: [file] })), false);
  assert.equal(isEmpty(report({ waiting: [file] })), false);
});

test('each kind of question has its own sentence', () => {
  const join = questionText(question({ kind: 'join', items: ['1월.csv', '2월.csv'] }));
  assert.equal(join.title, '열이 같은 표 2개를 한 표로 이을까요?');
  // macOS writes Korean file names in separate letters; the sentence still picks the right particle.
  const form = questionText(question({ kind: 'form', subject: '주간 보고서'.normalize('NFD') }));
  assert.equal(form.title, '"주간 보고서"는 표로 보기 어려워요. 어떻게 할까요?');
  const gone = questionText(question({ kind: 'gone', items: ['가.csv'] }));
  assert.equal(gone.title, questionCopy.gone.title(1));
  const later = questionText(question({ kind: 'later' as FolderQuestion['kind'] }));
  assert.deepEqual(later, { title: '서버 문장', hint: '' });
});

test('a workbook question lists its sheets, the others list files', () => {
  assert.deepEqual(questionItems(question({ kind: 'form', items: ['표지'] })), ['시트 "표지"']);
  assert.deepEqual(questionItems(question({ kind: 'gone', items: ['가.csv'] })), ['가.csv']);
});

test('a table says its size, files, hidden columns and set-aside rows', () => {
  const table = { name: '매출', files: ['1월.csv'], rows: 1234, held_rows: 0, masked_columns: [] };
  assert.deepEqual(tableLines(table), ['1,234행 · 1월.csv']);
  assert.deepEqual(
    tableLines({ ...table, files: ['1월.csv', '2월.csv', '3월.csv'], held_rows: 2, masked_columns: ['이름', '전화번호'] }),
    ['1,234행 · 1월.csv 외 2개', '가린 열: 이름, 전화번호', '형식이 달라 따로 적어 둔 행 2개'],
  );
});
