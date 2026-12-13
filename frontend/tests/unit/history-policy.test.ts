import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  PICKED_POLICY_EVENT,
  announcePickedPolicy,
  claimPickedPolicy,
  historyPolicyFrom,
  historyPolicyIdle,
  initialPolicyView,
  isHistoryPolicy,
  loadPolicyResult,
  parseHistoryPolicy,
  pickedPolicyFrom,
  pickPolicy,
  rememberPickedPolicy,
  revertedPolicy,
  savedPolicy,
  type HistoryPolicy,
  type HistoryPolicyModel,
} from '../../src/lib/historyPolicy.ts';

/** The tab state the settings section applies: the same-name policy only. */
type PolicyState = { policy: HistoryPolicy };
type Model = HistoryPolicyModel<PolicyState>;

/** A tiny browser storage double, so the tests never touch the real localStorage. */
class MemoryStorage {
  readonly values = new Map<string, string>();

  getItem(key: string): string | null {
    return this.values.get(key) ?? null;
  }

  setItem(key: string, value: string): void {
    this.values.set(key, value);
  }

  removeItem(key: string): void {
    this.values.delete(key);
  }
}

class BrokenStorage extends MemoryStorage {
  override getItem(): string | null {
    throw new Error('SecurityError');
  }

  override setItem(): void {
    throw new Error('SecurityError');
  }
}

/** The section after the saved value was read as `policy`. */
function loaded(policy: HistoryPolicy): Model {
  return loadPolicyResult(initialPolicyView<PolicyState>(), { policy });
}

test('an unknown stored value only counts as latest', () => {
  assert.equal(parseHistoryPolicy('oldest'), 'oldest');
  assert.equal(parseHistoryPolicy('latest'), 'latest');
  for (const value of [null, undefined, '', 'newest', 0, {}]) {
    assert.equal(parseHistoryPolicy(value), 'latest');
  }
  assert.equal(isHistoryPolicy('oldest'), true);
  assert.equal(isHistoryPolicy('latest'), true);
  assert.equal(isHistoryPolicy('newest'), false);
  assert.equal(isHistoryPolicy(null), false);
});

test('before the saved value arrives the options show latest and cannot be pressed', () => {
  const model = initialPolicyView<PolicyState>();
  assert.equal(model.loading, true);
  assert.equal(model.shown, 'latest');
  assert.equal(model.state, null);
});

test('a loaded value shows and is applied to the tab state', () => {
  const model = loaded('oldest');
  assert.equal(model.loading, false);
  assert.equal(model.shown, 'oldest');
  assert.deepEqual(model.state, { policy: 'oldest' });
  assert.equal(model.loadError, null);
  assert.equal(model.attempt, null);
});

test('a failed read keeps the value, says why, and leaves the options usable', () => {
  const model = loadPolicyResult(initialPolicyView<PolicyState>(), { error: 'unknown' });
  assert.equal(model.loading, false);
  assert.equal(model.loadError, 'unknown');
  assert.equal(model.unavailable, false);
  // The value the options show is the one the DB tab uses as well.
  assert.equal(model.shown, 'latest');
});

test('a press shows the new value at once and starts its save', () => {
  const model = pickPolicy(loaded('latest'), 'oldest');
  assert.equal(model.shown, 'oldest');
  assert.deepEqual(model.state, { policy: 'oldest' });
  assert.deepEqual(model.attempt, {
    request: { previous: 'latest', wanted: 'oldest' },
    status: 'saving',
    kind: null,
    unavailable: false,
  });
  assert.equal(model.note, null);
});

test('pressing the value already shown changes nothing', () => {
  const before = loaded('oldest');
  assert.equal(pickPolicy(before, 'oldest'), before);
});

test('the save is kept and the note names the saved value', () => {
  const model = savedPolicy(pickPolicy(loaded('latest'), 'oldest'), 'oldest');
  assert.equal(model.attempt, null);
  assert.equal(model.shown, 'oldest');
  assert.deepEqual(model.state, { policy: 'oldest' });
  assert.deepEqual(model.note, { kind: 'kept', policy: 'oldest', unavailable: false });
  assert.equal(model.kept, null);
});

