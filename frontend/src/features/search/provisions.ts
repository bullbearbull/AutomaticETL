import { formatInsertDate } from '../../lib/fileHistory.ts';
import type {
  DocProvisionsResult,
  ProvisionDateEditRequest,
  ProvisionNodeInfo,
  ProvisionReferenceInfo,
} from './api.ts';
import { provisionCopy } from './copy.ts';

export const OPEN_PROVISION_END = '2999-12-31';

const ISO_DATE_RE = /^(\d{4})-(\d{2})-(\d{2})$/;

export interface KeyedProvisionReference {
  key: string;
  ref: ProvisionReferenceInfo;
}

export interface VisibleTreeRow {
  node: ProvisionNodeInfo;
  depth: number;
  posInSet: number;
  setSize: number;
  parentId: string | null;
  hasChildren: boolean;
  isExpanded: boolean;
}

export type TreeKeyAction =
  | { type: 'focus'; id: string }
  | { type: 'expand'; id: string }
  | { type: 'collapse'; id: string }
  | { type: 'select'; id: string };

export interface ProvisionDateValidation {
  startError: string | null;
  endError: string | null;
  patch: Pick<ProvisionDateEditRequest, 'start_date' | 'end_date'>;
  hasChanges: boolean;
}

/** True when a provision has no fixed end date (sentinel `2999-12-31` with `default` source). */
export function isOpenEndedProvision(
  node: Pick<ProvisionNodeInfo, 'effectiveEndDate' | 'endSource'>,
): boolean {
  return node.endSource === 'default' && node.effectiveEndDate === OPEN_PROVISION_END;
}

/** True only when `value` is a real Gregorian calendar date in `YYYY-MM-DD` format. */
export function isValidIsoDate(value: string): boolean {
  const match = ISO_DATE_RE.exec(value);
  if (!match) return false;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  if (month < 1 || month > 12 || day < 1 || day > 31) return false;
  const dt = new Date(Date.UTC(year, month - 1, day));
  return (
    dt.getUTCFullYear() === year && dt.getUTCMonth() === month - 1 && dt.getUTCDate() === day
  );
}

/** Validates edited start/end inputs for a provision and builds the minimal patch payload. */
export function validateProvisionDateDraft(
  draft: { startInput: string; endInput: string },
  current: Pick<ProvisionNodeInfo, 'effectiveStartDate' | 'effectiveEndDate' | 'endSource'>,
): ProvisionDateValidation {
  const startTrimmed = draft.startInput.trim();
  const endTrimmed = draft.endInput.trim();
  const openEnded = isOpenEndedProvision(current);

  let startError: string | null = null;
  if (!startTrimmed) {
    startError = provisionCopy.dates.errors.startRequired;
  } else if (!isValidIsoDate(startTrimmed)) {
    startError = provisionCopy.dates.errors.invalidFormat;
  }

  let endError: string | null = null;
  if (!endTrimmed) {
    if (!openEnded) {
      endError =
        current.endSource === 'user'
          ? provisionCopy.dates.errors.endRequiredUserHint
          : provisionCopy.dates.errors.endRequired;
    }
  } else if (!isValidIsoDate(endTrimmed)) {
    endError = provisionCopy.dates.errors.invalidFormat;
  } else if (!startError && endTrimmed < startTrimmed) {
    endError = provisionCopy.dates.errors.endBeforeStart;
  }

  const patch: Pick<ProvisionDateEditRequest, 'start_date' | 'end_date'> = {};
  if (!startError && !endError) {
    if (startTrimmed !== current.effectiveStartDate) {
      patch.start_date = startTrimmed;
    }
    if (endTrimmed && (openEnded || endTrimmed !== current.effectiveEndDate)) {
      patch.end_date = endTrimmed;
    }
  }

  return {
    startError,
    endError,
    patch,
    hasChanges: patch.start_date !== undefined || patch.end_date !== undefined,
  };
}

/** Formats `label` and `title` into one concise provision heading without duplicate prefixes. */
export function formatProvisionHeading(
  node: Pick<ProvisionNodeInfo, 'label' | 'title'>,
): string {
  const label = node.label.trim();
  const title = node.title.trim();
  if (!label) return title;
  if (!title || title === label) return label;
  if (title.startsWith(label)) return title;
  return `${label} ${title}`;
}

