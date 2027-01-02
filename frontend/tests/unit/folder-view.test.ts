import assert from 'node:assert/strict';
import { test } from 'node:test';
import type {
  AiOffer,
  FolderAi,
  FolderDocument,
  FolderQuestion,
  FolderReport,
  FolderTable,
  FolderView,
  OfferedDownload,
} from '../../src/features/folder/api.ts';
import { aiCopy, folderStatusCopy, questionCopy } from '../../src/features/folder/copy.ts';
import {
  aiLine,
  chosenLabels,
  columnsLine,
  documentFix,
  documentLabels,
  downloadText,
  isEmpty,
  isLabelQuestion,
  labelRows,
  modelText,
  offeredModels,
  questionItem,
  questionText,
  statusLine,
  tableFixes,
  tableLabels,
  tableLines,
} from '../../src/features/folder/view.ts';

function view(changes: Partial<FolderView> = {}): FolderView {
  return {
    folder: '/예시/자료',
    is_default: true,
    state: 'ready',
    reading: null,
    notice: '',
    changing: [],
    ai: ai(),
    document_types: [],
    report: null,
    ...changes,
  };
}

function ai(changes: Partial<FolderAi> = {}): FolderAi {
  return {
    state: 'off',
    model: '',
    decided: false,
    asking: null,
    getting: null,
    spare_bytes: 0,
    notice: '',
    ...changes,
  };
}

function table(changes: Partial<FolderTable> = {}): FolderTable {
  return {
    name: '매출',
    files: ['1월.csv'],
    rows: 1234,
    held_rows: 0,
    masked_columns: [],
    label: null,
    columns: [],
    ...changes,
  };
}

function document(changes: Partial<FolderDocument> = {}): FolderDocument {
  return { path: '가.pdf', note: '', can_retry: false, type: null, date: null, ...changes };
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
  return {
    id: 'q',
    kind: 'join',
    subject: '',
    title: '서버 문장',
    items: [],
    choices: [],
    suggested_name: '',
    suggested: '',
    suggested_by: '',
    about: '',
    ...changes,
  };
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
  assert.equal(isEmpty(report({ documents: [document()] })), false);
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
  const mask = questionText(question({ kind: 'mask', about: 'TCH(강사 이름)' }));
  assert.equal(mask.title, '"TCH(강사 이름)" 열에 개인정보가 들어 있을 수 있어요. 가릴까요?');
  const later = questionText(question({ kind: 'later' as FolderQuestion['kind'] }));
  assert.deepEqual(later, { title: '서버 문장', hint: '' });
});

test('a workbook question lists its sheets, the others list files', () => {
  assert.equal(questionItem('form', '표지'), '시트 "표지"');
  assert.equal(questionItem('gone', '매출.csv'.normalize('NFD')), '매출.csv');
});

test('a table says its size, files, hidden columns and set-aside rows', () => {
  assert.deepEqual(tableLines(table()), ['1,234행 · 1월.csv']);
  assert.deepEqual(
    tableLines(table({ files: ['1월.csv', '2월.csv', '3월.csv'], held_rows: 2, masked_columns: ['이름', '전화번호'] })),
    ['1,234행 · 1월.csv 외 2개', '가린 열: 이름, 전화번호', '형식이 달라 따로 적어 둔 행 2개'],
  );
});

const NAMED = table({
  masked_columns: ['tel', 'TCH'],
  label: { value: '고객 명부', made_by: 'ai' },
  columns: [
    { name: 'TCH', label: { value: '강사 이름', made_by: 'ai' }, is_hidden: true, hidden_by: 'ai' },
    { name: 'tel', label: { value: '전화번호', made_by: 'user' }, is_hidden: true, hidden_by: null },
    { name: 'memo', label: null, is_hidden: true, hidden_by: 'user' },
  ],
});

test('a table says who chose to hide more columns and what the columns mean', () => {
  assert.deepEqual(tableLines(NAMED).slice(2), [
    'AI가 이름을 읽고 더 가린 열: TCH',
    '직접 정해 더 가린 열: memo',
  ]);
  assert.deepEqual(columnsLine(NAMED), { names: 'TCH(강사 이름), tel(전화번호)', byAi: true });
  assert.equal(columnsLine(table()), null);
  const wide = Array.from({ length: 9 }, (_, n) => ({
    name: `C${n}`,
    label: { value: `열${n}`, made_by: 'user' as const },
    is_hidden: false,
    hidden_by: null,
  }));
  const line = columnsLine(table({ columns: wide }));
  assert.equal(line?.names, 'C0(열0), C1(열1), C2(열2), C3(열3), C4(열4), C5(열5) 외 3개');
  assert.equal(line?.byAi, false);
});

test('only what was changed about a table is sent', () => {
  const now = tableLabels(NAMED);
  assert.deepEqual(tableFixes(NAMED, now, now), []);
  const written = {
    name: ' 고객 ',
    columns: {
      TCH: { name: '담당자', isHidden: false },
      tel: { name: ' ', isHidden: true },
      memo: { name: '', isHidden: false },
    },
  };
  assert.deepEqual(tableFixes(NAMED, now, written), [
    { table: '매출', name: '고객' },
    { table: '매출', column: 'TCH', name: '담당자', hide: false },
    { table: '매출', column: 'memo', hide: false },
  ]);
  assert.deepEqual(tableFixes(NAMED, now, { name: '', columns: {} }), []);
});

