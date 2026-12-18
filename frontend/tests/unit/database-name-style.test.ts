import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  analysisOptions,
  analyzeTables,
  loadDatabase,
  normalizeAnalyzeResponse,
  type LoadDbRequest,
} from '../../src/features/database/api.ts';
import {
  DEFAULT_DATABASE_SETTINGS,
  databaseReducer,
  didAnalysisSettingsChange,
  initialDatabaseState,
} from '../../src/features/database/state.ts';
import {
  buildSchemaOverrideSpec,
  findDuplicateTargetColumns,
  findInvalidTargetColumns,
  hasInvalidTargetColumnNames,
  overrideKey,
  rekeyOverridesForAnalysis,
  setOverrideDraft,
  targetColumnProblem,
  effectiveTargetColumn,
  type ColumnOverrideDraft,
} from '../../src/features/database/overrides.ts';
import {
  IDENTIFIER_MAX_BYTES,
  type TargetColumnProblem,
} from '../../src/features/database/overrides.ts';
import { targetColumnProblemText, validationCopy } from '../../src/features/database/copy.ts';

/** Captures the JSON body of the one POST the client sends and answers with `payload`. */
function recordingFetch(payload: unknown): { fetchImpl: typeof fetch; bodies: unknown[] } {
  const bodies: unknown[] = [];
  const fetchImpl = (async (_url: RequestInfo | URL, init?: RequestInit) => {
    bodies.push(JSON.parse(String(init?.body ?? '{}')));
    return new Response(JSON.stringify(payload), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    });
  }) as unknown as typeof fetch;
  return { fetchImpl, bodies };
}

const ANALYZE_PAYLOAD = {
  session_id: 'sess-1',
  tables: [{ source: { table_name: '고객', display_name: '고객.csv', row_count: 1, column_count: 2 } }],
  load_plan: { table_plans: [] },
};

/** Korean column names as the `original` style returns them, and the `english` ones. */
function koreanAnalysis() {
  return normalizeAnalyzeResponse({
    session_id: 'sess-1',
    tables: [{ source: { table_name: '고객', display_name: '고객.csv', row_count: 2, column_count: 2 } }],
    load_plan: {
      table_plans: [
        {
          source_table: '고객',
          target_table: '고객',
          column_mappings: [
            { source_column: '아이디', target_table: '고객', target_column: '아이디' },
            { source_column: '이름', target_table: '고객', target_column: '이름' },
          ],
        },
      ],
    },
  });
}

function englishAnalysis() {
  return normalizeAnalyzeResponse({
    session_id: 'sess-1',
    tables: [{ source: { table_name: '고객', display_name: '고객.csv', row_count: 2, column_count: 2 } }],
    load_plan: {
      table_plans: [
        {
          source_table: '고객',
          target_table: 'customers',
          column_mappings: [
            { source_column: '아이디', target_table: 'customers', target_column: 'id' },
            { source_column: '이름', target_table: 'customers', target_column: 'name' },
          ],
        },
      ],
    },
  });
}

test('original name style sends no name_style, english sends name_style: "english"', () => {
  assert.deepEqual(
    analysisOptions({ purpose: 'oltp', decomposeStrings: true, nameStyle: 'original' }),
    { purpose: 'oltp', decompose_strings: true },
  );
  assert.deepEqual(
    analysisOptions({ purpose: 'oltp', decomposeStrings: true, nameStyle: 'english' }),
    { purpose: 'oltp', decompose_strings: true, name_style: 'english' },
  );
});

