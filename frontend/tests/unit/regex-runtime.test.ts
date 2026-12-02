/**
 * Guards the line scanners that replaced regexes where a slow (super-linear)
 * pattern was reported: the original patterns are kept here and their
 * outcomes are compared with the current code on representative and
 * randomized input.
 *
 * A pathological 50,000-character input also has to finish within a second.
 * The old patterns take far longer than that on the same input, so the time
 * check fails as soon as one of them comes back.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { downloadFileName, normalizeAnalyzeResponse } from '../../src/features/database/api.ts';
import { extractPiiColumns } from '../../src/features/database/pii.ts';
import { zipFileName } from '../../src/features/extract/api.ts';
import { buildBody } from '../../src/features/extract/body.ts';
import { parsePageSpec } from '../../src/features/extract/settings.ts';
import { cleanPreviewText } from '../../src/features/search/highlight.ts';
import { hasSecondsInMessage } from '../../src/lib/elapsedMessage.ts';
import { endsWithFinalConsonant } from '../../src/lib/korean.ts';

// Time limit for one pathological input, the same margin as the other
// linear-time checks: the scans need a few milliseconds, while a super-linear
// pattern needs many seconds at 50,000 characters.
const LINEAR_TIME_LIMIT_MS = 1000;
const ADVERSARIAL_LENGTH = 50_000;

/** A small deterministic generator, so a failure can be replayed. */
function seededRandom(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (state * 1664525 + 1013904223) >>> 0;
    return state / 0x1_0000_0000;
  };
}

function pick<T>(random: () => number, items: readonly T[]): T {
  return items[Math.floor(random() * items.length)] as T;
}

/**
 * The characters JavaScript's `.` does not match. The patterns compared here
 * never crossed them, so randomized input has to hold them too.
 */
const LINE_SEPARATORS = '\u2028\u2029';

function randomText(random: () => number, alphabet: string, maxLength: number): string {
  const length = Math.floor(random() * (maxLength + 1));
  let out = '';
  for (let index = 0; index < length; index += 1) out += pick(random, alphabet.split(''));
  return out;
}

function duration<T>(run: () => T): { ms: number; result: T } {
  const start = performance.now();
  const result = run();
  return { ms: performance.now() - start, result };
}

// --- the original patterns, with their old callers -------------------------

const OLD_SECONDS_IN_MESSAGE = /\d+(?:\.\d+)?\s*초/;

