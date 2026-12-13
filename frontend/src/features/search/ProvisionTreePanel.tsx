import {
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
  type MouseEvent,
} from 'react';
import { Button, ErrorNotice, Icon } from '../../components/index.ts';
import type { AppError } from '../../lib/errors.ts';
import type {
  DocProvisionsResult,
  IndexedDocumentInfo,
  ProvisionDateEditRequest,
  ProvisionNodeInfo,
} from './api.ts';
import { provisionCopy, resultCopy } from './copy.ts';
import { baseFileName } from './formats.ts';
import {
  ancestorIdsOf,
  buildParentMap,
  collectExpandableIds,
  collectVersionTimestamps,
  flattenVisibleTree,
  formatProvisionHeading,
  formatProvisionPeriod,
  formatProvisionVersion,
  indexProvisionsById,
  isOpenEndedProvision,
  keyedReferences,
  resolveTreeKeyAction,
  validateProvisionDateDraft,
  type VisibleTreeRow,
} from './provisions.ts';
import styles from './ProvisionTreePanel.module.css';

export interface ProvisionDateFeedback {
  text: string;
  tone: 'ok' | 'warning' | 'error';
  seq: number;
}

export interface ProvisionTreePanelProps {
  provisionDocs: readonly IndexedDocumentInfo[];
  selectedDocId: string | null;
  onSelectDoc: (docId: string) => void;
  provisionData: DocProvisionsResult | null;
  loading: boolean;
  error: AppError | null;
  onRetryLoad: () => void;
  selectedProvisionId: string | null;
  onSelectProvision: (provisionId: string) => void;
  savingDates: boolean;
  isStale: boolean;
  dateFeedback: ProvisionDateFeedback | null;
  onSaveDates: (
    provisionId: string,
    patch: Pick<ProvisionDateEditRequest, 'start_date' | 'end_date'>,
    intent: 'save' | 'resetStart' | 'resetEnd',
  ) => void;
}

interface TreeListProps {
  rows: readonly VisibleTreeRow[];
  selectedId: string | null;
  focusedId: string | null;
  versionTimestamps: readonly number[];
  shouldFocusRef: { current: boolean };
  onFocusChange: (id: string) => void;
  onSelect: (id: string) => void;
  onToggleExpand: (id: string, expand?: boolean) => void;
}

