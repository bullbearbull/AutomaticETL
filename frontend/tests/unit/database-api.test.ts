import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  analyzeTables,
  buildDbDownloadFilename,
  downloadFileName,
  extractEmptyDataFileName,
  fetchDownloadFile,
  fetchMaskingKeyStatus,
  normalizeAnalyzeResponse,
  normalizeLoadDbResponse,
} from '../../src/features/database/api.ts';
import {
  cardinalityLabel,
  databaseErrorCopy,
  formatDatabaseWarning,
  formatPlainDatabaseNote,
  maskingCopy,
  maskingKeyCopy,
  statusText,
} from '../../src/features/database/copy.ts';
import { errorCopy } from '../../src/copy/common.ts';
import { AppError } from '../../src/lib/errors.ts';

test('normalizeAnalyzeResponse parses valid analyze payload defensively', () => {
  const parsed = normalizeAnalyzeResponse({
    session_id: 'sess-123',
    bundle_id: 'bundle-456',
    elapsed_seconds: 1.23,
    purpose: 'oltp',
    selected_candidate_id: 'C1_RELATIONAL',
    tables: [
      {
        source: {
          table_id: 't0',
          table_name: 'customers',
          display_name: 'customers.csv',
          source_path: 'customers.csv',
          source_kind: 'csv',
          sheet_name: null,
          row_count: 10,
          column_count: 3,
        },
        ingest: { files: [{ encoding: 'utf-8' }] },
        profiles: [
          {
            column: 'customer_name',
            count: 10,
            missing_count: 0,
            missing_rate: 0,
            unique_count: 10,
            top_patterns: [{ mask: '가가가', count: 10, rate: 1 }],
          },
        ],
        classifications: [
          {
            column: 'customer_name',
            physical_type: 'string',
            semantic_type: 'free_text',
            category: 'free_text',
            missing_count: 0,
            missing_rate: 0,
            unique_count: 10,
            reasons: ['text'],
          },
        ],
        warnings: [],
      },
    ],
    relations: {
      primary_keys: {
        customers: {
          table_name: 'customers',
          columns: ['customer_id'],
          is_composite: false,
          recommend_surrogate: false,
          surrogate_column_name: null,
          referenced_by_count: 1,
          reasons: ['unique 100%'],
        },
      },
      foreign_keys: [],
    },
    load_plan: {
      selected_candidate_id: 'C1_RELATIONAL',
      scorecards: [
        {
          candidate_id: 'C1_RELATIONAL',
          weighted_total: 88.5,
          integrity: { score: 95 },
          redundancy: { score: 85 },
          fitness: { score: 90 },
          validation: {
            trial_load_executed: true,
            trial_load_ok: true,
            constraint_violation_count: 0,
            cast_failure_count: 0,
          },
        },
      ],
      load_order: [{ table: 'customers', depends_on: [] }],
      table_plans: [
        {
          source_table: 'customers',
          target_table: 'customers',
          source_encoding: 'utf-8',
          load_order_index: 0,
          depends_on: [],
          primary_key: ['customer_id'],
          uses_surrogate_key: false,
          increment_mode: 'upsert',
          column_mappings: [
            {
              source_column: 'customer_name',
              target_table: 'customers',
              target_column: 'customer_name',
              transform: 'identity',
              type_cast: 'varchar(30)',
              null_handling: 'reject_row',
            },
          ],
          sensitive_columns: ['customer_name'],
          column_masking: { customer_name: 'none' },
          confirmed_unique_columns: [],
          expected_row_count: 10,
          notes: ['민감(PII) 컬럼 `customer_name` [L2 / name]: 마스킹'],
        },
      ],
      ddl_sql: 'CREATE TABLE customers (...);',
      erd_mermaid: 'erDiagram',
    },
    analysis_report_markdown: '# Report',
    warnings: [],
  });

  assert.equal(parsed.sessionId, 'sess-123');
  assert.equal(parsed.bundleId, 'bundle-456');
  assert.equal(parsed.tables.length, 1);
  assert.equal(parsed.tables[0]?.source.tableName, 'customers');
  assert.equal(parsed.loadPlan.tablePlans[0]?.sensitiveColumns[0], 'customer_name');
  assert.equal(Object.getPrototypeOf(parsed.loadPlan.tablePlans[0]?.columnMasking), null);
  assert.equal(parsed.loadPlan.tablePlans[0]?.columnMasking['constructor'], undefined);
  assert.equal(parsed.loadPlan.scorecards[0]?.trialLoadOk, true);
});

