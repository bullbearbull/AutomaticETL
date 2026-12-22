/**
 * The same-name file list shared by the tabs that keep file history
 * (`fileHistory.ts`): one row per name, the baseline version, the versions
 * folded under the name, and what a Set press does.
 *
 * Everything here is pure, so the list can be tested without a DOM. Calling
 * the server (the Set request) is the caller's job. Each tab turns its own
 * files into a `ListHistory` and its own labels into the row text.
 *
 * The baseline itself is picked by `resolveVersion` from `fileHistory.ts`,
 * the same rule a tab's requests use, so the row and the request never
 * disagree.
 */
import { fileHistoryCopy } from '../copy/fileHistory.ts';
import type { HistoryListing } from './historyApi.ts';
import {
  formatInsertDate,
  nameKey,
  resolveVersion,
  type FileHistory,
  type FileVersion,
} from './fileHistory.ts';

export interface HistoryState {
  /** Tab default when no version of the name is pinned. */
  policy: 'latest' | 'oldest';
  /** Name → pinned version id, as `GET /api/history` reports it. */
  pins: Readonly<Record<string, string>>;
}

export const initialHistoryState: HistoryState = { policy: 'latest', pins: {} };

/**
 * One version of the shared history, with the display fields the server list
 * reports (`effectiveStartDate` / `effectiveEndDate`, `YYYY-MM-DD`, end
 * inclusive).
 */
export type HistoryListVersion = {
  id: string;
  name: string;
  insertedAt: number;
  effectiveStartDate?: string;
  effectiveEndDate?: string;
};

/** One version in the folded history of a name.
 *
 * `serverId` is the version id the server knows; null for a file that is only
 * on screen. `isSet` is the version the server pinned for this name, so at
 * most one version per name has its Set on. `isBaseline` marks the version
 * the name's row shows (analyze/save send it).
 */
export interface HistoryRowVersion {
  /** Model id (`modelId`): stable across a save. */
  id: string;
  /** The on-screen file id, so this version can be taken out of the list. */
  fileId: string;
  /** Server version id, or null while the file is only on screen. */
  serverId: string | null;
  dateText: string;
  periodText: string;
  isBaseline: boolean;
  isSet: boolean;
  removeLabel: string;
}

/** One row: a name, the version shown for it, and its folded versions. */
export interface HistoryRow {
  key: string;
  name: string;
  baselineDateText: string;
  baselinePeriodText: string;
  /** True when the shown version is the newest insert of the name. */
  baselineIsLatest: boolean;
  /** True while the Set press for this name waits for the server. */
  setBusy: boolean;
  /** Bumped when a Set press settles, so a box drops its pending state. */
  pressSeq: number;
  versions: HistoryRowVersion[];
}

/** The screen's versions plus the server pins, as the list needs them. */
export type ListHistory = {
  versions: HistoryListVersion[];
  pinned: Record<string, string>;
};

/** One name with its versions, newest first. */
export type ListGroup = {
  name: string;
  versions: HistoryListVersion[];
  latestId: string;
  oldestId: string;
};

/** One version as the `GET /api/history` listing reports it. */
export type ListingHistoryVersion = {
  versionId: string;
  name: string;
  insertDateMs: number;
  effectiveStartDate?: string;
  effectiveEndDate?: string;
};

/**
 * A version the shared model can rank. `resolveVersion` reads only the id,
 * name, insert time, dates and pins, so one shared empty `File` is enough and
 * the list never copies file contents.
 */
const PLACEHOLDER_FILE = new File([], '');

function toSharedVersion(version: HistoryListVersion): FileVersion {
  return { ...version, file: PLACEHOLDER_FILE };
}

/** The baseline version of `name` under `policy`, or null. */
export function resolveBaseline(
  history: ListHistory,
  name: string,
  policy: 'latest' | 'oldest',
): HistoryListVersion | null {
  const shared: FileHistory = {
    versions: history.versions.map(toSharedVersion),
    pinned: history.pinned,
  };
  const picked = resolveVersion(shared, name, policy);
  if (picked === null) return null;
  return history.versions.find((version) => version.id === picked.id) ?? null;
}

/**
 * Groups versions by name key, newest first inside a group. Groups keep the
 * order of each name's first insertion.
 */
export function groupsOf(history: ListHistory): ListGroup[] {
  const order: string[] = [];
  const byKey = new Map<string, HistoryListVersion[]>();
  for (const version of history.versions) {
    const key = nameKey(version.name);
    const list = byKey.get(key);
    if (list === undefined) {
      order.push(key);
      byKey.set(key, [version]);
    } else {
      list.push(version);
    }
  }
  const groups: ListGroup[] = [];
  for (const key of order) {
    const list = byKey.get(key) ?? [];
    const versions = [...list].sort((a, b) => b.insertedAt - a.insertedAt);
    const latest = versions[0];
    const oldest = versions.at(-1);
    if (latest === undefined || oldest === undefined) continue;
    groups.push({ name: latest.name, versions, latestId: latest.id, oldestId: oldest.id });
  }
  return groups;
}

