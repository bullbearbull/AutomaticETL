import assert from 'node:assert/strict';
import { test } from 'node:test';
import { errorCopy, tabLabels } from '../../src/copy/common.ts';
import { AppError } from '../../src/lib/errors.ts';
import { formatInsertDate } from '../../src/lib/fileHistory.ts';
import {
  announceHistoryChanged,
  canClearAll,
  closeDeleteDialog,
  countPinnedVersions,
  countVersions,
  deleteAllDialog,
  deletedNoticeFor,
  deletePlanFor,
  failureNotice,
  formatStorageSize,
  HISTORY_CHANGED_EVENT,
  historyStorageFailure,
  isPinnedVersion,
  unavailableNotice,
  usageText,
  versionDeleteDialog,
} from '../../src/features/settings/historyStorage.ts';
import { historyStorageCopy } from '../../src/features/settings/historyStorageCopy.ts';
import type {
  HistoryListing,
  HistoryNameGroup,
  HistoryUsage,
  HistoryVersion,
} from '../../src/features/settings/historyStorageApi.ts';

const MB = 1024 * 1024;
const GB = 1024 * MB;
const EARLIER_MS = Date.UTC(2026, 11, 17, 2, 30, 0);
const LATER_MS = Date.UTC(2026, 11, 18, 4, 15, 0);

function makeVersion(overrides: Partial<HistoryVersion> = {}): HistoryVersion {
  return {
    version_id: 'v1',
    name: 'report.csv',
    insert_date_ms: LATER_MS,
    size: Math.round(1.5 * MB),
    sha256: 'abc',
    stored_file: 'stored-v1',
    effective_start_date: '2026-12-18',
    effective_end_date: '2999-12-31',
    effective_start_set: false,
    effective_end_set: false,
    ...overrides,
  };
}

function makeGroup(overrides: Partial<HistoryNameGroup> = {}): HistoryNameGroup {
  return {
    name: 'report.csv',
    name_key: 'report.csv',
    pinned: null,
    versions: [makeVersion()],
    ...overrides,
  };
}

function makeListing(names: HistoryNameGroup[], brokenCopies = 0): HistoryListing {
  return { names, policy: 'latest', broken_index_copies: brokenCopies };
}

const sampleUsage: HistoryUsage = {
  path: '/home/user/.autoetl/history',
  file_count: 3,
  total_bytes: Math.round(2.5 * MB),
};

function appError(status: number, kind: AppError['kind'] = 'request'): AppError {
  return new AppError({ kind, what: 'a', why: 'b', how: 'c', status });
}

test('stored sizes read in MB below 1GB and in GB from 1GB', () => {
  assert.equal(formatStorageSize(0), '0MB');
  assert.equal(formatStorageSize(-5), '0MB');
  assert.equal(formatStorageSize(Number.NaN), '0MB');
  assert.equal(formatStorageSize(1024), '0.1MB 미만');
  assert.equal(formatStorageSize(Math.floor(0.04 * MB)), '0.1MB 미만');
  assert.equal(formatStorageSize(MB), '1MB');
  assert.equal(formatStorageSize(Math.round(1.5 * MB)), '1.5MB');
  assert.equal(formatStorageSize(Math.round(12.4 * MB)), '12MB');
  assert.equal(formatStorageSize(GB), '1GB');
  assert.equal(formatStorageSize(Math.round(2.5 * GB)), '2.5GB');
  assert.equal(formatStorageSize(Math.round(12.6 * GB)), '13GB');
  assert.equal(formatStorageSize(GB - 1), '1GB');
});

test('the usage line shows the file count and the size', () => {
  const usage = { path: '/x', file_count: 2, total_bytes: Math.round(1.5 * MB) };
  assert.equal(usageText(usage), '파일 2개 · 1.5MB');
  assert.equal(usageText({ path: '', file_count: 0, total_bytes: 0 }), '파일 0개 · 0MB');
});

test('the single-version confirm asks before an irreversible delete and names the record', () => {
  const version = makeVersion();
  const group = makeGroup({ versions: [version] });
  const dialog = versionDeleteDialog(group, version);
  assert.equal(dialog.kind, 'version');
  assert.equal(dialog.content.title, '이 기록을 지우면 되돌릴 수 없어요');
  assert.equal(dialog.content.title, historyStorageCopy.deleteVersion.title);
  assert.ok(dialog.content.body.includes('report.csv'));
  assert.ok(dialog.content.body.includes(formatInsertDate(version.insert_date_ms)));
  assert.ok(dialog.content.body.includes('1.5MB'));
  assert.equal(dialog.content.pinNote, null);
  assert.equal(dialog.content.confirmLabel, historyStorageCopy.deleteVersion.confirm);
  assert.equal(deletedNoticeFor(dialog), historyStorageCopy.deletedVersionNotice(false));
});