const OLD_EXTENDED_FILENAME = /(?:^|;)\s*filename\*\s*=\s*([^';]*)'[^';]*'([^;]*)/i;
const OLD_PLAIN_FILENAME = /(?:^|;)\s*filename\s*=\s*(?:"((?:[^"\\]|\\.)*)"|([^;\s]+))/i;

function oldBaseName(name: string): string {
  return (name.split(/[\\/]/).pop() ?? '').trim();
}

function oldFileName(header: string, fallback: string): string {
  const extended = OLD_EXTENDED_FILENAME.exec(header);
  if (extended && (extended[1] ?? '').trim().toLowerCase() === 'utf-8') {
    try {
      const name = oldBaseName(decodeURIComponent((extended[2] ?? '').trim()));
      if (name) return name;
    } catch {
      // Malformed percent encoding: fall through.
    }
  }
  const plain = OLD_PLAIN_FILENAME.exec(header);
  if (plain) {
    const name = oldBaseName((plain[1] ?? plain[2] ?? '').replace(/\\(.)/g, '$1'));
    if (name) return name;
  }
  return fallback;
}

const OLD_PII_NOTE_RE = /^민감\(PII\)\s*컬럼\s*`([^`]+)`\s*\[(L[123])\s*\/\s*([^\]]+)\]:\s*(.*)$/;

const OLD_DASHES = /[~～〜–—−‐-]/g;
const OLD_RANGE_DASH_SPACES = /\s*-\s*/g;
const OLD_SEPARATORS = /[,，、;\s]+/;
const OLD_SINGLE_PAGE = /^\d+$/;
const OLD_PAGE_RANGE = /^(\d+)-(\d+)$/;

const MAX_PAGE_NUMBER = 99999;

function oldParsePageSpec(input: string): { ok: true; spec: string | null } | { ok: false; token: string } {
  const normalized = input.replace(OLD_DASHES, '-').replace(OLD_RANGE_DASH_SPACES, '-').trim();
  if (normalized === '') return { ok: true, spec: null };
  const parts: string[] = [];
  for (const token of normalized.split(OLD_SEPARATORS)) {
    if (token === '') continue;
    const single = OLD_SINGLE_PAGE.exec(token);
    const range = OLD_PAGE_RANGE.exec(token);
    if (single) {
      const page = Number(token);
      if (page < 1 || page > MAX_PAGE_NUMBER) return { ok: false, token };
      parts.push(String(page));
    } else if (range) {
      let start = Number(range[1]);
      let end = Number(range[2]);
      if (start > end) [start, end] = [end, start];
      if (start < 1 || end > MAX_PAGE_NUMBER) return { ok: false, token };
      parts.push(start === end ? String(start) : `${start}-${end}`);
    } else {
      return { ok: false, token };
    }
  }
  return { ok: true, spec: parts.length > 0 ? parts.join(',') : null };
}

const OLD_TRAILING_ASCII_WORD = /([a-zA-Z]+)$/;

/** The old table-border pattern from `cleanPreviewText`. */
const OLD_TABLE_SEPARATOR_RE =
  /^\s*\|(?:\s*:?-{2,}:?\s*\|)+\s*$|^\s*\|?(?:\s*:?-{2,}:?\s*\|)+\s*:?-{2,}:?\s*\|?\s*$/;

const OLD_TITLE_RE = /^#[ \t]+(.*?)[ \t]*$/;

function oldIsPipeTableRow(line: string): boolean {
  const trimmed = line.trim();
  return trimmed.startsWith('|') && trimmed.endsWith('|') && trimmed.length >= 2;
}

/** The old `cleanPreviewText`, kept to compare the table-border decision. */
function oldCleanPreviewText(text: string): string {
  const lines = text.split('\n');
  const isSeparator = lines.map((line) => OLD_TABLE_SEPARATOR_RE.test(line));
  const inTableBlock = new Array<boolean>(lines.length).fill(false);

  let runStart = 0;
  while (runStart < lines.length) {
    if (!isSeparator[runStart] && !oldIsPipeTableRow(lines[runStart]!)) {
      runStart += 1;
      continue;
    }
    let runEnd = runStart;
    let hasSep = false;
    while (runEnd < lines.length && (isSeparator[runEnd] || oldIsPipeTableRow(lines[runEnd]!))) {
      if (isSeparator[runEnd]) hasSep = true;
      runEnd += 1;
    }
    if (hasSep && runEnd - runStart >= 2) {
      for (let j = runStart; j < runEnd; j += 1) inTableBlock[j] = true;
    }
    runStart = runEnd;
  }

  const out: string[] = [];
  for (let i = 0; i < lines.length; i += 1) {
    if (inTableBlock[i] && isSeparator[i]) continue;
    const line = lines[i]!;
    if (inTableBlock[i]) {
      out.push(
        line
          .trim()
          .slice(1, -1)
          .split('|')
          .map((cell) => cell.trim() || '-')
          .join(' · '),
      );
    } else {
      out.push(line);
    }
  }
  return out.join('\n');
}

// --- StatusBar clock: the old `/\d+(?:\.\d+)?\s*초/` test ------------------

interface StatusBarInput {
  message: string;
  startedAt: number | null;
  now: number;
  endedAt: number | null;
}

function oldShowElapsed({ message, startedAt, now, endedAt }: StatusBarInput): boolean {
  const running = startedAt !== null && endedAt === null;
  const elapsed = startedAt === null ? null : Math.max(0, Math.floor(((endedAt ?? now) - startedAt) / 1000));
  return elapsed !== null && (running || (elapsed > 0 && !OLD_SECONDS_IN_MESSAGE.test(message)));
}

/**
 * The current condition in `src/components/StatusBar/StatusBar.tsx`, without
 * the React state: the same scanner the component uses.
 */
function newShowElapsed(input: StatusBarInput): boolean {
  const { message, startedAt, now, endedAt } = input;
  const running = startedAt !== null && endedAt === null;
  const elapsed = startedAt === null ? null : Math.max(0, Math.floor(((endedAt ?? now) - startedAt) / 1000));
  const elapsedInMessage = elapsed !== null && elapsed > 0 ? hasSecondsInMessage(message) : false;
  return elapsed !== null && (running || (elapsed > 0 && !elapsedInMessage));
}

test('the elapsed clock keeps its rule for messages that already hold seconds', () => {
  const messages = [
    '',
    '파일을 읽는 중',
    '2초 남음',
    '2 초 남음',
    '1.5초 남음',
    '1.5 초',
    '1.초',
    '1.',
    '12.5초',
    '1.5  초',
    '1.5\t초',
    '1.5\n초',
    '1.5초초',
    '1.5초 1.5초',
    '1.2.3초',
    '12:30초',
    '-3초',
    '3초',
    '숫자 1,000초',
    '초',
    '1,5초',
  ];
  const random = seededRandom(11);
  const alphabet = `0123456789. 초\t초a월${LINE_SEPARATORS}`;
  for (let count = 0; count < 300; count += 1) {
    messages.push(randomText(random, alphabet, 12));
  }

  for (const message of messages) {
    for (const [startedAt, endedAt] of [[null, null], [0, null], [0, 2000], [0, 300], [0, 500]] as const) {
      const input: StatusBarInput = { message, startedAt, now: 1500, endedAt };
      const label = `${JSON.stringify(message)} started=${startedAt} ended=${endedAt}`;
      assert.equal(newShowElapsed(input), oldShowElapsed(input), label);
    }
  }
});

test('the elapsed clock reads a long message with seconds quickly', () => {
  const messages = [
    '1'.repeat(ADVERSARIAL_LENGTH),
    '1.'.repeat(ADVERSARIAL_LENGTH / 2),
    `${'가'.repeat(ADVERSARIAL_LENGTH)}초`,
    `${'1'.repeat(ADVERSARIAL_LENGTH)}초`,
    `${'1 '.repeat(ADVERSARIAL_LENGTH / 2)}초`,
    `${'1.'.repeat(ADVERSARIAL_LENGTH / 2)}x`,
  ];
  for (const message of messages) {
    const { ms } = duration(() => newShowElapsed({ message, startedAt: 0, now: 5000, endedAt: 4000 }));
    assert.ok(ms < LINEAR_TIME_LIMIT_MS, `message of ${message.length} characters took ${ms}ms`);
  }
});

// --- Content-Disposition `filename*=` and `filename=` ----------------------

test('downloadFileName and zipFileName keep the old Content-Disposition results', () => {
  const headers = [
    '',
    'attachment',
    "attachment; filename*=UTF-8''%EA%B2%B0%EA%B3%BC.sqlite",
    "ATTACHMENT; FILENAME*=utf-8'ko'%ED%91%9C.zip",
    "attachment; filename*=UTF-8'ko'표.zip; size=1",
    "attachment; filename*=UTF-8''a.zip'",
    "attachment; filename*=UTF-8'ko''",
    "attachment; filename*=UTF-8''''",
    "attachment; filename*=UTF-8''",
    "filename*=UTF-8'ko a'b.zip",
    "filename*=UTF-8;a=b'x'c;d",
    "filename*=UTF-8'ko'bad; filename*=UTF-8''%EC%A2%8B.zip",
    "filename*=''a.zip; filename*=UTF-8''b.zip",
    "filename*=UTF-8;x''bad; filename*=UTF-8''real.zip",
    "filename*=UTF-8''a.zip; filename*=UTF-8''b.zip",
    "filename*=\tUTF-8\t''c.zip",
    "attachment; filename=''a.zip",
    "attachment; filename*= ISO-8859-1''x.zip",
    "attachment; filename*=UTF-8''%ZZ",
    "attachment; filename*=UTF-8''../../%EA%B2%B0%EA%B3%BC.zip",
    "attachment; filename*=UTF-8''C:\\\\temp\\\\x.zip",
    'attachment; filename="data.duckdb"',
    'attachment; filename=plain.zip',
    'attachment; filename="a \\"b\\".zip"',
    'attachment; filename="C:\\\\temp\\\\x.zip"',
    'attachment; filename=""',
    'attachment; filename=',
    'attachment; filename="unterminated.zip',
    "attachment; filename=\"safe.zip\"; filename*=UTF-8''%ZZ",
    "attachment; filename*=UTF-8''%ED%91%9C.zip; filename=\"plain.zip\"",
    `attachment; filename="다운로드.pdf"${'; '.repeat(50)}`,
    `${';'.repeat(80)} filename=x.zip`,
  ];
  const random = seededRandom(22);
  const alphabet = `filename*=UTF-8''";\\ ko%2.zip;abc\u00e9${LINE_SEPARATORS}`;
  for (let count = 0; count < 500; count += 1) {
    headers.push(randomText(random, alphabet, 40));
  }

  for (const header of headers) {
    assert.equal(downloadFileName(header, 'fallback.sqlite'), oldFileName(header, 'fallback.sqlite'), header);
    assert.equal(zipFileName(header), oldFileName(header, 'autoetl_bundle.zip'), header);
  }
  assert.equal(downloadFileName(null, 'f.sqlite'), oldFileName('', 'f.sqlite'));
  assert.equal(zipFileName(null), oldFileName('', 'autoetl_bundle.zip'));
});

