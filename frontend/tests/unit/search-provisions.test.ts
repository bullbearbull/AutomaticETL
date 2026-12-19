import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  buildDocIndex,
  fetchDocProvisions,
  normalizeBuildResponse,
  normalizeProvisionDateEditResponse,
  normalizeProvisionsResponse,
  updateProvisionDates,
  type ProvisionNodeInfo,
} from '../../src/features/search/api.ts';
import { listCopy, provisionCopy, resultCopy, searchErrorCopy } from '../../src/features/search/copy.ts';
import {
  ancestorIdsOf,
  buildParentMap,
  collectExpandableIds,
  collectReplayableDateOverrides,
  collectVersionTimestamps,
  flattenVisibleTree,
  formatProvisionCitationText,
  formatProvisionHeading,
  formatProvisionPeriod,
  formatProvisionVersion,
  indexProvisionsById,
  isOpenEndedProvision,
  isValidIsoDate,
  keyedReferences,
  OPEN_PROVISION_END,
  patchProvisionInResult,
  resolveTreeKeyAction,
  updateSavedDateOverrides,
  validateProvisionDateDraft,
  type SavedProvisionDateOverride,
} from '../../src/features/search/provisions.ts';
import {
  initialSearchState,
  searchReducer,
  stepFor,
  type SearchState,
} from '../../src/features/search/state.ts';
import { isAppError } from '../../src/lib/errors.ts';

function fakeFile(name: string, size = 64): File {
  return new File([new Uint8Array(size)], name, { type: 'application/octet-stream' });
}

function rawProvision(overrides: Record<string, unknown> = {}) {
  return {
    provision_id: 'doc-1:p0001',
    doc_id: 'doc-1',
    version_insert_date_ms: 1_700_000_000_000,
    seq: 1,
    kind: '조',
    label: '제1조',
    title: '목적',
    parent_id: null,
    category_path: ['제1장 총칙'],
    text: '이 규정은 목적을 정한다.',
    effective_start_date: '2041-03-01',
    effective_end_date: OPEN_PROVISION_END,
    start_source: 'auto',
    end_source: 'default',
    needs_review: false,
    previous_provision_id: null,
    references: [],
    children: [],
    ...overrides,
  };
}

function sampleState(): SearchState {
  return searchReducer(
    searchReducer(initialSearchState, {
      type: 'mergeFiles',
      items: [{ id: 'f1', file: fakeFile('rule.docx'), name: 'rule.docx', size: 64, insertedAt: 1 }],
    }),
    {
      type: 'buildSucceeded',
      fileRevision: 1,
      now: 100,
      result: normalizeBuildResponse({
        index_id: 'idx-1',
        download_token: 'tok-initial',
        elapsed_seconds: 0.2,
        summary: {
          documents_indexed: 1,
          documents_skipped: 0,
          sections_indexed: 1,
          tables_indexed: 0,
          elapsed_seconds: 0.2,
          warnings: [],
        },
        documents: [
          {
            doc_id: 'doc-1',
            source_path: 'rule.docx',
            format: 'docx',
            sha256: 'abc',
            title: '내규',
            page_count: 1,
            section_count: 1,
            table_count: 0,
            doc_type: 'provision',
          },
        ],
        sections: [],
        tables: [],
      }),
    },
  );
}

