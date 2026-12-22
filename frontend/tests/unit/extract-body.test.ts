import assert from 'node:assert/strict';
import { test } from 'node:test';
import { normalizeParseResponse } from '../../src/features/extract/api.ts';
import { buildBody, markdownForView, shiftHeading, type BodySegment } from '../../src/features/extract/body.ts';
import { sampleRaw } from './extract-sample.ts';

function sampleBody() {
  const result = normalizeParseResponse(sampleRaw());
  return buildBody({ markdown: result.markdown, tables: result.tables, visuals: result.visuals, unit: 'page' });
}

function texts(segments: readonly BodySegment[]): string[] {
  return segments.flatMap((segment) => (segment.kind === 'text' ? [segment.markdown] : []));
}

// Time limit for one pathological input. The current code needs well under 300 ms
// even on a busy CI runner measuring coverage, while a scan that is quadratic in
// the input length takes many seconds at these sizes, so the margin only absorbs
// machine noise.
const LINEAR_TIME_LIMIT_MS = 1000;

test('the body keeps the document order: text, table, page mark, text, figure, text', () => {
  const { segments } = sampleBody();
  assert.deepEqual(
    segments.map((segment) => segment.kind),
    ['text', 'table', 'page', 'text', 'visual', 'text'],
  );
  assert.deepEqual(segments[1], { kind: 'table', index: 0, caption: '표 1. 문서 종류별 담당 부서', continued: false });
  assert.deepEqual(segments[2], { kind: 'page', page: 2 });
  assert.deepEqual(segments[4], { kind: 'visual', index: 0 });
});

test('processing notes are taken out of the text', () => {
  const all = texts(sampleBody().segments).join('\n');
  for (const note of ['<!--', 'category=', 'strategy=', 'Page 1', 'Page 2', '출처', 'FIGURE_IMAGE', '크롭', '---']) {
    assert.ok(!all.includes(note), `text still holds ${note}`);
  }
});

test('headings move under the file name heading', () => {
  const [first] = texts(sampleBody().segments);
  assert.ok(first?.startsWith('### 문서관리 규정 (예시)\n\n#### 제1조(목적)'), first);
  assert.equal(shiftHeading('# 제목'), '### 제목');
  assert.equal(shiftHeading('## 둘'), '### 둘');
  assert.equal(shiftHeading('### 셋'), '#### 셋');
  assert.equal(shiftHeading('###### 여섯'), '###### 여섯');
  assert.equal(shiftHeading('#해시태그'), '#해시태그');
});

test('the copy text is plain text without markdown syntax, with TSV tables and a figure line', () => {
  const { copyText } = sampleBody();
  assert.ok(copyText.startsWith('문서관리 규정 (예시)\n\n제1조(목적)'), copyText);
  assert.ok(copyText.includes('표 1. 문서 종류별 담당 부서\n\n구분\t담당 부서\t비고\n회의록\t총무팀\t전자 문서로 보관\n계약서\t법무팀\t원본은 금고에 보관\n출장 보고서\t각 부서\t결재 후 등록'));
  assert.ok(copyText.includes('[그림: 그림 1. 문서 보관 흐름 (예시)]'));
  assert.ok(!copyText.includes('<!--'));
  assert.ok(!copyText.includes('출처'));
  assert.ok(!copyText.includes('| --- |'));
  assert.ok(!copyText.includes('# '));
  assert.ok(!copyText.includes('```'));
  assert.ok(!/\n{3,}/.test(copyText));
});