/** The same pins with every key in the shared name key form; one name keeps one pin. */
export function normalizedPins(pins: Readonly<Record<string, string>>): Record<string, string> {
  const result: Record<string, string> = {};
  for (const [name, versionId] of Object.entries(pins)) {
    result[nameKey(name)] = versionId;
  }
  return result;
}

/**
 * The state after a Set press that pins `versionId`, or unpins when null. The
 * pin is stored under the shared name key (`nameKey`, NFC), so the row, the
 * Set box and analyze find it whether the name is written precomposed or
 * decomposed.
 */
export function pinnedStateFor(
  state: HistoryState,
  name: string,
  versionId: string | null,
): HistoryState {
  const key = nameKey(name);
  const pins: Record<string, string> = {};
  for (const [entryName, id] of Object.entries(normalizedPins(state.pins))) {
    if (entryName !== key) pins[entryName] = id;
  }
  if (versionId !== null) pins[key] = versionId;
  return { ...state, pins };
}

/** What a Set box press does after the server answer is applied. */
export type PinDecision =
  | { type: 'pin'; name: string; versionId: string | null; nextState: HistoryState }
  | { type: 'inert'; name: string; versionId: string | null };

/**
 * What a Set box press does.
 *
 * - `next` is the box state the user asked for. A version the server kept
 *   becomes the name's pin; an off press unpins the name, so it goes back to
 *   the tab default.
 * - A press whose state the server already holds changes nothing.
 * - A version that is only on screen has nothing to pin, so the press does
 *   nothing.
 */
export function decidePin(
  state: HistoryState,
  press: { name: string; serverId: string | null; next: boolean },
): PinDecision {
  if (press.serverId === null) return { type: 'inert', name: press.name, versionId: null };
  const pinned = pinnedIdOf(state, press.name);
  const versionId = press.next ? press.serverId : null;
  if (pinned === versionId) return { type: 'inert', name: press.name, versionId };
  return {
    type: 'pin',
    name: press.name,
    versionId,
    nextState: pinnedStateFor(state, press.name, versionId),
  };
}

/** The pinned version id of a name (safe for two spellings of one name), or null. */
export function pinnedIdOf(state: HistoryState, name: string): string | null {
  const key = nameKey(name);
  for (const [entryName, versionId] of Object.entries(state.pins)) {
    if (nameKey(entryName) === key) return versionId;
  }
  return null;
}

/**
 * The state after the server answered a press: the name keeps one pin, the
 * version the server reports (`pinned`, null when unpinned). The list is
 * re-read from this state, so a refused press leaves the box where it was.
 *
 * `state` is the state at answer time, not the snapshot taken when the press
 * started: another name's pin may have changed meanwhile (its version left the
 * list), and that change must stand. Only the pressed name is replaced.
 */
export function applyServerPin(
  state: HistoryState,
  name: string,
  pinned: string | null,
): HistoryState {
  return pinnedStateFor(state, name, pinned);
}

/** The version the server reports as pinned for `name` (any spelling), or null. */
export function serverPinOf(
  listing: { names: ReadonlyArray<{ name: string; pinned: string | null }> },
  name: string,
): string | null {
  const key = nameKey(name);
  return listing.names.find((group) => nameKey(group.name) === key)?.pinned ?? null;
}

/** What one Set press got from the server. */
export type PinPressOutcome<L> =
  | { kind: 'answer'; pinned: string | null }
  /** The unpin was not sent: the server pins another version than the one shown. */
  | { kind: 'changed'; listing: L };

/**
 * Sends one Set press. An unpin is sent only while the server still pins the
 * version this screen shows (`shown`): another window may have pinned another
 * version of the name meanwhile, and clearing the name would clear that
 * choice too. Then the press sends nothing and returns the list it read.
 */
export async function sendPinPress<L extends { names: ReadonlyArray<{ name: string; pinned: string | null }> }>(
  press: { name: string; versionId: string | null; shown: string | null },
  deps: {
    list: () => Promise<L>;
    pin: (request: { name: string; versionId: string | null }) => Promise<{ pinned: string | null }>;
  },
): Promise<PinPressOutcome<L>> {
  if (press.versionId === null) {
    const listing = await deps.list();
    if (serverPinOf(listing, press.name) !== press.shown) return { kind: 'changed', listing };
  }
  const answer = await deps.pin({ name: press.name, versionId: press.versionId });
  return { kind: 'answer', pinned: answer.pinned };
}

