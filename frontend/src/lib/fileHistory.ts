/**
 * File history model shared by the tabs that keep track of the same file
 * inserted more than once (for example after editing it locally).
 *
 * Everything here is pure: functions never mutate their arguments and never
 * read React state, so the model can be tested on its own.
 */

/**
 * One insertion of a file. `insertedAt` is a millisecond timestamp.
 *
 * `effectiveStartDate` / `effectiveEndDate` are `YYYY-MM-DD` dates as the server
 * computes them (end inclusive); the server list endpoint reports them as
 * `effective_start_date` / `effective_end_date`. The frontend never derives or
 * adjusts them.
 */
export type FileVersion = {
  id: string;
  name: string;
  insertedAt: number;
  file: File;
  effectiveStartDate?: string;
  effectiveEndDate?: string;
};

/**
 * All inserted versions plus the pinned version per name.
 * `pinned` maps a name key (see `nameKey`) to a version id.
 */
export type FileHistory = {
  versions: readonly FileVersion[];
  pinned: Readonly<Record<string, string>>;
};

/** Which version to pick for a name when no insert date is given. */
export type HistoryPolicy = 'latest' | 'oldest';

/** Both keep the same name. */
export function nameKey(name: string): string {
  return name.trim().normalize('NFC');
}

/** The same version object, but with no guarantee about ordering. */
type Ranked = { version: FileVersion; index: number };

/**
 * Appends versions without overwriting existing ones. Order stays by
 * `insertedAt` (ascending); versions with the same millisecond keep the order
 * they were added in, both inside `items` and against versions already stored.
 * Items with an id that already exists are skipped. Returns `history` itself
 * when nothing was added.
 */
export function addVersions(history: FileHistory, items: readonly FileVersion[]): FileHistory {
  const known = new Set(history.versions.map((version) => version.id));
  const added: Ranked[] = [];
  for (const version of items) {
    if (known.has(version.id)) continue;
    known.add(version.id);
    added.push({ version, index: added.length });
  }
  if (added.length === 0) return history;

  const ranked: Ranked[] = [
    ...history.versions.map((version, index) => ({ version, index })),
    ...added.map((entry) => ({ version: entry.version, index: history.versions.length + entry.index })),
  ];
  ranked.sort((a, b) => a.version.insertedAt - b.version.insertedAt || a.index - b.index);

  return { versions: ranked.map((entry) => entry.version), pinned: history.pinned };
}

/** Versions of one name. */
export type NameGroup = {
  name: string;
  versions: FileVersion[];
  latestId: string;
  oldestId: string;
};

/**
 * Groups versions by name key. Within a group the list is most recent first.
 * Groups are ordered by the first insertion of each name. Ties on the same
 * millisecond keep the order of `history.versions`.
 */
export function groupByName(history: FileHistory): NameGroup[] {
  const groups = new Map<string, Ranked[]>();
  history.versions.forEach((version, index) => {
    const key = nameKey(version.name);
    const list = groups.get(key);
    if (list === undefined) groups.set(key, [{ version, index }]);
    else list.push({ version, index });
  });

  const result: (NameGroup & { firstIndex: number })[] = [];
  for (const list of groups.values()) {
    const firstIndex = list[0]?.index ?? Number.POSITIVE_INFINITY;
    const name = list[0]?.version.name ?? '';
    const recentFirst = [...list]
      .sort((a, b) => b.version.insertedAt - a.version.insertedAt || a.index - b.index)
      .map((entry) => entry.version);
    const latest = recentFirst[0];
    const oldest = recentFirst.at(-1);
    if (latest === undefined || oldest === undefined) continue;
    result.push({ name, versions: recentFirst, latestId: latest.id, oldestId: oldest.id, firstIndex });
  }
  return result.map(({ firstIndex, ...group }) => group);
}

/**
 * True when `asOf` (`YYYY-MM-DD`) is within the version's effective range.
 * A version without both dates is never a candidate.
 */
function coversAsOf(version: FileVersion, asOf: string): boolean {
  const start = version.effectiveStartDate;
  const end = version.effectiveEndDate;
  if (start === undefined || end === undefined) return false;
  return start <= asOf && asOf <= end;
}

/**
 * The candidate with the greatest effective start; a tie on the start goes to
 * the latest insert. `candidates` must not be empty.
 */
function latestEffective(candidates: readonly FileVersion[]): FileVersion {
  let best = candidates[0] as FileVersion;
  for (const candidate of candidates) {
    const start = candidate.effectiveStartDate ?? '';
    const bestStart = best.effectiveStartDate ?? '';
    if (start > bestStart || (start === bestStart && candidate.insertedAt > best.insertedAt)) best = candidate;
  }
  return best;
}

