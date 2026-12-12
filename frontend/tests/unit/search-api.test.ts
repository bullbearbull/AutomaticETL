import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  buildDocIndex,
  normalizeBuildResponse,
  normalizeQueryResponse,
  normalizeSectionResponse,
  normalizeTableSqlResponse,
  queryDocIndex,
  queryDocTableSql,
} from '../../src/features/search/api.ts';
import { searchErrorCopy } from '../../src/features/search/copy.ts';
import { AppError } from '../../src/lib/errors.ts';

test('normalizeBuildResponse parses valid /api/docindex/build payload', () => {
  const res = normalizeBuildResponse({
    index_id: 'idx-1',
    download_token: 'tok-1',
    elapsed_seconds: 0.42,
    summary: {
      documents_indexed: 1,
      documents_skipped: 0,
      sections_indexed: 2,
      tables_indexed: 1,
      elapsed_seconds: 0.4,
      warnings: [],
    },
    documents: [
      {
        doc_id: 'doc-1',
        source_path: 'docs/policy.pdf',
        format: 'pdf',
        sha256: 'abc',
        title: '보안 규정',
        page_count: 4,
        section_count: 2,
        table_count: 1,
      },
    ],
    sections: [
      {
        section_id: 'doc-1:s0001',
        doc_id: 'doc-1',
        source_path: 'docs/policy.pdf',
        heading_level: 1,
        title: '보관 기간',
        section_path: ['제1장', '보관 기간'],
        page_start: 2,
        page_end: 3,
        char_count: 120,
        table_ids: ['doc-1:p2_t1'],
      },
    ],
    tables: [
      {
        table_uid: 'doc-1:p2_t1',
        doc_id: 'doc-1',
        source_path: 'docs/policy.pdf',
        table_id: 'p2_t1',
        page: 2,
        caption: '보관 연한 표',
        row_count: 3,
        col_count: 2,
        headers: ['항목', '기간'],
      },
    ],
  });

  assert.equal(res.indexId, 'idx-1');
  assert.equal(res.documents[0]?.pageCount, 4);
  assert.equal(res.documents[0]?.docType, null);
  assert.equal(res.documents[0]?.detection, null);
  assert.equal(res.documents[0]?.detectedStartDate, null);
  assert.equal(res.documents[0]?.detectedEndDate, null);
  assert.equal(res.documents[0]?.needsReview, false);
  assert.deepEqual(res.sections[0]?.sectionPath, ['제1장', '보관 기간']);
  assert.equal(res.tables[0]?.tableUid, 'doc-1:p2_t1');
});