test('normalizeProvisionsResponse parses full tree, flat-only, tree-only, and rejects missing fields', () => {
  const full = normalizeProvisionsResponse({
    doc_id: 'doc-1',
    provisions: [
      rawProvision({ provision_id: 'p1', kind: '장', label: '제1장', title: '준비', category_path: [] }),
      rawProvision({
        provision_id: 'p2',
        seq: 2,
        label: '제1조',
        title: '목적',
        parent_id: 'p1',
        references: [
          {
            from_id: 'p2',
            raw_text: '제2조',
            target_label: '제2조',
            target_id: 'p3',
            external_law: null,
          },
        ],
      }),
    ],
    tree: [
      rawProvision({
        provision_id: 'p1',
        kind: '장',
        label: '제1장',
        title: '준비',
        start_source: 'insert',
        end_source: 'user',
        effective_end_date: '2042-12-31',
        children: [
          rawProvision({
            provision_id: 'p2',
            seq: 2,
            label: '제1조',
            title: '목적',
            parent_id: 'p1',
            references: [
              {
                from_id: 'p2',
                raw_text: '「도서관법」 제5조',
                target_label: '제5조',
                target_id: null,
                external_law: '도서관법',
              },
            ],
          }),
        ],
      }),
    ],
  });

  assert.equal(full.docId, 'doc-1');
  assert.equal(full.provisions.length, 2);
  assert.equal(full.tree[0]?.startSource, 'insert');
  assert.equal(full.tree[0]?.endSource, 'user');
  assert.equal(full.tree[0]?.children[0]?.references[0]?.externalLaw, '도서관법');

  // Flat-only response reconstructs parent -> children tree automatically.
  const flatOnly = normalizeProvisionsResponse({
    doc_id: 'doc-1',
    provisions: [
      rawProvision({ provision_id: 'p1', start_source: 'unknown', end_source: 'unknown' }),
      rawProvision({ provision_id: 'p2', seq: 2, parent_id: 'p1' }),
    ],
  });
  assert.equal(flatOnly.tree.length, 1);
  assert.equal(flatOnly.tree[0]?.children.length, 1);
  assert.equal(flatOnly.tree[0]?.startSource, 'auto');
  assert.equal(flatOnly.tree[0]?.endSource, 'default');

  // Tree-only response flattens into `provisions`.
  const treeOnly = normalizeProvisionsResponse({
    doc_id: 'doc-1',
    tree: [
      rawProvision({
        provision_id: 'p1',
        children: [rawProvision({ provision_id: 'p2', seq: 2, parent_id: 'p1' })],
      }),
    ],
  });
  assert.deepEqual(
    treeOnly.provisions.map((item) => item.provisionId),
    ['p1', 'p2'],
  );

  assert.throws(() => normalizeProvisionsResponse({ provisions: [] }), (err: unknown) => isAppError(err));
  assert.throws(() => normalizeProvisionsResponse({ doc_id: 'doc-1' }), (err: unknown) => isAppError(err));
});

test('normalizeProvisionDateEditResponse supports legacy and extended server responses', () => {
  const legacy = normalizeProvisionDateEditResponse({
    provision: rawProvision({
      effective_start_date: '2041-04-01',
      start_source: 'user',
    }),
    download_token: 'tok-2',
  });
  assert.equal(legacy.downloadToken, 'tok-2');
  assert.equal(legacy.downloadError, null);
  assert.deepEqual(legacy.reviewChangedProvisionIds, []);
  assert.equal(legacy.startRestoreSource, null);

  const extended = normalizeProvisionDateEditResponse({
    provision: rawProvision({
      effective_start_date: '2041-03-01',
      start_source: 'auto',
      needs_review: true,
    }),
    download_token: null,
    download_error: '날짜는 저장됐지만 내려받기 파일을 만들 수 없다.',
    review_changed_provision_ids: ['doc-1:p0001', 'doc-1:p0002'],
    start_restore_source: 'version_fallback',
  });
  assert.equal(extended.downloadToken, null);
  assert.equal(extended.downloadError, '날짜는 저장됐지만 내려받기 파일을 만들 수 없다.');
  assert.deepEqual(extended.reviewChangedProvisionIds, ['doc-1:p0001', 'doc-1:p0002']);
  assert.equal(extended.startRestoreSource, 'version_fallback');
  assert.equal(extended.provision.needsReview, true);

  assert.throws(
    () => normalizeProvisionDateEditResponse({ provision: {}, download_token: null }),
    (err: unknown) => isAppError(err),
  );
});

