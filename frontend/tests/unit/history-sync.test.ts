import assert from 'node:assert/strict';
import { describe, test } from 'node:test';
import type { HistoryListing } from '../../src/lib/historyApi.ts';
import { HISTORY_CHANGED_EVENT } from '../../src/lib/historyPolicy.ts';
import {
  announceHistoryChanged,
  changeCameFrom,
  createHistorySync,
} from '../../src/lib/historySync.ts';

/** One name with its versions, newest first. */
function listing(name: string, versionIds: string[], pinned: string | null = null): HistoryListing {
  return {
    policy: 'latest',
    names: [
      {
        name,
        pinned,
        versions: versionIds.map((versionId, index) => ({
          versionId,
          name,
          size: 1,
          insertDateMs: 1_000 - index,
        })),
      },
    ],
  };
}

function idsOf(list: HistoryListing): string[] {
  return list.names.flatMap((group) => group.versions.map((version) => version.versionId));
}

/** Lets every settled promise run its handlers. */
const settle = () => new Promise<void>((resolve) => setImmediate(resolve));

/** A tab whose reads are answered by hand. */
function fakeTab() {
  const reads: Array<{ resolve: (answer: string) => void; reject: (error: unknown) => void }> = [];
  const applied: string[] = [];
  const announced: string[] = [];
  const tab = { busy: false };
  const sync = createHistorySync<string>(
    'search',
    {
      ask: () => new Promise<string>((resolve, reject) => reads.push({ resolve, reject })),
      apply: (answer) => applied.push(answer),
      isBusy: () => tab.busy,
    },
    ({ source }) => announced.push(source),
  );
  return { tab, sync, reads, applied, announced };
}

describe('a tab reads the stored list again after another tab changed it', () => {
  test('the answer is shown, and an older read that answers late is not', async () => {
    const { sync, reads, applied } = fakeTab();
    sync.reread();
    sync.reread();
    assert.equal(reads.length, 2);
    reads[1]?.resolve('second');
    reads[0]?.resolve('first');
    await settle();
    assert.deepEqual(applied, ['second']);
  });

  test('a busy tab reads once it is free, one time for all the changes meanwhile', async () => {
    const { tab, sync, reads, applied } = fakeTab();
    tab.busy = true;
    sync.reread();
    sync.reread();
    sync.resume();
    assert.equal(reads.length, 0);
    tab.busy = false;
    sync.resume();
    sync.resume();
    assert.equal(reads.length, 1);
    reads[0]?.resolve('list');
    await settle();
    assert.deepEqual(applied, ['list']);
  });

  test('an answer that arrives while the tab became busy waits and is asked for again', async () => {
    const { tab, sync, reads, applied } = fakeTab();
    sync.reread();
    tab.busy = true;
    reads[0]?.resolve('old');
    await settle();
    assert.deepEqual(applied, []);
    tab.busy = false;
    sync.resume();
    reads[1]?.resolve('new');
    await settle();
    assert.deepEqual(applied, ['new']);
  });

  test('a failed read changes nothing, and the next change reads again', async () => {
    const { sync, reads, applied } = fakeTab();
    sync.reread();
    reads[0]?.reject(new Error('offline'));
    await settle();
    sync.resume();
    assert.equal(reads.length, 1);
    sync.reread();
    reads[1]?.resolve('list');
    await settle();
    assert.deepEqual(applied, ['list']);
  });
});