/**
 * The version to use for a name.
 *
 * - `insertDate` given: only the version inserted at exactly that millisecond.
 * - Otherwise `asOf` given: the version whose effective range contains that
 *   day (end inclusive). Versions without dates are skipped; the greatest
 *   start date wins, ties go to the later insert.
 * - Otherwise the pinned version of the name, when the pin still exists.
 * - Otherwise the latest or oldest version according to `policy`.
 * - Unknown name, or no match: `null`.
 */
export function resolveVersion(
  history: FileHistory,
  name: string,
  policy: HistoryPolicy,
  insertDate?: number,
  asOf?: string,
): FileVersion | null {
  const key = nameKey(name);
  const group = groupByName(history).find((entry) => nameKey(entry.name) === key);
  if (group === undefined) return null;

  if (insertDate !== undefined) {
    return group.versions.find((version) => version.insertedAt === insertDate) ?? null;
  }

  if (asOf !== undefined) {
    const matching = group.versions.filter((version) => coversAsOf(version, asOf));
    if (matching.length === 0) return null;
    return latestEffective(matching);
  }

  const pinnedId = history.pinned[key];
  if (pinnedId !== undefined) {
    const pinned = group.versions.find((version) => version.id === pinnedId);
    if (pinned !== undefined) return pinned;
  }

  const wantedId = policy === 'oldest' ? group.oldestId : group.latestId;
  return group.versions.find((version) => version.id === wantedId) ?? null;
}

/**
 * The versions of `files` as a history with no pins. Insert times are kept, so
 * `resolveVersion` can apply the tab default and `setPinned` can add the pins
 * the server reports. Ids are the ones the caller assigned (see `FileVersion`).
 */
export function historyFromVersions(
  files: readonly FileVersion[],
  pinned: Readonly<Record<string, string>> = {},
): FileHistory {
  return addVersions({ versions: [], pinned }, files);
}

/**
 * Pins the remote version with `versionId` for the name, when that version is
 * one of `files` (ids in `FileVersion`). A pin for a version the screen does
 * not show is ignored. Returns `history` itself when nothing changed.
 */
export function applyPinByName(
  history: FileHistory,
  name: string,
  versionId: string | null,
): FileHistory {
  const key = nameKey(name);
  if (versionId === null) {
    if (!(key in history.pinned)) return history;
    const pinned = { ...history.pinned };
    delete pinned[key];
    return { versions: history.versions, pinned };
  }
  const version = history.versions.find((entry) => entry.id === versionId && nameKey(entry.name) === key);
  if (version === undefined || history.pinned[key] === versionId) return history;
  return { versions: history.versions, pinned: { ...history.pinned, [key]: versionId } };
}

/**
 * One version per name, in the order the names were first inserted. This is
 * the list to hand to analyze/save.
 */
export function resolveAll(history: FileHistory, policy: HistoryPolicy): FileVersion[] {
  const resolved: FileVersion[] = [];
  for (const group of groupByName(history)) {
    const version = resolveVersion(history, group.name, policy);
    if (version !== null) resolved.push(version);
  }
  return resolved;
}

/**
 * Pins `versionId` for the name, or unpins the name when `versionId` is
 * `null`. A pin survives renaming of the same file only through the name key,
 * so a version of another name is ignored. Passing a `name` with no versions
 * also leaves the history unchanged.
 */
export function setPinned(
  history: FileHistory,
  versionId: string | null,
  name: string,
): FileHistory {
  const key = nameKey(name);
  const group = groupByName(history).find((entry) => nameKey(entry.name) === key);
  if (group === undefined) return history;

  if (versionId === null) {
    if (!(key in history.pinned)) return history;
    const pinned = { ...history.pinned };
    delete pinned[key];
    return { versions: history.versions, pinned };
  }

  if (!group.versions.some((version) => version.id === versionId)) return history;
  if (history.pinned[key] === versionId) return history;
  return { versions: history.versions, pinned: { ...history.pinned, [key]: versionId } };
}

/**
 * Removes one version. Removing the pinned version unpins its name; removing
 * the last version of a name removes the name and its pin entirely.
 */
export function removeVersion(history: FileHistory, versionId: string): FileHistory {
  const removed = history.versions.find((version) => version.id === versionId);
  if (removed === undefined) return history;

  const versions = history.versions.filter((version) => version.id !== versionId);
  const key = nameKey(removed.name);
  const nameStillUsed = versions.some((version) => nameKey(version.name) === key);

  const pinnedStillValid = nameStillUsed && history.pinned[key] !== versionId;
  if (pinnedStillValid || !(key in history.pinned)) {
    return { versions, pinned: history.pinned };
  }
  const pinned = { ...history.pinned };
  delete pinned[key];
  return { versions, pinned };
}

/** Local time as `YYYY-MM-DD HH:MM:SS.mmm`, zero-padded. */
export function formatInsertDate(ms: number): string {
  const date = new Date(ms);
  const pad = (value: number, width = 2) => String(value).padStart(width, '0');
  return (
    `${pad(date.getFullYear(), 4)}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ` +
    `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}.` +
    pad(date.getMilliseconds(), 3)
  );
}