test('analysis and load requests carry name_style: "english" for the english style', async () => {
  const analyze = recordingFetch(ANALYZE_PAYLOAD);
  await analyzeTables(
    {
      files: [{ filename: '고객.csv', content_base64: 'QQ==' }],
      options: analysisOptions({ purpose: 'oltp', decomposeStrings: true, nameStyle: 'english' }),
    },
    { fetchImpl: analyze.fetchImpl },
  );
  assert.equal(
    (analyze.bodies[0] as { options: { name_style?: string } }).options.name_style,
    'english',
  );

  const revalidate = recordingFetch(ANALYZE_PAYLOAD);
  await analyzeTables(
    {
      session_id: 'sess-1',
      options: analysisOptions({ purpose: 'oltp', decomposeStrings: true, nameStyle: 'english' }),
      overrides: buildSchemaOverrideSpec({}, DEFAULT_DATABASE_SETTINGS, null),
    },
    { fetchImpl: revalidate.fetchImpl },
  );
  assert.equal(
    (revalidate.bodies[0] as { options: { name_style?: string } }).options.name_style,
    'english',
  );

  const load = recordingFetch({
    download_token: 'tok',
    download_filename: 'autoetl_data.sqlite',
    load_result: { status: 'succeeded', tables: [] },
  });
  const loadRequest: LoadDbRequest = {
    session_id: 'sess-1',
    db_engine: 'sqlite',
    options: analysisOptions({ purpose: 'oltp', decomposeStrings: true, nameStyle: 'english' }),
    overrides: buildSchemaOverrideSpec({}, DEFAULT_DATABASE_SETTINGS, null),
    notes: '',
  };
  await loadDatabase(loadRequest, { fetchImpl: load.fetchImpl });
  assert.equal((load.bodies[0] as { options: { name_style?: string } }).options.name_style, 'english');

  // Turning the option off returns to the engine default, which the server reads as original.
  const original = recordingFetch(ANALYZE_PAYLOAD);
  await analyzeTables(
    {
      files: [{ filename: '고객.csv', content_base64: 'QQ==' }],
      options: analysisOptions({ purpose: 'oltp', decomposeStrings: true, nameStyle: 'original' }),
    },
    { fetchImpl: original.fetchImpl },
  );
  assert.equal(
    'name_style' in (original.bodies[0] as { options: Record<string, unknown> }).options,
    false,
  );
});

test('a name style change asks for a new analysis and the reducer keeps overrides', () => {
  assert.equal(didAnalysisSettingsChange(DEFAULT_DATABASE_SETTINGS, { nameStyle: 'english' }), true);
  assert.equal(didAnalysisSettingsChange(DEFAULT_DATABASE_SETTINGS, { nameStyle: 'original' }), false);
  assert.equal(DEFAULT_DATABASE_SETTINGS.nameStyle, 'original');

  const edited = setOverrideDraft({}, '고객', '아이디', { targetColumn: 'customer_id', masking: 'mask' });
  let state = databaseReducer(initialDatabaseState, {
    type: 'setOverrides',
    overrides: edited,
  });
  state = databaseReducer(state, { type: 'setSettings', patch: { nameStyle: 'english' } });
  assert.equal(state.settings.nameStyle, 'english');
  assert.deepEqual(state.overrides, edited);

  // The stored payload still names the raw file column, so the English
  // analysis resolves it to the same column and keeps the user's name.
  const spec = buildSchemaOverrideSpec(state.overrides, state.settings, englishAnalysis());
  assert.deepEqual(spec.columns, [
    { table: '고객', source_column: '아이디', target_column: 'customer_id', masking: 'mask' },
  ]);
});

test('overrides the user typed under each name style survive toggling back and forth', () => {
  const overrides: Record<string, ColumnOverrideDraft> = setOverrideDraft({}, '고객', '아이디', {
    targetColumn: 'customer_id',
  });

  // On the Korean analysis the edit is shown on top of the engine's own name.
  const koreanDraft = overrides['고객\0아이디'];
  assert.ok(koreanDraft);
  assert.equal(effectiveTargetColumn(koreanDraft, '아이디'), 'customer_id');

  // A blank edit keeps the engine's own name, in either style.
  // The emptied box keeps its blank draft while the user types, and the name
  // the DB gets is still the engine's own.
  const blank = setOverrideDraft({}, '고객', '이름', { targetColumn: '  ' });
  const blankDraft = blank['고객\0이름'];
  assert.ok(blankDraft);
  assert.equal(effectiveTargetColumn(blankDraft, 'name'), 'name');
  assert.equal(effectiveTargetColumn({}, 'name'), 'name');

  // Switching on and off only swaps the analysis; the drafts are untouched.
  let state = databaseReducer(initialDatabaseState, { type: 'setOverrides', overrides });
  state = databaseReducer(state, { type: 'setSettings', patch: { nameStyle: 'english' } });
  state = databaseReducer(state, { type: 'setSettings', patch: { nameStyle: 'original' } });
  assert.equal(state.settings.nameStyle, 'original');
  assert.equal(state.overrides['고객\0아이디']?.targetColumn, 'customer_id');

  // The English names no longer look like edits, and nothing is flagged invalid.
  assert.equal(hasInvalidTargetColumnNames(state.overrides, englishAnalysis()), false);
  assert.deepEqual(findDuplicateTargetColumns(state.overrides, englishAnalysis(), '고객'), []);
  assert.deepEqual(findInvalidTargetColumns(state.overrides, englishAnalysis()), []);
});