test('normalizeAnalyzeResponse throws AppError when session_id or tables missing', () => {
  assert.throws(
    () => normalizeAnalyzeResponse({ session_id: 'abc', tables: [] }),
    (err: unknown) => err instanceof AppError && err.kind === 'unreadable',
  );
  assert.throws(
    () => normalizeAnalyzeResponse({ tables: [{ source: { table_name: 'a' } }] }),
    (err: unknown) => err instanceof AppError && err.kind === 'server',
  );
});

test('normalizeLoadDbResponse handles load outcome and quarantine rows', () => {
  const res = normalizeLoadDbResponse({
    download_token: 'tok-1',
    download_filename: 'autoetl_data.sqlite',
    load_result: {
      batch_id: 'b-1',
      loaded_at: '2026-11-28T01:00:00Z',
      db_engine: 'sqlite',
      status: 'partial',
      tables: [
        {
          target_table: 'customers',
          dataset_kind: 'master_reference',
          source_name: 'customers.csv',
          rows_read: 5,
          rows_loaded: 4,
          rows_quarantined: 1,
          masked_columns: ['customer_name'],
          skipped_duplicate_file: false,
        },
      ],
      total_rows_read: 5,
      total_rows_loaded: 4,
      total_rows_quarantined: 1,
      warnings: [],
    },
    catalog: {
      quarantine: [
        {
          target_table: 'customers',
          source_row_number: 3,
          error_category: 'fk_orphan',
          error_column: 'branch_code',
          error_detail: 'missing parent key',
        },
      ],
    },
    management_ddl_sql: '',
  });

  assert.equal(res.downloadToken, 'tok-1');
  assert.equal(res.loadResult.status, 'partial');
  assert.equal(res.quarantine.length, 1);
  assert.equal(res.quarantine[0]?.sourceRowNumber, 3);
});

test('normalizeLoadDbResponse trusts the server key flags over the key-created warning', () => {
  const withWarning = (extra: Record<string, unknown>) =>
    normalizeLoadDbResponse({
      download_filename: 'autoetl_data.sqlite',
      load_result: {
        batch_id: 'b-1',
        db_engine: 'sqlite',
        status: 'succeeded',
        warnings: ['마스킹용 비밀 키를 만들었습니다. 백업해 두세요.'],
      },
      ...extra,
    });

  // Remote mode: the server says false for both, even though the warning is there.
  const remote = withWarning({ masking_key_created: false, masking_key_available: false });
  assert.equal(remote.maskingKeyCreated, false);
  assert.equal(remote.maskingKeyAvailable, false);

  const local = withWarning({ masking_key_created: true, masking_key_available: true });
  assert.equal(local.maskingKeyCreated, true);
  assert.equal(local.maskingKeyAvailable, true);

  // A response without the flags still falls back to the warning.
  const legacy = withWarning({});
  assert.equal(legacy.maskingKeyCreated, true);
  assert.equal(legacy.maskingKeyAvailable, true);
});

