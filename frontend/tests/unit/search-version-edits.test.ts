import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  editsToRemember,
  rememberedDocType,
  withoutDocType,
  withRememberedDates,
} from '../../src/features/search/versionEdits.ts';
import {
  keepSearchVersionEdits,
  loadSearchVersionEdits,
  saveSearchVersionEdits,
  SEARCH_VERSION_EDITS_KEY,
  type RememberedProvisionDates,
  type SearchVersionEdits,
} from '../../src/lib/searchVersionEdits.ts';
import type { StorageLike } from '../../src/lib/tabMemory.ts';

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

const DATES = { 'doc-1:p2': { docId: 'doc-1', label: '제2조', startDate: '2041-04-01' } };

test('edits are kept per version, and an emptied entry is forgotten', () => {
  const storage = memoryStorage();
  saveSearchVersionEdits(new Map<string, SearchVersionEdits>([['v1', { dates: DATES }], ['v2', { docType: 'general' }]]), storage);
  assert.deepEqual(
    [...loadSearchVersionEdits(storage)],
    [['v1', { dates: DATES }], ['v2', { docType: 'general' }]],
  );

  saveSearchVersionEdits(new Map([['v1', {}]]), storage);
  assert.deepEqual([...loadSearchVersionEdits(storage).keys()], ['v2']);

  keepSearchVersionEdits((id) => id !== 'v2', storage);
  assert.equal(storage.store.has(SEARCH_VERSION_EDITS_KEY), false);
});

test('broken or blocked storage reads as nothing remembered', () => {
  assert.equal(loadSearchVersionEdits(memoryStorage({ [SEARCH_VERSION_EDITS_KEY]: '{"v1":' })).size, 0);
  assert.equal(loadSearchVersionEdits(null).size, 0);
  const mixed = {
    v1: { docType: 'provision', dates: { a: { docId: 'd', startDate: 'soon' }, b: { docId: 'd', endDate: '2042-01-31' } } },
    v2: { docType: 'auto', dates: { c: { startDate: '2041-01-01' }, d: 3 } },
    v3: 'x',
  };
  assert.deepEqual(
    [...loadSearchVersionEdits(memoryStorage({ [SEARCH_VERSION_EDITS_KEY]: JSON.stringify(mixed) }))],
    [['v1', { docType: 'provision', dates: { b: { docId: 'd', endDate: '2042-01-31' } } }]],
  );

  const full: StorageLike = {
    getItem: () => null,
    setItem: () => {
      throw new Error('full');
    },
    removeItem: () => undefined,
  };
  assert.doesNotThrow(() => saveSearchVersionEdits(new Map([['v1', { docType: 'general' as const }]]), full));
});

test('the dates on screen and the type picked are noted for the stored baseline versions', () => {
  const input = {
    baseline: [
      { name: '내규.docx', serverVersionId: 'v1' },
      { name: '안내.docx', serverVersionId: 'v2' },
      { name: '저장 전.docx' },
    ],
    documents: [
      { docId: 'doc-1', sourcePath: '/tmp/docs/내규.docx' },
      { docId: 'doc-2', sourcePath: '/tmp/docs/안내.docx' },
      { docId: 'doc-3', sourcePath: '/tmp/docs/저장 전.docx' },
    ],
    overrides: new Map<string, RememberedProvisionDates>([
      ['doc-1:p2', DATES['doc-1:p2']],
      ['doc-3:p1', { docId: 'doc-3', endDate: '2042-01-31' }],
    ]),
    remembered: new Map<string, SearchVersionEdits>(),
  };
  assert.deepEqual([...editsToRemember({ ...input, docType: 'auto' })], [['v1', { dates: DATES }]]);
  assert.deepEqual(
    [...editsToRemember({ ...input, docType: 'provision' })],
    [['v1', { docType: 'provision', dates: DATES }], ['v2', { docType: 'provision' }]],
  );

  // Dates taken back leave the note; a type noted earlier stays under 'auto'.
  const remembered = new Map<string, SearchVersionEdits>([
    ['v1', { dates: DATES }],
    ['v2', { docType: 'general' }],
  ]);
  assert.deepEqual(
    [...editsToRemember({ ...input, overrides: new Map(), docType: 'auto', remembered })],
    [['v1', {}], ['v2', { docType: 'general' }]],
  );
});

test('a build puts back the remembered dates of its versions, and the ones on screen win', () => {
  const remembered = new Map<string, SearchVersionEdits>([['v1', { dates: DATES }], ['v9', { dates: { x: { docId: 'x', endDate: '2040-01-01' } } }]]);
  const baseline = [{ name: '내규.docx', serverVersionId: 'v1' }, { name: '새 문서.docx' }];
  assert.deepEqual(Object.fromEntries(withRememberedDates(new Map(), baseline, remembered)), DATES);
  const onScreen = new Map([['doc-1:p2', { docId: 'doc-1', startDate: '2041-05-01' }]]);
  assert.equal(withRememberedDates(onScreen, baseline, remembered).get('doc-1:p2')?.startDate, '2041-05-01');
});

test('the picked type comes back only when every baseline version has it', () => {
  const remembered = new Map<string, SearchVersionEdits>([
    ['v1', { docType: 'provision', dates: DATES }],
    ['v2', { docType: 'provision' }],
    ['v3', { docType: 'general' }],
  ]);
  const file = (serverVersionId?: string) => ({ name: `${serverVersionId}.docx`, serverVersionId });
  assert.equal(rememberedDocType([file('v1'), file('v2')], remembered), 'provision');
  assert.equal(rememberedDocType([file('v1'), file('v3')], remembered), 'auto');
  assert.equal(rememberedDocType([file('v1'), file('v4')], remembered), 'auto');
  assert.equal(rememberedDocType([], remembered), 'auto');

  assert.deepEqual(
    [...withoutDocType([file('v1'), file('v2'), file('v4'), file()], remembered)],
    [['v1', { dates: DATES }], ['v2', {}]],
  );
});
