import assert from 'node:assert/strict';
import { test } from 'node:test';
import { normalizeAnalyzeResponse, normalizeLoadDbResponse } from '../../src/features/database/api.ts';
import { evidenceCopy, levelLabel } from '../../src/features/database/copy.ts';
import { setOverrideDraft } from '../../src/features/database/overrides.ts';
import {
  appliedMasking,
  extractPiiColumns,
  formatPiiPreviewList,
  groupPiiByTable,
  hasHashMaskingSelection,
  keyColumnsByTable,
  unmaskedAfterSave,
  unmaskedPiiColumns,
} from '../../src/features/database/pii.ts';

function sampleAnalysis() {
  return normalizeAnalyzeResponse({
    session_id: 's1',
    bundle_id: 'b1',
    purpose: 'oltp',
    tables: [
      {
        source: {
          table_id: 't0',
          table_name: 'customers',
          display_name: 'customers.csv',
          source_path: 'customers.csv',
          source_kind: 'csv',
          row_count: 5,
          column_count: 3,
        },
        profiles: [
          {
            column: 'customer_name',
            count: 5,
            missing_count: 0,
            missing_rate: 0,
            unique_count: 5,
            top_patterns: [{ mask: '가가가', count: 5, rate: 1 }],
          },
          {
            column: 'phone',
            count: 5,
            missing_count: 0,
            missing_rate: 0,
            unique_count: 5,
            top_patterns: [{ mask: '999-9999-9999', count: 5, rate: 1 }],
          },
        ],
        classifications: [],
      },
    ],
    relations: { primary_keys: {}, foreign_keys: [] },
    load_plan: {
      table_plans: [
        {
          source_table: 'customers',
          target_table: 'customers',
          load_order_index: 0,
          column_mappings: [
            { source_column: 'customer_name', target_table: 'customers', target_column: 'customer_name', type_cast: 'varchar', null_handling: 'null' },
            { source_column: 'phone', target_table: 'customers', target_column: 'phone', type_cast: 'varchar', null_handling: 'null' },
          ],
          sensitive_columns: ['customer_name', 'phone'],
          column_masking: { customer_name: 'mask', phone: 'none' },
          expected_row_count: 5,
          notes: [
            '민감(PII) 컬럼 `customer_name` [L2 / name]: 가운데 글자 마스킹',
            '민감(PII) 컬럼 `phone` [L2 / phone_number]: 가운데 4자리 마스킹',
          ],
        },
      ],
    },
  });
}

test('extractPiiColumns parses notes, pattern masks, and effective overrides', () => {
  const analysis = sampleAnalysis();
  const initial = extractPiiColumns(analysis, {});
  assert.equal(initial.length, 2);
  assert.equal(initial[0]?.typeLabels[0], '이름');
  assert.equal(initial[0]?.patternMask, '가가가');
  assert.equal(initial[0]?.effectiveMasking, 'mask');
  assert.equal(initial[1]?.typeLabels[0], '전화번호');
  assert.equal(initial[1]?.effectiveMasking, 'none');

  const unmasked = unmaskedPiiColumns(analysis, {});
  assert.deepEqual(unmasked.map((u) => u.sourceColumn), ['phone']);

  // User overrides phone to 'hash' -> zero unmasked columns left & hasHashMaskingSelection turns true.
  assert.equal(hasHashMaskingSelection(analysis, {}), false);
  const drafts = setOverrideDraft({}, 'customers', 'phone', { masking: 'hash' });
  assert.equal(unmaskedPiiColumns(analysis, drafts).length, 0);
  assert.equal(hasHashMaskingSelection(analysis, drafts), true);
});

test('groupPiiByTable and formatPiiPreviewList summarize synthetic examples', () => {
  const analysis = sampleAnalysis();
  const all = extractPiiColumns(analysis, {});
  assert.deepEqual(groupPiiByTable(all), [
    { table: 'customers', displayName: 'customers.csv', columns: ['customer_name', 'phone'] },
  ]);
  assert.equal(formatPiiPreviewList(all), '김*수, 010-****-5678');
});