test('Content-Disposition parsing stays fast on a long header', () => {
  const headers = [
    `attachment; filename*=UTF-8''${'a'.repeat(ADVERSARIAL_LENGTH)}`,
    `attachment; filename*=UTF-8${"'ko'".repeat(ADVERSARIAL_LENGTH / 5)}`,
    `attachment; filename*=UTF-8'${'x'.repeat(ADVERSARIAL_LENGTH)}`,
    `${';'.repeat(ADVERSARIAL_LENGTH)} filename="x.zip"`,
    // The value scan used to look for a quote in the whole rest of the header,
    // so repeating an unquoted `filename*=UTF-8;` cost a pass per item.
    `attachment; ${'filename*=UTF-8;'.repeat(ADVERSARIAL_LENGTH / 16)}`,
    `attachment; filename="${'a\\'.repeat(ADVERSARIAL_LENGTH / 2)}"`,
    `attachment; filename*=UTF-8${LINE_SEPARATORS.repeat(ADVERSARIAL_LENGTH / 2)}'x`,
  ];
  for (const header of headers) {
    const { ms } = duration(() => {
      downloadFileName(header, 'f.sqlite');
      zipFileName(header);
    });
    assert.ok(ms < LINEAR_TIME_LIMIT_MS, `header of ${header.length} characters took ${ms}ms`);
  }
});