const TYPES = [
  { value: 'contract', label: '계약서' },
  { value: 'report', label: '보고서' },
];

test('only what was changed about a document is sent', () => {
  const file = document({
    type: { value: '계약서', made_by: 'ai' },
    date: { value: '2031-03-05', made_by: 'rule' },
  });
  const now = documentLabels(file, TYPES);
  assert.deepEqual(now, { type: 'contract', date: '2031-03-05' });
  assert.equal(documentFix(file, now, now), null);
  assert.deepEqual(documentFix(file, now, { ...now, type: 'report' }), { path: '가.pdf', type: 'report' });
  assert.deepEqual(documentFix(file, now, { ...now, date: '' }), { path: '가.pdf', date: 'none' });
  const plain = document();
  const none = documentLabels(plain, TYPES);
  assert.deepEqual(none, { type: '', date: '' });
  assert.deepEqual(documentFix(plain, none, { type: '', date: '2031-04-01' }), {
    path: '가.pdf',
    date: '2031-04-01',
  });
});

test('questions about one document are one row of the checklist', () => {
  const asked = [
    question({ id: 't1', kind: 'type', subject: '가.pdf', about: '가.pdf', suggested: 'contract', suggested_by: 'ai' }),
    question({ id: 'd1', kind: 'date', subject: '가.pdf', about: '가.pdf', suggested: '2031-03-05', suggested_by: 'ai' }),
    question({ id: 't2', kind: 'type', subject: '나.pdf', about: '나.pdf' }),
    question({ id: 'd3', kind: 'date', subject: '다.pdf', about: '다.pdf', suggested: '2031-05-01', suggested_by: 'ai' }),
    question({ id: 'j', kind: 'join' }),
  ];
  assert.deepEqual(asked.map(isLabelQuestion), [true, true, true, true, false]);
  const rows = labelRows(asked);
  assert.deepEqual(
    rows.map(({ name, type, date }) => [name, type?.id, date?.id]),
    [
      ['가.pdf', 't1', 'd1'],
      ['나.pdf', 't2', undefined],
      ['다.pdf', undefined, 'd3'],
    ],
  );
  // The type nobody chose is not sent.
  assert.deepEqual(chosenLabels(rows, {}), {
    answers: { t1: 'contract', d1: '2031-03-05', d3: '2031-05-01' },
    count: 2,
  });
  assert.deepEqual(chosenLabels(rows, { t1: 'report', d1: '', t2: 'report' }), {
    answers: { t1: 'report', d1: 'none', t2: 'report', d3: '2031-05-01' },
    count: 3,
  });
});

test('the AI line says what it is doing', () => {
  const asking = ai({ state: 'asking', asking: { about: '가.pdf', number: 3, total: 12 } });
  assert.deepEqual(aiLine(asking), {
    message: '"가.pdf"에 이름표를 붙이는 중이에요 · 12개 중 3번째',
    isBusy: true,
  });
  const getting = ai({ state: 'getting', getting: { done_bytes: 1_249_000_000, total_bytes: 3_370_000_000 } });
  assert.deepEqual(aiLine(getting), {
    message: 'AI를 받는 중이에요 · 3.4GB 중 1.2GB (37%)',
    isBusy: true,
  });
  assert.deepEqual(aiLine(ai({ state: 'ready' })), { message: aiCopy.ready, isBusy: false });
  assert.deepEqual(aiLine(ai({ state: 'stopped' })), { message: aiCopy.stopped, isBusy: false });
});

test('the models of all servers are in one list with their sizes', () => {
  const small = { name: 'small', size_bytes: 0, is_full: false };
  const large = { name: 'large', size_bytes: 3_349_516_256, is_full: true };
  const offer: AiOffer = {
    servers: [
      { title: 'Ollama', url: 'http://127.0.0.1:1', models: [small, large], cloud_models: 1 },
      { title: 'llama-server', url: 'http://127.0.0.1:2', models: [large], cloud_models: 0 },
    ],
    suggested: { url: 'http://127.0.0.1:2', model: 'large' },
    advice: { title: '예시', ollama_name: '예시' },
    downloads: [],
  };
  const found = offeredModels(offer);
  assert.deepEqual(
    found.map((one) => one.isSuggested),
    [false, false, true],
  );
  assert.equal(new Set(found.map((one) => one.key)).size, 3);
  assert.deepEqual(found.map((one) => modelText(one.model)), ['small', 'large (3.3GB)', 'large (3.3GB)']);
});

test('a model to download says how much is to come and whether it fits', () => {
  const model: OfferedDownload = { name: 'A', left_bytes: 3_370_000_000, is_full: true, is_suggested: true };
  assert.equal(downloadText(model), 'A (3.4GB 받기, 추천)');
  assert.equal(downloadText({ ...model, is_suggested: false }), 'A (3.4GB 받기)');
  assert.equal(downloadText({ ...model, left_bytes: 0, is_suggested: false }), 'A (받아 둠)');
});