/** Formats the effective date range of a provision, turning `2999-12-31` (`default`) into plain Korean. */
export function formatProvisionPeriod(
  node: Pick<ProvisionNodeInfo, 'effectiveStartDate' | 'effectiveEndDate' | 'endSource'>,
): string {
  const start = node.effectiveStartDate || provisionCopy.undated;
  if (isOpenEndedProvision(node)) {
    return `${start} ~ ${provisionCopy.openEnded}`;
  }
  const end = node.effectiveEndDate || provisionCopy.undated;
  return `${start} ~ ${end}`;
}

/** Collects sorted unique document version timestamps (`versionInsertDateMs > 0`). */
export function collectVersionTimestamps(
  provisions: readonly Pick<ProvisionNodeInfo, 'versionInsertDateMs'>[],
): number[] {
  const unique = new Set<number>();
  for (const item of provisions) {
    if (Number.isFinite(item.versionInsertDateMs) && item.versionInsertDateMs > 0) {
      unique.add(item.versionInsertDateMs);
    }
  }
  return Array.from(unique).sort((a, b) => a - b);
}

/** Formats a provision's document version timestamp (plus ordinal badge when multiple versions exist). */
export function formatProvisionVersion(
  versionInsertDateMs: number,
  allVersions: readonly number[],
): string {
  if (!Number.isFinite(versionInsertDateMs) || versionInsertDateMs <= 0) {
    return provisionCopy.versions.missing;
  }
  const timeText = formatInsertDate(versionInsertDateMs);
  if (allVersions.length <= 1) {
    return provisionCopy.versions.single(timeText);
  }
  const idx = allVersions.indexOf(versionInsertDateMs);
  const ordinal = idx >= 0 ? idx + 1 : 1;
  return provisionCopy.versions.badge(ordinal, allVersions.length, timeText);
}

/** Indexes all provisions by `provisionId` across both `tree` and `flat`. */
export function indexProvisionsById(
  tree: readonly ProvisionNodeInfo[],
  flat: readonly ProvisionNodeInfo[] = [],
): Map<string, ProvisionNodeInfo> {
  const map = new Map<string, ProvisionNodeInfo>();
  for (const item of flat) {
    if (item.provisionId) map.set(item.provisionId, item);
  }
  const visit = (nodes: readonly ProvisionNodeInfo[]) => {
    for (const node of nodes) {
      if (node.provisionId) map.set(node.provisionId, node);
      if (node.children.length > 0) visit(node.children);
    }
  };
  visit(tree);
  return map;
}

/** Maps each `provisionId` in `tree` to its parent's `provisionId` (or `null` for roots). */
export function buildParentMap(
  tree: readonly ProvisionNodeInfo[],
): Map<string, string | null> {
  const map = new Map<string, string | null>();
  const visit = (nodes: readonly ProvisionNodeInfo[], parentId: string | null) => {
    for (const node of nodes) {
      map.set(node.provisionId, parentId);
      if (node.children.length > 0) visit(node.children, node.provisionId);
    }
  };
  visit(tree, null);
  return map;
}

/** Returns ancestor `provisionId` values from root down to `provisionId`'s parent. */
export function ancestorIdsOf(
  provisionId: string,
  parentMap: ReadonlyMap<string, string | null>,
): string[] {
  const ancestors: string[] = [];
  const seen = new Set<string>([provisionId]);
  let cur = parentMap.get(provisionId) ?? null;
  while (cur && !seen.has(cur)) {
    seen.add(cur);
    ancestors.unshift(cur);
    cur = parentMap.get(cur) ?? null;
  }
  return ancestors;
}

/** Collects all `provisionId`s that have children so the tree starts expanded by default. */
export function collectExpandableIds(tree: readonly ProvisionNodeInfo[]): Set<string> {
  const ids = new Set<string>();
  const visit = (nodes: readonly ProvisionNodeInfo[]) => {
    for (const node of nodes) {
      if (node.children.length > 0) {
        ids.add(node.provisionId);
        visit(node.children);
      }
    }
  };
  visit(tree);
  return ids;
}

