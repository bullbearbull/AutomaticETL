import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  PICKED_POLICY_EVENT,
  announcePickedPolicy,
  claimPickedPolicy,
  historyPolicyIdle,
  initialPolicyView,
  isHistoryPolicy,
  loadPolicyResult,
  parseHistoryPolicy,
  pickedPolicyFrom,
  pickPolicy,
  revertedPolicy,
  savedPolicy,
  type HistoryPolicy,
  type HistoryPolicyModel,
} from '../../src/lib/historyPolicy.ts';

/** The tab state the settings section applies: the same-name policy only. */
type PolicyState = { policy: HistoryPolicy };
type Model = HistoryPolicyModel<PolicyState>;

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

test('a failed read leaves the shown value pressable', () => {
  const model = loadPolicyResult(initialPolicyView<PolicyState>(), { error: 'network' });
  // A press needs a state to apply; without one the options stay off.
  assert.deepEqual(model.state, { policy: 'latest' });
  const pressed = pickPolicy(model, 'oldest');
  assert.equal(pressed.attempt?.request.wanted, 'oldest');
});

for (const kind of ['forbidden', 'conflict'] as const) {
  test(`a ${kind} read switches the choice off`, () => {
    const model = loadPolicyResult(initialPolicyView<PolicyState>(), { error: kind });
    assert.equal(model.unavailable, true);
    assert.equal(model.state, null);
    assert.equal(pickPolicy(model, 'oldest'), model);
  });
}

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

test('an announce carries the saved value to the mounted tabs', () => {
  const seen: Array<{ type: string; policy: HistoryPolicy | null }> = [];
  // A stand-in for `window`: the listener is written the way a tab adds one.
  const target = new EventTarget();
  target.addEventListener(PICKED_POLICY_EVENT, (event) =>
    seen.push({ type: event.type, policy: pickedPolicyFrom(event) }),
  );

  announcePickedPolicy('oldest', { target });
  assert.deepEqual(seen, [{ type: PICKED_POLICY_EVENT, policy: 'oldest' }]);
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

test('after a refused save the next save remembers the value the server still holds', () => {
  const first = pickPolicy(loaded('latest'), 'oldest');
  const refused = revertedPolicy(first, 'oldest', { kind: 'network', unavailable: false });
  assert.equal(refused.kept, 'latest');
  // Back to latest: the server never stored oldest, so latest is the previous value.
  const second = pickPolicy(refused, 'latest');
  assert.equal(second.attempt?.request.previous, 'latest');
  const refusedAgain = revertedPolicy(second, 'latest', { kind: 'network', unavailable: false });
  assert.equal(refusedAgain.kept, 'latest');
  assert.deepEqual(refusedAgain.note, { kind: 'cannotSave', policy: 'latest', unavailable: false });
});