function ProvisionTreeList({
  rows,
  selectedId,
  focusedId,
  versionTimestamps,
  shouldFocusRef,
  onFocusChange,
  onSelect,
  onToggleExpand,
}: Readonly<TreeListProps>) {
  const itemRefs = useRef<Map<string, HTMLLIElement>>(new Map());
  const multiVersion = versionTimestamps.length > 1;

  useEffect(() => {
    if (!shouldFocusRef.current || !focusedId) return;
    shouldFocusRef.current = false;
    const target = itemRefs.current.get(focusedId);
    if (target && typeof target.focus === 'function') {
      target.focus();
      target.scrollIntoView?.({ block: 'nearest' });
    }
  }, [focusedId, rows, shouldFocusRef]);

  const handleRowKeyDown = (event: KeyboardEvent<HTMLLIElement>, rowId: string) => {
    const action = resolveTreeKeyAction(event.key, rows, rowId);
    if (!action) return;
    event.preventDefault();
    if (action.type === 'focus') {
      shouldFocusRef.current = true;
      onFocusChange(action.id);
    } else if (action.type === 'expand') {
      shouldFocusRef.current = true;
      onToggleExpand(action.id, true);
    } else if (action.type === 'collapse') {
      shouldFocusRef.current = true;
      onToggleExpand(action.id, false);
    } else {
      onFocusChange(action.id);
      onSelect(action.id);
    }
  };

  const handleRowClick = (event: MouseEvent<HTMLLIElement>, row: VisibleTreeRow) => {
    const clickedToggle =
      row.hasChildren &&
      event.target instanceof Element &&
      event.target.closest('[data-tree-toggle="true"]') !== null;
    onFocusChange(row.node.provisionId);
    if (clickedToggle) {
      shouldFocusRef.current = true;
      onToggleExpand(row.node.provisionId);
      return;
    }
    onSelect(row.node.provisionId);
  };

  return (
    <ul role="tree" aria-label={provisionCopy.treeLabel} className={styles.treeList}>
      {rows.map((row) => {
        const { node, depth, posInSet, setSize, hasChildren, isExpanded } = row;
        const isSelected = node.provisionId === selectedId;
        const isFocused = node.provisionId === focusedId;
        const heading = formatProvisionHeading(node);
        const period = formatProvisionPeriod(node);
        const hasManualDate = node.startSource === 'user' || node.endSource === 'user';
        let caretChar = '';
        if (hasChildren) {
          caretChar = isExpanded ? '▾' : '▸';
        }

        return (
          <li
            key={node.provisionId}
            ref={(el) => {
              if (el) itemRefs.current.set(node.provisionId, el);
              else itemRefs.current.delete(node.provisionId);
            }}
            role="treeitem"
            aria-level={depth}
            aria-posinset={posInSet}
            aria-setsize={setSize}
            aria-expanded={hasChildren ? isExpanded : undefined}
            aria-selected={isSelected}
            tabIndex={isFocused ? 0 : -1}
            style={{ paddingLeft: `calc(var(--space-1) + ${(depth - 1) * 14}px)` }}
            onClick={(event) => handleRowClick(event, row)}
            onKeyDown={(event) => handleRowKeyDown(event, node.provisionId)}
            className={`${styles.treeItem} ${isSelected ? styles.treeItemSelected : ''}`}
          >
            {hasChildren ? (
              <span aria-hidden="true" data-tree-toggle="true" className={styles.caret}>
                {caretChar}
              </span>
            ) : (
              <span aria-hidden="true" className={styles.caretSpacer} />
            )}
            <span className={styles.treeContent}>
              <span className={styles.treeTopLine}>
                <span className={styles.treeTitle}>{heading}</span>
                {node.needsReview ? (
                  <span className={styles.badgeReview}>{provisionCopy.badgeReview}</span>
                ) : null}
                {hasManualDate ? (
                  <span className={styles.badgeUser}>{provisionCopy.badgeUser}</span>
                ) : null}
              </span>
              <span className={`${styles.treePeriod} tabular-nums`}>
                {period}
                {multiVersion
                  ? ` · ${formatProvisionVersion(node.versionInsertDateMs, versionTimestamps)}`
                  : ''}
              </span>
            </span>
          </li>
        );
      })}
    </ul>
  );
}