test('deleting a Set-pinned version says the pin will be released', () => {
  const pinnedVersion = makeVersion({ version_id: 'pinned-1', insert_date_ms: EARLIER_MS });
  const otherVersion = makeVersion({ version_id: 'other', insert_date_ms: LATER_MS });
  const group = makeGroup({
    versions: [otherVersion, pinnedVersion],
    pinned: 'pinned-1',
  });

  assert.equal(isPinnedVersion(group, 'pinned-1'), true);
  assert.equal(isPinnedVersion(group, 'other'), false);
  assert.equal(isPinnedVersion(makeGroup({ pinned: null }), 'v1'), false);
  assert.equal(countPinnedVersions(makeListing([group])), 1);

  const dialog = versionDeleteDialog(group, pinnedVersion);
  assert.notEqual(dialog.content.pinNote, null);
  assert.ok(dialog.content.pinNote?.includes('고정'));
  assert.ok(dialog.content.pinNote?.includes('풀려요'));
  assert.equal(deletedNoticeFor(dialog), historyStorageCopy.deletedVersionNotice(true));
  assert.ok(deletedNoticeFor(dialog).includes('고정'));
});

test('the delete-all confirm shows the count and size to delete and any pins', () => {
  const listing = makeListing([
    makeGroup({
      name: 'alpha.csv',
      name_key: 'alpha.csv',
      pinned: 'v1',
      versions: [
        makeVersion({ version_id: 'v1', name: 'alpha.csv', insert_date_ms: EARLIER_MS }),
        makeVersion({ version_id: 'v2', name: 'alpha.csv' }),
      ],
    }),
    makeGroup({
      name: 'beta.csv',
      name_key: 'beta.csv',
      versions: [makeVersion({ version_id: 'v3', name: 'beta.csv' })],
    }),
  ]);

  assert.equal(countVersions(listing), 3);
  assert.equal(countPinnedVersions(listing), 1);
  const dialog = deleteAllDialog(listing, sampleUsage);
  assert.equal(dialog.kind, 'all');
  assert.equal(dialog.content.title, historyStorageCopy.deleteAll.title);
  assert.ok(dialog.content.body.includes('3개'));
  assert.ok(dialog.content.body.includes('이름 2개'));
  assert.ok(dialog.content.body.includes('2.5MB'));
  assert.ok(dialog.content.body.includes('되돌릴 수 없어요'));
  assert.equal(dialog.content.pinNote, historyStorageCopy.deleteAll.pinnedNote(1));
  assert.equal(dialog.content.confirmLabel, historyStorageCopy.deleteAll.confirm);
  assert.equal(deletedNoticeFor(dialog), historyStorageCopy.deletedAllNotice(true));

  const noPins = makeListing([makeGroup({ versions: [makeVersion()] })]);
  const unpinnedDialog = deleteAllDialog(noPins, sampleUsage);
  assert.equal(unpinnedDialog.content.pinNote, null);
  assert.equal(deletedNoticeFor(unpinnedDialog), historyStorageCopy.deletedAllNotice(false));
});

test('every delete says that files in the open tabs and their unsaved work go too', () => {
  const group = makeGroup({ versions: [makeVersion()] });
  for (const dialog of [
    versionDeleteDialog(group, makeVersion()),
    deleteAllDialog(makeListing([group]), sampleUsage),
  ]) {
    assert.match(dialog.content.body, /열어 둔 탭에서도 사라지고/);
    assert.match(dialog.content.body, /저장하지 않은 작업/);
  }
});

test('the section says that files of all three tabs are kept', () => {
  for (const label of [tabLabels.extract, tabLabels.database, tabLabels.search]) {
    assert.ok(historyStorageCopy.description.includes(label));
  }
});

test('delete all stays available while stored files remain without a listed version', () => {
  const empty = makeListing([]);
  const noFiles: HistoryUsage = { ...sampleUsage, file_count: 0, total_bytes: 0 };
  assert.equal(canClearAll(empty, noFiles), false);
  // A version whose original could not be removed leaves the list but keeps
  // its file: only delete all can reclaim that space.
  assert.equal(canClearAll(empty, { ...noFiles, file_count: 1, total_bytes: 2048 }), true);
  assert.equal(canClearAll(empty, { ...noFiles, total_bytes: 2048 }), true);
  assert.equal(canClearAll(makeListing([makeGroup({ versions: [makeVersion()] })]), noFiles), true);
});