test('normalizeLoadDbResponse rejects missing or unknown load status and cardinalityLabel distinguishes N:1', () => {
  assert.throws(
    () =>
      normalizeLoadDbResponse({
        download_filename: 'autoetl_data.sqlite',
        load_result: { batch_id: 'b1', db_engine: 'sqlite', status: 'mystery' },
      }),
    (err: unknown) => err instanceof AppError && err.kind === 'server',
  );
  assert.throws(
    () =>
      normalizeLoadDbResponse({
        download_filename: 'autoetl_data.sqlite',
        load_result: { batch_id: 'b1', db_engine: 'sqlite' },
      }),
    (err: unknown) => err instanceof AppError && err.kind === 'server',
  );
  assert.equal(cardinalityLabel('1:1'), '한 행씩 연결(1:1)');
  assert.equal(cardinalityLabel('N:1'), '여러 행이 한 행에 연결(N:1)');
  assert.equal(cardinalityLabel('1:N'), '한 행이 여러 행에 연결(1:N)');
  assert.equal(cardinalityLabel('N:M'), '여러 행끼리 연결(N:M)');
});

test('downloadFileName and fetchDownloadFile parse Content-Disposition and handle statuses', async () => {
  assert.equal(
    downloadFileName("attachment; filename*=UTF-8''%EA%B2%B0%EA%B3%BC.sqlite", 'fallback.sqlite'),
    '결과.sqlite',
  );
  assert.equal(downloadFileName('attachment; filename="data.duckdb"', 'fallback.duckdb'), 'data.duckdb');
  assert.equal(downloadFileName(null, 'autoetl_data.sqlite'), 'autoetl_data.sqlite');

  const ok = await fetchDownloadFile('tok', 'fallback.sqlite', new AbortController().signal, {
    fetch: async () =>
      new Response(new Uint8Array([1, 2, 3]), {
        status: 200,
        headers: { 'Content-Disposition': 'attachment; filename="out.sqlite"' },
      }),
  });
  assert.equal(ok.type, 'ok');
  if (ok.type === 'ok') assert.equal(ok.fileName, 'out.sqlite');

  const missing = await fetchDownloadFile('tok', 'fallback.sqlite', new AbortController().signal, {
    fetch: async () => new Response('gone', { status: 404 }),
  });
  assert.deepEqual(missing, { type: 'missing' });

  const failed = await fetchDownloadFile('tok', 'fallback.sqlite', new AbortController().signal, {
    fetch: async () => new Response('err', { status: 500 }),
  });
  assert.deepEqual(failed, { type: 'failed', status: 500 });

  const { exportMaskingKeyFile } = await import('../../src/features/database/api.ts');
  const blockedKey = await exportMaskingKeyFile(new AbortController().signal, {
    fetch: async () =>
      new Response(JSON.stringify({ error: '원격 접속 허용 모드 안내' }), {
        status: 403,
        headers: { 'Content-Type': 'application/json' },
      }),
  });
  assert.deepEqual(blockedKey, {
    type: 'failed',
    status: 403,
    message: '원격 접속 허용 모드 안내',
  });
});

test('analyzeTables maps header-only CSV 422 errors to noDataRows and extracts filename', async () => {
  const emptyErr = new AppError({
    kind: 'unreadable',
    what: 'w',
    why: 'y',
    how: 'h',
    detail: 'HTTP 422 · 데이터 행이 0건인 빈 테이블 파일이다(header_only.csv). 헤더 외에 최소 1행이 필요하다.',
  });
  assert.equal(extractEmptyDataFileName(emptyErr), 'header_only.csv');

  const parenErr = new AppError({
    kind: 'unreadable',
    what: 'w',
    why: 'y',
    how: 'h',
    detail: 'HTTP 422 · 데이터 행이 0건인 빈 테이블 파일이다(report (1). final.csv). 헤더 외에 최소 1행 이상의 데이터가 필요하다.',
  });
  assert.equal(extractEmptyDataFileName(parenErr), 'report (1). final.csv');

  const headerInNameErr = new AppError({
    kind: 'unreadable',
    what: 'w',
    why: 'y',
    how: 'h',
    detail: 'HTTP 422 · 데이터 행이 0건인 빈 테이블 파일이다(report (1). 헤더.csv). 헤더 외에 최소 1행 이상의 데이터가 필요하다.',
  });
  assert.equal(extractEmptyDataFileName(headerInNameErr), 'report (1). 헤더.csv');

  const fetchMock: typeof fetch = async () =>
    new Response(
      JSON.stringify({
        error: '데이터 행이 0건인 빈 테이블 파일이다(header_only.csv). 헤더 외에 최소 1행 이상의 데이터가 필요하다.',
      }),
      { status: 422, headers: { 'Content-Type': 'application/json' } },
    );

  await assert.rejects(
    () =>
      analyzeTables(
        {
          files: [{ filename: 'header_only.csv', content_base64: 'QQ==' }],
          options: { purpose: 'oltp', decompose_strings: true },
        },
        { fetchImpl: fetchMock },
      ),
    (err: unknown) =>
      err instanceof AppError &&
      err.kind === 'unreadable' &&
      err.what === databaseErrorCopy.noDataRows('header_only.csv').what,
  );
});