test('a header of about 200,000 characters of repeated unquoted filename*= reads at once', () => {
  const items = 'filename*=UTF-8;'.repeat(200_000 / 16);
  const header = `attachment; ${items}`;
  assert.ok(header.length >= 200_000, `header is ${header.length} characters`);

  const start = performance.now();
  const name = downloadFileName(header, 'f.sqlite');
  const zip = zipFileName(header);
  const elapsed = performance.now() - start;

  // No quoted name anywhere, so both fall back; the old scan was O(n²) here.
  assert.equal(name, 'f.sqlite');
  assert.equal(zip, 'autoetl_bundle.zip');
  assert.ok(elapsed < LINEAR_TIME_LIMIT_MS, `header of ${header.length} characters took ${elapsed}ms`);
});

// --- sensitive-column notes (`PII_NOTE_RE`) --------------------------------

function noteAnalysis(note: string) {
  return normalizeAnalyzeResponse({
    session_id: 's',
    bundle_id: 'b',
    purpose: 'oltp',
    tables: [
      {
        source: { table_id: 't0', table_name: 'kyc', display_name: 'kyc.csv', row_count: 1, column_count: 2 },
        profiles: [],
        classifications: [],
      },
    ],
    relations: { primary_keys: {}, foreign_keys: [] },
    load_plan: {
      table_plans: [
        {
          source_table: 'kyc',
          target_table: 'kyc',
          load_order_index: 0,
          column_mappings: [],
          sensitive_columns: [],
          column_masking: {},
          expected_row_count: 1,
          notes: [note],
        },
      ],
    },
  });
}

interface NoteInfo {
  level: string;
  types: string[];
  recommendation: string;
}

function oldNoteInfo(note: string): NoteInfo | null {
  const match = OLD_PII_NOTE_RE.exec(note.trim());
  if (!match) return null;
  const column = match[1]?.trim() ?? '';
  if (!column) return null;
  const types = (match[3] ?? '')
    .split(',')
    .map((part) => part.trim())
    .filter(Boolean);
  return { level: match[2] as string, types, recommendation: (match[4] ?? '').trim() };
}

function newNoteInfo(note: string): NoteInfo | null {
  const found = extractPiiColumns(noteAnalysis(note)).find((item) => item.sourceColumn === 'rrn');
  if (!found) return null;
  return { level: found.level ?? '', types: found.types, recommendation: found.recommendation };
}