/**
 * The pins a stored list puts on screen. A Set answer that arrived after the
 * list was asked for is newer than the list, so the pressed name keeps the
 * pin that answer left (`current`), set or cleared; every other name takes
 * the list's pin. `answeredSince` holds the names (any spelling) whose Set
 * answer arrived after the list was asked for.
 */
export function pinsAfterListing(
  listingPins: Readonly<Record<string, string>>,
  current: HistoryState,
  answeredSince: ReadonlySet<string>,
): Readonly<Record<string, string>> {
  const newer = new Set([...answeredSince].map((name) => nameKey(name)));
  const pins: Record<string, string> = {};
  for (const [name, versionId] of Object.entries(normalizedPins(listingPins))) {
    if (!newer.has(name)) pins[name] = versionId;
  }
  for (const name of newer) {
    const pinned = pinnedIdOf(current, name);
    if (pinned !== null) pins[name] = pinned;
  }
  return pins;
}

/** The end date the server keeps for a version that no later one replaced. */
const OPEN_END_DATE = '2999-12-31';

/** The small period text of one version, from the server's applied dates. */
export function appliedPeriodText(version: HistoryListVersion): string {
  const start = version.effectiveStartDate;
  const end = version.effectiveEndDate;
  if (start !== undefined && end === OPEN_END_DATE) return fileHistoryCopy.appliedOpenEnd(start);
  // ISO dates compare as text. An end before the start is the server's way to
  // say that no day uses this version.
  if (start !== undefined && end !== undefined && end < start) return fileHistoryCopy.appliedReplaced;
  if (start !== undefined && end !== undefined) return fileHistoryCopy.appliedPeriod(start, end);
  if (start !== undefined) return fileHistoryCopy.appliedFrom(start);
  return fileHistoryCopy.appliedUnknown;
}

/** Where one version's insert sits among the name's versions (0 = newest, -1 = absent). */
export function versionOrdinal(
  versions: readonly HistoryListVersion[],
  versionId: string,
): number {
  return versions.findIndex((version) => version.id === versionId);
}

/**
 * One name's row, with the copied text. `serverIds` and `fileIds` map a model
 * id to the stored version id and the on-screen file id. `busyName` is the
 * name whose Set waits for the server.
 */
export function rowForGroup(
  group: ListGroup,
  baseline: HistoryListVersion,
  state: HistoryState,
  maps: {
    serverIds: ReadonlyMap<string, string>;
    fileIds: ReadonlyMap<string, string>;
  },
  busyName: string | null,
  pressSeq: number,
): HistoryRow {
  const pinned = pinnedIdOf(state, group.name);
  const key = nameKey(group.name);
  const versions = group.versions.map((version) => ({
    id: version.id,
    fileId: maps.fileIds.get(version.id) ?? version.id,
    serverId: maps.serverIds.get(version.id) ?? null,
    dateText: formatInsertDate(version.insertedAt),
    periodText: appliedPeriodText(version),
    isBaseline: version.id === baseline.id,
    isSet: version.id === pinned,
    removeLabel: fileHistoryCopy.removeLabel(group.name, formatInsertDate(version.insertedAt)),
  }));
  return {
    key,
    name: group.name,
    baselineDateText: formatInsertDate(baseline.insertedAt),
    baselinePeriodText: appliedPeriodText(baseline),
    baselineIsLatest: versionOrdinal(group.versions, baseline.id) === 0,
    setBusy: busyName !== null && nameKey(busyName) === key,
    pressSeq,
    versions,
  };
}

/** The screen-reader text for one list change. */
export function announceFor(
  input:
    | { kind: 'latest'; name: string }
    | { kind: 'pin'; name: string; set: boolean }
    | { kind: 'removed'; name: string },
): string {
  if (input.kind === 'removed') return fileHistoryCopy.announceRemoved(input.name);
  if (input.kind === 'latest') return fileHistoryCopy.announceLatest(input.name);
  return input.set
    ? fileHistoryCopy.announcePinned(input.name)
    : fileHistoryCopy.announceUnpinned(input.name);
}

/**
 * A file a tab shows in its same-name list: an upload this screen holds, or a
 * version restored from the stored history (`serverVersionId`).
 */
export interface HistoryScreenFile {
  id: string;
  name: string;
  size: number;
  insertedAt: number;
  serverVersionId?: string;
}

/**
 * The version id the shared model uses for a file: the server's id when there
 * is one. A saved file keeps the id it had on screen, so it shares no id with
 * the server placeholder.
 */
export function screenModelId(file: Pick<HistoryScreenFile, 'id' | 'serverVersionId'>): string {
  return file.serverVersionId ?? file.id;
}