function ProvisionReferences({
  provision,
  byId,
  onJump,
}: Readonly<{
  provision: ProvisionNodeInfo;
  byId: ReadonlyMap<string, ProvisionNodeInfo>;
  onJump: (targetId: string) => void;
}>) {
  if (provision.references.length === 0) return null;
  const items = keyedReferences(provision.references);

  return (
    <section className={styles.sectionBlock}>
      <h4 className={styles.subHeading}>{provisionCopy.references.heading}</h4>
      <ul className={styles.refList}>
        {items.map(({ key, ref }) => {
          const targetId = ref.targetId;
          const targetNode = targetId ? byId.get(targetId) : undefined;
          const label = ref.rawText || ref.targetLabel;
          if (targetId && targetNode && !ref.externalLaw) {
            return (
              <li key={key} className={styles.refItem}>
                <Button
                  variant="quiet"
                  onPress={() => onJump(targetId)}
                  aria-label={provisionCopy.references.jumpLabel(label)}
                  className={styles.refBtn}
                >
                  {label}
                </Button>
              </li>
            );
          }
          const externalDisplay =
            ref.externalLaw && !label.includes(ref.externalLaw)
              ? `${ref.externalLaw} ${label}`
              : label;
          return (
            <li key={key} className={styles.refItem}>
              <span className={styles.refExternalText}>{externalDisplay}</span>
              {ref.externalLaw ? (
                <span className={styles.badgeExternal}>{provisionCopy.references.externalBadge}</span>
              ) : null}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function feedbackClassFor(tone: ProvisionDateFeedback['tone']): string {
  if (tone === 'warning') return styles.feedbackWarn;
  if (tone === 'error') return styles.feedbackErr;
  return styles.feedbackOk;
}

function ProvisionDateEditor({
  provision,
  saving,
  isStale,
  feedback,
  onSaveDates,
}: Readonly<{
  provision: ProvisionNodeInfo;
  saving: boolean;
  isStale: boolean;
  feedback: ProvisionDateFeedback | null;
  onSaveDates: ProvisionTreePanelProps['onSaveDates'];
}>) {
  const startId = useId();
  const endId = useId();
  const startErrId = useId();
  const endErrId = useId();
  const openEnded = isOpenEndedProvision(provision);
  const initialEndInput = openEnded ? '' : provision.effectiveEndDate;

  const [startInput, setStartInput] = useState(provision.effectiveStartDate);
  const [endInput, setEndInput] = useState(initialEndInput);
  const [startError, setStartError] = useState<string | null>(null);
  const [endError, setEndError] = useState<string | null>(null);

  useEffect(() => {
    setStartInput(provision.effectiveStartDate);
    setEndInput(isOpenEndedProvision(provision) ? '' : provision.effectiveEndDate);
    setStartError(null);
    setEndError(null);
  }, [
    provision.provisionId,
    provision.effectiveStartDate,
    provision.effectiveEndDate,
    provision.startSource,
    provision.endSource,
  ]);

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (saving || isStale) return;
    const validation = validateProvisionDateDraft({ startInput, endInput }, provision);
    setStartError(validation.startError);
    setEndError(validation.endError);
    if (validation.startError || validation.endError || !validation.hasChanges) return;
    onSaveDates(provision.provisionId, validation.patch, 'save');
  };

  const disabled = saving || isStale;

  return (
    <section className={styles.sectionBlock}>
      <h4 className={styles.subHeading}>{provisionCopy.dates.heading}</h4>
      <form onSubmit={handleSubmit} className={styles.dateForm} noValidate>
        <div className={styles.dateField}>
          <div className={styles.dateLabelRow}>
            <label htmlFor={startId} className={styles.fieldLabel}>
              {provisionCopy.dates.startLabel}
            </label>
            <span
              className={
                provision.startSource === 'user' ? styles.badgeUser : styles.badgeSource
              }
            >
              {provisionCopy.sources.start[provision.startSource]}
            </span>
          </div>
          <div className={styles.dateInputRow}>
            <input
              id={startId}
              type="text"
              inputMode="numeric"
              value={startInput}
              disabled={disabled}
              placeholder={provisionCopy.dates.startPlaceholder}
              aria-invalid={startError ? 'true' : undefined}
              aria-describedby={startError ? startErrId : undefined}
              onChange={(event) => {
                setStartInput(event.target.value);
                if (startError) setStartError(null);
              }}
              className={styles.dateInput}
            />
            {provision.startSource === 'user' ? (
              <Button
                variant="secondary"
                isDisabled={disabled}
                aria-label={provisionCopy.dates.resetStartLabel}
                onPress={() => onSaveDates(provision.provisionId, { start_date: null }, 'resetStart')}
                className={styles.resetBtn}
              >
                {provisionCopy.dates.resetButton}
              </Button>
            ) : null}
          </div>
          {startError ? (
            <p id={startErrId} role="alert" className={styles.fieldError}>
              {startError}
            </p>
          ) : null}
        </div>

        <div className={styles.dateField}>
          <div className={styles.dateLabelRow}>
            <label htmlFor={endId} className={styles.fieldLabel}>
              {provisionCopy.dates.endLabel}
            </label>
            <span
              className={provision.endSource === 'user' ? styles.badgeUser : styles.badgeSource}
            >
              {provisionCopy.sources.end[provision.endSource]}
            </span>
          </div>
          <div className={styles.dateInputRow}>
            <input
              id={endId}
              type="text"
              inputMode="numeric"
              value={endInput}
              disabled={disabled}
              placeholder={provisionCopy.dates.endPlaceholder}
              aria-invalid={endError ? 'true' : undefined}
              aria-describedby={endError ? endErrId : undefined}
              onChange={(event) => {
                setEndInput(event.target.value);
                if (endError) setEndError(null);
              }}
              className={styles.dateInput}
            />
            {provision.endSource === 'user' ? (
              <Button
                variant="secondary"
                isDisabled={disabled}
                aria-label={provisionCopy.dates.resetEndLabel}
                onPress={() => onSaveDates(provision.provisionId, { end_date: null }, 'resetEnd')}
                className={styles.resetBtn}
              >
                {provisionCopy.dates.resetButton}
              </Button>
            ) : null}
          </div>
          {endError ? (
            <p id={endErrId} role="alert" className={styles.fieldError}>
              {endError}
            </p>
          ) : null}
        </div>

        <div className={styles.dateActions}>
          <Button type="submit" variant="primary" isDisabled={disabled}>
            {saving ? provisionCopy.dates.saving : provisionCopy.dates.saveButton}
          </Button>
        </div>

        <output className={`${styles.feedback} ${feedback ? feedbackClassFor(feedback.tone) : ''}`}>
          {feedback ? <span>{feedback.text}</span> : null}
        </output>
      </form>
    </section>
  );
}

/**
 * Interactive provision tree view and effective-date editor rendered under the
 * `조항 트리` sub-tab when at least one indexed document has `docType === 'provision'`.
 */
export function ProvisionTreePanel({
  provisionDocs,
  selectedDocId,
  onSelectDoc,
  provisionData,
  loading,
  error,
  onRetryLoad,
  selectedProvisionId,
  onSelectProvision,
  savingDates,
  isStale,
  dateFeedback,
  onSaveDates,
}: Readonly<ProvisionTreePanelProps>) {
  const docSelectId = useId();
  const activeDoc =
    provisionDocs.find((doc) => doc.docId === selectedDocId) ?? provisionDocs[0] ?? null;

  const [expandedIds, setExpandedIds] = useState<Set<string>>(() => new Set());
  const [focusedId, setFocusedId] = useState<string | null>(null);
  const [jumpNotice, setJumpNotice] = useState<string | null>(null);
  const loadedDocIdRef = useRef<string | null>(null);
  const shouldFocusTreeRef = useRef(false);

  const treeNodes = provisionData?.tree ?? [];
  const flatNodes = provisionData?.provisions ?? [];

  useEffect(() => {
    if (!provisionData) {
      loadedDocIdRef.current = null;
      return;
    }
    if (loadedDocIdRef.current !== provisionData.docId) {
      loadedDocIdRef.current = provisionData.docId;
      setExpandedIds(collectExpandableIds(provisionData.tree));
      setFocusedId(provisionData.tree[0]?.provisionId ?? provisionData.provisions[0]?.provisionId ?? null);
      setJumpNotice(null);
    }
  }, [provisionData]);

  const byId = useMemo(() => indexProvisionsById(treeNodes, flatNodes), [treeNodes, flatNodes]);
  const parentMap = useMemo(() => buildParentMap(treeNodes), [treeNodes]);
  const versionTimestamps = useMemo(() => collectVersionTimestamps(flatNodes), [flatNodes]);
  const visibleRows = useMemo(
    () => flattenVisibleTree(treeNodes, expandedIds),
    [treeNodes, expandedIds],
  );

  const effectiveSelectedId =
    selectedProvisionId && byId.has(selectedProvisionId)
      ? selectedProvisionId
      : (visibleRows[0]?.node.provisionId ?? flatNodes[0]?.provisionId ?? null);
  const selectedProvision = effectiveSelectedId ? (byId.get(effectiveSelectedId) ?? null) : null;
  const effectiveFocusedId =
    focusedId && visibleRows.some((row) => row.node.provisionId === focusedId)
      ? focusedId
      : (visibleRows[0]?.node.provisionId ?? null);

  const handleToggleExpand = (id: string, forceExpand?: boolean) => {
    setExpandedIds((prev) => {
      const next = new Set(prev);
      const shouldOpen = forceExpand ?? !prev.has(id);
      if (shouldOpen) next.add(id);
      else next.delete(id);
      return next;
    });
  };

  const handleJumpToProvision = (targetId: string) => {
    const targetNode = byId.get(targetId);
    if (!targetNode) return;
    const ancestors = ancestorIdsOf(targetId, parentMap);
    if (ancestors.length > 0) {
      setExpandedIds((prev) => {
        const next = new Set(prev);
        for (const ancestorId of ancestors) next.add(ancestorId);
        return next;
      });
    }
    shouldFocusTreeRef.current = true;
    setFocusedId(targetId);
    onSelectProvision(targetId);
    setJumpNotice(provisionCopy.references.jumpedAnnouncement(formatProvisionHeading(targetNode)));
  };

  const renderTreeBody = () => {
    if (loading && !provisionData) {
      return (
        <p className={styles.waiting}>
          <Icon name="spinner" />
          <span>{provisionCopy.loading}</span>
        </p>
      );
    }
    if (error && !provisionData) {
      return (
        <ErrorNotice
          error={error}
          actions={<Button onPress={onRetryLoad}>{resultCopy.retryPrepare}</Button>}
        />
      );
    }
    if (!provisionData || flatNodes.length === 0) {
      return (
        <div className={styles.emptyBox}>
          <p className={styles.emptyTitle}>{provisionCopy.emptyTitle}</p>
          <p className={styles.emptyBody}>{provisionCopy.emptyBody}</p>
        </div>
      );
    }
    return (
      <div className={styles.split}>
        <div className={styles.treeWrap}>
          <h3 className={styles.subHeading}>{provisionCopy.treeHeading}</h3>
          <ProvisionTreeList
            rows={visibleRows}
            selectedId={effectiveSelectedId}
            focusedId={effectiveFocusedId}
            versionTimestamps={versionTimestamps}
            shouldFocusRef={shouldFocusTreeRef}
            onFocusChange={setFocusedId}
            onSelect={(id) => {
              setJumpNotice(null);
              onSelectProvision(id);
            }}
            onToggleExpand={handleToggleExpand}
          />
        </div>

        <div className={styles.detailWrap}>
          {selectedProvision ? (
            <div className={styles.detailCard}>
              <div className={styles.detailHeader}>
                {selectedProvision.categoryPath.length > 0 ? (
                  <p className={styles.categoryPath}>
                    {selectedProvision.categoryPath.join(' › ')}
                  </p>
                ) : null}
                <div className={styles.detailTitleRow}>
                  <h3 className={styles.detailHeading}>
                    {formatProvisionHeading(selectedProvision)}
                  </h3>
                  {selectedProvision.needsReview ? (
                    <span className={styles.badgeReview}>{provisionCopy.badgeReview}</span>
                  ) : null}
                </div>
                <p className={`${styles.detailMeta} tabular-nums`}>
                  {formatProvisionPeriod(selectedProvision)}
                  {selectedProvision.versionInsertDateMs > 0
                    ? ` · ${provisionCopy.versions.label}: ${formatProvisionVersion(
                        selectedProvision.versionInsertDateMs,
                        versionTimestamps,
                      )}`
                    : ''}
                </p>
              </div>

              {selectedProvision.text ? (
                <pre className={styles.provisionBody}>{selectedProvision.text}</pre>
              ) : null}

              <ProvisionReferences
                provision={selectedProvision}
                byId={byId}
                onJump={handleJumpToProvision}
              />

              <ProvisionDateEditor
                provision={selectedProvision}
                saving={savingDates}
                isStale={isStale}
                feedback={dateFeedback}
                onSaveDates={onSaveDates}
              />
            </div>
          ) : (
            <p className={styles.emptyBody}>{provisionCopy.pickHint}</p>
          )}
        </div>
      </div>
    );
  };

  return (
    <div className={styles.root}>
      {provisionDocs.length > 1 || versionTimestamps.length > 1 ? (
        <div className={styles.docBar}>
          {provisionDocs.length > 1 && activeDoc ? (
            <div className={styles.docSelectGroup}>
              <label htmlFor={docSelectId} className={styles.fieldLabel}>
                {provisionCopy.docSelectLabel}
              </label>
              <select
                id={docSelectId}
                value={activeDoc.docId}
                onChange={(event) => onSelectDoc(event.target.value)}
                className={styles.select}
              >
                {provisionDocs.map((doc) => (
                  <option key={doc.docId} value={doc.docId}>
                    {baseFileName(doc.sourcePath) || doc.title || doc.docId}
                  </option>
                ))}
              </select>
            </div>
          ) : null}
          {versionTimestamps.length > 1 ? (
            <span className={`${styles.versionCount} tabular-nums`}>
              {provisionCopy.versions.summary(versionTimestamps.length)}
            </span>
          ) : null}
        </div>
      ) : null}

      <output className={styles.liveAnnouncement}>{jumpNotice ?? ''}</output>

      {error && provisionData ? <ErrorNotice error={error} /> : null}

      {renderTreeBody()}
    </div>
  );
}