test('a list file that could not be read can be cleared, and its dialog says what goes', () => {
  const noFiles: HistoryUsage = { ...sampleUsage, file_count: 0, total_bytes: 0 };
  const onlyBroken = makeListing([], 1);
  assert.equal(canClearAll(onlyBroken, noFiles), true);
  const shown = makeListing([makeGroup()], 1);
  assert.equal(
    deleteAllDialog(shown, sampleUsage).content.body,
    historyStorageCopy.deleteAll.brokenListBody(1, '2.5MB'),
  );
  assert.match(deleteAllDialog(onlyBroken, noFiles).content.body, /보이지 않는 파일/);
});

test('the size in the delete dialog takes the particle that fits it', () => {
  const listing = makeListing([makeGroup()]);
  const bodyFor = (bytes: number) =>
    deleteAllDialog(listing, { ...sampleUsage, total_bytes: bytes }).content.body;
  assert.match(bodyFor(1024), /모두 0\.1MB 미만을 지워요/);
  assert.match(bodyFor(3 * MB), /모두 3MB를 지워요/);
});

test('confirm produces the delete request and cancel deletes nothing', () => {
  const version = makeVersion();
  const group = makeGroup({ versions: [version] });
  const versionDialog = versionDeleteDialog(group, version);
  assert.deepEqual(deletePlanFor(versionDialog), { kind: 'version', versionId: 'v1' });

  const cancelled = closeDeleteDialog();
  assert.equal(cancelled, null);
  assert.equal(deletePlanFor(cancelled), null);

  const allDialog = deleteAllDialog(makeListing([group]), sampleUsage);
  assert.deepEqual(deletePlanFor(allDialog), { kind: 'all' });
  assert.equal(deletePlanFor(closeDeleteDialog()), null);
});

test('403 and 409 stop the buttons; other failures leave them usable', () => {
  assert.deepEqual(historyStorageFailure(appError(403)), { kind: 'forbidden', unavailable: true });
  assert.deepEqual(historyStorageFailure(appError(409)), { kind: 'conflict', unavailable: true });
  assert.deepEqual(historyStorageFailure(appError(500, 'server')), {
    kind: 'server',
    unavailable: false,
  });
  assert.deepEqual(historyStorageFailure(appError(400)), {
    kind: 'request',
    unavailable: false,
  });
  assert.deepEqual(historyStorageFailure(appError(401, 'restarted')), {
    kind: 'restarted',
    unavailable: false,
  });
  assert.equal(failureNotice('restarted').how, errorCopy.restarted.how);
  const network = new AppError({ kind: 'network', what: 'a', why: 'b', how: 'c' });
  assert.deepEqual(historyStorageFailure(network), { kind: 'network', unavailable: false });
  assert.deepEqual(historyStorageFailure(new TypeError('failed')), {
    kind: 'network',
    unavailable: false,
  });
  assert.deepEqual(historyStorageFailure(new Error('unknown')), {
    kind: 'unknown',
    unavailable: false,
  });
});

test('failure notices explain what happened and keep the raw detail folded', () => {
  const notice = failureNotice('request', 'HTTP 400 · 잘못된 버전 id다.');
  assert.equal(notice.what, historyStorageCopy.failure.request.what);
  assert.equal(notice.why, historyStorageCopy.failure.request.why);
  assert.equal(notice.how, historyStorageCopy.failure.request.how);
  assert.equal(notice.detail, 'HTTP 400 · 잘못된 버전 id다.');

  const withoutDetail = failureNotice('unknown');
  assert.equal(withoutDetail.what, historyStorageCopy.failure.unknown.what);
  assert.equal(withoutDetail.detail, undefined);

  const forbidden = unavailableNotice('forbidden');
  const conflict = unavailableNotice('conflict');
  assert.equal(forbidden.what, historyStorageCopy.unavailable.forbidden.what);
  assert.equal(conflict.what, historyStorageCopy.unavailable.conflict.what);
  assert.notEqual(forbidden.what, conflict.what);
  assert.notEqual(forbidden.why, conflict.why);
});

test('announceHistoryChanged sends only the history-changed event without detail', () => {
  const sent: Event[] = [];
  const target = {
    dispatchEvent: (event: Event) => {
      sent.push(event);
      return true;
    },
  };
  announceHistoryChanged({ target });
  assert.equal(sent.length, 1);
  const event = sent[0];
  assert.ok(event instanceof CustomEvent);
  assert.equal(event.type, 'autoetl:history-changed');
  assert.equal(event.type, HISTORY_CHANGED_EVENT);
  assert.equal(event.detail, null);

  announceHistoryChanged({ target: null });
  assert.equal(sent.length, 1);
});