/**
 * The versions on screen with the applied period the listing reports for the
 * same id (a version the screen holds has no dates of its own), ordered by
 * insert. The listing never adds a version: the list shows what a request
 * can send.
 */
function screenVersions(
  files: readonly HistoryScreenFile[],
  listing: readonly ListingHistoryVersion[],
): HistoryListVersion[] {
  const dates = new Map(
    listing.map((version) => [
      version.versionId,
      {
        ...(version.effectiveStartDate !== undefined
          ? { effectiveStartDate: version.effectiveStartDate }
          : {}),
        ...(version.effectiveEndDate !== undefined
          ? { effectiveEndDate: version.effectiveEndDate }
          : {}),
      },
    ]),
  );
  return files
    .map((file): HistoryListVersion => {
      const id = screenModelId(file);
      return { id, name: file.name, insertedAt: file.insertedAt, ...dates.get(id) };
    })
    .sort((a, b) => a.insertedAt - b.insertedAt);
}

/**
 * The screen's files as the list history under `state`. The server pins are
 * keyed by the shared name key (`nameKey`, NFC): `resolveVersion` looks a pin
 * up by that key, while the listing and the server report names as they were
 * stored (macOS may send an NFD name).
 */
export function screenListHistory(
  files: readonly HistoryScreenFile[],
  state: HistoryState,
  listing: readonly ListingHistoryVersion[],
): ListHistory {
  return { versions: screenVersions(files, listing), pinned: normalizedPins(state.pins) };
}

/**
 * The stored version id of every model id on screen, for the rows and Set
 * presses: a saved file carries its own id, and a restored placeholder (whose
 * model id is the stored id) is stored already.
 */
export function screenServerIds(
  files: readonly HistoryScreenFile[],
  listing: readonly ListingHistoryVersion[],
): Map<string, string> {
  const ids = new Map<string, string>();
  for (const file of files) {
    if (file.serverVersionId !== undefined) ids.set(screenModelId(file), file.serverVersionId);
  }
  for (const version of listing) ids.set(version.versionId, version.versionId);
  return ids;
}

/**
 * The whole list: one row per name, with the version a request would send.
 * `busyName` marks the name whose Set waits for the server.
 */
export function screenHistoryRows(
  files: readonly HistoryScreenFile[],
  state: HistoryState,
  listing: readonly ListingHistoryVersion[],
  view: { busyName: string | null; pressSeq: number },
): HistoryRow[] {
  const history = screenListHistory(files, state, listing);
  const maps = {
    serverIds: screenServerIds(files, listing),
    fileIds: new Map(files.map((file) => [screenModelId(file), file.id])),
  };
  const rows: HistoryRow[] = [];
  for (const group of groupsOf(history)) {
    const baseline = resolveBaseline(history, group.name, state.policy);
    if (baseline === null) continue;
    rows.push(rowForGroup(group, baseline, state, maps, view.busyName, view.pressSeq));
  }
  return rows;
}

/** The on-screen file each name's baseline version is, in first-inserted order. */
export function screenBaselineFiles<T extends HistoryScreenFile>(
  files: readonly T[],
  state: HistoryState,
): T[] {
  const history = screenListHistory(files, state, []);
  const byId = new Map(files.map((file) => [screenModelId(file), file]));
  const result: T[] = [];
  for (const group of groupsOf(history)) {
    const version = resolveBaseline(history, group.name, state.policy);
    if (version === null) continue;
    const file = byId.get(version.id);
    if (file !== undefined) result.push(file);
  }
  return result;
}

/** The server's pinned version ids, keyed by name as the server stored them. */
export function pinsOfListing(listing: {
  names: ReadonlyArray<{ name: string; pinned: string | null }>;
}): Readonly<Record<string, string>> {
  const pins: Record<string, string> = {};
  for (const group of listing.names) {
    if (group.pinned !== null) pins[group.name] = group.pinned;
  }
  return pins;
}

/**
 * The stored versions of a listing, flat and with the applied dates the rows
 * show. The rows only need the dates: which version is the baseline comes from
 * the shared history, not from the listing's own defaults.
 */
export function listingHistoryVersions(listing: HistoryListing): ListingHistoryVersion[] {
  return listing.names.flatMap((group) =>
    group.versions.map((version) => ({
      versionId: version.versionId,
      name: version.name,
      insertDateMs: version.insertDateMs,
      ...(version.effectiveStartDate !== undefined
        ? { effectiveStartDate: version.effectiveStartDate }
        : {}),
      ...(version.effectiveEndDate !== undefined
        ? { effectiveEndDate: version.effectiveEndDate }
        : {}),
    })),
  );
}