test('sensitive-column notes keep the old level, types and recommendation', () => {
  // `rrn` is also the column `sensitive_columns` names, so it needs no note.
  const notes = [
    '민감(PII) 컬럼 `rrn` [L3 / resident_registration_number]: 주민등록번호 뒷자리 마스킹',
    '민감(PII) 컬럼 `rrn` [L2 / bank_account]: 계좌 마스킹',
    '민감(PII) 컬럼 `rrn` [L2 / phone_number]: 가운데 4자리 마스킹',
    '민감(PII) 컬럼 `rrn` [L1 / name, email]: 두 가지',
    '민감(PII) 컬럼 `rrn` [L1 / name ,  email ]: 앞뒤 공백',
    '민감(PII)   컬럼   `rrn`   [ L2 / phone_number ]:  공백  ',
    '민감(PII)\t컬럼\t`rrn`\t[L1\t/\tname]:\t탭',
    '민감(PII) 컬럼 `rrn` [L4 / name]: 잘못된 등급',
    '민감(PII) 컬럼 `rrn` [L1 name]: 슬래시 없음',
    '민감(PII) 컬럼 `rrn` [L1 / ]: 유형 없음',
    '민감(PII) 컬럼 `rrn` [L1 / name] 콜론 없음',
    '민감(PII) 컬럼 `rrn` [L1 / name]: 대괄호 없음',
    '민감(pii) 컬럼 `rrn` [L1 / name]: 소문자',
    ' 민감(PII) 컬럼 `rrn` [L1 / name]: 앞 공백 ',
    '민감(PII) 컬럼 `rrn` [L1 / name]: 설명\n둘째 줄',
    '다른 안내: 민감(PII) 컬럼 `rrn` [L1 / name]: 앞에 다른 말',
    '민감(PII) 컬럼 `rrn` [L1 / name]:',
    '민감(PII) 컬럼 `rrn` [L1 / name]: 설명에 대괄호 없음',
  ];
  for (const note of notes) {
    assert.deepEqual(newNoteInfo(note), oldNoteInfo(note), JSON.stringify(note));
  }
});

test('sensitive-column notes with brackets in their text keep the old result', () => {
  const notes = [
    '민감(PII) 컬럼 `rrn` [L1 / name]: 값은 [필수] 항목',
    '민감(PII) 컬럼 `rrn` [L1 / name]: 끝 대괄호 ]',
    '민감(PII) 컬럼 `rrn` [L1 / name]: ] 바로 뒤',
    '민감(PII) 컬럼 `rrn` [L1 / name]: a]b]:c',
  ];
  for (const note of notes) {
    assert.deepEqual(newNoteInfo(note), oldNoteInfo(note), JSON.stringify(note));
  }
});

test('sensitive-column notes parse in linear time', () => {
  const notes = [
    `민감(PII) 컬럼 \`${'a'.repeat(ADVERSARIAL_LENGTH)}\` [L1 / name]: 긴 이름`,
    `민감(PII) 컬럼 \`x\` [L1 / ${'n'.repeat(ADVERSARIAL_LENGTH)}]: 긴 유형`,
    `민감(PII) 컬럼 \`x\` [L1 / ${'n'.repeat(ADVERSARIAL_LENGTH)} 콜론 없음`,
    `민감(PII) 컬럼 \`x\` [L1 / name]: ${']'.repeat(ADVERSARIAL_LENGTH)}`,
    `민감(PII) 컬럼 \`x\` [L1 / name]: ${'가'.repeat(ADVERSARIAL_LENGTH)}`,
    `민감(PII) ${' '.repeat(ADVERSARIAL_LENGTH)}`,
  ];
  for (const note of notes) {
    const { ms } = duration(() => extractPiiColumns(noteAnalysis(note)));
    assert.ok(ms < LINEAR_TIME_LIMIT_MS, `note of ${note.length} characters took ${ms}ms`);
  }
});

// --- body line markers: compared with the old patterns in extract-body.test.ts

test('page lists keep the old results', () => {
  const inputs = [
    '',
    '   ',
    ' , ,',
    '1-3, 5',
    '1~3 5',
    '1 - 3',
    '2–4，7',
    '1,,2',
    '007',
    '5-3',
    '3-3',
    '1〜3',
    '1 − 3',
    '1‐3',
    '1 –\t– 3',
    '100000',
    '0',
    '-3',
    '3-',
    '1-2-3',
    '1 - - 3',
    '1-99999',
    '1-100000',
    'a',
    '1 2 x',
    '1;2',
    '1、2',
    '99999',
    '1 -   3 , 5 - 7',
  ];
  const random = seededRandom(33);
  const alphabet = `0123456789- ~～–,;\t\nab${LINE_SEPARATORS}`;
  for (let count = 0; count < 500; count += 1) {
    inputs.push(randomText(random, alphabet, 14));
  }
  for (const input of inputs) {
    assert.deepEqual(parsePageSpec(input), oldParsePageSpec(input), JSON.stringify(input));
  }
});

