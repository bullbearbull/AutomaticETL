import assert from 'node:assert/strict';
import { describe, test } from 'node:test';
import { fileHistoryCopy } from '../../src/copy/fileHistory.ts';
import { formatInsertDate } from '../../src/lib/fileHistory.ts';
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

describe('the shared file list row', () => {
  test('every version names its remove button with its insert time', () => {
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
      },
      null,
      0,
    );
    assert.deepEqual(
      row.versions.map((version) => [version.id, version.fileId, version.serverId, version.removeLabel]),
      [
        ['v2', 'v2', null, fileHistoryCopy.removeLabel('notes.pdf', formatInsertDate(200))],
        ['v1', 'v1', 'v1', fileHistoryCopy.removeLabel('notes.pdf', formatInsertDate(100))],
      ],
    );
    assert.equal(row.baselineIsLatest, true);
    assert.equal(row.baselinePeriodText, fileHistoryCopy.appliedFrom('2026-12-01'));
  });
});