test('a name style switch renames tables and the edits follow their file', () => {
  const korean = normalizeAnalyzeResponse({
    session_id: 'sess-1',
    tables: [{ source: { table_id: 't0', table_name: '고객명단', display_name: '고객명단.csv', source_path: '고객명단.csv' } }],
    load_plan: {
      table_plans: [
        {
          source_table: '고객명단',
          target_table: '고객명단',
          column_mappings: [{ source_column: '고객이름', target_table: '고객명단', target_column: '고객이름' }],
        },
      ],
    },
  });
  const english = normalizeAnalyzeResponse({
    session_id: 'sess-1',
    tables: [{ source: { table_id: 't0', table_name: 'customer_name_dan', display_name: '고객명단.csv', source_path: '고객명단.csv' } }],
    load_plan: {
      table_plans: [
        {
          source_table: 'customer_name_dan',
          target_table: 'customer_name_dan',
          column_mappings: [
            { source_column: '고객이름', target_table: 'customer_name_dan', target_column: 'customer_name' },
          ],
        },
      ],
    },
  });
  const drafts = setOverrideDraft({}, '고객명단', '고객이름', { targetColumn: 'member_name' });
  const rekeyed = rekeyOverridesForAnalysis(drafts, korean, english);
  assert.deepEqual(rekeyed['customer_name_dan\0고객이름'], { targetColumn: 'member_name' });
  assert.equal(rekeyed['고객명단\0고객이름'], undefined);

  // The request names the current table and the user's name, so the server finds it.
  assert.deepEqual(buildSchemaOverrideSpec(rekeyed, DEFAULT_DATABASE_SETTINGS, english).columns, [
    { table: 'customer_name_dan', source_column: '고객이름', target_column: 'member_name' },
  ]);

  // And back again.
  const back = rekeyOverridesForAnalysis(rekeyed, english, korean);
  assert.deepEqual(back['고객명단\0고객이름'], { targetColumn: 'member_name' });

  // The reducer applies the same rekey whenever a new analysis arrives.
  let state = databaseReducer(initialDatabaseState, {
    type: 'analyzeSucceeded',
    result: korean,
    fileRevision: initialDatabaseState.fileRevision,
    now: 1,
  });
  state = databaseReducer(state, { type: 'setOverrides', overrides: drafts });
  state = databaseReducer(state, {
    type: 'analyzeSucceeded',
    result: english,
    fileRevision: initialDatabaseState.fileRevision,
    now: 2,
  });
  assert.deepEqual(state.overrides['customer_name_dan\0고객이름'], { targetColumn: 'member_name' });
  assert.deepEqual(buildSchemaOverrideSpec(state.overrides, state.settings, english).columns, [
    { table: 'customer_name_dan', source_column: '고객이름', target_column: 'member_name' },
  ]);
});

test('without a table id or file path the edits stay on the same table name', () => {
  // The old analysis gives this table no `table_id` (missing or blank) and no
  // `source_path`, but the new analysis still has one table of this name and
  // the user's manual override must survive the re-analysis.
  const previous = normalizeAnalyzeResponse({
    session_id: 'sess-1',
    tables: [{ source: { table_id: '  ', table_name: '고객명단', display_name: '고객명단.csv' } }],
    load_plan: {
      table_plans: [
        {
          source_table: '고객명단',
          target_table: '고객명단',
          column_mappings: [{ source_column: '고객이름', target_table: '고객명단', target_column: '고객이름' }],
        },
      ],
    },
  });
  const next = normalizeAnalyzeResponse({
    session_id: 'sess-1',
    tables: [{ source: { table_id: 't0', table_name: '고객명단', display_name: '고객명단.csv' } }],
    load_plan: {
      table_plans: [
        {
          source_table: '고객명단',
          target_table: '고객명단',
          column_mappings: [{ source_column: '고객이름', target_table: '고객명단', target_column: '고객이름' }],
        },
      ],
    },
  });
  const drafts = setOverrideDraft({}, '고객명단', '고객이름', { targetColumn: 'member_name' });

  const rekeyed = rekeyOverridesForAnalysis(drafts, previous, next);
  assert.deepEqual(rekeyed[overrideKey('고객명단', '고객이름')], { targetColumn: 'member_name' });

  // And the override is still sent, so the save keeps the user's name.
  assert.deepEqual(buildSchemaOverrideSpec(rekeyed, DEFAULT_DATABASE_SETTINGS, next).columns, [
    { table: '고객명단', source_column: '고객이름', target_column: 'member_name' },
  ]);
});

/** One plan per file: each table has an `id` and a `phone` column. */
function filesAnalysis(files: readonly string[]) {
  return normalizeAnalyzeResponse({
    session_id: 'sess-1',
    tables: files.map((file, index) => ({
      source: { table_id: `t${index}`, table_name: file, display_name: `${file}.csv`, source_path: `${file}.csv` },
    })),
    load_plan: {
      table_plans: files.map((file) => ({
        source_table: file,
        target_table: file,
        column_mappings: [
          { source_column: 'id', target_table: file, target_column: 'id' },
          { source_column: 'phone', target_table: file, target_column: 'phone' },
        ],
      })),
    },
  });
}

