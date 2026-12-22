import assert from 'node:assert/strict';
import { test } from 'node:test';
import { normalizeAnalyzeResponse } from '../../src/features/database/api.ts';
import {
  applyMaskToUnmaskedColumns,
  buildSchemaOverrideSpec,
  classifyTableMappings,
  countActiveOverrides,
  findDuplicateTargetColumns,
  findInvalidTargetColumns,
  hasInvalidTargetColumnNames,
  isValidTargetColumnName,
  setOverrideDraft,
  tablesOwnedByFile,
} from '../../src/features/database/overrides.ts';

test('identifier validation follows the backend unicode name rule or empty', () => {
  assert.equal(isValidTargetColumnName(''), true);
  assert.equal(isValidTargetColumnName('customer_full_name'), true);
  assert.equal(isValidTargetColumnName('col_2'), true);
  assert.equal(isValidTargetColumnName('고객번호'), true);
  assert.equal(isValidTargetColumnName('매출_2026'), true);
  // Backend validation allows any unicode letter, including uppercase ASCII.
  assert.equal(isValidTargetColumnName('UpperCase'), true);
  assert.equal(isValidTargetColumnName('2bad'), false);
  assert.equal(isValidTargetColumnName('_leading'), false);
  assert.equal(isValidTargetColumnName('has space'), false);
  assert.equal(isValidTargetColumnName('col²'), false);
  // PostgreSQL NAMEDATALEN - 1 = 63 UTF-8 bytes.
  assert.equal(isValidTargetColumnName('a'.repeat(63)), true);
  assert.equal(isValidTargetColumnName('a'.repeat(64)), false);
  assert.equal(isValidTargetColumnName('가'.repeat(21)), true);
  assert.equal(isValidTargetColumnName('가'.repeat(22)), false);
});

test('buildSchemaOverrideSpec emits valid overrides and filters unknown columns', () => {
  const analysis = normalizeAnalyzeResponse({
    session_id: 's1',
    tables: [{ source: { table_name: 'customers', display_name: 'customers.csv', row_count: 1, column_count: 2 } }],
    load_plan: {
      table_plans: [
        {
          source_table: 'customers',
          target_table: 'customers',
          load_order_index: 0,
          column_mappings: [
            { source_column: 'phone', target_table: 'customers', target_column: 'phone', type_cast: 'varchar', null_handling: 'null' },
          ],
          sensitive_columns: ['phone'],
          column_masking: {},
          expected_row_count: 1,
        },
      ],
    },
  });

  let drafts = setOverrideDraft({}, 'customers', 'phone', {
    targetColumn: 'mobile_no',
    unique: true,
    masking: 'mask',
  });
  drafts = setOverrideDraft(drafts, 'ghost_table', 'x', { masking: 'hash' });

  assert.equal(hasInvalidTargetColumnNames(drafts), false);
  assert.equal(countActiveOverrides(drafts), 2);

  const spec = buildSchemaOverrideSpec(
    drafts,
    { orphanPolicy: 'reject_all', includeAuditColumns: false, includeManagementTables: true },
    analysis,
  );
  assert.equal(spec.orphan_policy, 'reject_all');
  assert.equal(spec.include_audit_columns, false);
  assert.equal(spec.columns.length, 1);
  assert.deepEqual(spec.columns[0], {
    table: 'customers',
    source_column: 'phone',
    target_column: 'mobile_no',
    unique: true,
    masking: 'mask',
  });
});

test('applyMaskToUnmaskedColumns preserves existing target names while masking PII', () => {
  const drafts = setOverrideDraft({}, 'customers', 'customer_name', {
    targetColumn: 'member_name',
  });
  const masked = applyMaskToUnmaskedColumns(drafts, [
    { table: 'customers', sourceColumn: 'customer_name' },
    { table: 'customers', sourceColumn: 'phone' },
  ]);

  assert.equal(masked['customers\0customer_name']?.targetColumn, 'member_name');
  assert.equal(masked['customers\0customer_name']?.masking, 'mask');
  assert.equal(masked['customers\0phone']?.masking, 'mask');
});