test('plain copy keeps numbered headings without # and strips inline markdown while keeping snake_case', () => {
  const markdown = [
    '##### 1. 개요',
    '',
    '- **강조**된 _기울임_ 및 [링크 텍스트](https://example.com)와 `**x**` `inline_code`',
    '- **앞 `code` 뒤**, **`**x**`**, `$1` 코드와 ![그림](https://example.com/a.png "설명")',
    '> 인용문 안의 **굵은** snake_case_identifier',
    '계산: 2 * 3 * 4 및 *기울임*',
    '# 제목 #',
    '# C#',
    '비밀번호 끝 문자: #',
    '1) 숫자 항목',
  ].join('\n');
  const body = buildBody({ markdown, tables: [], visuals: [], unit: 'page' });
  assert.equal(
    body.copyText,
    [
      '1. 개요',
      '',
      '강조된 기울임 및 링크 텍스트와 **x** inline_code',
      '앞 code 뒤, **x**, $1 코드와 그림',
      '인용문 안의 굵은 snake_case_identifier',
      '계산: 2 * 3 * 4 및 기울임',
      '제목',
      'C#',
      '비밀번호 끝 문자: #',
      '1) 숫자 항목',
    ].join('\n'),
  );
  assert.ok(body.segments.some((segment) => segment.kind === 'text' && segment.markdown.includes('##### 1. 개요')));
});

test('plain copy table rows keep hyphen cells, trailing empty tabs, formula safety, and TSV quoting', () => {
  const table = [
    '| 항목 | 값 |',
    '| --- | --- |',
    '| - | - |',
    '| =SUM(A1) | |',
    '| safe\t=1+1 | =2\t=3 |',
    '| "인용" 값 | 일반 |',
  ].join('\n');
  const body = buildBody({
    markdown: table,
    tables: [{ markdown: table, caption: null }],
    visuals: [],
    unit: 'page',
  });
  assert.equal(
    body.copyText,
    [
      '항목\t값',
      '-\t-',
      "'=SUM(A1)\t",
      '"safe\t=1+1"\t"\'=2\t=3"',
      '"""인용"" 값"\t일반',
    ].join('\n'),
  );
});

test('plain copy handles balanced parentheses in URLs and completes linearly on pathological brackets', () => {
  const withParens = [
    '[설명](https://example.com/a_(b)/detail)',
    '[중첩](https://example.com/a_(b_(c))/detail "제목")',
    '[이스케이프](https://example.com/a_\\)/detail)',
    '![그림](https://example.com/a_(1).png "설명")',
    '[닫히지 않음](https://example.com/a_(b)',
  ].join('\n');
  const parenBody = buildBody({ markdown: withParens, tables: [], visuals: [], unit: 'page' });
  assert.equal(
    parenBody.copyText,
    ['설명', '중첩', '이스케이프', '그림', '[닫히지 않음](https://example.com/a_(b)'].join('\n'),
  );

  for (const adversarial of [
    '['.repeat(100_000),
    '['.repeat(100_000) + ']()',
    '[a]('.repeat(30_000),
    '[a]('.repeat(30_000) + ')',
  ]) {
    const start = performance.now();
    const out = buildBody({ markdown: adversarial, tables: [], visuals: [], unit: 'page' });
    const elapsed = performance.now() - start;
    assert.ok(elapsed < LINEAR_TIME_LIMIT_MS, `adversarial input took ${elapsed}ms`);
    assert.equal(out.copyText, adversarial);
  }
});

