import { useEffect, useId, useRef, useState, type Key, type ReactNode, type Ref } from 'react';
import { FileTrigger, Tab, TabList, TabPanel, Tabs } from 'react-aria-components';
import {
  Button,
  DataTable,
  Details,
  ErrorNotice,
  HandoffButtons,
  Icon,
  MarkdownView,
  UploadNotices,
} from '../../components/index.ts';
import type { AppError } from '../../lib/errors.ts';
import type { HandoffOffer, HandoffSource } from '../../lib/tabFormats.ts';
import {
  formatDatabaseWarning,
  formatPlainDatabaseNote,
  maskingCopy,
  maskingKeyCopy,
  physicalTypeLabel,
  purposeCopy,
  resultCopy,
  targetColumnProblemText,
} from './copy.ts';
import {
  classifyTableMappings,
  countActiveOverrides,
  findDuplicateTargetColumns,
  getOverrideDraft,
  targetColumnProblem,
  type ColumnOverrideDraft,
} from './overrides.ts';
import {
  buildTableDisplayNameMap,
  extractPiiColumns,
  hasHashMaskingSelection,
  keyColumnsByTable,
  maskingResolver,
  protectedTextSources,
  splitLinksBySave,
  type KeyColumnKind,
} from './pii.ts';
import type {
  AnalyzeResult,
  DbEngine,
  ForeignKeyInfo,
  LoadDbResult,
  MaskingPolicy,
  Purpose,
} from './api.ts';
import { formatKindLabel } from './formats.ts';
import styles from './ResultPanel.module.css';

export type ResultTabId = 'schema' | 'relations' | 'plan' | 'saved';

export type DbDownloadState = 'idle' | 'downloading' | 'downloaded' | 'missing' | 'failed';

export interface FocusColumnRequest {
  table: string;
  sourceColumn: string;
  seq: number;
}

export interface ResultPanelProps {
  headingRef: Ref<HTMLHeadingElement>;
  phase: 'idle' | 'analyzing' | 'revalidating' | 'ready' | 'error';
  isStale?: boolean;
  analysis: AnalyzeResult | null;
  selectedTable: string | null;
  purpose: Purpose;
  error: AppError | null;
  noticeError: AppError | null;
  onDismissNotice: () => void;
  skippedFilesNotice: AppError | null;
  onDismissSkippedNotice: () => void;
  hasFiles: boolean;
  handoffOffers?: readonly HandoffOffer[];
  handoffSource?: HandoffSource | null;
  onHandoff?: (offer: HandoffOffer) => void;
  onPickOther: (files: File[]) => void;
  onRetryAnalyze: () => void;
  overrides: Readonly<Record<string, ColumnOverrideDraft>>;
  onUpdateColumnName: (table: string, sourceColumn: string, targetColumn: string) => void;
  onCommitColumnName: () => void;
  onToggleUnique: (table: string, sourceColumn: string, unique: boolean) => void;
  onChangeMasking: (table: string, sourceColumn: string, masking: MaskingPolicy) => void;
  onResetOverrides: () => void;
  focusColumnRequest?: FocusColumnRequest | null;
  activeTab: ResultTabId;
  onTabChange: (tab: ResultTabId) => void;
  loadOutcome: LoadDbResult | null;
  savedUnmaskedCount: number;
  /** The PII columns a save left with their original values, by table. */
  savedUnmaskedGroups?: ReadonlyArray<{ table: string; displayName: string; columns: string[] }>;
  onMaskAndResave: () => void;
  dbEngine: DbEngine;
  canSave?: boolean;
  savingDb?: boolean;
  downloadState: DbDownloadState;
  downloadedFilename: string | null;
  onRedownloadDb: (outcome: LoadDbResult) => void;
  redownloadingDb: boolean;
  maskingKeyAvailable: boolean;
  backingUpKey: boolean;
  keyBackupFeedback: { text: string; ok: boolean } | null;
  onBackupKey: () => void;
}

const MASKING_OPTIONS: readonly MaskingPolicy[] = ['none', 'mask', 'hash'];

function formatLocalTime(iso: string): string {
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso || '방금 전';
  return parsed.toLocaleString('ko-KR');
}

/** The value-kind label of a schema row: a made-up integer, or the mapped column type. */
function valueKindLabel(kind: string, typeCast: Parameters<typeof physicalTypeLabel>[0]): string {
  if (kind === 'surrogate') return '정수';
  return physicalTypeLabel(typeCast, 'free_text');
}

/** The PII badge on an editable column: warning while visible, lock once masked. */
function PiiBadge({ masked }: Readonly<{ masked: boolean }>) {
  if (masked) {
    return (
      <span className={styles.badgePiiSafe}>
        <Icon name="lock" />
        {resultCopy.badges.piiProtected}
      </span>
    );
  }
  return (
    <span className={styles.badgePiiWarn}>
      <Icon name="warning" />
      {resultCopy.badges.piiUnmasked}
    </span>
  );
}

interface LinkCardProps {
  link: ForeignKeyInfo;
  labelOf: (rawTable: string) => string;
  meta: string;
}