test('applyMaskToUnmaskedColumns changes key columns into codes, since part of a key cannot be masked', () => {
  const masked = applyMaskToUnmaskedColumns({}, [
    { table: 'applicants', sourceColumn: '이름', keyKind: 'primary' },
    { table: 'consults', sourceColumn: '전화번호', keyKind: 'link' },
    { table: 'applicants', sourceColumn: '이메일', keyKind: null },
  ]);
  assert.equal(masked['applicants\0이름']?.masking, 'hash');
  assert.equal(masked['consults\0전화번호']?.masking, 'hash');
  assert.equal(masked['applicants\0이메일']?.masking, 'mask');
});

test('applyMaskToUnmaskedColumns leaves a text that carries other values to the server', () => {
  const masked = applyMaskToUnmaskedColumns({}, [
    { table: 'members', sourceColumn: '이름', textSources: [] },
    { table: 'files', sourceColumn: '파일명', textSources: ['이름'] },
  ]);
  assert.equal(masked['members\0이름']?.masking, 'mask');
  // A policy on the text itself would drop the link found in it.
  assert.equal(masked['files\0파일명'], undefined);
});

test('classifyTableMappings isolates surrogate and decomposed rows from editable columns', () => {
  const classified = classifyTableMappings([
    {
      sourceColumn: '__surrogate__',
      targetTable: 'logs',
      targetColumn: 'logs_id',
      transform: 'generated_always_as_identity',
      typeCast: 'integer',
      nullHandling: 'reject_row',
    },
    {
      sourceColumn: 'item_code',
      targetTable: 'logs',
      targetColumn: 'item_code',
      transform: 'identity',
      typeCast: 'varchar',
      nullHandling: 'null',
    },
    {
      sourceColumn: 'item_code',
      targetTable: 'logs',
      targetColumn: 'item_code_year',
      transform: "NULLIF(regexp_extract(item_code, '^ORD-(\\d+)', 1), '')",
      typeCast: 'integer',
      nullHandling: 'null',
    },
  ]);

  assert.deepEqual(
    classified.map((c) => [c.mapping.targetColumn, c.kind]),
    [
      ['logs_id', 'surrogate'],
      ['item_code', 'editable'],
      ['item_code_year', 'decomposed'],
    ],
  );
});