test('normalizeBuildResponse parses document type analysis and handles legacy/invalid fields safely', () => {
  const res = normalizeBuildResponse({
    index_id: 'idx-analysis',
    summary: { documents_indexed: 3, documents_skipped: 0, sections_indexed: 3, tables_indexed: 0, elapsed_seconds: 0.2, warnings: [] },
    documents: [
      {
        doc_id: 'doc-prov',
        source_path: 'rule.docx',
        format: 'docx',
        sha256: 'a',
        title: '대여 내규',
        page_count: 2,
        section_count: 3,
        table_count: 0,
        doc_type: 'provision',
        detection: {
          doc_type: 'provision',
          article_count: 12,
          has_supplement: true,
          has_enforcement_cue: true,
          article_ratio: 0.4,
        },
        detected_start_date: '2041-03-01',
        detected_end_date: '2043-02-28',
        needs_review: false,
      },
      {
        doc_id: 'doc-malformed',
        source_path: 'legacy.pdf',
        format: 'pdf',
        sha256: 'b',
        title: '안내문',
        page_count: 1,
        section_count: 1,
        table_count: 0,
        doc_type: 'unexpected',
        detection: 'not-an-object',
        detected_start_date: 123,
        detected_end_date: '',
        needs_review: 'true',
      },
      {
        doc_id: 'doc-fallback-type',
        source_path: 'semi.docx',
        format: 'docx',
        sha256: 'c',
        title: '부분 응답',
        page_count: 1,
        section_count: 1,
        table_count: 0,
        detection: {
          doc_type: 'general',
          article_count: -4,
          has_supplement: 'yes',
          has_enforcement_cue: true,
          article_ratio: 5,
        },
        needs_review: true,
      },
    ],
    sections: [],
    tables: [],
  });

  assert.equal(res.documents[0]?.docType, 'provision');
  assert.deepEqual(res.documents[0]?.detection, {
    docType: 'provision',
    articleCount: 12,
    hasSupplement: true,
    hasEnforcementCue: true,
    articleRatio: 0.4,
  });
  assert.equal(res.documents[0]?.detectedStartDate, '2041-03-01');
  assert.equal(res.documents[0]?.detectedEndDate, '2043-02-28');
  assert.equal(res.documents[0]?.needsReview, false);

  assert.equal(res.documents[1]?.docType, null);
  assert.equal(res.documents[1]?.detection, null);
  assert.equal(res.documents[1]?.detectedStartDate, null);
  assert.equal(res.documents[1]?.detectedEndDate, null);
  assert.equal(res.documents[1]?.needsReview, false);

  assert.equal(res.documents[2]?.docType, 'general');
  assert.deepEqual(res.documents[2]?.detection, {
    docType: 'general',
    articleCount: 0,
    hasSupplement: false,
    hasEnforcementCue: true,
    articleRatio: 1,
  });
  assert.equal(res.documents[2]?.needsReview, true);
});

test('normalizers show a non-string field as displayText shows it', () => {
  // str() keeps strings and the fallback for missing values, and writes any
  // other value as text: a number as itself, an object as JSON.
  const pack = normalizeQueryResponse({
    query: '보관',
    elapsed_ms: 0,
    hits: [
      {
        section_id: 7,
        source_path: { path: 'docs/a.pdf' },
        title: 12,
        full_text: '본문',
        matched_terms: ['보관', 3, null],
      },
    ],
  });
  assert.equal(pack.hits[0]?.sectionId, '7');
  assert.equal(pack.hits[0]?.sourcePath, '{"path":"docs/a.pdf"}');
  assert.equal(pack.hits[0]?.title, '12');
  assert.deepEqual(pack.hits[0]?.matchedTerms, ['보관', '3']);
  assert.equal(pack.mode, 'fts5_bm25');
  // A value that has no text of its own leaves the fallback.
  const circular: Record<string, unknown> = {};
  circular.self = circular;
  const table = normalizeTableSqlResponse({ columns: [circular], rows: [] });
  assert.deepEqual(table.columns, ['']);
});

test('normalizers reject malformed payloads with AppError', () => {
  assert.throws(
    () => normalizeBuildResponse({ documents: [] }),
    (err: unknown) => err instanceof AppError && err.kind === 'server',
  );
  assert.throws(
    () => normalizeQueryResponse({ query: '보관' }),
    (err: unknown) => err instanceof AppError && err.kind === 'server',
  );
  assert.throws(
    () => normalizeSectionResponse({ full_text: '본문' }),
    (err: unknown) => err instanceof AppError && err.kind === 'server',
  );
  assert.throws(
    () => normalizeTableSqlResponse({ columns: ['a'] }),
    (err: unknown) => err instanceof AppError && err.kind === 'server',
  );
});