test('plain copy handles balanced brackets, angle-bracket URLs, multi-backtick spans, and structured table cells', () => {
  const advanced = [
    '[문서 [PDF]](/report.pdf)',
    '![그림 [1]](/a.png)',
    '[겉 [안](/u)]',
    '[닫히지 않음 [PDF]',
    '[a](<b)c>)',
    '[a](<b)c> "제목")',
    String.raw`[a](<b\>c>)`,
    '[a](<unclosed)',
    '``a`b``',
    '`` `code` ``',
    '**앞 ``a`b`` 뒤** 및 ``**x**`y``',
  ].join('\n');
  const advancedBody = buildBody({ markdown: advanced, tables: [], visuals: [], unit: 'page' });
  assert.equal(
    advancedBody.copyText,
    [
      '문서 [PDF]',
      '그림 [1]',
      '[겉 안]',
      '[닫히지 않음 [PDF]',
      'a',
      'a',
      'a',
      '[a](<unclosed)',
      'a`b',
      '`code`',
      '앞 a`b 뒤 및 **x**`y',
    ].join('\n'),
  );

  // Server replaces raw cell newlines with <br> in markdown; copyText must use raw headers/rows.
  const structuredMarkdown = '| 항목 | 수식 |\n| --- | --- |\n| A<br>B | =1+1 |';
  const structuredBody = buildBody({
    markdown: structuredMarkdown,
    tables: [
      {
        markdown: structuredMarkdown,
        caption: null,
        headers: ['항목', '수식'],
        rows: [['A\nB', '=1+1']],
      },
    ],
    visuals: [],
    unit: 'page',
  });
  assert.equal(structuredBody.copyText, '항목\t수식\n"A\nB"\t\'=1+1');

  for (const unclosedTicks of ['text ' + '`'.repeat(50_000), 'text `` ' + 'a '.repeat(20_000) + '`x']) {
    const start = performance.now();
    const ticksOut = buildBody({ markdown: unclosedTicks, tables: [], visuals: [], unit: 'page' });
    assert.ok(performance.now() - start < LINEAR_TIME_LIMIT_MS);
    assert.equal(ticksOut.copyText, unclosedTicks);
  }
});

test('a table is matched only as a block of its own', () => {
  const table = '| 가 | 나 |\n| --- | --- |\n| 1 | 2 |';
  const markdown = ['<!-- Page 1 | category=digital_text | strategy=native_text -->', '## Page 1 (디지털 본문 · 네이티브 텍스트 추출)', '', table, '', '끝'].join('\n');
  const body = buildBody({ markdown, tables: [{ markdown: table, caption: null }], visuals: [], unit: 'page' });
  assert.deepEqual(body.segments.map((segment) => segment.kind), ['table', 'text']);

  const glued = ['문단 바로 뒤', table].join('\n');
  const unmatched = buildBody({ markdown: glued, tables: [{ markdown: table, caption: null }], visuals: [], unit: 'page' });
  assert.deepEqual(unmatched.segments.map((segment) => segment.kind), ['text']);
});

test('a continued table is marked as continued', () => {
  const table = '*(이전 페이지 표 `p001_t01`에서 이어짐)*\n\n| 가 |\n| --- |\n| 1 |';
  const body = buildBody({ markdown: `${table}\n`, tables: [{ markdown: table, caption: null }], visuals: [], unit: 'page' });
  assert.deepEqual(body.segments, [{ kind: 'table', index: 0, caption: null, continued: true }]);
});

test('an empty page gets a plain note in the unit of the file', () => {
  const markdown = [
    '<!-- Page 1 | category=blank | strategy=native_text -->',
    '## Page 1 (빈 페이지 · 네이티브 텍스트 추출)',
    '',
    '*(추출된 본문 블록이 없는 페이지)*',
    '',
  ].join('\n');
  const body = buildBody({ markdown, tables: [], visuals: [], unit: 'slide' });
  assert.deepEqual(body.segments, [{ kind: 'text', markdown: '*이 슬라이드에서는 읽을 글을 찾지 못했어요.*' }]);
  assert.equal(body.copyText, '');
});

test('fenced code is left exactly as it is', () => {
  const markdown = ['```text', '<!-- Page 9 | category=x | strategy=y -->', '# 그대로', '---', '```', ''].join('\n');
  const body = buildBody({ markdown, tables: [], visuals: [], unit: 'page' });
  assert.deepEqual(body.segments, [{ kind: 'text', markdown: markdown.trimEnd() }]);
});

