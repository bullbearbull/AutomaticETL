/**
 * The baseline version a same-name file uses when the name has no Set
 * version. `GET /api/history` reports it as `settings.policy`, and
 * `POST /api/history/policy` changes it.
 *
 * The settings tab offers the choice and the DB tab applies it, so both tabs
 * share this module:
 * - the choice section's whole state as a view model (`HistoryPolicyModel`
 *   with `initialPolicyView`, `pickPolicy`, `savedPolicy`, `revertedPolicy`,
 *   `loadPolicyResult`), so the screen only renders it,
 * - what the DB tab does with a value another tab saved
 *   (`historyPolicyFrom`, `claimPickedPolicy`),
 * - the browser `announcePickedPolicy` call that tells the other tabs, and the
 *   value a tab that opens later starts from (`rememberPickedPolicy`).
 *
 * Everything but the two browser calls runs in a unit test without a DOM.
 */
/** Which version of a same-name file is used when the name has no Set version. */
export type HistoryPolicy = 'latest' | 'oldest';

/** `latest` is the server's own default, so an unknown value falls back to it. */
export function parseHistoryPolicy(value: unknown): HistoryPolicy {
  return value === 'oldest' ? 'oldest' : 'latest';
}

/** True when the value names the baseline (`latest` | `oldest`). */
export function isHistoryPolicy(value: unknown): value is HistoryPolicy {
  return value === 'latest' || value === 'oldest';
}

/** The same-name policy part of the DB tab's `HistoryState`. */
export interface PolicyState {
  policy: HistoryPolicy;
}

/** A save the settings screen sent and is still waiting for. */
export interface PolicyRequest {
  /** The value the server held when the user pressed. */
  previous: HistoryPolicy;
  /** The value the user asked for. */
  wanted: HistoryPolicy;
}

/** What went wrong with a read or save of the choice. */
export type PolicyFailureKind =
  | 'forbidden'
  | 'conflict'
  | 'network'
  | 'request'
  | 'server'
  | 'unknown';

/** The last save: waiting for the server, or refused by it. */
export interface PolicyAttempt {
  request: PolicyRequest;
  status: 'saving' | 'failed';
  /** Only for `failed`: what went wrong. */
  kind: PolicyFailureKind | null;
  /** Only for `failed`: true for 403·409, where history does not work here. */
  unavailable: boolean;
}

/** The short line under the options; `null` when there is nothing to say. */
export interface PolicyNote {
  /** `kept`: the change is saved. `cannotSave`: the change was refused. */
  kind: 'kept' | 'cannotSave';
  /** The value the note talks about: the saved one, or the one the server still holds. */
  policy: HistoryPolicy;
  /** True when the refusal means history does not work here. */
  unavailable: boolean;
}

/**
 * The whole choice section. `state` is what the tab keeps, so the options
 * and the DB tab always show the same value.
 */
export interface HistoryPolicyModel<S extends PolicyState = PolicyState> {
  /** The value the options show. */
  shown: HistoryPolicy;
  /** The tab state to apply: null until the saved value is loaded. */
  state: S | null;
  /** True while `GET /api/history` is read. */
  loading: boolean;
  /** A short "why" when the saved value could not be read, or null. */
  loadError: PolicyFailureKind | null;
  /** The value the server held when the last save was refused, or null. */
  kept: HistoryPolicy | null;
  /** True when the options are disabled: no value yet, or history does not work here. */
  unavailable: boolean;
  attempt: PolicyAttempt | null;
  note: PolicyNote | null;
}

/** What one `GET /api/history` answered: the value, or why it could not be read. */
export type PolicyLoadResult = { policy: HistoryPolicy } | { error: PolicyFailureKind };

/**
 * The saved value is either known from the server read, or chosen by a press.
 * A press only reaches this point after a read settled, so a chosen value is
 * the only way `state` starts.
 */
function withPolicy<S extends PolicyState>(state: S | null, policy: HistoryPolicy): S {
  // A press only runs after a read, which sets `state`; `policy` is the only
  // field the tab state shares with this module.
  return state === null ? ({ policy } as S) : { ...state, policy };
}

/**
 * The section before the saved value arrives: nothing can be pressed yet, and
 * no state is applied (`state` is null), so the DB tab never lists a value
 * the server may not hold.
 */
export function initialPolicyView<S extends PolicyState = PolicyState>(): HistoryPolicyModel<S> {
  return {
    shown: 'latest',
    state: null,
    loading: true,
    loadError: null,
    kept: null,
    unavailable: false,
    attempt: null,
    note: null,
  };
}

/** Whether the tab is idle enough to read the history: no analysis, no save, no DB download. */
export function historyPolicyIdle(input: {
  savingDb: boolean;
  phase: string;
  autoDownloading: boolean;
}): boolean {
  return !input.savingDb && input.phase !== 'analyzing' && !input.autoDownloading;
}

/**
 * The section after `GET /api/history` answers. A loaded value replaces what
 * the options showed; a failed read keeps the value on screen, says why, and
 * leaves the options usable (the DB tab still works with the value it has).
 */
export function loadPolicyResult<S extends PolicyState>(
  model: HistoryPolicyModel<S>,
  result: PolicyLoadResult,
): HistoryPolicyModel<S> {
  if ('error' in result) {
    return {
      ...model,
      loading: false,
      kept: null,
      loadError: result.error,
      unavailable: false,
      attempt: null,
      note: null,
    };
  }
  const policy = result.policy;
  return {
    shown: policy,
    state: withPolicy(model.state, policy),
    loading: false,
    loadError: null,
    kept: null,
    unavailable: false,
    attempt: null,
    note: null,
  };
}