test('page lists stay fast on a long input', () => {
  const inputs = [
    `1${' '.repeat(ADVERSARIAL_LENGTH)}1`,
    '1 - 2, '.repeat(ADVERSARIAL_LENGTH / 7),
    '1 -'.repeat(ADVERSARIAL_LENGTH / 3),
    '1-'.repeat(ADVERSARIAL_LENGTH / 2),
    `${'1 - '.repeat(ADVERSARIAL_LENGTH / 4)}x`,
    '~'.repeat(ADVERSARIAL_LENGTH),
    '1,'.repeat(ADVERSARIAL_LENGTH / 2),
  ];
  for (const input of inputs) {
    // The scan only: the old function is far slower on these inputs and is
    // compared on the shorter ones above.
    const { ms } = duration(() => parsePageSpec(input));
    assert.ok(ms < LINEAR_TIME_LIMIT_MS, `page list of ${input.length} characters took ${ms}ms`);
  }
});

// --- table borders (`TABLE_SEPARATOR_RE` in `cleanPreviewText`) -----------

test('table borders are recognized the way the old pattern did', () => {
  const rows = [
    '| --- | --- |',
    '|---|:--:|---:|',
    ' --- | --- ',
    '| -- | --- |',
    '| --- | ---',
    '--- | ---',
    '--- | --- |',
    '| --- | x | --- |',
    '| --- || --- |',
    '|| --- |',
    '|',
    '||',
    '',
    '   ',
    '| :---: | ---: | :--- |',
    '|-|-|',
    '| --- | --- | --- |',
    '| ---------- | :-: |',
    '| --- |---|',
    ' --- | --- | --- ',
    '| --- ',
    ' ---',
    '| --- |x',
    'x| --- |',
    '|	---	|	---	|',
    '| :--- |',
    '| ---: |',
    '| :-- |',
    '| --- : |',
    '|---|---|---',
    '---',
    '| ---- |',
  ];
  const random = seededRandom(77);
  const alphabet = `|-: x\t${LINE_SEPARATORS}`;
  for (let count = 0; count < 400; count += 1) rows.push(randomText(random, alphabet, 14));

  for (const row of rows) {
    // `cleanPreviewText` in a one-row table of its own: a border alone is not
    // removed, so the surrounding lines make the difference visible.
    const text = `| a | b |\n${row}\n| 1 | 2 |`;
    assert.equal(cleanPreviewText(text), oldCleanPreviewText(text), JSON.stringify(row));
  }
});

test('table borders are checked in linear time', () => {
  const rows = [
    '|'.repeat(ADVERSARIAL_LENGTH),
    `|${' --- |'.repeat(ADVERSARIAL_LENGTH / 6)}`,
    `|${' :-- |'.repeat(ADVERSARIAL_LENGTH / 6)}`,
    `|${' '.repeat(ADVERSARIAL_LENGTH)}`,
    `${'| --- '.repeat(ADVERSARIAL_LENGTH / 6)}`,
    `| ${'-'.repeat(ADVERSARIAL_LENGTH)} |`,
  ];
  for (const row of rows) {
    const { ms } = duration(() => cleanPreviewText(`| a | b |\n${row}\n| 1 | 2 |`));
    assert.ok(ms < LINEAR_TIME_LIMIT_MS, `border of ${row.length} characters took ${ms}ms`);
  }
});

// --- `# Title` lines (`TITLE`) --------------------------------------------