test('blank lines inside fenced code are kept; runs outside are still squeezed', () => {
  const markdown = ['앞 문단', '', '', '', '```text', 'first', '', '', 'last', '```', '', '', '뒤 문단'].join('\n');
  const expectedMarkdown = ['앞 문단', '', '```text', 'first', '', '', 'last', '```', '', '뒤 문단'].join('\n');
  const expectedPlain = ['앞 문단', '', 'first', '', '', 'last', '', '뒤 문단'].join('\n');
  const body = buildBody({ markdown, tables: [], visuals: [], unit: 'page' });
  assert.deepEqual(body.segments, [{ kind: 'text', markdown: expectedMarkdown }]);
  assert.equal(body.copyText, expectedPlain);
});

test('a code fence left open at the end keeps its last lines as they are', () => {
  const markdown = ['앞 문단', '', '```text', 'first', '', ''].join('\n');
  const body = buildBody({ markdown, tables: [], visuals: [], unit: 'page' });
  assert.deepEqual(body.segments, [{ kind: 'text', markdown }]);
  assert.equal(body.copyText, ['앞 문단', '', 'first', '', ''].join('\n'));
});

test('a figure the vision step described becomes a figure part', () => {
  const markdown = ['<!-- p001_v01: vector_diagram via local -->', '*흐름도*', '<sub>시각 해석: `local`</sub>', '', '설명 글'].join('\n');
  const body = buildBody({
    markdown,
    tables: [],
    visuals: [{ id: 'p001_v01', kind: 'vector_diagram', caption: '흐름도' }],
    unit: 'page',
  });
  assert.deepEqual(body.segments.map((segment) => segment.kind), ['visual', 'text']);
  assert.ok(body.copyText.startsWith('[도식·차트: 흐름도]'));
  assert.ok(!body.copyText.includes('<sub>'));
});

test('a title that only repeats the file name is left out of both the view and copy text', () => {
  const markdown = '# 보고서.pdf\n\n본문';
  const body = buildBody({ markdown, tables: [], visuals: [], unit: 'page', fileName: '보고서.pdf' });
  assert.deepEqual(body.segments, [{ kind: 'text', markdown: '본문' }]);
  assert.equal(body.copyText, '본문');
});

test('a table with very many rows does not overflow the call stack', () => {
  // Spreading this many lines into one call throws RangeError in V8.
  const rows = Array.from({ length: 150_000 }, (_, index) => `| ${index} | 값 |`);
  const table = ['| 번호 | 값 |', '| --- | --- |', ...rows].join('\n');
  const markdown = ['<!-- Page 1 | category=digital_text | strategy=native_text -->', '## Page 1 (디지털 본문 · 네이티브 텍스트 추출)', '', table, '', '끝'].join('\n');
  const body = buildBody({ markdown, tables: [{ markdown: table, caption: null }], visuals: [], unit: 'page' });
  assert.deepEqual(body.segments.map((segment) => segment.kind), ['table', 'text']);
  assert.ok(body.copyText.includes('번호\t값\n0\t값'));
  assert.ok(!body.copyText.includes('| --- |'));
});

test('copyText strips nested images inside links while keeping plain brackets in labels', () => {
  const markdown = '[![상태](/badge.svg)](/jobs) · [문서 [PDF]](/report.pdf)';
  const body = buildBody({ markdown, tables: [], visuals: [], unit: 'page' });
  assert.equal(body.copyText, '상태 · 문서 [PDF]');
});

test('copyText strips empty-alt images and empty links while keeping literal or unclosed brackets', () => {
  const markdown = '[![](/badge.svg)](/jobs)![](/x.png)[](/jobs) · literal [] and [![](/x';
  const body = buildBody({ markdown, tables: [], visuals: [], unit: 'page' });
  assert.equal(body.copyText, ' · literal [] and [![](/x');
});