/** One link between two tables, with what the analysis or the save says about it. */
function LinkCard({ link, labelOf, meta }: Readonly<LinkCardProps>) {
  return (
    <li className={styles.listCard}>
      <span className={styles.listCardTitle}>
        {resultCopy.relations.fkCard(
          labelOf(link.childTable),
          link.childColumns,
          labelOf(link.parentTable),
          link.parentColumns,
          link.cardinality,
        )}
      </span>
      <span className={`${styles.listCardMeta} tabular-nums`}>{meta}</span>
    </li>
  );
}

type SavedIconName = 'error' | 'warning' | 'check';

/** Failed first, then any warning tone; otherwise the plain check. */
function savedIconName(isFailed: boolean, isWarning: boolean): SavedIconName {
  if (isFailed) return 'error';
  return isWarning ? 'warning' : 'check';
}

function savedIconClass(isFailed: boolean, isWarnTone: boolean): string {
  if (isFailed) return styles.errorIcon;
  if (isWarnTone) return styles.warningIcon;
  return styles.doneIcon;
}

/** Headline of the save result: failed, saved but some PII is still visible, or saved. */
function savedTitle(isFailed: boolean, isUnmaskedWarn: boolean, unmaskedCount: number): string {
  if (isFailed) return resultCopy.saved.failedTitle;
  if (isUnmaskedWarn) return resultCopy.saved.unmaskedHeading(unmaskedCount);
  return resultCopy.saved.heading;
}

/** Body of the save result, matching the headline. */
function savedBody(
  isFailed: boolean,
  isUnmaskedWarn: boolean,
  result: { totalRowsLoaded: number; totalRowsRead: number; totalRowsQuarantined: number },
): string {
  if (isFailed) return resultCopy.saved.failedBody;
  if (isUnmaskedWarn) return resultCopy.saved.unmaskedBody;
  return resultCopy.saved.summary(result.totalRowsLoaded, result.totalRowsRead, result.totalRowsQuarantined);
}

function savedDownloadStatus(
  downloadState: DbDownloadState,
  downloadFilename: string,
): ReactNode {
  if (downloadState === 'downloading') {
    return (
      <output className={styles.downloadStatus}>
        <Icon name="spinner" />
        <span>{resultCopy.saved.downloadingNotice}</span>
      </output>
    );
  }
  if (downloadState === 'downloaded') {
    return (
      <output className={styles.downloadStatus}>
        <Icon name="check" className={styles.doneIcon} />
        <span>{resultCopy.saved.downloadedNotice(downloadFilename)}</span>
      </output>
    );
  }
  if (downloadState === 'missing') {
    return (
      <output className={styles.downloadStatus}>
        <Icon name="warning" className={styles.warningIcon} />
        <span>{resultCopy.saved.downloadMissingNotice}</span>
      </output>
    );
  }
  if (downloadState === 'failed') {
    return (
      <output className={styles.downloadStatus}>
        <Icon name="warning" className={styles.warningIcon} />
        <span>{resultCopy.saved.downloadRetryNotice}</span>
      </output>
    );
  }
  return null;
}

/** The DB file kind shown next to the saved file's time and name. */
function savedEngineLabel(loadEngine: DbEngine | undefined, dbEngine: DbEngine): string {
  return (loadEngine || dbEngine) === 'duckdb' ? 'DuckDB (.duckdb)' : 'SQLite (.sqlite)';
}

/**
 * Center column (`결과`) for the DB tab:
 * - Loading & error states (with non-blocking dismissible notice on existing analysis)
 * - Inline editable schema table (`표 구조`): editable rows are keyed by table +
 *   `sourceColumn` to preserve input focus across revalidation, while read-only
 *   surrogate & decomposed string-slot rows are keyed by table + `targetColumn`
 * - Relations (`표 연결`), save order + folded SQL/report (`저장 순서·정리`), and save summary (`저장 결과`)
 */
interface MaskCellProps {
  column: string;
  masking: MaskingPolicy;
  keyKind: KeyColumnKind | null;
  /** Whether a key column says why it cannot be partly masked. */
  showKeyHint: boolean;
  /** The protected columns whose values are inside this text. */
  textSources: readonly string[];
  /** The text has no choice of its own, so it changes together with `textSources`. */
  followsSources: boolean;
  hintId: string;
  isDisabled: boolean;
  onChange: (policy: MaskingPolicy) => void;
}

function MaskCell({
  column,
  masking,
  keyKind,
  showKeyHint,
  textSources,
  followsSources,
  hintId,
  isDisabled,
  onChange,
}: MaskCellProps) {
  const carriesProtected = textSources.length > 0;
  let hint = keyKind !== null && showKeyHint ? resultCopy.keyMaskingHint(keyKind) : null;
  if (carriesProtected) hint = resultCopy.textFollowHint(textSources);
  return (
    <div className={styles.maskCell}>
      <select
        value={followsSources ? 'none' : masking}
        disabled={isDisabled}
        aria-label={resultCopy.maskingInputLabel(column)}
        aria-describedby={hint ? hintId : undefined}
        onChange={(e) => onChange(e.target.value as MaskingPolicy)}
        className={styles.maskSelect}
      >
        {MASKING_OPTIONS.map((policy) => {
          // The server cannot mask part of a key, so that choice is closed.
          const closed = policy === 'mask' && keyKind !== null;
          let label: string = maskingCopy[policy].label;
          if (closed) label = resultCopy.keyMaskOptionLabel;
          else if (policy === 'none' && carriesProtected) label = resultCopy.textFollowOptionLabel;
          return (
            <option key={policy} value={policy} disabled={closed}>
              {label}
            </option>
          );
        })}
      </select>
      {hint ? (
        <span id={hintId} className={styles.maskHint}>
          {hint}
        </span>
      ) : null}
    </div>
  );
}