/** What the screen says when the server refuses the picked file with `message`. */
async function refusedWith(message: string): Promise<AppError> {
  const fetchImpl: typeof fetch = async () =>
    new Response(JSON.stringify({ error: message }), {
      status: 422,
      headers: { 'Content-Type': 'application/json' },
    });
  const options = { purpose: 'oltp', decompose_strings: true } as const;
  try {
    await analyzeTables({ files: [{ filename: '주문.csv', content_base64: 'QQ==' }], options }, { fetchImpl });
  } catch (error) {
    if (error instanceof AppError) return error;
    throw error;
  }
  throw new Error('the request was not refused');
}

const RESAVE_CAUTION = '엑셀에서 열어 그대로 다시 저장하면 어긋난 자리를 찾을 수 없게 돼요.';

test('a CSV with a quote left open names the line and asks for a text editor', async () => {
  const message =
    '파일의 6번째 줄에서 연 따옴표가 제자리에서 닫히지 않아 뒤의 줄까지 한 칸으로 읽힌다(주문 (1). 최종.csv). ' +
    '메모장 같은 글 편집기에서 그 줄의 따옴표를 고쳐야 한다. ' +
    '엑셀 같은 프로그램에서 열어 그대로 다시 저장하면 어긋난 자리를 찾을 수 없게 된다.';
  const error = await refusedWith(message);

  assert.equal(error.kind, 'unreadable');
  assert.equal(error.what, '주문 (1). 최종.csv 파일의 6번째 줄에서 연 따옴표가 제자리에서 닫히지 않았어요');
  assert.equal(error.why, '그 뒤의 줄까지 한 칸으로 읽혀서, 어디까지가 한 행인지 알 수 없어요.');
  assert.equal(
    error.how,
    `메모장 같은 글 편집기로 열어 그 줄의 따옴표를 고친 뒤 다시 넣어 주세요. ${RESAVE_CAUTION}`,
  );
  assert.equal(error.detail, `HTTP 422 · ${message}`);
});

test('a CSV whose rows do not fit its header row says both counts and what to look at', async () => {
  const checks =
    '제목 줄에 빠진 이름이 없는지, 제목 줄 위에 다른 글이 없는지, 쉼표나 줄바꿈이 든 칸을 큰따옴표로 묶었는지, ' +
    '줄 끝에 쉼표가 하나씩 더 있지 않은지';
  const error = await refusedWith(
    `제목 줄은 5칸인데 자료는 대부분 6칸이라 값이 어느 열의 것인지 알 수 없다(주문 (1). 최종.csv). ${checks} ` +
      '메모장 같은 글 편집기에서 확인해야 한다. ' +
      '엑셀 같은 프로그램에서 열어 그대로 다시 저장하면 어긋난 자리를 찾을 수 없게 된다.',
  );

  assert.equal(error.what, '주문 (1). 최종.csv 파일은 줄의 칸 수가 서로 맞지 않아요');
  assert.equal(
    error.why,
    '제목 줄은 5칸인데 자료는 대부분 6칸이라 값이 어느 열의 것인지 알 수 없어요.',
  );
  assert.equal(error.how, `메모장 같은 글 편집기로 열어 ${checks} 확인해 주세요. ${RESAVE_CAUTION}`);
});

