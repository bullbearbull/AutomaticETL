import assert from 'node:assert/strict';
import { test } from 'node:test';
import { DEFAULT_DATABASE_SETTINGS } from '../../src/features/database/state.ts';
import { DEFAULT_SEARCH_SETTINGS } from '../../src/features/search/state.ts';
import {
  clearTabMemory,
  hasRememberedSettings,
  loadRememberedDatabaseSettings,
  loadRememberedSearchSettings,
  loadTabMemory,
  saveRememberedDatabaseSettings,
  saveRememberedSearchSettings,
  TAB_MEMORY_STORAGE_KEY,
  type StorageLike,
} from '../../src/lib/tabMemory.ts';

function memoryStorage(initial: Record<string, string> = {}): StorageLike & { store: Map<string, string> } {
  const store = new Map<string, string>(Object.entries(initial));
  return {
    store,
    getItem: (key) => store.get(key) ?? null,
    setItem: (key, value) => {
      store.set(key, value);
    },
    removeItem: (key) => {
      store.delete(key);
    },
  };
}

test('tabMemory saves, loads, and clears Search and Database settings independently', () => {
  const storage = memoryStorage();
  assert.equal(hasRememberedSettings(storage), false);
  assert.deepEqual(loadRememberedSearchSettings(DEFAULT_SEARCH_SETTINGS, storage), DEFAULT_SEARCH_SETTINGS);
  assert.deepEqual(
    loadRememberedDatabaseSettings(DEFAULT_DATABASE_SETTINGS, storage),
    DEFAULT_DATABASE_SETTINGS,
  );

  assert.equal(
    saveRememberedSearchSettings(
      {
        topK: 14,
        synonyms: '휴가=연차',
        reranker: 'onnx',
        rerankerModel: '/models/rerank',
      },
      storage,
    ),
    true,
  );
  assert.equal(
    saveRememberedDatabaseSettings(
      {
        ...DEFAULT_DATABASE_SETTINGS,
        purpose: 'analytics',
        dbEngine: 'duckdb',
        includeManagementTables: false,
        notes: 'should-not-be-stored',
      },
      storage,
    ),
    true,
  );
  assert.equal(hasRememberedSettings(storage), true);

  const loadedSearch = loadRememberedSearchSettings(DEFAULT_SEARCH_SETTINGS, storage);
  assert.deepEqual(loadedSearch, {
    topK: 14,
    synonyms: '휴가=연차',
    reranker: 'onnx',
    rerankerModel: '/models/rerank',
  });

  const loadedDb = loadRememberedDatabaseSettings(DEFAULT_DATABASE_SETTINGS, storage);
  assert.equal(loadedDb.purpose, 'analytics');
  assert.equal(loadedDb.dbEngine, 'duckdb');
  assert.equal(loadedDb.includeManagementTables, false);
  // Notes belong to one run rather than remembered browser defaults.
  assert.equal(loadedDb.notes, '');

  assert.equal(clearTabMemory(storage), true);
  assert.equal(hasRememberedSettings(storage), false);
  assert.deepEqual(loadRememberedSearchSettings(DEFAULT_SEARCH_SETTINGS, storage), DEFAULT_SEARCH_SETTINGS);
  assert.deepEqual(
    loadRememberedDatabaseSettings(DEFAULT_DATABASE_SETTINGS, storage),
    DEFAULT_DATABASE_SETTINGS,
  );
});

test('tabMemory sanitizes corrupt or out-of-range storage payloads safely', () => {
  const corrupt = memoryStorage({ [TAB_MEMORY_STORAGE_KEY]: '{not-json' });
  assert.deepEqual(loadTabMemory(corrupt), {});
  assert.deepEqual(loadRememberedSearchSettings(DEFAULT_SEARCH_SETTINGS, corrupt), DEFAULT_SEARCH_SETTINGS);

  const oddValues = memoryStorage({
    [TAB_MEMORY_STORAGE_KEY]: JSON.stringify({
      search: { topK: 999, reranker: 'invalid', synonyms: 42 },
      database: { purpose: 'unknown', dbEngine: 'duckdb', includeAuditColumns: 'yes' },
    }),
  });
  const search = loadRememberedSearchSettings(DEFAULT_SEARCH_SETTINGS, oddValues);
  assert.equal(search.topK, 20);
  assert.equal(search.reranker, 'none');
  assert.equal(search.synonyms, '');

  const db = loadRememberedDatabaseSettings(DEFAULT_DATABASE_SETTINGS, oddValues);
  assert.equal(db.purpose, 'oltp');
  assert.equal(db.dbEngine, 'duckdb');
  assert.equal(db.includeAuditColumns, true);
});

test('tabMemory stays silent when storage is null or throws SecurityError / QuotaExceededError', () => {
  const blocked: StorageLike = {
    getItem: () => {
      throw new DOMException('Blocked', 'SecurityError');
    },
    setItem: () => {
      throw new DOMException('Quota exceeded', 'QuotaExceededError');
    },
    removeItem: () => {
      throw new DOMException('Blocked', 'SecurityError');
    },
  };

  assert.deepEqual(loadRememberedSearchSettings(DEFAULT_SEARCH_SETTINGS, blocked), DEFAULT_SEARCH_SETTINGS);
  assert.deepEqual(
    loadRememberedDatabaseSettings(DEFAULT_DATABASE_SETTINGS, blocked),
    DEFAULT_DATABASE_SETTINGS,
  );
  assert.equal(saveRememberedSearchSettings(DEFAULT_SEARCH_SETTINGS, blocked), false);
  assert.equal(saveRememberedDatabaseSettings(DEFAULT_DATABASE_SETTINGS, blocked), false);
  assert.equal(clearTabMemory(blocked), false);

  assert.equal(saveRememberedSearchSettings(DEFAULT_SEARCH_SETTINGS, null), false);
  assert.equal(clearTabMemory(null), false);
});