test('adding a file that sorts first keeps each edit on its own file', () => {
  // The server numbers table ids by position, so after adding a.csv the id t0
  // that b.csv had now belongs to a.csv. The mask the user set on b must stay
  // on b, or the save would leave b's phone column unprotected.
  const before = filesAnalysis(['b']);
  const after = filesAnalysis(['a', 'b']);
  const drafts = setOverrideDraft({}, 'b', 'phone', { masking: 'mask' });

  const rekeyed = rekeyOverridesForAnalysis(drafts, before, after);
  assert.deepEqual(rekeyed, { [overrideKey('b', 'phone')]: { masking: 'mask' } });
  assert.deepEqual(buildSchemaOverrideSpec(rekeyed, DEFAULT_DATABASE_SETTINGS, after).columns, [
    { table: 'b', source_column: 'phone', masking: 'mask' },
  ]);

  // Removing the file again keeps it there too.
  assert.deepEqual(rekeyOverridesForAnalysis(rekeyed, after, before), rekeyed);
});

test('an override naming the new English name does not collide with the auto name', () => {
  // The user typed `name` for 이름. After switching to English the same user
  // text now equals the engine's name, so it must not count as a collision.
  const drafts = setOverrideDraft({}, '고객', '이름', { targetColumn: 'name' });
  assert.deepEqual(findDuplicateTargetColumns(drafts, englishAnalysis(), '고객'), []);

  // An override is the user's choice and is always sent, under either style.
  const real: Record<string, ColumnOverrideDraft> = {
    [overrideKey('고객', '이름')]: { targetColumn: 'member_name', masking: 'mask' },
  };
  assert.deepEqual(
    buildSchemaOverrideSpec(real, DEFAULT_DATABASE_SETTINGS, englishAnalysis()).columns,
    [{ table: '고객', source_column: '이름', target_column: 'member_name', masking: 'mask' }],
  );
});

test('name problems say which rule is broken: pattern, then the byte limit', () => {
  assert.deepEqual(targetColumnProblem(''), { reason: 'empty' });
  assert.equal(targetColumnProblem('고객번호'), null);
  assert.equal(targetColumnProblem('customer_id'), null);
  assert.deepEqual(targetColumnProblem('2bad'), { reason: 'pattern' });
  assert.deepEqual(targetColumnProblem('has space'), { reason: 'pattern' });
  assert.equal(targetColumnProblem('가'.repeat(21)), null);
  assert.deepEqual(targetColumnProblem('가'.repeat(22)), { reason: 'tooLong', byteLength: 66 });
  assert.deepEqual(targetColumnProblem('a'.repeat(64)), { reason: 'tooLong', byteLength: 64 });

  // The reasons spoken next to the cell name the broken rule, including the length.
  const tooLong: TargetColumnProblem = { reason: 'tooLong', byteLength: 66 };
  assert.equal(
    targetColumnProblemText(tooLong),
    validationCopy.identifierTooLongReason(66, IDENTIFIER_MAX_BYTES),
  );
  assert.match(
    validationCopy.identifierTooLongReason(66, 63),
    /66바이트라 너무 길어요\. 최대 63바이트/,
  );
  assert.equal(
    targetColumnProblemText({ reason: 'pattern' }),
    validationCopy.identifierPatternReason,
  );
  assert.match(validationCopy.identifierPatternReason, /문자로 시작해 문자·숫자·밑줄\(_\)만/);
});

test('an invalid reason is found for the offending column so the cell can show it', () => {
  const drafts = setOverrideDraft({}, '고객', '아이디', { targetColumn: '아이디-2' });
  const invalid = findInvalidTargetColumns(drafts, koreanAnalysis());
  assert.equal(invalid.length, 1);
  assert.equal(invalid[0]?.table, '고객');
  assert.equal(invalid[0]?.sourceColumn, '아이디');
  assert.equal(invalid[0]?.displayName, '고객.csv');
  assert.deepEqual(targetColumnProblem(invalid[0]?.value ?? '')?.reason, 'pattern');
  assert.equal(hasInvalidTargetColumnNames(drafts, koreanAnalysis()), true);
  assert.deepEqual(
    buildSchemaOverrideSpec(drafts, DEFAULT_DATABASE_SETTINGS, koreanAnalysis()).columns,
    [],
  );
});
