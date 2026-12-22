import { useEffect, useId, useRef, useState, type FormEvent, type Key, type ReactNode, type Ref } from 'react';
import { FileTrigger, Tab, TabList, TabPanel, Tabs } from 'react-aria-components';
import {
  Button,
  DataTable,
  Details,
  ErrorNotice,
  HandoffButtons,
  Icon,
  UploadNotices,
} from '../../components/index.ts';
import type { AppError } from '../../lib/errors.ts';
import type { HandoffOffer, HandoffSource } from '../../lib/tabFormats.ts';
import type {
  DocIndexBuildResult,
  DocProvisionsResult,
  DocSectionContent,
  DocTableQueryResult,
  EvidenceHitInfo,
  ProvisionDateEditRequest,
  SearchEvidencePack,
} from './api.ts';
import { resultCopy } from './copy.ts';
import { baseFileName, formatPageRange, isApproxPageFormat, pageUnitFor } from './formats.ts';
import {
  analyzeHitMatch,
  cleanPreviewText,
  collectHighlightTerms,
  extractSurroundingPassage,
  partitionHitsByRelevance,
} from './highlight.ts';
import { HighlightedText } from './HighlightedText.tsx';
import { ProvisionTreePanel, type ProvisionDateFeedback } from './ProvisionTreePanel.tsx';
import type { BuildPhase } from './state.ts';
import styles from './ResultPanel.module.css';

const resultsCopy = resultCopy.results;
const outlineCopy = resultCopy.outline;
const tablesCopy = resultCopy.tables;

export type SearchSubTabId = 'results' | 'outline' | 'tables' | 'provisions';

export interface ResultPanelProps {
  headingRef: Ref<HTMLHeadingElement>;
  buildPhase: BuildPhase;
  isStale: boolean;
  hasFiles: boolean;
  index: DocIndexBuildResult | null;
  docFilterId: string;
  error: AppError | null;
  noticeError: AppError | null;
  onDismissNotice: () => void;
  skippedFilesNotice: AppError | null;
  onDismissSkippedNotice: () => void;
  handoffOffers?: readonly HandoffOffer[];
  handoffSource?: HandoffSource | null;
  onHandoff?: (offer: HandoffOffer) => void;
  onPickOther: (files: File[]) => void;
  onRetryBuild: () => void;
  queryInput: string;
  onQueryInputChange: (query: string) => void;
  onSubmitSearch: () => void;
  searching: boolean;
  searchResult: SearchEvidencePack | null;
  partitionedHits?: { primary: EvidenceHitInfo[]; lowRelevance: EvidenceHitInfo[] } | null;
  selectedHitId: string | null;
  onSelectHit: (sectionId: string) => void;
  activeTab: SearchSubTabId;
  onTabChange: (tab: SearchSubTabId) => void;
  selectedSectionId: string | null;
  sectionContent: DocSectionContent | null;
  loadingSection: boolean;
  onSelectSection: (sectionId: string) => void;
  selectedTableUid: string | null;
  tableSql: string;
  onTableSqlChange: (sql: string) => void;
  tableResult: DocTableQueryResult | null;
  tableError?: AppError | null;
  loadingTable: boolean;
  onSelectTable: (tableUid: string) => void;
  onOpenTable: (tableUid: string) => void;
  onRunTableSql: (sql?: string) => void;
  onResetTable?: () => void;
  selectedProvisionDocId?: string | null;
  onSelectProvisionDoc?: (docId: string) => void;
  provisionData?: DocProvisionsResult | null;
  loadingProvisions?: boolean;
  provisionsError?: AppError | null;
  onRetryProvisions?: () => void;
  selectedProvisionId?: string | null;
  onSelectProvision?: (provisionId: string) => void;
  savingProvisionDates?: boolean;
  provisionDateFeedback?: ProvisionDateFeedback | null;
  onSaveProvisionDates?: (
    provisionId: string,
    patch: Pick<ProvisionDateEditRequest, 'start_date' | 'end_date'>,
    intent: 'save' | 'resetStart' | 'resetEnd',
  ) => void;
  onCopied: () => void;
  hasEvidencePrimaryAction: boolean;
}