test('other refusals keep the copy they had', async () => {
  const blank = await refusedWith('빈칸만 든 줄뿐이라 저장할 행이 없다(주문.csv).');
  assert.equal(blank.what, databaseErrorCopy.noDataRows('주문.csv').what);

  const other = await refusedWith('테이블을 DuckDB에 적재하지 못했다(주문.csv): ConversionException');
  assert.equal(other.what, errorCopy.unreadable.what);
  assert.equal(other.how, errorCopy.unreadable.how);
});

function keyStatusResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json; charset=utf-8' },
  });
}

test('fetchMaskingKeyStatus marks a 403 (remote-access mode) as unavailable instead of "no key"', async () => {
  const fetchImpl = (async () =>
    keyStatusResponse(403, { error: '원격 접속 허용 모드에서는 웹 UI에서 비밀 키 상태를 조회할 수 없습니다.' })) as unknown as typeof fetch;
  const status = await fetchMaskingKeyStatus({ fetchImpl });
  assert.equal(status.unavailable, true);
  assert.equal(status.exists, false);
});

test('fetchMaskingKeyStatus keeps available status and still throws other errors', async () => {
  const okFetch = (async () => keyStatusResponse(200, { exists: true, key_id: 'k-1' })) as unknown as typeof fetch;
  const ok = await fetchMaskingKeyStatus({ fetchImpl: okFetch });
  assert.equal(ok.exists, true);
  assert.equal(ok.unavailable, false);
  const failFetch = (async () => keyStatusResponse(500, { error: 'boom' })) as unknown as typeof fetch;
  await assert.rejects(fetchMaskingKeyStatus({ fetchImpl: failFetch }), AppError);
});

test('buildDbDownloadFilename appends _masked or _unmasked cleanly without double suffixing', () => {
  assert.equal(
    buildDbDownloadFilename('autoetl_data.sqlite', { maskedCount: 2, unmaskedPiiCount: 0 }),
    'autoetl_data_masked.sqlite',
  );
  assert.equal(
    buildDbDownloadFilename('autoetl_data.duckdb', { maskedCount: 0, unmaskedPiiCount: 1 }),
    'autoetl_data_unmasked.duckdb',
  );
  assert.equal(
    buildDbDownloadFilename('autoetl_data.sqlite', { maskedCount: 1, unmaskedPiiCount: 1 }),
    'autoetl_data_unmasked.sqlite',
  );
  assert.equal(
    buildDbDownloadFilename('autoetl_data.sqlite', { maskedCount: 0, unmaskedPiiCount: 0 }),
    'autoetl_data.sqlite',
  );
  assert.equal(
    buildDbDownloadFilename('autoetl_data_masked.sqlite', { maskedCount: 2, unmaskedPiiCount: 0 }),
    'autoetl_data_masked.sqlite',
  );
});

test('formatPlainDatabaseNote replaces internal jargon and maps table_N to filenames', () => {
  const map = new Map([['table_1', '고객.csv']]);
  assert.equal(
    formatPlainDatabaseNote('table_1: 단일 칼럼 키, 결측 없음 · FK 탐색은 생략되었다.', map),
    '고객.csv: 한 열이 행을 구분함, 빈 칸 없음 · 표가 1개뿐이라 다른 표와의 연결은 찾지 않았어요.',
  );
  assert.equal(
    formatPlainDatabaseNote('structured_string · 해시화 · PII 권한 분리 · 외래 키'),
    '구조화된 코드 문자열 · 알아볼 수 없게 바꾸기 · 개인정보 보호 분리 · 연결 열',
  );
  assert.equal(
    formatPlainDatabaseNote('단일 테이블 입력이라 테이블 간 FK 탐색은 생략되었다.'),
    '표가 1개뿐이라 다른 표와의 연결은 찾지 않았어요.',
  );
  assert.equal(formatPlainDatabaseNote('외래키'), '연결 열');
  assert.equal(formatPlainDatabaseNote('외래  키'), '연결 열');
  assert.equal(formatPlainDatabaseNote('단일칼럼키'), '한 열이 행을 구분함');
  assert.equal(formatPlainDatabaseNote('단일 칼럼  키'), '한 열이 행을 구분함');
  assert.equal(formatPlainDatabaseNote('결측없음'), '빈 칸 없음');
  assert.equal(formatPlainDatabaseNote('결측  없음 · 결측'), '빈 칸 없음 · 빈 칸');
});