test('empty structured table grids fall back to Markdown pipe-table copy lines', () => {
  const tableMarkdown = ['| A |', '| --- |', '| B |'].join('\n');
  const markdown = ['<!-- Page 1 | category=digital_text | strategy=native_text -->', '', tableMarkdown].join('\n');
  const body = buildBody({
    markdown,
    tables: [
      {
        markdown: tableMarkdown,
        caption: null,
        headers: [],
        rows: [],
        cells: [
          { row: 0, col: 0, rowSpan: 1, colSpan: 1, text: 'A', isHeader: false },
          { row: 1, col: 0, rowSpan: 1, colSpan: 1, text: 'B', isHeader: false },
        ],
      },
    ],
    visuals: [],
    unit: 'page',
  });
  assert.equal(body.copyText, 'A\nB');
});

// The page-comment, vision-comment, figure-note and `<sub>` patterns used to
// scan a whole line with a trailing `.*`. The scanners below replace them; the
// old patterns stay here, with the old loop reduced to one line, so both read
// the same lines to the same page or figure.
const OLD_PAGE_COMMENT_RE = /^<!--\s*Page\s+(\d+)\b.*-->\s*$/;
const OLD_PAGE_HEADING_RE = /^##\s+Page\s+(\d+)\b.*$/;
const OLD_VISION_COMMENT_RE = /^<!--\s*([^\s:]+):\s*\S+\s+via\b.*-->\s*$/;
const OLD_VISUAL_NOTE_RE = /^>\s*\*\*\[[^\]·]*·\s*([^\]\s]+)\s*\]\*\*/;
const OLD_SUB_LINE_RE = /^\s*<sub>.*<\/sub>\s*$/;

/** What the old patterns alone take from `line`: a page, a figure, or the text. */
function oldLineMarker(line: string): string {
  const pageComment = OLD_PAGE_COMMENT_RE.exec(line);
  if (pageComment) return `page:${Number(pageComment[1])}`;
  const pageHeading = OLD_PAGE_HEADING_RE.exec(line);
  if (pageHeading) return `page:${Number(pageHeading[1])}`;
  // The old loop tested the vision comment before the `<sub>` line, so a line
  // that reads as both is a figure comment.
  const visionComment = OLD_VISION_COMMENT_RE.exec(line);
  if (visionComment) return `visual:${visionComment[1]}`;
  const visualNote = OLD_VISUAL_NOTE_RE.exec(line);
  if (visualNote) return `visual:${visualNote[1]}`;
  return `text:${line}`;
}

const MARKER_VISUAL_IDS = ['p0', 'p002_v01', 'p003_v02', 'p004_v03', 'p005_v04'];
const MARKER_VISUALS = MARKER_VISUAL_IDS.map((id) => ({
  id,
  page: 1,
  kind: 'figure_image',
  reason: '',
  caption: null,
  cropStatus: 'ok',
  imageDataUrl: null,
}));

/** The page or figure the body takes from `line`, in the words `oldLineMarker` uses. */
function newLineMarker(line: string): string {
  // `## Page 1` opens the document: page 1 leaves no mark. A first page before
  // the line under test therefore makes page 1 itself show as a mark.
  const { segments } = buildBody({
    markdown: `<!-- Page 0 -->\n\n${line}\n다음`,
    tables: [],
    visuals: MARKER_VISUALS,
    unit: 'page',
  });
  for (const segment of segments) {
    if (segment.kind === 'page') return `page:${segment.page}`;
    if (segment.kind === 'visual') return `visual:${MARKER_VISUAL_IDS[segment.index]}`;
  }
  return `text:${line}`;
}

test('a plain <sub> line is dropped as before', () => {
  const lines = [
    '<sub>a</sub>',
    '  <sub>a</sub>  ',
    '<sub>a</sub> 뒤',
    '<sub>a',
    '<sub></sub>',
    '<sub>a</sub>b</sub>',
    '<sub>a</sub></sub>',
    '<sub></sub></sub>',
    '<sub>a</sub></sub> 뒤',
  ];
  for (const line of lines) {
    const copy = buildBody({ markdown: `\n${line}\n\n다음`, tables: [], visuals: [], unit: 'page' }).copyText;
    assert.equal(!copy.includes('<sub>'), OLD_SUB_LINE_RE.test(line), JSON.stringify(line));
  }
});