/** The part of the results tab that changes between the prompt, empty and hit-list states. */
function resultsBodyContent({
  searchResult,
  primaryHits,
  lowHits,
  onBrowseOutline,
  renderHitCard,
}: {
  searchResult: SearchEvidencePack;
  primaryHits: readonly EvidenceHitInfo[];
  lowHits: readonly EvidenceHitInfo[];
  onBrowseOutline: () => void;
  renderHitCard: (hit: EvidenceHitInfo) => ReactNode;
}) {
  if (searchResult.hits.length === 0) {
    return (
      <div className={styles.emptyBox}>
        <p className={styles.emptyTitle}>{resultsCopy.emptyTitle}</p>
        <p className={styles.emptyBody}>{resultsCopy.emptyBody}</p>
        <div>
          <Button onPress={onBrowseOutline}>{resultsCopy.browseOutline}</Button>
        </div>
      </div>
    );
  }
  if (primaryHits.length === 0) {
    return (
      <>
        <p className={`${styles.meta} tabular-nums`}>
          {resultsCopy.fragmentOnlySummary(lowHits.length, searchResult.elapsedMs, searchResult.mode)}
        </p>
        <div className={styles.emptyBox}>
          <p className={styles.emptyTitle}>{resultsCopy.emptyTitle}</p>
          <p className={styles.emptyBody}>{resultsCopy.fragmentOnlyBody(lowHits.length)}</p>
          <div>
            <Button onPress={onBrowseOutline}>{resultsCopy.browseOutline}</Button>
          </div>
        </div>
        <Details
          summary={resultsCopy.fragmentOnlyToggle(lowHits.length)}
          className={styles.lowRelevance}
        >
          <ul className={styles.hitList}>{lowHits.map(renderHitCard)}</ul>
        </Details>
      </>
    );
  }
  return (
    <>
      <p className={`${styles.meta} tabular-nums`}>
        {resultsCopy.summary(primaryHits.length, searchResult.elapsedMs, searchResult.mode)}
      </p>
      <ul className={styles.hitList}>{primaryHits.map(renderHitCard)}</ul>
      {lowHits.length > 0 ? (
        <Details
          summary={resultsCopy.lowRelevanceToggle(lowHits.length)}
          className={styles.lowRelevance}
        >
          <ul className={styles.hitList}>{lowHits.map(renderHitCard)}</ul>
        </Details>
      ) : null}
    </>
  );
}