test('fetchDocProvisions, updateProvisionDates, and buildDocIndex map 400, 404, 503, and expired responses', async () => {
  const okFetch = async (input: string | URL | Request): Promise<Response> => {
    const url = String(input);
    if (url.endsWith('/provisions')) {
      return new Response(
        JSON.stringify({ doc_id: 'doc-1', provisions: [rawProvision()], tree: [rawProvision()] }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      );
    }
    return new Response(
      JSON.stringify({ provision: rawProvision({ start_source: 'user' }), download_token: 'tok-3' }),
      { status: 200, headers: { 'Content-Type': 'application/json' } },
    );
  };

  const fetched = await fetchDocProvisions(
    { index_id: 'idx-1', doc_id: 'doc-1' },
    { fetchImpl: okFetch },
  );
  assert.equal(fetched.provisions.length, 1);

  const edited = await updateProvisionDates(
    { index_id: 'idx-1', provision_id: 'doc-1:p0001', start_date: '2041-04-01' },
    { fetchImpl: okFetch },
  );
  assert.equal(edited.downloadToken, 'tok-3');

  const statusFetch = (status: number, errorMsg: string) => async (): Promise<Response> =>
    new Response(JSON.stringify({ error: errorMsg }), {
      status,
      headers: { 'Content-Type': 'application/json' },
    });

  await assert.rejects(
    buildDocIndex({ files: [] }, { fetchImpl: statusFetch(503, '모든 문서 인덱스 캐시 항목이 사용 중이다.') }),
    (err: unknown) => isAppError(err) && err.what === searchErrorCopy.indexCacheBusy.what && err.status === 503,
  );
  await assert.rejects(
    fetchDocProvisions(
      { index_id: 'idx-1', doc_id: 'missing' },
      { fetchImpl: statusFetch(404, '문서를 찾을 수 없다.') },
    ),
    (err: unknown) => isAppError(err) && err.what === searchErrorCopy.provisionsDocNotFound.what,
  );
  await assert.rejects(
    fetchDocProvisions(
      { index_id: 'expired', doc_id: 'doc-1' },
      { fetchImpl: statusFetch(404, '문서 인덱스를 찾을 수 없다.') },
    ),
    (err: unknown) => isAppError(err) && err.kind === 'expired',
  );
  await assert.rejects(
    updateProvisionDates(
      { index_id: 'idx-1', provision_id: 'doc-1:p0001', end_date: 'bad' },
      { fetchImpl: statusFetch(400, '날짜는 YYYY-MM-DD') },
    ),
    (err: unknown) => isAppError(err) && err.what === searchErrorCopy.invalidProvisionDates.what,
  );
  await assert.rejects(
    updateProvisionDates(
      { index_id: 'idx-1', provision_id: 'missing', start_date: null },
      { fetchImpl: statusFetch(404, '조항을 찾을 수 없다.') },
    ),
    (err: unknown) => isAppError(err) && err.what === searchErrorCopy.provisionNotFound.what,
  );
  await assert.rejects(
    updateProvisionDates(
      { index_id: 'idx-1', provision_id: 'doc-1:p0001', start_date: null },
      { fetchImpl: statusFetch(503, '모든 문서 인덱스 캐시 항목이 사용 중이다.') },
    ),
    (err: unknown) => isAppError(err) && err.what === searchErrorCopy.indexCacheBusy.what,
  );
});

test('searchReducer updateDownloadToken updates current revision only and stepFor handles provisions', () => {
  const ready = sampleState();
  assert.equal(stepFor(ready, 'provisions'), 2);
  assert.equal(ready.index?.downloadToken, 'tok-initial');

  const updated = searchReducer(ready, {
    type: 'updateDownloadToken',
    downloadToken: 'tok-updated',
    fileRevision: ready.fileRevision,
  });
  assert.equal(updated.index?.downloadToken, 'tok-updated');

  const cleared = searchReducer(updated, {
    type: 'updateDownloadToken',
    downloadToken: null,
    fileRevision: updated.fileRevision,
  });
  assert.equal(cleared.index?.downloadToken, null);

  const ignored = searchReducer(updated, {
    type: 'updateDownloadToken',
    downloadToken: 'tok-stale',
    fileRevision: updated.fileRevision + 1,
  });
  assert.equal(ignored.index?.downloadToken, 'tok-updated');
});

test('isValidIsoDate and validateProvisionDateDraft enforce calendar and start/end order rules', () => {
  assert.equal(isValidIsoDate('2024-02-29'), true);
  assert.equal(isValidIsoDate('2023-02-29'), false);
  assert.equal(isValidIsoDate('2041-13-01'), false);
  assert.equal(isValidIsoDate('2041-3-1'), false);

  const openEndedNode: ProvisionNodeInfo = {
    provisionId: 'p1',
    docId: 'doc-1',
    versionInsertDateMs: 100,
    seq: 1,
    kind: '조',
    label: '제1조',
    title: '목적',
    parentId: null,
    categoryPath: [],
    text: '',
    effectiveStartDate: '2041-03-01',
    effectiveEndDate: OPEN_PROVISION_END,
    startSource: 'auto',
    endSource: 'default',
    needsReview: false,
    previousProvisionId: null,
    references: [],
    children: [],
  };

  assert.equal(isOpenEndedProvision(openEndedNode), true);

  // Empty end input allowed while open-ended default.
  const onlyStartChanged = validateProvisionDateDraft(
    { startInput: '2041-04-01', endInput: '' },
    openEndedNode,
  );
  assert.equal(onlyStartChanged.startError, null);
  assert.equal(onlyStartChanged.endError, null);
  assert.deepEqual(onlyStartChanged.patch, { start_date: '2041-04-01' });
  assert.equal(onlyStartChanged.hasChanges, true);

  // Same values produce no changes.
  const unchanged = validateProvisionDateDraft(
    { startInput: '2041-03-01', endInput: '' },
    openEndedNode,
  );
  assert.equal(unchanged.hasChanges, false);

  // Invalid date format caught per field.
  const badDates = validateProvisionDateDraft(
    { startInput: '2041-02-30', endInput: 'not-a-date' },
    openEndedNode,
  );
  assert.equal(badDates.startError, provisionCopy.dates.errors.invalidFormat);
  assert.equal(badDates.endError, provisionCopy.dates.errors.invalidFormat);

  // Missing start date & end earlier than start.
  const missingStart = validateProvisionDateDraft(
    { startInput: '', endInput: '2041-05-01' },
    openEndedNode,
  );
  assert.equal(missingStart.startError, provisionCopy.dates.errors.startRequired);

  const reversed = validateProvisionDateDraft(
    { startInput: '2041-05-01', endInput: '2041-04-01' },
    openEndedNode,
  );
  assert.equal(reversed.endError, provisionCopy.dates.errors.endBeforeStart);

  // Clearing end date on a user-edited or concrete-end provision warns cleanly.
  const userEnd = validateProvisionDateDraft(
    { startInput: '2041-05-01', endInput: '' },
    { ...openEndedNode, effectiveEndDate: '2042-05-01', endSource: 'user' },
  );
  assert.equal(userEnd.endError, provisionCopy.dates.errors.endRequiredUserHint);

  const autoEnd = validateProvisionDateDraft(
    { startInput: '2041-05-01', endInput: '' },
    { ...openEndedNode, effectiveEndDate: '2042-05-01', endSource: 'auto' },
  );
  assert.equal(autoEnd.endError, provisionCopy.dates.errors.endRequired);

  // Moving start forward while leaving an auto-computed end date unchanged defers recalculation to server.
  const autoRelativeNode: ProvisionNodeInfo = {
    ...openEndedNode,
    effectiveStartDate: '2031-03-01',
    effectiveEndDate: '2033-02-28',
    endSource: 'auto',
  };
  const movedForward = validateProvisionDateDraft(
    { startInput: '2035-01-01', endInput: '2033-02-28' },
    autoRelativeNode,
  );
  assert.equal(movedForward.startError, null);
  assert.equal(movedForward.endError, null);
  assert.deepEqual(movedForward.patch, { start_date: '2035-01-01' });

  // Fixed user-edited end date still rejects end < start when start moves forward.
  const fixedUserEnd = validateProvisionDateDraft(
    { startInput: '2035-01-01', endInput: '2033-02-28' },
    { ...autoRelativeNode, endSource: 'user' },
  );
  assert.equal(fixedUserEnd.endError, provisionCopy.dates.errors.endBeforeStart);
});

test('tree formatting, version display, navigation, patching, and copy helpers have zero jargon', () => {
  const tree = normalizeProvisionsResponse({
    doc_id: 'doc-1',
    tree: [
      rawProvision({
        provision_id: 'ch1',
        kind: '장',
        label: '제1장',
        title: '준비',
        version_insert_date_ms: 1_700_000_000_000,
        children: [
          rawProvision({
            provision_id: 'art1',
            seq: 2,
            label: '제1조',
            title: '제1조 목적',
            parent_id: 'ch1',
            version_insert_date_ms: 1_700_000_000_000,
          }),
          rawProvision({
            provision_id: 'art2',
            seq: 3,
            label: '제2조',
            title: '',
            parent_id: 'ch1',
            version_insert_date_ms: 1_700_086_400_000,
            effective_end_date: '2042-01-01',
            end_source: 'user',
          }),
        ],
      }),
    ],
  });

  const flat = tree.provisions;
  const byId = indexProvisionsById(tree.tree, flat);
  assert.equal(formatProvisionHeading(byId.get('ch1')!), '제1장 준비');
  assert.equal(formatProvisionHeading(byId.get('art1')!), '제1조 목적');
  assert.equal(formatProvisionHeading(byId.get('art2')!), '제2조');
  assert.equal(formatProvisionPeriod(byId.get('art1')!), '2041-03-01 ~ 끝나는 날 없음');
  assert.equal(formatProvisionPeriod(byId.get('art2')!), '2041-03-01 ~ 2042-01-01');

  const versions = collectVersionTimestamps(flat);
  assert.equal(versions.length, 2);
  assert.match(formatProvisionVersion(versions[0]!, versions), /^버전 1\/2 · /);
  assert.match(formatProvisionVersion(versions[1]!, versions), /^버전 2\/2 · /);
  assert.equal(formatProvisionVersion(0, versions), provisionCopy.versions.missing);
  assert.equal(formatProvisionVersion(versions[0]!, [versions[0]!]).includes('버전 1/'), false);

  const parentMap = buildParentMap(tree.tree);
  assert.deepEqual(ancestorIdsOf('art2', parentMap), ['ch1']);

  const expanded = collectExpandableIds(tree.tree);
  assert.deepEqual(Array.from(expanded), ['ch1']);

  const rows = flattenVisibleTree(tree.tree, expanded);
  assert.equal(rows.length, 3);
  assert.deepEqual(resolveTreeKeyAction('ArrowDown', rows, 'ch1'), { type: 'focus', id: 'art1' });
  assert.deepEqual(resolveTreeKeyAction('ArrowUp', rows, 'art1'), { type: 'focus', id: 'ch1' });
  assert.deepEqual(resolveTreeKeyAction('End', rows, 'ch1'), { type: 'focus', id: 'art2' });
  assert.deepEqual(resolveTreeKeyAction('Home', rows, 'art2'), { type: 'focus', id: 'ch1' });
  assert.deepEqual(resolveTreeKeyAction('ArrowLeft', rows, 'ch1'), { type: 'collapse', id: 'ch1' });
  assert.deepEqual(resolveTreeKeyAction('ArrowLeft', rows, 'art2'), { type: 'focus', id: 'ch1' });
  assert.deepEqual(resolveTreeKeyAction('ArrowRight', rows, 'ch1'), { type: 'focus', id: 'art1' });
  const collapsedRows = flattenVisibleTree(tree.tree, new Set());
  assert.deepEqual(resolveTreeKeyAction('ArrowRight', collapsedRows, 'ch1'), {
    type: 'expand',
    id: 'ch1',
  });
  assert.deepEqual(resolveTreeKeyAction('Enter', rows, 'art1'), { type: 'select', id: 'art1' });
  assert.deepEqual(resolveTreeKeyAction(' ', rows, 'art1'), { type: 'select', id: 'art1' });
  assert.equal(resolveTreeKeyAction('Escape', rows, 'art1'), null);

  // Patch edited provision into existing data preserves references when edit response omits them.
  const withRefs = normalizeProvisionsResponse({
    doc_id: 'doc-1',
    tree: [
      rawProvision({
        provision_id: 'p1',
        references: [
          { from_id: 'p1', raw_text: '제2조', target_label: '제2조', target_id: 'p2', external_law: null },
          { from_id: 'p1', raw_text: '제2조', target_label: '제2조', target_id: 'p2', external_law: null },
        ],
      }),
    ],
  });
  const keyed = keyedReferences(withRefs.provisions[0]!.references);
  assert.notEqual(keyed[0]!.key, keyed[1]!.key);

  const patched = patchProvisionInResult(withRefs, {
    ...withRefs.provisions[0]!,
    effectiveStartDate: '2041-04-01',
    startSource: 'user',
    references: [],
  });
  assert.equal(patched.provisions[0]?.effectiveStartDate, '2041-04-01');
  assert.equal(patched.tree[0]?.references.length, 2);

  assert.match(
    formatProvisionCitationText({
      fileName: '내규.docx',
      heading: '제1조 목적',
      period: '2041-03-01 ~ 끝나는 날 없음',
      text: '목적을 정한다.',
    }),
    /^내규\.docx \(제1조 목적, 2041-03-01 ~ 끝나는 날 없음\)\n목적을 정한다\.$/,
  );

  // UI copy must avoid internal jargon.
  const allCopyText = JSON.stringify([listCopy.provisions, resultCopy.tabs, provisionCopy]);
  for (const banned of ['인덱스', '인덱싱', '쿼리', '질의', '섹션', '업로드', '다운로드']) {
    assert.equal(allCopyText.includes(banned), false, `banned word found: ${banned}`);
  }
});

test('saved date overrides persist across rebuilds and drop deleted or reset entries', () => {
  let overrides = new Map<string, SavedProvisionDateOverride>();
  overrides = updateSavedDateOverrides(overrides, 'doc-1', {
    provisionId: 'doc-1:p0002',
    effectiveStartDate: '2041-04-01',
    effectiveEndDate: '2042-03-31',
    startSource: 'user',
    endSource: 'user',
  });
  overrides = updateSavedDateOverrides(overrides, 'doc-removed', {
    provisionId: 'doc-removed:p0001',
    effectiveStartDate: '2040-01-01',
    effectiveEndDate: OPEN_PROVISION_END,
    startSource: 'user',
    endSource: 'default',
  });

  const replayed = collectReplayableDateOverrides(overrides, [
    { docId: 'doc-1', docType: 'provision' },
    { docId: 'doc-general', docType: 'general' },
  ]);
  assert.equal(replayed.retained.has('doc-removed:p0001'), false);
  assert.deepEqual(replayed.replayList, [
    {
      provisionId: 'doc-1:p0002',
      patch: { start_date: '2041-04-01', end_date: '2042-03-31' },
    },
  ]);

  // Switching doc_type to general keeps retained map without replaying to general index.
  const skippedGeneral = collectReplayableDateOverrides(replayed.retained, [
    { docId: 'doc-1', docType: 'general' },
  ]);
  assert.equal(skippedGeneral.retained.has('doc-1:p0002'), true);
  assert.deepEqual(skippedGeneral.replayList, []);

  // Resetting both sources removes the override completely.
  const afterReset = updateSavedDateOverrides(overrides, 'doc-1', {
    provisionId: 'doc-1:p0002',
    effectiveStartDate: '2041-03-01',
    effectiveEndDate: OPEN_PROVISION_END,
    startSource: 'auto',
    endSource: 'default',
  });
  assert.equal(afterReset.has('doc-1:p0002'), false);
});
