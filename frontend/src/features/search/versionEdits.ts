/**
 * Joins the search tab's hand-made edits (document type, provision dates)
 * with the stored version each belongs to, so `lib/searchVersionEdits.ts`
 * can remember them per version. Pure, so it runs in a unit test.
 */
import { nameKey } from '../../lib/fileHistory.ts';
import type {
  RememberedProvisionDates,
  SearchVersionEdits,
  SearchVersionEditsMap,
} from '../../lib/searchVersionEdits.ts';
import type { DocumentTypeSelection } from './api.ts';
import { baseFileName } from './formats.ts';
import type { SavedProvisionDateOverride } from './provisions.ts';
import type { SearchFileItem } from './state.ts';

type Baseline = readonly Pick<SearchFileItem, 'name' | 'serverVersionId'>[];

/** The dates a build puts back: the ones on screen, plus the baseline versions' remembered ones. */
export function withRememberedDates(
  current: ReadonlyMap<string, SavedProvisionDateOverride>,
  baseline: Baseline,
  remembered: SearchVersionEditsMap,
): Map<string, SavedProvisionDateOverride> {
  const merged = new Map(current);
  for (const { serverVersionId } of baseline) {
    const dates = remembered.get(serverVersionId ?? '')?.dates ?? {};
    for (const [provisionId, entry] of Object.entries(dates)) {
      if (!merged.has(provisionId)) merged.set(provisionId, entry);
    }
  }
  return merged;
}

/** The type picked for every one of the baseline versions, or 'auto' when they do not agree. */
export function rememberedDocType(
  baseline: Baseline,
  remembered: SearchVersionEditsMap,
): DocumentTypeSelection {
  const types = new Set(baseline.map((file) => remembered.get(file.serverVersionId ?? '')?.docType));
  const [only] = types;
  return types.size === 1 && only !== undefined ? only : 'auto';
}

/**
 * What to remember for the baseline versions of the index on screen. A
 * version the server has not stored yet has no id and is left for the next
 * call. A picked type is noted; 'auto' leaves an older note alone, because
 * only the user picking 'auto' (`withoutDocType`) takes it back.
 */
export function editsToRemember(input: {
  baseline: Baseline;
  documents: readonly { docId: string; sourcePath: string }[];
  overrides: ReadonlyMap<string, SavedProvisionDateOverride>;
  docType: DocumentTypeSelection;
  remembered: SearchVersionEditsMap;
}): Map<string, SearchVersionEdits> {
  const docIds = new Map(
    input.documents.map((doc) => [nameKey(baseFileName(doc.sourcePath)), doc.docId]),
  );
  const updates = new Map<string, SearchVersionEdits>();
  for (const { name, serverVersionId } of input.baseline) {
    const docId = docIds.get(nameKey(name));
    if (serverVersionId === undefined || docId === undefined) continue;
    const before = input.remembered.get(serverVersionId);
    const docType = input.docType === 'auto' ? before?.docType : input.docType;
    const dates: Record<string, RememberedProvisionDates> = Object.fromEntries(
      [...input.overrides].filter(([, entry]) => entry.docId === docId),
    );
    const hasDates = Object.keys(dates).length > 0;
    if (before === undefined && docType === undefined && !hasDates) continue;
    updates.set(serverVersionId, {
      ...(docType === undefined ? {} : { docType }),
      ...(hasDates ? { dates } : {}),
    });
  }
  return updates;
}

/** The baseline versions' notes without a document type: the user went back to 'auto'. */
export function withoutDocType(
  baseline: Baseline,
  remembered: SearchVersionEditsMap,
): Map<string, SearchVersionEdits> {
  const updates = new Map<string, SearchVersionEdits>();
  for (const { serverVersionId } of baseline) {
    const before = remembered.get(serverVersionId ?? '');
    if (serverVersionId === undefined || before?.docType === undefined) continue;
    updates.set(serverVersionId, before.dates ? { dates: before.dates } : {});
  }
  return updates;
}