test('levelLabel treats L3 as highest sensitivity and L1 as lowest', () => {
  assert.equal(levelLabel('L3'), '고위험 식별정보');
  assert.equal(levelLabel('L2'), '개인정보');
  assert.equal(levelLabel('L1'), '민감 참고정보');
});

test('extractPiiColumns matches backend mask_value previews and builds factual reason', () => {
  const analysis = normalizeAnalyzeResponse({
    session_id: 's2',
    bundle_id: 'b2',
    purpose: 'oltp',
    tables: [
      {
        source: { table_id: 't0', table_name: 'kyc', display_name: 'kyc.csv', row_count: 1, column_count: 5 },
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
          sensitive_columns: ['rrn', 'acct', 'client_ip', 'biz_no', 'secret_note'],
          column_masking: {},
          expected_row_count: 1,
          notes: [
            '민감(PII) 컬럼 `rrn` [L3 / resident_registration_number]: 주민등록번호 뒷자리 마스킹',
            '민감(PII) 컬럼 `acct` [L2 / bank_account]: 계좌 마스킹',
            '민감(PII) 컬럼 `client_ip` [L1 / ip_address]: IP 마지막 옥텟 마스킹',
            '민감(PII) 컬럼 `biz_no` [L1 / business_registration_number]: 사업자번호 뒷자리 마스킹',
          ],
        },
      ],
    },
  });

  const byCol = new Map(extractPiiColumns(analysis, {}).map((item) => [item.sourceColumn, item]));
  assert.equal(byCol.get('rrn')?.maskExample, '900101-1******');
  assert.equal(byCol.get('acct')?.maskExample, '110-***-***789');
  assert.equal(byCol.get('client_ip')?.maskExample, '192.168.1.***');
  assert.equal(byCol.get('biz_no')?.maskExample, '123-**-***90');
  assert.equal(byCol.get('secret_note')?.maskExample, '일부 글자를 *로 가림');

  assert.equal(byCol.get('rrn')?.recommendation, '주민등록번호 뒷자리 마스킹');
  const rrnReason = evidenceCopy.piiReasonText(
    'rrn',
    byCol.get('rrn')?.typeLabels ?? [],
    byCol.get('rrn')?.level ?? null,
  );
  assert.match(rrnReason, /고위험 식별정보/);
  assert.match(rrnReason, /주민등록번호/);
  assert.doesNotMatch(rrnReason, /값 모양|마스킹/);
});

/**
 * Two made-up lists linked by phone number. `applicants` has no number
 * column, so the server makes 전화번호 its key; `consults` links to it, and
 * its own key is a generated number.
 */
function linkedAnalysis() {
  const mapping = (table: string, column: string) => ({
    source_column: column,
    target_table: table,
    target_column: column,
    type_cast: 'varchar',
    null_handling: 'null',
  });
  return normalizeAnalyzeResponse({
    session_id: 's1',
    bundle_id: 'b1',
    purpose: 'oltp',
    tables: ['applicants', 'consults'].map((name) => ({
      source: {
        table_id: name,
        table_name: name,
        display_name: `${name}.csv`,
        source_path: `${name}.csv`,
        source_kind: 'csv',
        row_count: 3,
        column_count: 3,
      },
      profiles: [],
      classifications: [],
    })),
    relations: {
      primary_keys: {
        applicants: { table_name: 'applicants', columns: ['전화번호'], recommend_surrogate: false },
        consults: { table_name: 'consults', columns: ['상담 내용'], recommend_surrogate: true },
      },
      foreign_keys: [
        {
          child_table: 'consults',
          child_columns: ['전화번호'],
          child_slot_name: null,
          parent_table: 'applicants',
          parent_columns: ['전화번호'],
        },
        // A link found inside a split column is a separate derived column.
        {
          child_table: 'consults',
          child_columns: ['상담 내용'],
          child_slot_name: '상담 내용_part1',
          parent_table: 'applicants',
          parent_columns: ['전화번호'],
        },
      ],
    },
    load_plan: {
      table_plans: [
        {
          source_table: 'applicants',
          target_table: 'applicants',
          primary_key: ['전화번호'],
          column_mappings: [mapping('applicants', '이름'), mapping('applicants', '전화번호')],
          sensitive_columns: ['이름', '전화번호'],
          column_masking: {},
          notes: [],
        },
        {
          source_table: 'consults',
          target_table: 'consults',
          primary_key: ['consults_id'],
          uses_surrogate_key: true,
          column_mappings: [mapping('consults', '전화번호'), mapping('consults', '상담 내용')],
          sensitive_columns: ['전화번호', '상담 내용'],
          column_masking: {},
          notes: [],
        },
      ],
    },
  });
}