test('a note line whose rest holds a line separator and text stays in the body', () => {
  // The old trailing `\s*$` read the whole rest: a U+2028/U+2029 there is
  // whitespace, so a note followed by one and then text did not match it and
  // the line stayed plain text. Dropping the line would also lose that text.
  const notes = [
    '<!-- p002_v01: x via y -->',
    '<sub>a</sub>',
  ];
  const separators = ['\u2028', '\u2029'];
  for (const note of notes) {
    for (const separator of separators) {
      const line = `${note}${separator}본문`;
      const markdown = ['앞 문단', '', line, '', '뒤 문단'].join('\n');
      const body = buildBody({
        markdown,
        tables: [],
        visuals: [{ id: 'p002_v01', kind: 'figure_image', caption: null }],
        unit: 'page',
      });
      assert.ok(body.copyText.includes(line), JSON.stringify({ line, copyText: body.copyText }));
      assert.deepEqual(
        texts(body.segments).join('\n'),
        `앞 문단\n\n${line}\n\n뒤 문단`,
        JSON.stringify(line),
      );
    }
  }
});

test('a note line whose rest is only whitespace is still dropped', () => {
  const dropped = [
    '<sub>a</sub>   \u2028  ',
    '<sub>a</sub>\u2029  \t',
    '<sub>a</sub>\u00a0',
    '<sub>a</sub>  \u2028',
    '<sub>a</sub>\u2029',
  ];
  for (const line of dropped) {
    const body = buildBody({
      markdown: ['앞 문단', '', line, '', '뒤 문단'].join('\n'),
      tables: [],
      visuals: [],
      unit: 'page',
    });
    assert.equal(body.copyText, '앞 문단\n\n뒤 문단', JSON.stringify({ line, copyText: body.copyText }));
  }

  // A vision comment is a note for its figure, so a kept one still leaves the
  // figure's own line; the note line itself leaves no plain text.
  for (const tail of ['\u00a0', '\u000b', '  \u000b  ']) {
    const line = `<!-- p002_v01: x via y -->${tail}`;
    const body = buildBody({
      markdown: ['앞 문단', '', line, '', '뒤 문단'].join('\n'),
      tables: [],
      visuals: [{ id: 'p002_v01', kind: 'figure_image', caption: null }],
      unit: 'page',
    });
    assert.equal(body.copyText, '앞 문단\n\n[그림]\n\n뒤 문단', JSON.stringify({ line, copyText: body.copyText }));
  }
});

test('a note line whose rest is only a line separator is still dropped', () => {
  // The old trailing `\s*$` read a U+2028/U+2029 after `-->` as whitespace, so
  // the line was a note there though the old `.` never had to cross it.
  const notes = ['<!-- note -->', ' <!-- note -->', '<!-- p002_v01: x via y -->'];
  const separators = ['\u2028', '\u2029'];
  for (const note of notes) {
    for (const separator of separators) {
      const line = `${note}${separator}`;
      const body = buildBody({
        markdown: ['앞 문단', '', line, '', '뒤 문단'].join('\n'),
        tables: [],
        visuals: [{ id: 'p002_v01', kind: 'figure_image', caption: null }],
        unit: 'page',
      });
      const isFigure = note === '<!-- p002_v01: x via y -->';
      const expected = isFigure ? '앞 문단\n\n[그림]\n\n뒤 문단' : '앞 문단\n\n뒤 문단';
      assert.equal(body.copyText, expected, JSON.stringify({ line, copyText: body.copyText }));
      if (isFigure) {
        assert.deepEqual(
          body.segments.map((segment) => segment.kind),
          ['text', 'visual', 'text'],
          JSON.stringify(line),
        );
      }
    }
  }
});

