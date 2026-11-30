import assert from 'node:assert/strict';
import { test } from 'node:test';
import { appCopy, tabIds, tabLabels } from '../../src/copy/common.ts';
import { hashForTab, tabFromHash, titleForTab } from '../../src/app/tabAddress.ts';

test('tabFromHash reads a known tab from the fragment', () => {
  assert.equal(tabFromHash('#extract'), 'extract');
  assert.equal(tabFromHash('#database'), 'database');
  assert.equal(tabFromHash('#search'), 'search');
  assert.equal(tabFromHash('#settings'), 'settings');
});

test('tabFromHash opens the extract tab for a missing or unknown fragment', () => {
  assert.equal(tabFromHash(''), 'extract');
  assert.equal(tabFromHash('#'), 'extract');
  assert.equal(tabFromHash('#nope'), 'extract');
  assert.equal(tabFromHash('#Database'), 'extract');
  assert.equal(tabFromHash('#search/extra'), 'extract');
});

test('hashForTab and tabFromHash round-trip every tab', () => {
  for (const id of tabIds) {
    assert.equal(tabFromHash(hashForTab(id)), id);
  }
});

test('titleForTab ends with the app name and starts with the tab label', () => {
  assert.equal(titleForTab('extract'), `${tabLabels.extract} · AutoETL`);
  assert.equal(titleForTab('database'), '엑셀·CSV로 DB 만들기 · AutoETL');
  assert.equal(titleForTab('settings'), '설정 · AutoETL');
  assert.equal(appCopy.tabTitle('설정'), '설정 · AutoETL');
});

test('every tab has its own title', () => {
  const titles = tabIds.map((id) => titleForTab(id));
  assert.equal(new Set(titles).size, tabIds.length);
});