test('normalizeQueryResponse parses hits and table_hits', () => {
  const pack = normalizeQueryResponse({
    query: '보관 기간',
    mode: 'fts5_bm25',
    floor_calibrated: true,
    elapsed_ms: 4.5,
    total_candidates: 2,
    hits: [
      {
        section_id: 'doc-1:s0001',
        doc_id: 'doc-1',
        source_path: 'policy.docx',
        title: '제3조 보관 기간',
        section_path: ['제3조 보관 기간'],
        page_start: 1,
        page_end: 2,
        full_text: '보관 기간은 5년이다.',
        bm25_score: 2.1,
        outline_boost: 1.0,
        rerank_score: null,
        final_score: 0.76,
        matched_terms: ['보관', '기간'],
        table_ids: [],
      },
    ],
    table_hits: [],
  });
  assert.equal(pack.hits.length, 1);
  assert.equal(pack.hits[0]?.finalScore, 0.76);
  assert.deepEqual(pack.hits[0]?.matchedTerms, ['보관', '기간']);
});

test('buildDocIndex and queryDocIndex post JSON and map expired 404 responses', async () => {
  let calledUrl = '';
  const fetchMock: typeof fetch = async (input) => {
    calledUrl = String(input);
    return new Response(
      JSON.stringify({ error: '문서 인덱스를 찾을 수 없다(만료되었거나 잘못된 index_id).' }),
      { status: 404, headers: { 'Content-Type': 'application/json' } },
    );
  };

  await assert.rejects(
    () => queryDocIndex({ index_id: 'gone', query: '보관', top_k: 5 }, { fetchImpl: fetchMock }),
    (err: unknown) => err instanceof AppError && err.kind === 'expired',
  );
  assert.equal(calledUrl, '/api/docindex/query');

  const okFetch: typeof fetch = async () =>
    new Response(
      JSON.stringify({
        index_id: 'idx-ok',
        elapsed_seconds: 0.1,
        summary: { documents_indexed: 0, documents_skipped: 0, sections_indexed: 0, tables_indexed: 0, elapsed_seconds: 0.1, warnings: [] },
        documents: [],
        sections: [],
        tables: [],
      }),
      { status: 200, headers: { 'Content-Type': 'application/json' } },
    );
  const built = await buildDocIndex(
    { files: [{ filename: 'a.pdf', content_base64: 'QQ==' }] },
    { fetchImpl: okFetch },
  );
  assert.equal(built.indexId, 'idx-ok');
});

test('queryDocTableSql maps SQL 400 errors to sqlFailed copy while keeping 404 expired errors', async () => {
  const sqlErrFetch: typeof fetch = async () =>
    new Response(JSON.stringify({ error: 'SQL 파싱 실패: 없는 열' }), {
      status: 400,
      headers: { 'Content-Type': 'application/json' },
    });

  await assert.rejects(
    () =>
      queryDocTableSql(
        { index_id: 'idx-1', table_uid: 't1', sql: 'SELECT nope FROM tbl' },
        { fetchImpl: sqlErrFetch },
      ),
    (err: unknown) =>
      err instanceof AppError &&
      err.kind === 'request' &&
      err.what === searchErrorCopy.sqlFailed.what &&
      Boolean(err.detail?.includes('SQL 파싱 실패')),
  );

  const expiredFetch: typeof fetch = async () =>
    new Response(
      JSON.stringify({ error: '문서 인덱스를 찾을 수 없다(만료되었거나 잘못된 index_id).' }),
      { status: 404, headers: { 'Content-Type': 'application/json' } },
    );

  await assert.rejects(
    () =>
      queryDocTableSql(
        { index_id: 'gone', table_uid: 't1', sql: 'SELECT * FROM tbl' },
        { fetchImpl: expiredFetch },
      ),
    (err: unknown) => err instanceof AppError && err.kind === 'expired',
  );

  const missingTableFetch: typeof fetch = async () =>
    new Response(JSON.stringify({ error: "추출 표를 찾을 수 없다: 't99'" }), {
      status: 400,
      headers: { 'Content-Type': 'application/json' },
    });
  await assert.rejects(
    () =>
      queryDocTableSql(
        { index_id: 'idx-1', table_uid: 't99', sql: 'SELECT * FROM tbl' },
        { fetchImpl: missingTableFetch },
      ),
    (err: unknown) => err instanceof AppError && err.what === searchErrorCopy.tableNotFound.what,
  );
});