test('keyColumnsByTable finds own keys and links, skipping generated keys and split-column links', () => {
  const keys = keyColumnsByTable(linkedAnalysis());
  assert.deepEqual([...(keys.get('applicants') ?? [])], [['전화번호', 'primary']]);
  // consults' own key is a generated number, and the split-column link is not 상담 내용 itself.
  assert.deepEqual([...(keys.get('consults') ?? [])], [['전화번호', 'link']]);
  assert.equal(keyColumnsByTable(null).size, 0);
});

test('mask on a key column counts as unchanged, while hash counts as protected', () => {
  assert.equal(appliedMasking('mask', 'primary'), 'none');
  assert.equal(appliedMasking('mask', 'link'), 'none');
  assert.equal(appliedMasking('hash', 'primary'), 'hash');
  assert.equal(appliedMasking('mask', null), 'mask');

  const analysis = linkedAnalysis();
  let drafts = setOverrideDraft({}, 'applicants', '이름', { masking: 'mask' });
  drafts = setOverrideDraft(drafts, 'applicants', '전화번호', { masking: 'mask' });
  drafts = setOverrideDraft(drafts, 'consults', '전화번호', { masking: 'hash' });
  drafts = setOverrideDraft(drafts, 'consults', '상담 내용', { masking: 'mask' });
  const items = extractPiiColumns(analysis, drafts);
  const byName = new Map(items.map((item) => [`${item.table}.${item.sourceColumn}`, item]));
  assert.equal(byName.get('applicants.이름')?.effectiveMasking, 'mask');
  assert.equal(byName.get('applicants.이름')?.keyKind, null);
  assert.equal(byName.get('applicants.전화번호')?.effectiveMasking, 'none');
  assert.equal(byName.get('applicants.전화번호')?.keyKind, 'primary');
  assert.equal(byName.get('consults.전화번호')?.effectiveMasking, 'hash');
  assert.equal(byName.get('consults.상담 내용')?.effectiveMasking, 'mask');
  assert.deepEqual(
    unmaskedPiiColumns(analysis, drafts).map((item) => `${item.table}.${item.sourceColumn}`),
    ['applicants.전화번호'],
  );
  // Key columns are changed into codes, not masked, so they give no mask example.
  assert.equal(formatPiiPreviewList(items), '김*수, 일부 글자를 *로 가림');
});

test('unmaskedAfterSave trusts the columns the server reports as changed', () => {
  const analysis = linkedAnalysis();
  const drafts = setOverrideDraft({}, 'applicants', '이름', { masking: 'mask' });
  const items = extractPiiColumns(analysis, drafts);
  const outcome = normalizeLoadDbResponse({
    load_result: {
      status: 'succeeded',
      tables: [{ target_table: 'applicants', masked_columns: ['전화번호'] }],
    },
  });
  // applicants: the server changed 전화번호 only, whatever the screen chose for 이름.
  // consults: not reported, so the screen's choice (none) decides.
  assert.deepEqual(
    unmaskedAfterSave(items, outcome).map((item) => `${item.table}.${item.sourceColumn}`),
    ['applicants.이름', 'consults.전화번호', 'consults.상담 내용'],
  );
});