describe('a tab that stores its own files', () => {
  test('reads wait for the save, then the other tabs hear about the new versions', async () => {
    const { sync, reads, applied, announced } = fakeTab();
    sync.reread();
    let finish: () => void = () => undefined;
    const saving = sync.whileSaving(async (stored) => {
      await new Promise<void>((resolve) => {
        finish = resolve;
      });
      stored('v1');
    });
    // This answer may or may not hold the file being stored.
    reads[0]?.resolve('before the save');
    sync.reread();
    await settle();
    assert.deepEqual([reads.length, applied, announced], [1, [], []]);
    finish();
    await saving;
    assert.deepEqual(announced, ['search']);
    reads[1]?.resolve('after the save');
    await settle();
    assert.deepEqual(applied, ['after the save']);
  });

  test('a save that stored nothing tells nobody', async () => {
    const { sync, announced } = fakeTab();
    await sync.whileSaving(async () => undefined);
    await assert.rejects(sync.whileSaving(() => Promise.reject(new Error('no'))));
    assert.deepEqual(announced, []);
  });

  test('two saves at once: reads wait for the last one', async () => {
    const { sync, reads } = fakeTab();
    const ends: Array<() => void> = [];
    const save = () => sync.whileSaving(() => new Promise<void>((resolve) => ends.push(resolve)));
    const both = [save(), save()];
    sync.reread();
    ends[0]?.();
    await both[0];
    assert.equal(reads.length, 0);
    ends[1]?.();
    await both[1];
    assert.equal(reads.length, 1);
  });

  test('a Set press the server answered is told to the other tabs', () => {
    const { sync, announced } = fakeTab();
    sync.pinAnswered('a.docx', 'v1');
    sync.pinAnswered('a.docx', null);
    sync.pinsRead(listing('a.docx', ['v1'], 'v1'));
    assert.deepEqual(announced, ['search', 'search', 'search']);
  });
});

describe('a file the user took off the screen stays off', () => {
  test('a change elsewhere brings new versions only', () => {
    const { sync } = fakeTab();
    sync.met(['v1', 'v2']);
    // v1 was taken off; another tab stored v3.
    const taken = sync.forScreen(listing('a.docx', ['v3', 'v2', 'v1']), new Set(['v2']));
    assert.deepEqual(idsOf(taken), ['v3', 'v2']);
  });

  test('a name with every version taken off is left out with its pin', () => {
    const { sync } = fakeTab();
    sync.met(['v1']);
    sync.pinAnswered('a.docx', 'v1');
    assert.deepEqual(sync.forScreen(listing('a.docx', ['v1'], 'v1'), new Set()).names, []);
  });

  test('a pin on a version taken off does not count for the versions that stay', () => {
    const { sync } = fakeTab();
    sync.met(['v1', 'v2']);
    sync.pinAnswered('a.docx', 'v1');
    const taken = sync.forScreen(listing('a.docx', ['v2', 'v1'], 'v1'), new Set(['v2']));
    assert.deepEqual([idsOf(taken), taken.names[0]?.pinned], [['v2'], null]);
  });

  test('a version another tab pins meanwhile comes back as the baseline', () => {
    const { sync } = fakeTab();
    sync.met(['v1', 'v2']);
    const pinnedElsewhere = listing('a.docx', ['v2', 'v1'], 'v1');
    const taken = sync.forScreen(pinnedElsewhere, new Set(['v2']));
    assert.deepEqual([idsOf(taken), taken.names[0]?.pinned], [['v2', 'v1'], 'v1']);
    // Taken off once more, the same pin does not bring it back again.
    assert.deepEqual(idsOf(sync.forScreen(pinnedElsewhere, new Set(['v2']))), ['v2']);
  });
});

describe('the change event between the tabs', () => {
  test('a tab skips its own change and reads for every other one', () => {
    const target = new EventTarget();
    const seen: Array<[boolean, boolean]> = [];
    target.addEventListener(HISTORY_CHANGED_EVENT, (event) => {
      seen.push([changeCameFrom(event, 'search'), changeCameFrom(event, 'database')]);
    });
    announceHistoryChanged({ source: 'search', target });
    announceHistoryChanged({ target });
    assert.deepEqual(seen, [
      [true, false],
      [false, false],
    ]);
    assert.equal(changeCameFrom(new Event(HISTORY_CHANGED_EVENT), 'search'), false);
  });

  test('without a window, or with a listener that throws, nothing breaks', () => {
    assert.doesNotThrow(() => announceHistoryChanged());
    assert.doesNotThrow(() => announceHistoryChanged({ target: null }));
    let asked = 0;
    const target = {
      dispatchEvent: () => {
        asked += 1;
        throw new Error('listener');
      },
    };
    assert.doesNotThrow(() => announceHistoryChanged({ target }));
    assert.equal(asked, 1);
  });
});