/** The part of the outline that changes between the loading, matched and idle states. */
function outlineBodyContent({
  loadingSection,
  matchedSectionContent,
  docFormatById,
  highlightTerms,
  visibleTables,
  onOpenTable,
}: {
  loadingSection: boolean;
  matchedSectionContent: DocSectionContent | null;
  docFormatById: ReadonlyMap<string, string>;
  highlightTerms: readonly string[];
  visibleTables: readonly { tableUid: string }[];
  onOpenTable: (tableUid: string) => void;
}) {
  if (loadingSection) {
    return (
      <p className={styles.waiting}>
        <Icon name="spinner" />
        <span>{outlineCopy.loading}</span>
      </p>
    );
  }
  if (!matchedSectionContent) {
    return <p className={styles.emptyBody}>{outlineCopy.pickHint}</p>;
  }
  const section = matchedSectionContent.section;
  const sectionFormat = docFormatById.get(section.docId) ?? section.sourcePath;
  const heading = section.sectionPath.length > 0 ? section.sectionPath.join(' › ') : section.title;
  const meta = `${baseFileName(section.sourcePath)} · ${formatPageRange(
    section.pageStart,
    section.pageEnd,
    pageUnitFor(sectionFormat),
    isApproxPageFormat(sectionFormat),
  )} · ${outlineCopy.charCount(section.charCount)}`;
  return (
    <>
      <h3 className={styles.outlineHeading}>{heading}</h3>
      <p className={`${styles.meta} tabular-nums`}>{meta}</p>
      <pre className={styles.sectionBody}>
        <HighlightedText
          text={cleanPreviewText(matchedSectionContent.fullText)}
          terms={highlightTerms}
        />
      </pre>
      {matchedSectionContent.tables.length > 0 ? (
        <div className={styles.embeddedSection}>
          <h4 className={styles.subHeading}>{outlineCopy.embeddedTablesHeading}</h4>
          <ul className={styles.relatedList}>
            {matchedSectionContent.tables.map((tbl, idx) => {
              const visibleIdx = visibleTables.findIndex((vt) => vt.tableUid === tbl.tableUid);
              const displayIdx = visibleIdx >= 0 ? visibleIdx : idx;
              return (
                <li key={tbl.tableUid} className={styles.relatedRow}>
                  <span className={styles.relatedMeta}>
                    {`${tbl.caption || outlineCopy.fallbackTableLabel(displayIdx)} (${outlineCopy.tableSizeOnly(tbl.rowCount, tbl.colCount)})`}
                  </span>
                  <Button onPress={() => onOpenTable(tbl.tableUid)}>{resultsCopy.openTable}</Button>
                </li>
              );
            })}
          </ul>
        </div>
      ) : null}
    </>
  );
}

/** The table area: a waiting line, an error with an optional reset, or the matched rows. */
function tableBodyContent({
  loadingTable,
  tableError,
  matchedTableResult,
  onResetTable,
  handleResetTable,
  tableName,
  onCopied,
}: {
  loadingTable: boolean;
  tableError: AppError | null | undefined;
  matchedTableResult: DocTableQueryResult | null;
  onResetTable?: () => void;
  handleResetTable: () => void;
  tableName: string;
  onCopied: () => void;
}) {
  if (loadingTable) {
    return (
      <p className={styles.waiting}>
        <Icon name="spinner" />
        <span>{tablesCopy.runningSql}</span>
      </p>
    );
  }
  if (tableError) {
    return (
      <ErrorNotice
        error={tableError}
        actions={
          onResetTable ? <Button onPress={handleResetTable}>{tablesCopy.resetTable}</Button> : undefined
        }
      />
    );
  }
  if (!matchedTableResult) return null;
  return (
    <DataTable
      name={tableName}
      columns={matchedTableResult.columns}
      rows={matchedTableResult.rows}
      onCopied={() => onCopied()}
    />
  );
}

/** Caption of the shown table, or its file name and "표 N", or the default name. */
function selectedTableName(
  selectedTable: { caption?: string | null } | null,
  selectedTableIndex: number,
  selectedTableFile: string,
): string {
  const caption = selectedTable?.caption;
  if (caption) return caption;
  if (selectedTableIndex >= 0) {
    const fileName = selectedTableFile || tablesCopy.defaultDocName;
    return `${fileName} ${outlineCopy.fallbackTableLabel(selectedTableIndex)}`;
  }
  return tablesCopy.defaultTableName(selectedTableFile || tablesCopy.defaultDocName);
}

/**
 * Center column (`결과`) for the search tab:
 * - Blocking error or initial preparation view before index exists
 * - Search bar (`내용 찾기`) with stale guard and empty validation
 * - Tabs: `찾은 내용` (with low-relevance fold), `목차`, `문서 속 표`
 */