test('a title line that repeats the file name is left out as before', () => {
  const cases: Array<[string, string]> = [
    ['# 제목', '제목'],
    ['#  제목', '제목'],
    ['#\t제목', '제목'],
    ['# 제목   ', '제목'],
    ['# 제목\t\t', '제목'],
    ['#제목', '제목'],
    ['# 제목 #', '제목'],
    ['# 제목 #', '제목 #'],
    ['# 제목 x', '제목'],
    ['## 제목', '제목'],
    ['# 제목', '제목 '],
    ['# 제목', '# 제목'],
    [' # 제목', '제목'],
    ['# a b ', 'a b'],
  ];
  for (const [line, fileName] of cases) {
    const markdown = `${line}\n\n본문`;
    const withName = buildBody({ markdown, tables: [], visuals: [], unit: 'page', fileName }).copyText;
    const withoutName = buildBody({ markdown, tables: [], visuals: [], unit: 'page' }).copyText;
    const oldMatches = OLD_TITLE_RE.exec(line)?.[1] === fileName;
    assert.equal(withName !== withoutName, oldMatches, `${JSON.stringify(line)} / ${JSON.stringify(fileName)}`);
  }
});

test('title lines are read in linear time', () => {
  for (const line of [`# ${'a'.repeat(ADVERSARIAL_LENGTH)}`, `# ${' '.repeat(ADVERSARIAL_LENGTH)}`, `# ${'a '.repeat(ADVERSARIAL_LENGTH / 2)}`]) {
    const { ms } = duration(() => buildBody({ markdown: line, tables: [], visuals: [], unit: 'page', fileName: 'x' }));
    assert.ok(ms < LINEAR_TIME_LIMIT_MS, `title of ${line.length} characters took ${ms}ms`);
  }
});

// --- Korean particle helpers (`/([a-zA-Z]+)$/`) ---------------------------

const CLOSING = new Set(['"', "'", '”', '’', ')', ']', '}', '>', '»', '」', '』']);
const LATIN_HAS_FINAL = new Set(['l', 'm', 'n', 'r']);
const DIGIT_HAS_FINAL = [true, true, false, true, false, false, true, true, true, false];

function trimTrailingClosing(word: string): string {
  let end = word.length;
  while (end > 0) {
    const ch = word[end - 1]!;
    if (ch.trim() !== '' && !CLOSING.has(ch)) break;
    end -= 1;
  }
  return word.slice(0, end);
}

/** The old result for a word without a trailing ASCII run. */
function oldFallback(word: string): boolean {
  const trimmed = trimTrailingClosing(word);
  const last = trimmed.at(-1);
  if (last === undefined) return false;
  const code = last.codePointAt(0) ?? 0;
  if (code >= 0xac00 && code <= 0xd7a3) return (code - 0xac00) % 28 !== 0;
  if (last >= '0' && last <= '9') return DIGIT_HAS_FINAL[Number(last)] ?? false;
  return LATIN_HAS_FINAL.has(last.toLowerCase());
}

test('final consonants keep the old English-word handling', () => {
  const words = [
    'zip',
    'ZIP',
    'Zip',
    'pdf',
    'a.zip',
    'a.ZIP',
    '보고서.zip',
    '보고서.zip)',
    'zip ',
    '"zip"',
    'x.csv',
    'x.csvx',
    'naïve-html',
    'HTML',
    '한글abc',
    '가a',
    'a',
    'aa',
    'zz',
    'sql',
    'db.gz',
    '',
    '   ',
    '「zip」',
  ];
  const random = seededRandom(55);
  const alphabet = `abcXYZ.zipPdf() "가나-${LINE_SEPARATORS}`;
  for (let count = 0; count < 400; count += 1) words.push(randomText(random, alphabet, 10));

  for (const word of words) {
    const label = JSON.stringify(word);
    const trailing = OLD_TRAILING_ASCII_WORD.exec(trimTrailingClosing(word))?.[1]?.toLowerCase();
    if (trailing === undefined) {
      assert.equal(endsWithFinalConsonant(word), oldFallback(word), label);
      continue;
    }
    // The old code handed the ASCII run to the English-word table.
    assert.equal(endsWithFinalConsonant(word), endsWithFinalConsonant(trailing), label);
  }
});

test('final consonants are found quickly on long words', () => {
  const words = [
    'a'.repeat(ADVERSARIAL_LENGTH),
    `${'a'.repeat(ADVERSARIAL_LENGTH)}1`,
    `${'a'.repeat(ADVERSARIAL_LENGTH)}.`,
    '가'.repeat(ADVERSARIAL_LENGTH),
    `${' '.repeat(ADVERSARIAL_LENGTH)}zip`,
    `${'가'.repeat(ADVERSARIAL_LENGTH)})`,
  ];
  for (const word of words) {
    const { ms } = duration(() => endsWithFinalConsonant(word));
    assert.ok(ms < LINEAR_TIME_LIMIT_MS, `word of ${word.length} characters took ${ms}ms`);
  }
});