test('the reasons for a table key read as plain Korean', () => {
  const internalWords = /유일성|결측|칼럼|복합|외래|서로게이트|IDENTITY|FK|명명|감점|유형/;
  for (const reason of [
    '전수 유일성 100% · 결측 0건',
    '타 테이블 2곳에서 외래 키로 참조됨',
    '안정적인 키 유형(integer)',
    '연속 수치·장문 텍스트 포함으로 감점',
    '식별자 명명 신호 일치',
    '단일 칼럼 키',
    '3칼럼 복합 키',
    '상세(약한 개체) 테이블의 FK + 순번 복합 키',
    '연결(매핑/상세) 테이블의 복합 FK 키',
    '유일성 100%·결측 0건을 만족하는 후보 키가 없어 서로게이트 키(IDENTITY) 추가를 권장',
    '유일 칼럼이 있으나 장문 텍스트·실수 등 불안정 유형이라 서로게이트 키 추가를 권장',
  ]) {
    assert.doesNotMatch(formatPlainDatabaseNote(reason), internalWords, reason);
  }
  assert.equal(formatPlainDatabaseNote('타 테이블 2곳에서 외래 키로 참조됨'), '다른 표 2곳이 이 열로 이어짐');
  assert.equal(formatPlainDatabaseNote('3칼럼 복합 키'), '열 3개를 함께 써서 행을 구분함');
  // A word that is also a property every object has is not a known reason.
  assert.equal(formatPlainDatabaseNote('constructor'), 'constructor');
});

test('the notes on linked key columns name the file and the choice that hides them', () => {
  const map = new Map([['table_2', '상담.csv']]);
  const linked = formatDatabaseWarning("연결된 키에 해시 정책을 적용합니다. 'table_2'.'회원번호'", map);
  assert.match(linked, /^상담\.csv의 회원번호 열은 .*알아볼 수 없게 바꿔 저장해요\.$/);
  const kept = formatDatabaseWarning(
    "키 열 가리기 미적용 'table_2'.'회원번호'. 키를 가리려면 hash 정책을 지정해 주세요.",
    map,
  );
  assert.match(kept, /^상담\.csv의 회원번호 열은 .*원래 값 그대로 저장해요\./);
  assert.ok(kept.includes(`"${maskingCopy.hash.label}"`));
  assert.doesNotMatch(`${linked}${kept}`, /해시|hash|정책/);
});

test('the key backup note names the button that is on the screen', () => {
  const text = formatDatabaseWarning('새 가리기 키를 만들었다. `autoetl key export <파일>`로 백업해 두세요.');
  assert.ok(text.includes(`[${maskingKeyCopy.backupButton}]를 눌러 백업해 두세요.`));
  assert.doesNotMatch(text, /autoetl key/);
});

test('the status line never shows an analysis as 0.0 seconds', () => {
  assert.equal(statusText.ready(1, 0, 0.004), '표 1개를 확인했어요 (0.1초 미만)');
  assert.equal(statusText.ready(2, 1, 1.24), '표 2개와 연결 관계 1개를 찾았어요 (1.2초)');
  assert.equal(statusText.ready(1, 0, 0), '표 1개를 확인했어요');
});