/**
 * A press on one option. Pressing the value already shown changes nothing;
 * otherwise the new value shows at once and its save starts.
 */
export function pickPolicy<S extends PolicyState>(
  model: HistoryPolicyModel<S>,
  wanted: HistoryPolicy,
): HistoryPolicyModel<S> {
  if (model.loading || model.unavailable || model.shown === wanted) return model;
  const previous = model.shown;
  return {
    shown: wanted,
    state: withPolicy(model.state, wanted),
    loading: false,
    loadError: model.loadError,
    kept: null,
    unavailable: false,
    attempt: { request: { previous, wanted }, status: 'saving', kind: null, unavailable: false },
    note: null,
  };
}

/**
 * The section after the server kept the value of the save in flight. An
 * answer for a save the user has since replaced (`wanted` no longer in
 * flight) changes nothing.
 */
export function savedPolicy<S extends PolicyState>(
  model: HistoryPolicyModel<S>,
  wanted: HistoryPolicy,
): HistoryPolicyModel<S> {
  const attempt = model.attempt;
  if (attempt === null || attempt.status !== 'saving' || attempt.request.wanted !== wanted) {
    return model;
  }
  return {
    ...model,
    kept: null,
    attempt: null,
    note: { kind: 'kept', policy: wanted, unavailable: false },
  };
}

/**
 * The section after the server refused the save in flight. The refused value
 * stays in `shown` so the user sees what they picked, `kept` names the value
 * the server still holds, and a 403·409 switches the options off.
 */
export function revertedPolicy<S extends PolicyState>(
  model: HistoryPolicyModel<S>,
  wanted: HistoryPolicy,
  failure: { kind: PolicyFailureKind; unavailable: boolean },
): HistoryPolicyModel<S> {
  const attempt = model.attempt;
  if (attempt === null || attempt.status !== 'saving' || attempt.request.wanted !== wanted) {
    return model;
  }
  const kept = attempt.request.previous;
  return {
    ...model,
    kept,
    unavailable: failure.unavailable,
    attempt: { ...attempt, status: 'failed', kind: failure.kind, unavailable: failure.unavailable },
    note: { kind: 'cannotSave', policy: kept, unavailable: failure.unavailable },
  };
}

function browserStorage(): Storage | null {
  try {
    return typeof globalThis.localStorage === 'object' ? globalThis.localStorage : null;
  } catch {
    return null;
  }
}

/** The part of browser storage this module reads and writes. */
export type PolicyStorage = Pick<Storage, 'getItem' | 'setItem'>;

/** Where a saved value waits for a DB tab that opens later. */
const PICKED_POLICY_STORAGE_KEY = 'autoetl.historyPolicy.v1';

/** The browser event that tells the mounted tabs a value was saved. */
export const PICKED_POLICY_EVENT = 'autoetl:history-policy';

/** Records a saved value for a tab that opens later (best effort). */
export function rememberPickedPolicy(policy: HistoryPolicy, storage?: PolicyStorage | null): void {
  const target = storage === undefined ? browserStorage() : storage;
  if (!target) return;
  try {
    target.setItem(PICKED_POLICY_STORAGE_KEY, policy);
  } catch {
    // Blocked storage only means the next tab reads the value from the server.
  }
}

/**
 * Tells the other tabs mounted in this page that the value was saved, so the
 * DB tab lists the new baseline at once. A page without `window` (a unit
 * test) only records the value.
 */
export function announcePickedPolicy(
  policy: HistoryPolicy,
  options: { target?: { dispatchEvent: (event: Event) => boolean } | null; storage?: PolicyStorage | null } = {},
): void {
  rememberPickedPolicy(policy, options.storage);
  const target = options.target === undefined ? globalThis.window : options.target;
  if (!target) return;
  try {
    target.dispatchEvent(new CustomEvent(PICKED_POLICY_EVENT, { detail: { policy } }));
  } catch {
    // No listener is fine: the tab that saved reads the value itself.
  }
}

/** The value a `PICKED_POLICY_EVENT` carries, or null for any other event. */
export function pickedPolicyFrom(event: Event): HistoryPolicy | null {
  if (!(event instanceof CustomEvent)) return null;
  const detail: unknown = event.detail;
  if (typeof detail !== 'object' || detail === null) return null;
  const policy = (detail as { policy?: unknown }).policy;
  return isHistoryPolicy(policy) ? policy : null;
}

/**
 * The value a newly opened DB tab starts from: the one the settings tab
 * saved in this browser, or null when nothing was saved.
 */
export function historyPolicyFrom(storage?: PolicyStorage | null): HistoryPolicy | null {
  const target = storage === undefined ? browserStorage() : storage;
  if (!target) return null;
  try {
    const raw = target.getItem(PICKED_POLICY_STORAGE_KEY);
    return isHistoryPolicy(raw) ? raw : null;
  } catch {
    return null;
  }
}

/**
 * The value a DB tab applies when a settings tab announces one: a value on an
 * event, or the saved value read at open. An announce for the value the tab
 * already has changes nothing, so applying it never re-lists a second time.
 */
export function claimPickedPolicy(
  current: HistoryPolicy,
  next: HistoryPolicy | null,
): HistoryPolicy | null {
  if (next === null || next === current) return null;
  return next;
}