export function ResultPanel({
  headingRef,
  phase,
  isStale = false,
  analysis,
  selectedTable,
  purpose,
  error,
  noticeError,
  onDismissNotice,
  skippedFilesNotice,
  onDismissSkippedNotice,
  hasFiles,
  handoffOffers = [],
  handoffSource = null,
  onHandoff,
  onPickOther,
  onRetryAnalyze,
  overrides,
  onUpdateColumnName,
  onCommitColumnName,
  onToggleUnique,
  onChangeMasking,
  onResetOverrides,
  focusColumnRequest = null,
  activeTab,
  onTabChange,
  loadOutcome,
  savedUnmaskedCount,
  savedUnmaskedGroups = [],
  onMaskAndResave,
  dbEngine,
  canSave = true,
  savingDb = false,
  downloadState,
  downloadedFilename,
  onRedownloadDb,
  redownloadingDb,
  maskingKeyAvailable,
  backingUpKey,
  keyBackupFeedback,
  onBackupKey,
}: Readonly<ResultPanelProps>) {
  const [ddlMessage, setDdlMessage] = useState<string | null>(null);
  const ddlTimer = useRef<number | undefined>(undefined);
  const columnInputRefs = useRef(new Map<string, HTMLInputElement>());
  const lastHandledFocusSeq = useRef(0);
  const nameHintBaseId = useId();

  useEffect(() => () => window.clearTimeout(ddlTimer.current), []);

  const currentTable =
    analysis?.tables.find((t) => t.source.tableName === selectedTable) ?? analysis?.tables[0] ?? null;
  const currentPlan =
    (currentTable
      ? analysis?.loadPlan.tablePlans.find((tp) => tp.sourceTable === currentTable.source.tableName)
      : undefined) ?? null;

  const effectiveTab: ResultTabId =
    activeTab === 'saved' && !loadOutcome ? 'schema' : activeTab;

  useEffect(() => {
    if (!focusColumnRequest || !currentTable || effectiveTab !== 'schema') return;
    if (focusColumnRequest.seq === lastHandledFocusSeq.current) return;
    if (currentTable.source.tableName !== focusColumnRequest.table) return;
    const targetInput = columnInputRefs.current.get(
      `${focusColumnRequest.table}\0${focusColumnRequest.sourceColumn}`,
    );
    if (!targetInput) return;
    lastHandledFocusSeq.current = focusColumnRequest.seq;
    targetInput.scrollIntoView({ block: 'center', behavior: 'auto' });
    targetInput.focus();
  }, [focusColumnRequest, currentTable, effectiveTab]);

  if (error && !analysis) {
    const showErrorHandoff = handoffSource === 'error' && handoffOffers.length > 0 && Boolean(onHandoff);
    return (
      <div className={styles.root}>
        <header className={styles.header}>
          <h2 ref={headingRef} tabIndex={-1} className={styles.title}>
            {error.kind === 'unsupportedFile' ? resultCopy.unsupportedTitle : resultCopy.errorTitle}
          </h2>
        </header>
        <UploadNotices
          skippedFilesNotice={skippedFilesNotice}
          onDismissSkippedNotice={onDismissSkippedNotice}
          handoffOffers={handoffOffers}
          handoffSource={handoffSource === 'skipped' ? 'skipped' : null}
          onHandoff={onHandoff}
          onPickOther={onPickOther}
          pickOtherLabel={resultCopy.pickOtherFiles}
          dismissLabel={resultCopy.dismissNotice}
        />
        <ErrorNotice
          error={error}
          actions={
            <>
              {showErrorHandoff && onHandoff ? (
                <HandoffButtons offers={handoffOffers} onHandoff={onHandoff} />
              ) : null}
              <FileTrigger
                allowsMultiple
                onSelect={(list) => {
                  const files = list ? Array.from(list) : [];
                  if (files.length > 0) onPickOther(files);
                }}
              >
                <Button variant={showErrorHandoff ? 'secondary' : 'primary'}>
                  {resultCopy.pickOtherFiles}
                </Button>
              </FileTrigger>
              {hasFiles ? <Button onPress={onRetryAnalyze}>{resultCopy.retryAnalyze}</Button> : null}
            </>
          }
        />
      </div>
    );
  }

  if (!analysis || !currentTable) {
    return (
      <div className={styles.root}>
        <header className={styles.header}>
          <h2 ref={headingRef} tabIndex={-1} className={styles.title}>
            {resultCopy.loadingTitle}
          </h2>
        </header>
        <p className={styles.waiting}>
          <Icon name="spinner" />
          <span>{resultCopy.loadingBody}</span>
        </p>
      </div>
    );
  }

  const pkInfo = analysis.relations.primaryKeys[currentTable.source.tableName];
  const pkColumns = new Set(currentPlan?.primaryKey ?? pkInfo?.columns ?? []);
  const confirmedUnique = new Set(currentPlan?.confirmedUniqueColumns ?? []);
  const profileMap = new Map(currentTable.profiles.map((p) => [p.column, p]));
  const classMap = new Map(currentTable.classifications.map((c) => [c.column, c]));
  const displayNameMap = buildTableDisplayNameMap(analysis);
  const labelOf = (raw: string) => displayNameMap.get(raw) ?? raw;
  const allPii = extractPiiColumns(analysis, overrides);
  const tableKeys = keyColumnsByTable(analysis).get(currentTable.source.tableName);
  const unmaskedTotalCount = allPii.filter((item) => item.effectiveMasking === 'none').length;
  const piiMap = new Map(
    allPii
      .filter((item) => item.table === currentTable.source.tableName)
      .map((item) => [item.sourceColumn, item]),
  );
  const classifiedRows = classifyTableMappings(currentPlan?.columnMappings ?? []);
  const duplicateCols = findDuplicateTargetColumns(overrides, analysis, currentTable.source.tableName);
  const hasHashSelected = hasHashMaskingSelection(analysis, overrides);
  const resolveMasking = maskingResolver(analysis, overrides);
  const editedTableCount = new Set(
    Object.entries(overrides)
      .filter(
        ([, draft]) =>
          (draft.targetColumn !== undefined && draft.targetColumn.trim() !== '') ||
          draft.unique !== undefined ||
          draft.masking !== undefined,
      )
      .map(([k]) => k.slice(0, Math.max(0, k.indexOf('\0'))))
      .filter(Boolean),
  ).size;

  const combinedDdl = [
    analysis.loadPlan.ddlSql,
    analysis.loadPlan.indexDdlSql,
    analysis.loadPlan.commentDdlSql,
  ]
    .filter((s) => s.trim() !== '')
    .join('\n\n');

  const copyDdl = async () => {
    window.clearTimeout(ddlTimer.current);
    setDdlMessage(null);
    try {
      if (!navigator.clipboard) throw new Error('clipboard unavailable');
      await navigator.clipboard.writeText(combinedDdl);
      setDdlMessage(resultCopy.plan.copiedDdl);
    } catch {
      setDdlMessage(resultCopy.plan.copyDdlFailed);
    }
    ddlTimer.current = window.setTimeout(() => setDdlMessage(null), 5000);
  };

  const activeOverrideCount = countActiveOverrides(
    overrides,
    analysis,
    currentTable.source.tableName,
  );
  const links = splitLinksBySave(analysis, resolveMasking);
  const pkEntries = Object.values(analysis.relations.primaryKeys);

  return (
    <div className={styles.root}>
      <header className={styles.header}>
        <div className={styles.titleRow}>
          <h2 ref={headingRef} tabIndex={-1} className={styles.title}>
            {currentTable.source.displayName}
          </h2>
          {activeOverrideCount > 0 ? (
            <Button
              variant="quiet"
              isDisabled={savingDb}
              onPress={onResetOverrides}
              className={styles.resetBtn}
            >
              {editedTableCount > 1 ? resultCopy.resetOverridesSingle : resultCopy.resetOverrides}
            </Button>
          ) : null}
        </div>
        <p className={`${styles.meta} tabular-nums`}>
          {resultCopy.tableSummary(
            formatKindLabel(currentTable.source.sourceKind),
            currentTable.source.rowCount,
            currentTable.source.columnCount,
            currentTable.source.sheetName,
          )}
        </p>
      </header>

      <UploadNotices
        skippedFilesNotice={skippedFilesNotice}
        onDismissSkippedNotice={onDismissSkippedNotice}
        noticeError={noticeError}
        onDismissNotice={onDismissNotice}
        handoffOffers={handoffOffers}
        handoffSource={handoffSource}
        onHandoff={onHandoff}
        onPickOther={onPickOther}
        pickOtherLabel={resultCopy.pickOtherFiles}
        dismissLabel={resultCopy.dismissNotice}
      />

      <output className={styles.revalidating}>
        {!isStale && phase === 'revalidating' ? (
          <>
            <Icon name="spinner" />
            <span>{resultCopy.revalidatingNotice}</span>
          </>
        ) : null}
      </output>

      <Tabs
        selectedKey={effectiveTab}
        onSelectionChange={(key: Key) => onTabChange(String(key) as ResultTabId)}
        className={styles.tabs}
      >
        <TabList aria-label={resultCopy.tabs.listLabel} className={styles.tabList}>
          <Tab id="schema" className={styles.tab}>
            {resultCopy.tabs.schema}
          </Tab>
          <Tab id="relations" className={styles.tab}>
            {resultCopy.tabs.relations(links.kept.length)}
          </Tab>
          <Tab id="plan" className={styles.tab}>
            {resultCopy.tabs.plan}
          </Tab>
          {loadOutcome ? (
            <Tab id="saved" className={styles.tab}>
              {resultCopy.tabs.saved}
            </Tab>
          ) : null}
        </TabList>

        <TabPanel id="schema" className={styles.panel}>
          {purpose === 'archive' && unmaskedTotalCount > 0 ? (
            <p className={styles.archiveActiveBanner}>
              <Icon name="warning" className={styles.warningIcon} />
              <span>{purposeCopy.archiveActiveBanner(unmaskedTotalCount)}</span>
            </p>
          ) : null}

          {duplicateCols.length > 0 ? (
            <p role="alert" className={styles.archiveActiveBanner}>
              <Icon name="warning" className={styles.warningIcon} />
              <span>{resultCopy.duplicateNamesWarning(duplicateCols)}</span>
            </p>
          ) : null}

          {hasHashSelected ? (
            <div className={styles.hashKeyNotice}>
              <Icon name="lock" className={styles.hashKeyIcon} />
              <div className={styles.saveText}>
                <p className={styles.saveTitle}>{maskingKeyCopy.hashSelectedTitle}</p>
                <p>{maskingKeyCopy.hashSelectedBody}</p>
                <p className={styles.listCardMeta}>{maskingKeyCopy.hashSelectedSaveTip}</p>
                {keyBackupFeedback ? (
                  <output className={styles.listCardMeta}>
                    {keyBackupFeedback.text}
                  </output>
                ) : null}
              </div>
              {maskingKeyAvailable ? (
                <Button isPending={backingUpKey} isDisabled={savingDb || backingUpKey} onPress={onBackupKey}>
                  {backingUpKey ? maskingKeyCopy.backingUpButton : maskingKeyCopy.backupButton}
                </Button>
              ) : null}
            </div>
          ) : null}

          <section
            className={styles.tableScroll}
            aria-label={resultCopy.schemaScrollRegion(currentTable.source.displayName)}
            tabIndex={0}
          >
            <table className={styles.schemaTable}>
              <thead>
                <tr>
                  <th scope="col">{resultCopy.schemaColumns.sourceColumn}</th>
                  <th scope="col">{resultCopy.schemaColumns.targetColumn}</th>
                  <th scope="col">{resultCopy.schemaColumns.valueKind}</th>
                  <th scope="col">{resultCopy.schemaColumns.unique}</th>
                  <th scope="col">{resultCopy.schemaColumns.masking}</th>
                </tr>
              </thead>
              <tbody>
                {classifiedRows.map(({ mapping, kind }, idx) => {
                  const col = mapping.sourceColumn;
                  const targetCol = mapping.targetColumn;
                  const isPk = pkColumns.has(targetCol);
                  const isConfirmedUnique = confirmedUnique.has(targetCol);

                  if (kind === 'surrogate' || kind === 'decomposed') {
                    const isSurrogate = kind === 'surrogate';
                    const displaySource = isSurrogate
                      ? resultCopy.surrogateSourceLabel
                      : resultCopy.decomposedSourceLabel(col);
                    const readOnlyNote = isSurrogate
                      ? resultCopy.readOnlySurrogateNote
                      : resultCopy.readOnlyDecomposedNote;

                    return (
                      <tr key={`ro:${currentTable.source.tableName}:${targetCol}`}>
                        <td>
                          <div className={styles.colCell}>
                            <span className={styles.sourceColName}>{displaySource}</span>
                            {isPk ? (
                              <div className={styles.badgeRow}>
                                <span className={styles.badgePk}>{resultCopy.badges.primaryKey}</span>
                              </div>
                            ) : null}
                          </div>
                        </td>
                        <td>
                          <code className={styles.readOnlyCode}>{targetCol}</code>
                        </td>
                        <td>
                          <div className={styles.kindCell}>
                            <span>{valueKindLabel(kind, mapping.typeCast)}</span>
                          </div>
                        </td>
                        <td className={styles.checkCell}>
                          <label className={styles.checkWrap}>
                            <input
                              type="checkbox"
                              checked={isPk || isConfirmedUnique}
                              disabled
                              aria-label={resultCopy.uniqueInputLabel(targetCol)}
                              className={styles.checkbox}
                            />
                          </label>
                        </td>
                        <td>
                          <span className={styles.readOnlyNote}>{readOnlyNote}</span>
                        </td>
                      </tr>
                    );
                  }

                  const draft = getOverrideDraft(overrides, currentTable.source.tableName, col);
                  // An emptied box stays empty while the user types; empty means
                  // "keep the automatic name", so it is not a problem to show.
                  const inputValue = draft.targetColumn ?? targetCol;
                  const typedProblem = targetColumnProblem(inputValue);
                  const nameProblem = typedProblem?.reason === 'empty' ? null : typedProblem;
                  const errorId = `${nameHintBaseId}-${idx}`;

                  const profile = profileMap.get(col);
                  const cls = classMap.get(col);
                  const pii = piiMap.get(col);
                  const effectiveUnique = isPk || (draft.unique ?? isConfirmedUnique);
                  const keyKind = tableKeys?.get(col) ?? null;
                  const effectiveMasking = resolveMasking(currentTable.source.tableName, col);
                  const textSources = protectedTextSources(
                    analysis,
                    resolveMasking,
                    currentTable.source.tableName,
                    col,
                  );

                  return (
                    <tr key={`ed:${currentTable.source.tableName}:${col}`}>
                      <td>
                        <div className={styles.colCell}>
                          <span className={styles.sourceColName}>{col}</span>
                          <div className={styles.badgeRow}>
                            {isPk ? <span className={styles.badgePk}>{resultCopy.badges.primaryKey}</span> : null}
                            {pii ? <PiiBadge masked={effectiveMasking !== 'none'} /> : null}
                          </div>
                        </div>
                      </td>

                      <td>
                        <div className={styles.nameField}>
                          <input
                            ref={(el) => {
                              const inputKey = `${currentTable.source.tableName}\0${col}`;
                              if (el) columnInputRefs.current.set(inputKey, el);
                              else columnInputRefs.current.delete(inputKey);
                            }}
                            type="text"
                            value={inputValue}
                            disabled={savingDb}
                            aria-label={resultCopy.targetColumnInputLabel(col)}
                            aria-invalid={nameProblem ? true : undefined}
                            aria-describedby={nameProblem ? errorId : undefined}
                            onChange={(e) =>
                              onUpdateColumnName(currentTable.source.tableName, col, e.target.value)
                            }
                            onBlur={onCommitColumnName}
                            onKeyDown={(e) => {
                              if (e.key === 'Enter') onCommitColumnName();
                            }}
                            className={`${styles.nameInput} ${nameProblem ? styles.nameInputInvalid : ''}`}
                          />
                          {nameProblem ? (
                            <span id={errorId} role="alert" className={styles.nameError}>
                              {targetColumnProblemText(nameProblem)}
                            </span>
                          ) : null}
                        </div>
                      </td>

                      <td>
                        <div className={styles.kindCell}>
                          <span>
                            {physicalTypeLabel(cls?.physicalType ?? 'string', cls?.semanticType ?? 'free_text')}
                          </span>
                          {profile ? (
                            <span className={`${styles.kindSub} tabular-nums`}>
                              {resultCopy.missingRate(profile.missingCount, profile.missingRate)}
                            </span>
                          ) : null}
                        </div>
                      </td>

                      <td className={styles.checkCell}>
                        <label className={styles.checkWrap}>
                          <input
                            type="checkbox"
                            checked={effectiveUnique}
                            disabled={isPk || savingDb}
                            aria-label={resultCopy.uniqueInputLabel(col)}
                            onChange={(e) =>
                              onToggleUnique(currentTable.source.tableName, col, e.target.checked)
                            }
                            className={styles.checkbox}
                          />
                        </label>
                      </td>

                      <td>
                        <MaskCell
                          column={col}
                          masking={effectiveMasking}
                          keyKind={keyKind}
                          showKeyHint={pii !== undefined || draft.masking === 'mask'}
                          textSources={textSources}
                          followsSources={textSources.length > 0 && (draft.masking ?? 'none') === 'none'}
                          hintId={`${nameHintBaseId}-mask-${idx}`}
                          isDisabled={savingDb}
                          onChange={(policy) => onChangeMasking(currentTable.source.tableName, col, policy)}
                        />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </section>
        </TabPanel>

        <TabPanel id="relations" className={styles.panel}>
          <div className={styles.sectionStack}>
            <section className={styles.block}>
              <h3 className={styles.blockHeading}>{resultCopy.relations.pkHeading}</h3>
              <ul className={styles.simpleList}>
                {pkEntries.map((pk) => {
                  const plan = analysis.loadPlan.tablePlans.find((tp) => tp.sourceTable === pk.tableName);
                  const displayName = labelOf(pk.tableName);
                  const rawSurrogate =
                    plan?.usesSurrogateKey || pk.recommendSurrogate
                      ? pk.surrogateColumnName ?? 'id'
                      : null;
                  const surrogateLabel =
                    rawSurrogate && /^table_\d+_id$/.test(rawSurrogate) ? '일련번호' : rawSurrogate;
                  return (
                    <li key={pk.tableName} className={styles.listCard}>
                      <span className={styles.listCardTitle}>
                        {resultCopy.relations.pkRow(displayName, pk.columns, surrogateLabel)}
                      </span>
                      {pk.reasons.length > 0 ? (
                        <span className={styles.listCardMeta}>
                          {pk.reasons
                            .map((reason) => formatPlainDatabaseNote(reason, displayNameMap))
                            .join(' · ')}
                        </span>
                      ) : null}
                    </li>
                  );
                })}
              </ul>
            </section>

            <section className={styles.block}>
              <h3 className={styles.blockHeading}>{resultCopy.relations.fkHeading}</h3>
              {links.kept.length === 0 ? (
                <p className={styles.emptyNote}>
                  {links.dropped.length > 0
                    ? resultCopy.relations.fkNoneSaved
                    : resultCopy.relations.fkNone}
                </p>
              ) : (
                <ul className={styles.simpleList}>
                  {links.kept.map((fk, idx) => (
                    <LinkCard
                      key={`${fk.childTable}-${fk.parentTable}-${idx}`}
                      link={fk}
                      labelOf={labelOf}
                      meta={resultCopy.relations.fkMatch(fk.inclusionRate, fk.orphanRows)}
                    />
                  ))}
                </ul>
              )}
            </section>

            {links.dropped.length > 0 ? (
              <section className={styles.block}>
                <h3 className={styles.blockHeading}>{resultCopy.relations.droppedHeading}</h3>
                <ul className={styles.simpleList}>
                  {links.dropped.map((fk, idx) => (
                    <LinkCard
                      key={`${fk.childTable}-${fk.parentTable}-${idx}`}
                      link={fk}
                      labelOf={labelOf}
                      meta={resultCopy.relations.droppedReason(fk.childColumns.join(', '))}
                    />
                  ))}
                </ul>
              </section>
            ) : null}
          </div>
        </TabPanel>

        <TabPanel id="plan" className={styles.panel}>
          <div className={styles.sectionStack}>
            {analysis.loadPlan.cycleWarnings.length > 0 ? (
              <div className={styles.warningBox}>
                <Icon name="warning" className={styles.warningIcon} />
                <div>
                  <p>{resultCopy.plan.cycleWarning}</p>
                  <ul className={styles.rawList}>
                    {analysis.loadPlan.cycleWarnings.map((w, i) => (
                      <li key={i}>{formatDatabaseWarning(w, displayNameMap)}</li>
                    ))}
                  </ul>
                </div>
              </div>
            ) : null}

            <section className={styles.block}>
              <h3 className={styles.blockHeading}>{resultCopy.plan.orderHeading}</h3>
              <ol className={styles.orderList}>
                {(analysis.loadPlan.loadOrder.length > 0
                  ? analysis.loadPlan.loadOrder
                  : analysis.loadPlan.tablePlans.map((tp) => ({
                      table: tp.targetTable,
                      dependsOn: tp.dependsOn,
                    }))
                ).map((item, index) => {
                  const tp = analysis.loadPlan.tablePlans.find(
                    (plan) => plan.targetTable === item.table || plan.sourceTable === item.table,
                  );
                  return (
                    <li key={item.table} className={styles.listCard}>
                      <span className={styles.listCardTitle}>
                        {resultCopy.plan.orderItem(
                          index,
                          labelOf(item.table),
                          tp?.expectedRowCount ?? 0,
                          item.dependsOn.map(labelOf),
                        )}
                      </span>
                    </li>
                  );
                })}
              </ol>
            </section>

            <Details summary={resultCopy.plan.detailsSummary}>
              <div className={styles.detailsStack}>
                {combinedDdl ? (
                  <div className={styles.codeSection}>
                    <div className={styles.codeHeader}>
                      <h4 className={styles.subHeading}>{resultCopy.plan.ddlHeading}</h4>
                      <Button onPress={() => void copyDdl()}>{resultCopy.plan.copyDdl}</Button>
                    </div>
                    <p className={styles.listCardMeta}>{resultCopy.plan.postgresNote}</p>
                    {ddlMessage ? (
                      <output className={styles.inlineStatus}>
                        {ddlMessage}
                      </output>
                    ) : null}
                    <pre className={styles.codeBlock}>{combinedDdl}</pre>
                  </div>
                ) : null}

                {analysis.managementDdlSql.trim() !== '' ? (
                  <div className={styles.codeSection}>
                    <h4 className={styles.subHeading}>{resultCopy.plan.managementDdlHeading}</h4>
                    <pre className={styles.codeBlock}>{analysis.managementDdlSql}</pre>
                  </div>
                ) : null}

                {analysis.loadPlan.erdMermaid.trim() !== '' ? (
                  <div className={styles.codeSection}>
                    <h4 className={styles.subHeading}>{resultCopy.plan.erdHeading}</h4>
                    <pre className={styles.codeBlock}>{analysis.loadPlan.erdMermaid}</pre>
                  </div>
                ) : null}

                {analysis.loadPlan.scorecards.length > 0 ? (
                  <DataTable
                    name={resultCopy.plan.scorecardHeading}
                    copyable={false}
                    columns={[...resultCopy.plan.scorecardColumns]}
                    rows={analysis.loadPlan.scorecards.map((sc) => [
                      sc.candidateId,
                      `${Math.round(sc.weightedTotal * 10) / 10}`,
                      `${Math.round(sc.integrityScore * 10) / 10}`,
                      `${Math.round(sc.redundancyScore * 10) / 10}`,
                      sc.trialLoadOk ? resultCopy.plan.trialPass : resultCopy.plan.trialWarn,
                    ])}
                  />
                ) : null}

                {analysis.analysisReportMarkdown.trim() !== '' ? (
                  <div className={styles.codeSection}>
                    <h4 className={styles.subHeading}>{resultCopy.plan.reportHeading}</h4>
                    <MarkdownView source={analysis.analysisReportMarkdown} />
                  </div>
                ) : null}
              </div>
            </Details>
          </div>
        </TabPanel>

        {loadOutcome ? (
          <TabPanel id="saved" className={styles.panel}>
            <div className={styles.sectionStack}>
              {(() => {
                const isFailed = loadOutcome.loadResult.status === 'failed';
                const isPartial = loadOutcome.loadResult.status === 'partial';
                const isUnmaskedWarn = !isFailed && savedUnmaskedCount > 0;
                const isWarnTone = isFailed || isUnmaskedWarn || isPartial;
                const boxClass = isFailed || isUnmaskedWarn ? styles.warningBox : styles.doneBox;
                const iconName = savedIconName(isFailed, isUnmaskedWarn || isPartial);
                const iconClass = savedIconClass(isFailed, isWarnTone);

                return (
                  <div className={boxClass}>
                    <Icon name={iconName} className={iconClass} />
                    <div className={styles.saveText}>
                      <p className={styles.saveTitle}>
                        {savedTitle(isFailed, isUnmaskedWarn, savedUnmaskedCount)}
                      </p>
                      <p>{savedBody(isFailed, isUnmaskedWarn, loadOutcome.loadResult)}</p>
                      {isUnmaskedWarn && savedUnmaskedGroups.length > 0 ? (
                        <ul className={styles.unmaskedList}>
                          {savedUnmaskedGroups.map((group) => (
                            <li key={group.table}>
                              {resultCopy.saved.unmaskedColumnsLine(group.displayName, group.columns)}
                            </li>
                          ))}
                        </ul>
                      ) : null}
                      {!isFailed && isUnmaskedWarn ? (
                        <p className={styles.listCardMeta}>
                          {resultCopy.saved.summary(
                            loadOutcome.loadResult.totalRowsLoaded,
                            loadOutcome.loadResult.totalRowsRead,
                            loadOutcome.loadResult.totalRowsQuarantined,
                          )}
                        </p>
                      ) : null}
                      {loadOutcome.loadResult.status === 'skipped_duplicate' ? (
                        <p className={styles.listCardMeta}>{resultCopy.saved.skippedDuplicate}</p>
                      ) : null}
                      {loadOutcome.loadResult.status === 'partial' ? (
                        <p className={styles.listCardMeta}>{resultCopy.saved.partialNote}</p>
                      ) : null}
                      {savedDownloadStatus(
                        downloadState,
                        downloadedFilename ?? loadOutcome.downloadFilename,
                      )}
                      <p className={`${styles.listCardMeta} tabular-nums`}>
                        {resultCopy.saved.meta(
                          savedEngineLabel(loadOutcome.loadResult.dbEngine, dbEngine),
                          formatLocalTime(loadOutcome.loadResult.loadedAt),
                          loadOutcome.downloadFilename,
                        )}
                      </p>
                    </div>
                    <div className={styles.savedActions}>
                      {isUnmaskedWarn ? (
                        <Button
                          variant="primary"
                          isDisabled={!canSave || savingDb || redownloadingDb}
                          onPress={onMaskAndResave}
                        >
                          {resultCopy.saved.maskAndResave}
                        </Button>
                      ) : null}
                      {loadOutcome.downloadToken && downloadState !== 'missing' ? (
                        <Button
                          isPending={redownloadingDb || downloadState === 'downloading'}
                          isDisabled={savingDb || redownloadingDb || downloadState === 'downloading'}
                          onPress={() => onRedownloadDb(loadOutcome)}
                        >
                          {resultCopy.saved.redownload}
                        </Button>
                      ) : null}
                    </div>
                  </div>
                );
              })()}

              {loadOutcome.maskingKeyCreated ? (
                <div className={styles.warningBox}>
                  <Icon name="warning" className={styles.warningIcon} />
                  <div className={styles.saveText}>
                    <p className={styles.saveTitle}>{maskingKeyCopy.newKeyCreatedTitle}</p>
                    <p>{maskingKeyCopy.newKeyCreatedBody}</p>
                    {keyBackupFeedback ? (
                      <output className={styles.listCardMeta}>
                        {keyBackupFeedback.text}
                      </output>
                    ) : null}
                  </div>
                  <Button
                    isPending={backingUpKey}
                    isDisabled={savingDb || backingUpKey}
                    onPress={onBackupKey}
                  >
                    {backingUpKey ? maskingKeyCopy.backingUpButton : maskingKeyCopy.backupButton}
                  </Button>
                </div>
              ) : maskingKeyAvailable ? (
                <div className={styles.keyBackupRow}>
                  <Button
                    isPending={backingUpKey}
                    isDisabled={savingDb || backingUpKey}
                    onPress={onBackupKey}
                  >
                    {backingUpKey ? maskingKeyCopy.backingUpButton : maskingKeyCopy.backupButton}
                  </Button>
                  {keyBackupFeedback ? (
                    <output className={styles.listCardMeta}>
                      {keyBackupFeedback.text}
                    </output>
                  ) : null}
                </div>
              ) : null}

              {loadOutcome.loadResult.warnings.length > 0 ? (
                <section className={styles.block}>
                  <h3 className={styles.subHeading}>{resultCopy.saved.warningsHeading}</h3>
                  <ul className={styles.rawList}>
                    {loadOutcome.loadResult.warnings.map((w, i) => (
                      <li key={i}>{formatDatabaseWarning(w, displayNameMap)}</li>
                    ))}
                  </ul>
                </section>
              ) : null}

              {loadOutcome.loadResult.tables.length > 0 ? (
                <DataTable
                  name={resultCopy.saved.tableHeading}
                  columns={[...resultCopy.saved.tableColumns]}
                  rows={loadOutcome.loadResult.tables.map((t) => [
                    labelOf(t.targetTable),
                    t.sourceName,
                    t.rowsRead,
                    t.rowsLoaded,
                    t.rowsQuarantined,
                    t.maskedColumns.length > 0
                      ? t.maskedColumns.join(', ')
                      : resultCopy.saved.noMaskedColumns,
                  ])}
                />
              ) : null}

              {loadOutcome.quarantine.length > 0 ? (
                <DataTable
                  name={resultCopy.saved.quarantineHeading(loadOutcome.quarantine.length)}
                  columns={[...resultCopy.saved.quarantineColumns]}
                  rows={loadOutcome.quarantine.map((q) => [
                    labelOf(q.targetTable),
                    q.sourceRowNumber,
                    q.errorColumn,
                    q.errorCategory,
                    q.errorDetail,
                  ])}
                />
              ) : null}
            </div>
          </TabPanel>
        ) : null}
      </Tabs>
    </div>
  );
}