test('hasInvalidTargetColumnNames scopes validation to editable columns in current analysis', () => {
  const analysis = normalizeAnalyzeResponse({
    session_id: 's1',
    tables: [{ source: { table_name: 'orders', display_name: 'orders.csv', row_count: 1, column_count: 1 } }],
    load_plan: {
      table_plans: [
        {
          source_table: 'orders',
          target_table: 'orders',
          load_order_index: 0,
          column_mappings: [
            { source_column: 'amount', target_table: 'orders', target_column: 'amount', transform: 'identity', type_cast: 'int', null_handling: 'null' },
          ],
        },
      ],
    },
  });

  const drafts = setOverrideDraft({}, 'removed_table', 'col_a', { targetColumn: '2bad' });
  assert.equal(hasInvalidTargetColumnNames(drafts), true);
  assert.equal(hasInvalidTargetColumnNames(drafts, analysis), false);

  let dupDrafts = setOverrideDraft({}, 'orders', 'amount', { targetColumn: 'same_name' });
  assert.deepEqual(findInvalidTargetColumns(dupDrafts, analysis), []);
  assert.deepEqual(findDuplicateTargetColumns(dupDrafts, analysis, 'orders'), []);

  const invalidDrafts = setOverrideDraft(dupDrafts, 'orders', 'amount', { targetColumn: '2이름' });
  assert.deepEqual(findInvalidTargetColumns(invalidDrafts, analysis), [
    { table: 'orders', displayName: 'orders.csv', sourceColumn: 'amount', value: '2이름' },
  ]);
  const unicodeDrafts = setOverrideDraft(dupDrafts, 'orders', 'amount', { targetColumn: '이름' });
  assert.deepEqual(findInvalidTargetColumns(unicodeDrafts, analysis), []);

  const twoColAnalysis = normalizeAnalyzeResponse({
    session_id: 's2',
    tables: [{ source: { table_name: 'orders', display_name: 'orders.csv', row_count: 1, column_count: 2 } }],
    load_plan: {
      table_plans: [
        {
          source_table: 'orders',
          target_table: 'orders',
          load_order_index: 0,
          column_mappings: [
            { source_column: 'a', target_table: 'orders', target_column: 'col_a', transform: 'identity', type_cast: 'int', null_handling: 'null' },
            { source_column: 'b', target_table: 'orders', target_column: 'col_b', transform: 'identity', type_cast: 'int', null_handling: 'null' },
          ],
        },
      ],
    },
  });
  let blankDrafts = setOverrideDraft({}, 'orders', 'a', { targetColumn: '' });
  blankDrafts = setOverrideDraft(blankDrafts, 'orders', 'b', { targetColumn: 'col_a' });
  assert.deepEqual(findDuplicateTargetColumns(blankDrafts, twoColAnalysis, 'orders'), ['col_a']);

  const withAutoColsAnalysis = normalizeAnalyzeResponse({
    session_id: 's3',
    tables: [{ source: { table_name: 'orders', display_name: 'orders.csv', row_count: 1, column_count: 1 } }],
    load_plan: {
      table_plans: [
        {
          source_table: 'orders',
          target_table: 'orders',
          load_order_index: 0,
          column_mappings: [
            { source_column: '__surrogate__', target_table: 'orders', target_column: 'orders_id', transform: 'generated_always_as_identity', type_cast: 'integer', null_handling: 'reject_row' },
            { source_column: 'item_code', target_table: 'orders', target_column: 'item_code', transform: 'identity', type_cast: 'varchar', null_handling: 'null' },
            { source_column: 'item_code', target_table: 'orders', target_column: 'item_code_year', transform: "NULLIF(regexp_extract(item_code, '^ORD-(\\d+)', 1), '')", type_cast: 'integer', null_handling: 'null' },
          ],
        },
      ],
    },
  });
  const collisionDrafts = setOverrideDraft({}, 'orders', 'item_code', { targetColumn: 'orders_id' });
  assert.deepEqual(findDuplicateTargetColumns(collisionDrafts, withAutoColsAnalysis, 'orders'), ['orders_id']);
  const decompCollisionDrafts = setOverrideDraft({}, 'orders', 'item_code', { targetColumn: 'item_code_year' });
  assert.deepEqual(findDuplicateTargetColumns(decompCollisionDrafts, withAutoColsAnalysis, 'orders'), ['item_code_year']);
  // A rename applies to the editable row only: the split row keeps its own name.
  const renamedDrafts = setOverrideDraft({}, 'orders', 'item_code', { targetColumn: 'code' });
  assert.deepEqual(findDuplicateTargetColumns(renamedDrafts, withAutoColsAnalysis, 'orders'), []);
});

test('tablesOwnedByFile prefers sourcePath over prefix matching on displayName', () => {
  const analysis = normalizeAnalyzeResponse({
    session_id: 's-own',
    tables: [
      { source: { table_name: 'customers', source_path: '/tmp/customers.csv', display_name: 'customers.csv', row_count: 1, column_count: 1 } },
      { source: { table_name: 'customers_bak', source_path: '/tmp/customers.csv (backup).csv', display_name: 'customers.csv (backup).csv', row_count: 1, column_count: 1 } },
      { source: { table_name: 'sales_q1', source_path: 'C:\\data\\sales.xlsx', display_name: 'sales.xlsx::Q1 (2행)', row_count: 1, column_count: 1 } },
      { source: { table_name: 'legacy_sheet', display_name: 'sales.xlsx::Q2', row_count: 1, column_count: 1 } },
    ],
    load_plan: { table_plans: [] },
  });

  assert.deepEqual([...tablesOwnedByFile(analysis, 'customers.csv')], ['customers']);
  assert.deepEqual([...tablesOwnedByFile(analysis, 'sales.xlsx')], ['sales_q1', 'legacy_sheet']);
  // Surrounding whitespace on the target file name is ignored, like on the analysis side.
  assert.deepEqual([...tablesOwnedByFile(analysis, '  customers.csv ')], ['customers']);
  assert.deepEqual([...tablesOwnedByFile(analysis, ' sales.xlsx\t')], ['sales_q1', 'legacy_sheet']);
});