/** Flattens visible nodes in visual top-to-bottom order with ARIA TreeView position metadata. */
export function flattenVisibleTree(
  tree: readonly ProvisionNodeInfo[],
  expandedIds: ReadonlySet<string>,
): VisibleTreeRow[] {
  const rows: VisibleTreeRow[] = [];
  const visit = (nodes: readonly ProvisionNodeInfo[], depth: number, parentId: string | null) => {
    const setSize = nodes.length;
    nodes.forEach((node, index) => {
      const hasChildren = node.children.length > 0;
      const isExpanded = hasChildren && expandedIds.has(node.provisionId);
      rows.push({
        node,
        depth,
        posInSet: index + 1,
        setSize,
        parentId,
        hasChildren,
        isExpanded,
      });
      if (isExpanded) {
        visit(node.children, depth + 1, node.provisionId);
      }
    });
  };
  visit(tree, 1, null);
  return rows;
}

/** Pure WAI-ARIA TreeView keyboard transition helper for `treeitem` navigation. */
export function resolveTreeKeyAction(
  key: string,
  visibleRows: readonly VisibleTreeRow[],
  focusedId: string,
): TreeKeyAction | null {
  if (visibleRows.length === 0) return null;
  const currentIdx = visibleRows.findIndex((row) => row.node.provisionId === focusedId);
  const idx = currentIdx >= 0 ? currentIdx : 0;
  const row = visibleRows[idx];
  if (!row) return null;

  switch (key) {
    case 'ArrowDown': {
      const next = visibleRows[idx + 1];
      return next ? { type: 'focus', id: next.node.provisionId } : null;
    }
    case 'ArrowUp': {
      const prev = visibleRows[idx - 1];
      return prev ? { type: 'focus', id: prev.node.provisionId } : null;
    }
    case 'Home':
      return { type: 'focus', id: visibleRows[0]!.node.provisionId };
    case 'End':
      return { type: 'focus', id: visibleRows.at(-1)!.node.provisionId };
    case 'ArrowRight':
      if (!row.hasChildren) return null;
      if (!row.isExpanded) return { type: 'expand', id: row.node.provisionId };
      return row.node.children[0]
        ? { type: 'focus', id: row.node.children[0].provisionId }
        : null;
    case 'ArrowLeft':
      if (row.hasChildren && row.isExpanded) {
        return { type: 'collapse', id: row.node.provisionId };
      }
      return row.parentId ? { type: 'focus', id: row.parentId } : null;
    case 'Enter':
    case ' ':
      return { type: 'select', id: row.node.provisionId };
    default:
      return null;
  }
}

function replaceProvisionInTree(
  nodes: readonly ProvisionNodeInfo[],
  edited: ProvisionNodeInfo,
): ProvisionNodeInfo[] {
  return nodes.map((node) => {
    const nextChildren =
      node.children.length > 0 ? replaceProvisionInTree(node.children, edited) : node.children;
    if (node.provisionId !== edited.provisionId) {
      return nextChildren === node.children ? node : { ...node, children: nextChildren };
    }
    return {
      ...node,
      ...edited,
      references: edited.references.length > 0 ? edited.references : node.references,
      children: nextChildren,
    };
  });
}

/** Updates one edited provision inside existing tree/flat data as an immediate fallback. */
export function patchProvisionInResult(
  data: DocProvisionsResult,
  edited: ProvisionNodeInfo,
): DocProvisionsResult {
  const nextProvisions = data.provisions.map((item) => {
    if (item.provisionId !== edited.provisionId) return item;
    return {
      ...item,
      ...edited,
      references: edited.references.length > 0 ? edited.references : item.references,
      children: item.children,
    };
  });
  return {
    docId: data.docId,
    provisions: nextProvisions,
    tree: replaceProvisionInTree(data.tree, edited),
  };
}

/** Builds deterministic, non-index React keys for provision references. */
export function keyedReferences(
  references: readonly ProvisionReferenceInfo[],
): KeyedProvisionReference[] {
  const counts = new Map<string, number>();
  return references.map((ref) => {
    const sig = `${ref.fromId}|${ref.targetId ?? ''}|${ref.externalLaw ?? ''}|${ref.rawText}|${ref.targetLabel}`;
    const seen = (counts.get(sig) ?? 0) + 1;
    counts.set(sig, seen);
    return { key: `${sig}#${seen}`, ref };
  });
}

/** Formats a provision excerpt for clipboard copy via `[이 조항 복사하기]`. */
export function formatProvisionCitationText(args: {
  fileName: string;
  heading: string;
  period: string;
  text: string;
}): string {
  return `${args.fileName} (${args.heading}, ${args.period})\n${args.text}`;
}