test('an answer for a save the user replaced changes nothing', () => {
  const pressed = pickPolicy(loaded('latest'), 'oldest');
  const ignored = savedPolicy(pressed, 'latest');
  assert.equal(ignored, pressed);
  const refused = revertedPolicy(pressed, 'latest', { kind: 'unknown', unavailable: false });
  assert.equal(refused, pressed);
});

test('a refused save keeps the picked value shown and names the value the server still holds', () => {
  const model = revertedPolicy(pickPolicy(loaded('oldest'), 'latest'), 'latest', {
    kind: 'conflict',
    unavailable: true,
  });
  // The user sees what they picked, while the server still has `oldest`.
  assert.equal(model.shown, 'latest');
  assert.equal(model.kept, 'oldest');
  assert.equal(model.unavailable, true);
  assert.equal(model.attempt?.status, 'failed');
  assert.equal(model.attempt?.kind, 'conflict');
  assert.deepEqual(model.note, { kind: 'cannotSave', policy: 'oldest', unavailable: true });
});

test('a failure that is not 403 or 409 keeps the options usable', () => {
  const model = revertedPolicy(pickPolicy(loaded('latest'), 'oldest'), 'oldest', {
    kind: 'unknown',
    unavailable: false,
  });
  assert.equal(model.unavailable, false);
  assert.equal(
    pickPolicy(model, 'latest').attempt?.status,
    'saving',
    'the next press starts another save',
  );
});

test('a value is only listed when the tab is idle', () => {
  assert.equal(
    historyPolicyIdle({ savingDb: false, phase: 'ready', autoDownloading: false }),
    true,
  );
  assert.equal(historyPolicyIdle({ savingDb: true, phase: 'ready', autoDownloading: false }), false);
  assert.equal(
    historyPolicyIdle({ savingDb: false, phase: 'analyzing', autoDownloading: false }),
    false,
  );
  assert.equal(historyPolicyIdle({ savingDb: false, phase: 'ready', autoDownloading: true }), false);
});

test('a saved value waits for a DB tab that opens later', () => {
  const storage = new MemoryStorage();
  assert.equal(historyPolicyFrom(storage), null);
  rememberPickedPolicy('oldest', storage);
  assert.equal(historyPolicyFrom(storage), 'oldest');
  rememberPickedPolicy('latest', storage);
  assert.equal(historyPolicyFrom(storage), 'latest');
});

test('blocked storage and a corrupt value only fall back to the server', () => {
  const broken = new BrokenStorage();
  rememberPickedPolicy('oldest', broken);
  assert.equal(historyPolicyFrom(broken), null);
  const corrupt = new MemoryStorage();
  corrupt.setItem('autoetl.historyPolicy.v1', 'newest');
  assert.equal(historyPolicyFrom(corrupt), null);
});

test('an announce carries the saved value and records it for later tabs', () => {
  const storage = new MemoryStorage();
  const seen: Array<{ type: string; policy: HistoryPolicy | null }> = [];
  // A stand-in for `window`: the listener is written the way a tab adds one.
  const target = new EventTarget();
  target.addEventListener(PICKED_POLICY_EVENT, (event) =>
    seen.push({ type: event.type, policy: pickedPolicyFrom(event) }),
  );

  announcePickedPolicy('oldest', { target, storage });
  assert.deepEqual(seen, [{ type: PICKED_POLICY_EVENT, policy: 'oldest' }]);
  assert.equal(historyPolicyFrom(storage), 'oldest');
});

test('an event without a known value is ignored', () => {
  assert.equal(pickedPolicyFrom(new Event(PICKED_POLICY_EVENT)), null);
  const detailEvent = (detail: unknown) =>
    new CustomEvent(PICKED_POLICY_EVENT, { detail }) as CustomEvent;
  assert.equal(pickedPolicyFrom(detailEvent({ policy: 'newest' })), null);
  assert.equal(pickedPolicyFrom(detailEvent(null)), null);
  assert.equal(pickedPolicyFrom(detailEvent({ policy: 'latest' })), 'latest');
});

test('a DB tab applies an announced value only when it differs', () => {
  assert.equal(claimPickedPolicy('latest', 'oldest'), 'oldest');
  assert.equal(claimPickedPolicy('oldest', 'oldest'), null);
  assert.equal(claimPickedPolicy('latest', null), null);
});