test('a comment line whose separator is inside it stays in the body', () => {
  // The old `.*` could not cross a U+2028/U+2029 there, so the line was text.
  const lines = ['<!-- no\u2028te -->', '<!-- note \u2029 -->', '<!-- p002_v01: x via y\u2028z -->'];
  for (const line of lines) {
    const body = buildBody({
      markdown: ['앞 문단', '', line, '', '뒤 문단'].join('\n'),
      tables: [],
      visuals: [{ id: 'p002_v01', kind: 'figure_image', caption: null }],
      unit: 'page',
    });
    assert.ok(body.copyText.includes(line), JSON.stringify({ line, copyText: body.copyText }));
    assert.deepEqual(
      body.segments.map((segment) => segment.kind),
      ['text'],
      JSON.stringify(line),
    );
  }
});

test('a whole comment line is left out and other comment-like lines stay', () => {
  // Same lines as the old `^\s*<!--.*-->\s*$` pattern: a body between `<!--`
  // and the last `-->` on one line, with only whitespace around it.
  const dropped = [
    '<!-- note -->',
    '  <!-- note -->\t',
    '\u00a0<!-- note -->\u00a0',
    '<!---->',
    '<!--a--->',
    '<!-- a --> -->',
    '<!-- a --> <!-- b -->',
  ];
  const kept = ['<!--->', '<!-->', '<!-- note --!>', '<!-- note --> 뒤', '앞 <!-- note -->', '<!-- note'];
  for (const line of [...dropped, ...kept]) {
    const body = buildBody({
      markdown: ['앞 문단', '', line, '', '뒤 문단'].join('\n'),
      tables: [],
      visuals: [],
      unit: 'page',
    });
    if (dropped.includes(line)) {
      assert.equal(body.copyText, '앞 문단\n\n뒤 문단', JSON.stringify({ line, copyText: body.copyText }));
    } else {
      assert.equal(body.copyText, `앞 문단\n\n${line}\n\n뒤 문단`, JSON.stringify({ line, copyText: body.copyText }));
    }
  }
});

test('a page 1 heading right after its comment is skipped as before', () => {
  const withHeading = buildBody({
    markdown: '<!-- Page 1 -->\n## Page 1 (표 중심 · 격자선 표 복원)\n\n본문',
    tables: [],
    visuals: [],
    unit: 'page',
  });
  const withoutHeading = buildBody({ markdown: '본문', tables: [], visuals: [], unit: 'page' });
  assert.deepEqual(withHeading.segments, withoutHeading.segments);
  assert.equal(withHeading.copyText, withoutHeading.copyText);

  // The same pair on page 2 leaves one page mark, not two.
  const pageTwo = buildBody({
    markdown: '<!-- Page 1 -->\n\n첫 쪽\n\n<!-- Page 2 -->\n## Page 2 (디지털 · 텍스트)\n\n둘째 쪽',
    tables: [],
    visuals: [],
    unit: 'page',
  });
  assert.deepEqual(pageTwo.segments.map((segment) => segment.kind), ['text', 'page', 'text']);
});

function seededRandom2(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (state * 1664525 + 1013904223) >>> 0;
    return state / 0x1_0000_0000;
  };
}

