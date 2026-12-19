import { useId, useRef, type ReactNode } from 'react';
import { ListBox, ListBoxItem, useDrop } from 'react-aria-components';
import { Button, ErrorNotice, FileDropZone } from '../../components/index.ts';
import type { AppError } from '../../lib/errors.ts';
import { filesFromItems } from '../../lib/dropFiles.ts';
import type { DocIndexBuildResult, DocumentTypeSelection } from './api.ts';
import { formatDocumentAnalysis, listCopy, resultCopy, type DocumentDateDisplay } from './copy.ts';
import { baseFileName, isApproxPageFormat, pageUnitFor } from './formats.ts';
import styles from './DocumentList.module.css';

export interface DocumentListProps {
  /** The 넣은 문서 list: one row per name with its versions (`FileHistoryList`). */
  fileList: ReactNode;
  /** Short notice about keeping documents in the file history, or null. */
  historyNotice?: AppError | null;
  onDismissHistoryNotice?: () => void;
  onFiles: (files: File[]) => void;
  index: DocIndexBuildResult | null;
  docFilterId: string;
  onDocFilterChange: (docId: string) => void;
  selectedDocType?: DocumentTypeSelection | null;
  activeProvisionDocId?: string | null;
  onOpenProvisions?: (docId: string) => void;
  settings: ReactNode;
  disabled?: boolean;
}

const ALL_DOCS_KEY = '__all__';

function DateRow({ date }: Readonly<{ date: DocumentDateDisplay }>) {
  return (
    <span className={styles.docDateRow}>
      <span className={styles.docDateLabel}>{date.label}:</span>
      <span className={`${styles.docDateValue} tabular-nums`}>{date.value}</span>
      {date.badgeText ? (
        <span className={date.badge === 'review' ? styles.badgeReview : styles.badgeAuto}>
          {date.badgeText}
        </span>
      ) : null}
    </span>
  );
}

/**
 * Left column (`목록`) for the search tab:
 * - Uploaded documents, one row per name with its versions, and the drop target
 * - Search scope filter (`전체 문서` or one specific document) with read-only type/date metadata
 * - Folded 세부 설정
 */
export function DocumentList({
  fileList,
  historyNotice = null,
  onDismissHistoryNotice,
  onFiles,
  index,
  docFilterId,
  onDocFilterChange,
  selectedDocType = 'auto',
  activeProvisionDocId = null,
  onOpenProvisions,
  settings,
  disabled = false,
}: Readonly<DocumentListProps>) {
  const docsHeadingId = useId();
  const provisionHeadingId = useId();
  const dropRef = useRef<HTMLDivElement>(null);
  const { dropProps, isDropTarget } = useDrop({
    ref: dropRef,
    isDisabled: disabled,
    getDropOperation: () => 'copy',
    onDrop: (event) => {
      if (disabled) return;
      void filesFromItems(event.items).then((dropped) => {
        if (dropped.length > 0) onFiles(dropped);
      });
    },
  });

  const provisionDocs = index ? index.documents.filter((doc) => doc.docType === 'provision') : [];
  const scopeItems = index
    ? [
        {
          id: ALL_DOCS_KEY,
          name: listCopy.allDocumentsLabel(index.documents.length),
          meta: listCopy.allDocumentsOption(index.sections.length),
          analysis: null,
        },
        ...index.documents.map((doc) => {
          const name = baseFileName(doc.sourcePath) || doc.title || doc.docId;
          const unit = pageUnitFor(doc.format || name);
          const pageLabel = isApproxPageFormat(doc.format || name)
            ? `약 ${doc.pageCount}${unit}`
            : `${doc.pageCount}${unit}`;
          return {
            id: doc.docId,
            name,
            meta: listCopy.documentMeta(pageLabel, doc.sectionCount, doc.tableCount),
            analysis: formatDocumentAnalysis(doc, selectedDocType),
          };
        }),
      ]
    : [];

  return (
    <div className={styles.root}>
      <div
        {...dropProps}
        ref={dropRef}
        className={styles.drop}
        data-drop-target={isDropTarget || undefined}
      >
        {fileList}
        {historyNotice ? (
          <ErrorNotice
            error={historyNotice}
            actions={
              onDismissHistoryNotice ? (
                <Button variant="quiet" onPress={onDismissHistoryNotice}>
                  {resultCopy.dismissNotice}
                </Button>
              ) : null
            }
          />
        ) : null}

        <FileDropZone variant="compact" onFiles={onFiles} isDisabled={disabled} />
      </div>

      {scopeItems.length > 0 ? (
        <div className={styles.scopeSection}>
          <h2 id={docsHeadingId} className={styles.heading}>
            {listCopy.documentsHeading(index?.documents.length ?? 0)}
          </h2>
          <ListBox
            aria-labelledby={docsHeadingId}
            items={scopeItems}
            selectionMode="single"
            selectionBehavior="replace"
            disallowEmptySelection
            selectedKeys={[docFilterId || ALL_DOCS_KEY]}
            onSelectionChange={(keys) => {
              if (keys === 'all') return;
              const [first] = keys;
              if (first !== undefined) {
                const val = String(first);
                onDocFilterChange(val === ALL_DOCS_KEY ? '' : val);
              }
            }}
            className={styles.docList}
          >
            {(item) => (
              <ListBoxItem
                id={item.id}
                textValue={listCopy.documentOption(item.name, item.meta)}
                className={styles.docItem}
              >
                <span className={styles.docName}>{item.name}</span>{' '}
                <span className={`${styles.docMeta} tabular-nums`}>{item.meta}</span>
                {item.analysis ? (
                  <span className={styles.docAnalysis}>
                    <span className={styles.docType}>{item.analysis.typeLabel}</span>
                    {item.analysis.evidenceLine ? (
                      <span className={styles.docEvidence}>{item.analysis.evidenceLine}</span>
                    ) : null}
                    <span className={styles.docDates}>
                      <DateRow date={item.analysis.startDate} />
                      <DateRow date={item.analysis.endDate} />
                    </span>
                  </span>
                ) : null}
              </ListBoxItem>
            )}
          </ListBox>
        </div>
      ) : null}

      {provisionDocs.length > 0 && onOpenProvisions ? (
        <div className={styles.provisionSection}>
          <h2 id={provisionHeadingId} className={styles.heading}>
            {listCopy.provisions.heading}
          </h2>
          <ul aria-labelledby={provisionHeadingId} className={styles.provisionList}>
            {provisionDocs.map((doc) => {
              const name = baseFileName(doc.sourcePath) || doc.title || doc.docId;
              const isActive = doc.docId === activeProvisionDocId;
              return (
                <li key={doc.docId} className={styles.provisionRow}>
                  <span className={styles.provisionName}>{name}</span>
                  <Button
                    variant={isActive ? 'secondary' : 'quiet'}
                    isDisabled={disabled}
                    onPress={() => onOpenProvisions(doc.docId)}
                    aria-label={listCopy.provisions.openLabel(name)}
                    className={styles.provisionBtn}
                  >
                    {listCopy.provisions.openButton}
                  </Button>
                </li>
              );
            })}
          </ul>
        </div>
      ) : null}

      <div className={styles.settings}>{settings}</div>
    </div>
  );
}