export function ResultPanel({
  headingRef,
  buildPhase,
  isStale,
  hasFiles,
  index,
  docFilterId,
  error,
  noticeError,
  onDismissNotice,
  skippedFilesNotice,
  onDismissSkippedNotice,
  handoffOffers = [],
  handoffSource = null,
  onHandoff,
  onPickOther,
  onRetryBuild,
  queryInput,
  onQueryInputChange,
  onSubmitSearch,
  searching,
  searchResult,
  partitionedHits = null,
  selectedHitId,
  onSelectHit,
  activeTab,
  onTabChange,
  selectedSectionId,
  sectionContent,
  loadingSection,
  onSelectSection,
  selectedTableUid,
  tableSql,
  onTableSqlChange,
  tableResult,
  tableError = null,
  loadingTable,
  onSelectTable,
  onOpenTable,
  onRunTableSql,
  onResetTable,
  selectedProvisionDocId = null,
  onSelectProvisionDoc,
  provisionData = null,
  loadingProvisions = false,
  provisionsError = null,
  onRetryProvisions,
  selectedProvisionId = null,
  onSelectProvision,
  savingProvisionDates = false,
  provisionDateFeedback = null,
  onSaveProvisionDates,
  onCopied,
  hasEvidencePrimaryAction,
}: Readonly<ResultPanelProps>) {
  const [emptyQueryError, setEmptyQueryError] = useState(false);
  const queryInputId = useId();
  const tableSelectId = useId();
  const sqlInputId = useId();
  const tableSelectRef = useRef<HTMLSelectElement>(null);

  useEffect(() => {
    if (queryInput.trim() !== '') setEmptyQueryError(false);
  }, [queryInput]);

  const handleResetTable = () => {
    tableSelectRef.current?.focus();
    onResetTable?.();
  };

  if (error && !index) {
    const showErrorHandoff = handoffSource === 'error' && handoffOffers.length > 0 && Boolean(onHandoff);
    return (
      <div className={styles.root}>
        <header className={styles.header}>
          <h2 ref={headingRef} tabIndex={-1} className={styles.title}>
            {resultCopy.errorTitle}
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
                onSelect={(list) => {
                  const files = list ? Array.from(list) : [];
                  if (files.length > 0) onPickOther(files);
                }}
              >
                <Button variant={showErrorHandoff ? 'secondary' : 'primary'}>
                  {resultCopy.pickOtherFiles}
                </Button>
              </FileTrigger>
              {hasFiles ? <Button onPress={onRetryBuild}>{resultCopy.retryPrepare}</Button> : null}
            </>
          }
        />
      </div>
    );
  }

  if (!index) {
    return (
      <div className={styles.root}>
        <header className={styles.header}>
          <h2 ref={headingRef} tabIndex={-1} className={styles.title}>
            {resultCopy.preparingTitle}
          </h2>
        </header>
        <p className={styles.waiting}>
          <Icon name="spinner" />
          <span>{resultCopy.preparingBody}</span>
        </p>
      </div>
    );
  }

  const handleFormSubmit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (queryInput.trim() === '') {
      setEmptyQueryError(true);
      return;
    }
    setEmptyQueryError(false);
    onSubmitSearch();
  };

  const docFormatById = new Map(index.documents.map((d) => [d.docId, d.format]));
  const filteredDoc = docFilterId
    ? index.documents.find((d) => d.docId === docFilterId) ?? null
    : null;
  const visibleSections = docFilterId
    ? index.sections.filter((s) => s.docId === docFilterId)
    : index.sections;
  const visibleTables = docFilterId
    ? index.tables.filter((t) => t.docId === docFilterId)
    : index.tables;
  const provisionDocs = index.documents.filter((d) => d.docType === 'provision');
  const headerDocCount = filteredDoc ? 1 : index.summary.documentsIndexed;
  const headerSectionCount = filteredDoc ? visibleSections.length : index.summary.sectionsIndexed;
  const headerTableCount = filteredDoc ? visibleTables.length : index.summary.tablesIndexed;

  const { primary: primaryHits, lowRelevance: lowHits } =
    partitionedHits ??
    (searchResult
      ? partitionHitsByRelevance(searchResult.hits, searchResult.query)
      : { primary: [] as EvidenceHitInfo[], lowRelevance: [] as EvidenceHitInfo[] });

  const highlightTerms = searchResult
    ? collectHighlightTerms(
        searchResult.query,
        searchResult.hits.flatMap((h) => h.matchedTerms),
      )
    : [];

  const selectedTable =
    visibleTables.find((t) => t.tableUid === selectedTableUid) ?? visibleTables[0] ?? null;
  const selectedTableFile = selectedTable ? baseFileName(selectedTable.sourcePath) : '';
  const selectedTableIndex = selectedTable
    ? visibleTables.findIndex((t) => t.tableUid === selectedTable.tableUid)
    : -1;
  const matchedSectionContent =
    sectionContent && (!selectedSectionId || sectionContent.section.sectionId === selectedSectionId)
      ? sectionContent
      : null;
  const matchedTableResult =
    selectedTable && tableResult?.tableUid === selectedTable.tableUid ? tableResult : null;

  const renderHitCard = (hit: EvidenceHitInfo) => {
    const fileName = baseFileName(hit.sourcePath);
    const fmt = docFormatById.get(hit.docId) ?? fileName;
    const unit = pageUnitFor(fmt);
    const pageLabel = formatPageRange(hit.pageStart, hit.pageEnd, unit, isApproxPageFormat(fmt));
    const sectionHeading = hit.sectionPath.length > 0 ? hit.sectionPath.join(' › ') : hit.title;
    const matchInfo = analyzeHitMatch(hit, searchResult?.query ?? '');
    const hitTerms = collectHighlightTerms(searchResult?.query ?? '', hit.matchedTerms);
    const { passage } = extractSurroundingPassage(cleanPreviewText(hit.fullText), hitTerms, {
      maxChars: 280,
      contextSentences: 1,
    });
    const isSelected = hit.sectionId === selectedHitId;

    return (
      <li key={hit.sectionId} className={styles.hitListItem}>
        <button
          type="button"
          aria-pressed={isSelected}
          onClick={() => onSelectHit(hit.sectionId)}
          className={`${styles.hitCard} ${isSelected ? styles.hitCardSelected : ''}`}
        >
          <span className={styles.hitTitle}>
            <HighlightedText text={sectionHeading} terms={hitTerms} />
          </span>
          <span className={`${styles.hitMeta} tabular-nums`}>
            <span>{fileName}</span>
            <span>·</span>
            <span>{pageLabel}</span>
            <span>·</span>
            <span>{resultCopy.results.matchLabel(matchInfo, hit.outlineBoost)}</span>
            {hit.tableIds.length > 0 ? (
              <>
                <span>·</span>
                <span>{resultCopy.results.embeddedTables(hit.tableIds.length)}</span>
              </>
            ) : null}
          </span>
          <span className={styles.hitExcerpt}>
            <HighlightedText text={passage} terms={hitTerms} />
          </span>
        </button>
      </li>
    );
  };

  return (
    <div className={styles.root}>
      <header className={styles.header}>
        <div className={styles.titleRow}>
          <h2 ref={headingRef} tabIndex={-1} className={styles.title}>
            {resultCopy.headerTitle(headerDocCount, headerSectionCount, headerTableCount)}
          </h2>
          {isStale && buildPhase !== 'building' ? (
            <Button variant="primary" onPress={onRetryBuild}>
              {resultCopy.retryPrepare}
            </Button>
          ) : null}
        </div>
      </header>

      {isStale ? (
        <p className={styles.staleBanner}>
          <Icon name="warning" className={styles.staleIcon} />
          <span>{resultCopy.staleNotice}</span>
        </p>
      ) : null}

      {index.summary.warnings.length > 0 ? (
        <div className={styles.staleBanner} aria-live="polite" aria-atomic="true">
          <Icon name="warning" className={styles.staleIcon} />
          <div className={styles.warningsContent}>
            <p className={styles.warningsTitle}>
              {resultCopy.partialWarningsTitle(index.summary.warnings.length)}
            </p>
            <ul className={styles.warningsList}>
              {index.summary.warnings.map((w, i) => (
                <li key={i}>{resultCopy.formatBuildWarning(w)}</li>
              ))}
            </ul>
          </div>
        </div>
      ) : null}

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

      <form role="search" onSubmit={handleFormSubmit} className={styles.searchForm}>
        <label htmlFor={queryInputId} className={styles.searchLabel}>
          {resultCopy.searchForm.label}
        </label>
        <div className={styles.searchRow}>
          <input
            id={queryInputId}
            type="search"
            value={queryInput}
            disabled={isStale || buildPhase === 'building'}
            placeholder={resultCopy.searchForm.placeholder}
            aria-invalid={emptyQueryError || undefined}
            onChange={(e) => onQueryInputChange(e.target.value)}
            className={styles.searchInput}
          />
          <Button
            type="submit"
            variant={isStale || hasEvidencePrimaryAction ? 'secondary' : 'primary'}
            isDisabled={isStale || buildPhase === 'building' || searching}
            isPending={searching}
            className={styles.searchSubmit}
          >
            {resultCopy.searchForm.submitButton}
          </Button>
        </div>
        {emptyQueryError ? (
          <p role="alert" className={styles.validationError}>
            {resultCopy.searchForm.emptyQueryError}
          </p>
        ) : null}
      </form>

      <output className={styles.searchingStatus}>
        {searching ? (
          <>
            <Icon name="spinner" />
            <span>{resultCopy.searchForm.searching}</span>
          </>
        ) : null}
      </output>

      <Tabs
        selectedKey={activeTab}
        onSelectionChange={(key: Key) => onTabChange(String(key) as SearchSubTabId)}
        className={styles.tabs}
      >
        <TabList aria-label={resultCopy.tabs.listLabel} className={styles.tabList}>
          <Tab id="results" className={styles.tab}>
            {resultCopy.tabs.results(searchResult ? primaryHits.length : null)}
          </Tab>
          <Tab id="outline" className={styles.tab}>
            {resultCopy.tabs.outline(visibleSections.length)}
          </Tab>
          <Tab id="tables" className={styles.tab}>
            {resultCopy.tabs.tables(visibleTables.length)}
          </Tab>
          {provisionDocs.length > 0 ? (
            <Tab id="provisions" className={styles.tab}>
              {resultCopy.tabs.provisions(provisionDocs.length)}
            </Tab>
          ) : null}
        </TabList>

        <TabPanel id="results" className={styles.panel}>
          {searchResult ? (
            <div className={styles.resultsStack}>
              {resultsBodyContent({
                searchResult,
                primaryHits,
                lowHits,
                onBrowseOutline: () => onTabChange('outline'),
                renderHitCard,
              })}
              {searchResult.tableHits.length > 0 ? (
                <section className={styles.relatedTables}>
                  <h3 className={styles.subHeading}>{resultCopy.results.relatedTablesHeading}</h3>
                  <ul className={styles.relatedList}>
                    {searchResult.tableHits.map((tbl, idx) => {
                      const fname = baseFileName(tbl.sourcePath);
                      const fmt = docFormatById.get(tbl.docId) ?? fname;
                      const unit = pageUnitFor(fmt);
                      const pageText = formatPageRange(
                        tbl.page,
                        tbl.page,
                        unit,
                        isApproxPageFormat(fmt),
                      );
                      const visibleIdx = visibleTables.findIndex((vt) => vt.tableUid === tbl.tableUid);
                      const displayIdx = visibleIdx >= 0 ? visibleIdx : idx;
                      return (
                        <li key={tbl.tableUid} className={styles.relatedRow}>
                          <div className={styles.relatedInfo}>
                            <span className={styles.relatedTitle}>
                              {tbl.caption || outlineCopy.fallbackTableLabel(displayIdx)}
                            </span>
                            <span className={`${styles.relatedMeta} tabular-nums`}>
                              {`${fname} · ${resultCopy.tables.meta(pageText, tbl.rowCount, tbl.colCount)}`}
                              {tbl.headers.length > 0 ? ` · ${tbl.headers.slice(0, 5).join(', ')}` : ''}
                            </span>
                          </div>
                          <Button onPress={() => onOpenTable(tbl.tableUid)}>
                            {resultCopy.results.openTable}
                          </Button>
                        </li>
                      );
                    })}
                  </ul>
                </section>
              ) : null}
            </div>
          ) : (
            <div className={styles.emptyBox}>
              <p className={styles.emptyTitle}>{resultsCopy.promptTitle}</p>
              <p className={styles.emptyBody}>{resultsCopy.promptBody}</p>
            </div>
          )}
        </TabPanel>

        <TabPanel id="outline" className={styles.panel}>
          <div className={styles.outlineSplit}>
            <div className={styles.outlineListWrap}>
              <h3 className={styles.subHeading}>{resultCopy.outline.listHeading}</h3>
              {(() => {
                const renderOutlineItem = (sec: (typeof visibleSections)[number]) => {
                  const fileName = baseFileName(sec.sourcePath);
                  const active = sec.sectionId === selectedSectionId;
                  const indentLevel = Math.min(3, sec.headingLevel);
                  return (
                    <li key={sec.sectionId}>
                      <button
                        type="button"
                        aria-current={active ? 'true' : undefined}
                        style={{ paddingLeft: `calc(var(--space-2) + ${indentLevel * 12}px)` }}
                        onClick={() => onSelectSection(sec.sectionId)}
                        className={`${styles.outlineBtn} ${active ? styles.outlineBtnActive : ''}`}
                      >
                        <span className={styles.outlineTitle}>{sec.title || fileName}</span>
                      </button>
                    </li>
                  );
                };

                if (!filteredDoc && index.documents.length > 1) {
                  const groups: Array<{
                    docId: string;
                    fileName: string;
                    sections: Array<(typeof visibleSections)[number]>;
                  }> = [];
                  const byDoc = new Map<string, number>();
                  for (const sec of visibleSections) {
                    let groupIdx = byDoc.get(sec.docId);
                    if (groupIdx === undefined) {
                      groupIdx = groups.length;
                      byDoc.set(sec.docId, groupIdx);
                      groups.push({
                        docId: sec.docId,
                        fileName: baseFileName(sec.sourcePath),
                        sections: [],
                      });
                    }
                    groups[groupIdx]!.sections.push(sec);
                  }
                  return (
                    <div className={styles.outlineGroups}>
                      {groups.map((group) => (
                        <div key={group.docId} className={styles.outlineGroup}>
                          <p className={styles.outlineGroupTitle}>{group.fileName}</p>
                          <ul className={styles.outlineList}>{group.sections.map(renderOutlineItem)}</ul>
                        </div>
                      ))}
                    </div>
                  );
                }

                return <ul className={styles.outlineList}>{visibleSections.map(renderOutlineItem)}</ul>;
              })()}
            </div>

            <div className={styles.outlineBodyWrap}>
              {outlineBodyContent({
                loadingSection,
                matchedSectionContent,
                docFormatById,
                highlightTerms,
                visibleTables,
                onOpenTable,
              })}
            </div>
          </div>
        </TabPanel>

        <TabPanel id="tables" className={styles.panel}>
          {visibleTables.length === 0 ? (
            <div className={styles.emptyBox}>
              <p className={styles.emptyTitle}>{resultCopy.tables.emptyTitle}</p>
              <p className={styles.emptyBody}>{resultCopy.tables.emptyBody}</p>
            </div>
          ) : (
            <div className={styles.tablesStack}>
              {selectedTable ? (
                <div className={styles.tableControls}>
                  <label htmlFor={tableSelectId} className={styles.searchLabel}>
                    {resultCopy.tables.selectLabel}
                  </label>
                  <select
                    ref={tableSelectRef}
                    id={tableSelectId}
                    value={selectedTable.tableUid}
                    onChange={(e) => onSelectTable(e.target.value)}
                    className={styles.select}
                  >
                    {visibleTables.map((tbl, idx) => {
                      const fname = baseFileName(tbl.sourcePath);
                      const fmt = docFormatById.get(tbl.docId) ?? fname;
                      const unit = pageUnitFor(fmt);
                      const pageText = formatPageRange(
                        tbl.page,
                        tbl.page,
                        unit,
                        isApproxPageFormat(fmt),
                      );
                      const label = tbl.caption
                        ? resultCopy.tables.namedOptionLabel(fname, tbl.caption, pageText, tbl.rowCount, tbl.colCount)
                        : resultCopy.tables.numberedOptionLabel(fname, idx, pageText, tbl.rowCount, tbl.colCount);
                      return (
                        <option key={tbl.tableUid} value={tbl.tableUid}>
                          {label}
                        </option>
                      );
                    })}
                  </select>
                  <p className={`${styles.meta} tabular-nums`}>
                    {matchedTableResult
                      ? resultCopy.tables.rowCount(
                          matchedTableResult.rows.length,
                          matchedTableResult.totalMatched,
                          matchedTableResult.truncated,
                        )
                      : resultCopy.tables.meta(
                          formatPageRange(
                            selectedTable.page,
                            selectedTable.page,
                            pageUnitFor(
                              docFormatById.get(selectedTable.docId) ?? selectedTableFile,
                            ),
                            isApproxPageFormat(
                              docFormatById.get(selectedTable.docId) ?? selectedTableFile,
                            ),
                          ),
                          selectedTable.rowCount,
                          selectedTable.colCount,
                        )}
                  </p>
                </div>
              ) : null}

              {tableBodyContent({
                loadingTable,
                tableError,
                matchedTableResult,
                onResetTable,
                handleResetTable,
                tableName: selectedTableName(selectedTable, selectedTableIndex, selectedTableFile),
                onCopied,
              })}

              {selectedTable ? (
                <Details summary={resultCopy.tables.sqlSummary}>
                  <div className={styles.sqlBox}>
                    <p className={styles.emptyBody}>{resultCopy.tables.sqlHint}</p>
                    <label htmlFor={sqlInputId} className={styles.searchLabel}>
                      {resultCopy.tables.sqlLabel}
                    </label>
                    <textarea
                      id={sqlInputId}
                      value={tableSql}
                      rows={3}
                      onChange={(e) => onTableSqlChange(e.target.value)}
                      className={styles.sqlTextarea}
                    />
                    <div className={styles.sqlActions}>
                      {/* Pending, not disabled: a disabled button drops the keyboard focus. */}
                      <Button isPending={loadingTable} isDisabled={isStale} onPress={() => onRunTableSql()}>
                        {resultCopy.tables.runSql}
                      </Button>
                      {onResetTable && (tableError || tableSql.trim() !== '') ? (
                        <Button variant="quiet" isDisabled={loadingTable || isStale} onPress={handleResetTable}>
                          {resultCopy.tables.resetTable}
                        </Button>
                      ) : null}
                    </div>
                  </div>
                </Details>
              ) : null}
            </div>
          )}
        </TabPanel>

        {provisionDocs.length > 0 ? (
          <TabPanel id="provisions" className={styles.panel}>
            <ProvisionTreePanel
              provisionDocs={provisionDocs}
              selectedDocId={selectedProvisionDocId}
              onSelectDoc={(docId) => onSelectProvisionDoc?.(docId)}
              provisionData={provisionData}
              loading={loadingProvisions}
              error={provisionsError}
              onRetryLoad={() => onRetryProvisions?.()}
              selectedProvisionId={selectedProvisionId}
              onSelectProvision={(provisionId) => onSelectProvision?.(provisionId)}
              savingDates={savingProvisionDates}
              isStale={isStale || buildPhase === 'building'}
              dateFeedback={provisionDateFeedback}
              onSaveDates={(provisionId, patch, intent) =>
                onSaveProvisionDates?.(provisionId, patch, intent)
              }
            />
          </TabPanel>
        ) : null}
      </Tabs>
    </div>
  );
}
