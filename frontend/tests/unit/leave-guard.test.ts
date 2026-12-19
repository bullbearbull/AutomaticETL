import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  confirmLeaving,
  databaseHolds,
  extractHolds,
  searchHolds,
} from '../../src/lib/leaveGuard.ts';
import { initialDatabaseState } from '../../src/features/database/state.ts';
import { initialState as initialExtractState } from '../../src/features/extract/state.ts';
import type { DatabaseState } from '../../src/features/database/state.ts';
import type { ExtractState } from '../../src/features/extract/state.ts';
import type { SearchState } from '../../src/features/search/state.ts';
import { initialSearchState } from '../../src/features/search/state.ts';

test('confirmLeaving cancels the leave and blanks the return value', () => {
  const event = {
    defaultPrevented: false,
    returnValue: 'x',
    preventDefault() {
      this.defaultPrevented = true;
    },
  };
  confirmLeaving(event as unknown as BeforeUnloadEvent);
  assert.equal(event.defaultPrevented, true);
  assert.equal(event.returnValue, '');
});

test('an extract tab holds nothing until a file is added', () => {
  assert.equal(extractHolds(initialExtractState), false);
  const withFile: ExtractState = { ...initialExtractState, entries: [{ id: 'f1' } as ExtractState['entries'][number]] };
  assert.equal(extractHolds(withFile), true);
});

test('a database tab holds nothing until a file or an analysis is there', () => {
  assert.equal(databaseHolds(initialDatabaseState), false);
  const withFile: DatabaseState = {
    ...initialDatabaseState,
    files: [{ id: 'f1', file: new File(['x'], 'x.csv'), name: 'x.csv', size: 1, insertedAt: 1000, source: 'memory' }],
  };
  assert.equal(databaseHolds(withFile), true);
});

test('a search tab holds nothing until a file or an index is there', () => {
  assert.equal(searchHolds(initialSearchState), false);
  const withFile: SearchState = {
    ...initialSearchState,
    files: [{ id: 'f1', file: new File(['x'], 'x.docx'), name: 'x.docx', size: 1, insertedAt: 1 }],
  };
  assert.equal(searchHolds(withFile), true);
});