test('queryDocIndex maps ONNX 422 errors to missingRerankerModel or rerankerError', async () => {
  const missingOnnxFetch: typeof fetch = async () =>
    new Response(JSON.stringify({ error: 'ONNX 리랭커 모델 파일 경로(`reranker_model`)가 필요하다.' }), {
      status: 422,
      headers: { 'Content-Type': 'application/json' },
    });
  await assert.rejects(
    () =>
      queryDocIndex(
        { index_id: 'idx-1', query: '보관', top_k: 5, reranker: 'onnx', reranker_model: null },
        { fetchImpl: missingOnnxFetch },
      ),
    (err: unknown) =>
      err instanceof AppError && err.what === searchErrorCopy.missingRerankerModel.what,
  );

  const missingDepsFetch: typeof fetch = async () =>
    new Response(
      JSON.stringify({ error: 'ONNX 리랭커에는 선택 의존성 `onnxruntime`, `numpy`, `tokenizers`가 필요하다.' }),
      { status: 422, headers: { 'Content-Type': 'application/json' } },
    );
  await assert.rejects(
    () =>
      queryDocIndex(
        { index_id: 'idx-1', query: '보관', top_k: 5, reranker: 'onnx', reranker_model: '/tmp/model.onnx' },
        { fetchImpl: missingDepsFetch },
      ),
    (err: unknown) =>
      err instanceof AppError && err.what === searchErrorCopy.rerankerError.what,
  );

  // Structured error_code works even when the server message has no ONNX keywords.
  const codedMissingFetch: typeof fetch = async () =>
    new Response(JSON.stringify({ error: 'generic', error_code: 'missing_reranker_model' }), {
      status: 422,
      headers: { 'Content-Type': 'application/json' },
    });
  await assert.rejects(
    () =>
      queryDocIndex(
        { index_id: 'idx-1', query: '보관', top_k: 5, reranker: 'onnx', reranker_model: null },
        { fetchImpl: codedMissingFetch },
      ),
    (err: unknown) =>
      err instanceof AppError && err.what === searchErrorCopy.missingRerankerModel.what,
  );

  const codedErrFetch: typeof fetch = async () =>
    new Response(JSON.stringify({ error: 'generic', error_code: 'reranker_error' }), {
      status: 422,
      headers: { 'Content-Type': 'application/json' },
    });
  await assert.rejects(
    () =>
      queryDocIndex(
        { index_id: 'idx-1', query: '보관', top_k: 5, reranker: 'onnx', reranker_model: '/bad.onnx' },
        { fetchImpl: codedErrFetch },
      ),
    (err: unknown) =>
      err instanceof AppError && err.what === searchErrorCopy.rerankerError.what,
  );
});

test('buildDocIndex serializes selected doc_type in the request body', async () => {
  const seenBodies: unknown[] = [];
  const captureFetch: typeof fetch = async (_input, init) => {
    seenBodies.push(JSON.parse(String(init?.body ?? '{}')));
    return new Response(
      JSON.stringify({
        index_id: 'idx-type',
        elapsed_seconds: 0.1,
        summary: {
          documents_indexed: 0,
          documents_skipped: 0,
          sections_indexed: 0,
          tables_indexed: 0,
          elapsed_seconds: 0.1,
          warnings: [],
        },
        documents: [],
        sections: [],
        tables: [],
      }),
      { status: 200, headers: { 'Content-Type': 'application/json' } },
    );
  };

  for (const docType of ['auto', 'general', 'provision'] as const) {
    await buildDocIndex(
      { files: [{ filename: 'rule.docx', content_base64: 'QQ==' }], doc_type: docType },
      { fetchImpl: captureFetch },
    );
  }
  assert.deepEqual(
    seenBodies.map((body) => (body as { doc_type?: string }).doc_type),
    ['auto', 'general', 'provision'],
  );
});