test('page, vision and figure markers keep the old recognition', () => {
  const lines = [
    '<!-- Page 1 -->',
    '<!-- Page 1 | category=table_heavy | strategy=ruled_table -->',
    '<!--Page 2-->',
    '<!--  Page   3   -->',
    '<!-- Page 4',
    '<!-- Page -->',
    '<!-- Page 1x -->',
    '<!-- Page 1 --->',
    '<!-- Page 1 --> <!-- Page 2 -->',
    '<!-- 페이지 1 -->',
    '## Page 1 (표 중심 · 격자선 표 복원)',
    '## Page 7',
    '## Page 8x',
    '## Page x',
    '##  Page 9',
    '### Page 1',
    '<!-- p002_v01: figure_image via vision -->',
    '<!-- p002_v01: figure_image viavision -->',
    '<!-- p002_v01: figure_image via -->',
    '<!-- p002_v01:figure_image via x -->',
    '<!-- p002 v01: figure_image via x -->',
    '<!-- p003_v02: figure_image -->',
    '<!-- p0: x via y -->',
    '<sub>a</sub>',
    '  <sub>a</sub>  ',
    '> **[FIGURE_IMAGE · p002_v01]** 권장 전략: 표',
    '> **[FIGURE_IMAGE ·  p003_v02  ]** x',
    '> **[FIGURE_IMAGE·p004_v03]** x',
    '>  **[FIGURE_IMAGE · p003_v02]** x',
    '> **[a]b · p002_v01]** x',
    '> **[가·나 · p004_v03]** x',
    '> **[가·나·다 · p005_v04]** x',
    '> **[FIGURE_IMAGE · ]** x',
    '> **[FIGURE_IMAGE · p005_v04]**',
    '그냥 본문',
    // U+2028/U+2029 inside a line: the old `.` did not cross them, so these
    // stay plain text, and a `\s` split across one reads as a note again.
    '## Page 1\u2028x',
    '## Page 1\u2028',
    '## Page 1\u2028\u2028\tx',
    '<!-- Page 1 -->\u2028',
    '<sub>앞\u2028뒤</sub>',
    '<sub>앞</sub>\u2028뒤',
    '<sub>앞\u2029</sub>',
    '<sub>앞</sub>\u2028',
    '\u2028<sub>a</sub>',
    '<!--\u2028Page 2 -->',
    '<!-- Page 1\ntry -->\u2028',
    '<!-- p002_v01: x via\u2028 y -->',
    '<!-- p002_v01: x via y\u2028z -->',
    '<!-- p002_v01: x via\u2029y -->',
    '> **[FIGURE_IMAGE\u2028· p002_v01]** x',
    '> **[FIGURE_IMAGE ·\u2028p002_v01]** x',
    '> **[FIGURE_IMAGE · p002_v01]\u2028** x',
    '> **[FIGURE_IMAGE · p002_v01]\u2028**',
    '=====<!--\u2028Page 1 -->',
  ];
  const random = seededRandom2(66);
  const heads = ['<!-- Page ', '## Page ', '<!-- ', '> **[', '<sub>', '', '<!-- Page 1 -->'];
  // U+2028 and U+2029 stay inside one line here (only `\n`/`\r` split it), and
  // the old patterns' `.` did not cross them, so they are part of the alphabet.
  const alphabet = 'ab :·>][*-\t가1\u2028\u2029';
  for (let count = 0; count < 400; count += 1) {
    let line = heads[Math.floor(random() * heads.length)] as string;
    const length = Math.floor(random() * 13);
    for (let index = 0; index < length; index += 1) {
      line += alphabet[Math.floor(random() * alphabet.length)];
    }
    lines.push(line);
  }

  for (const line of lines) {
    assert.equal(newLineMarker(line), oldLineMarker(line), JSON.stringify(line));
  }
});

test('the markdown view leaves out only the page comments', () => {
  const markdown = [
    '# 보고서',
    '',
    '<!-- Page 1 | category=table_heavy | strategy=ruled_table -->',
    '## Page 1 (표 중심 · 격자선 표 복원)',
    '',
    '<!-- 문서에 적힌 글 -->',
    '본문 <!-- Page 2 --> 이어지는 글',
    '<!-- Page 2 -->',
    '끝',
    '',
  ].join('\n');
  assert.equal(
    markdownForView(markdown),
    [
      '# 보고서',
      '',
      '## Page 1 (표 중심 · 격자선 표 복원)',
      '',
      '<!-- 문서에 적힌 글 -->',
      '본문 <!-- Page 2 --> 이어지는 글',
      '끝',
      '',
    ].join('\n'),
  );
});
