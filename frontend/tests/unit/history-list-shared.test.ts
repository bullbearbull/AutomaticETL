import assert from 'node:assert/strict';
import { describe, test } from 'node:test';
import { fileHistoryCopy } from '../../src/copy/fileHistory.ts';
import {
  groupsOf,
  initialHistoryState,
  resolveBaseline,
  rowForGroup,
  type ListHistory,
} from '../../src/lib/historyList.ts';

const history: ListHistory = {
  versions: [
    { id: 'v1', name: 'notes.pdf', insertedAt: 100 },
    { id: 'v2', name: 'notes.pdf', insertedAt: 200, effectiveStartDate: '2026-12-01' },
  ],
  pinned: {},
};

describe('the shared file list row takes its labels from the tab', () => {
  test('a row names each version remove button with the label the tab passes', () => {
    const [group] = groupsOf(history);
    assert.ok(group);
    const baseline = resolveBaseline(history, group.name, initialHistoryState.policy);
    assert.ok(baseline);
    const row = rowForGroup(
      group,
      baseline,
      initialHistoryState,
      {
        serverIds: new Map([['v1', 'v1']]),
        fileIds: new Map(),
        removeLabel: (name) => `take ${name} out`,
      },
      null,
      0,
    );
    assert.deepEqual(
      row.versions.map((version) => [version.id, version.fileId, version.serverId, version.removeLabel]),
      [
        ['v2', 'v2', null, 'take notes.pdf out'],
        ['v1', 'v1', 'v1', 'take notes.pdf out'],
      ],
    );
    assert.equal(row.baselineIsLatest, true);
    assert.equal(row.baselinePeriodText, fileHistoryCopy.appliedFrom('2026-12-01'));
  });
});
