import { useEffect, useRef } from 'react';
import type { TabProps } from '../../app/TabContent.tsx';
import { Button, ErrorNotice } from '../../components/index.ts';
import { AiPanel } from './AiPanel.tsx';
import { answerLabels, answerQuestion, retryFiles, type FolderReport, type FolderView } from './api.ts';
import { folderCopy, listCopy, sectionCopy } from './copy.ts';
import { DocumentItem } from './DocumentItem.tsx';
import { FileItem, FileList, Section } from './FileList.tsx';
import { FolderDetails } from './FolderDetails.tsx';
import { FolderPanel } from './FolderPanel.tsx';
import styles from './FolderTab.module.css';
import { LabelChecklist } from './LabelChecklist.tsx';
import { QuestionCard } from './QuestionCard.tsx';
import { TableItem } from './TableItem.tsx';
import { useFolder, type FolderModel } from './useFolder.ts';
import { isEmpty, isLabelQuestion, shownName } from './view.ts';

/**
 * Entry of the "내 자료" tab: the folder the user puts files into, and what
 * became of them. The server keeps looking at the folder while it runs; this
 * screen only shows how it is (`GET /api/folder`) and sends the answers.
 */
export default function FolderTab({ isActive = true }: Readonly<Pick<TabProps, 'isActive'>> = {}) {
  const folder = useFolder(isActive);
  const { view, loadError, actionError, acting } = folder;
  const titleRef = useRef<HTMLHeadingElement>(null);

  // An answered question takes its buttons with it, and the keyboard focus
  // would start over at the top of the page. The page itself stays where the
  // user was reading.
  const wasActing = useRef(acting);
  useEffect(() => {
    const ended = wasActing.current && !acting;
    wasActing.current = acting;
    if (ended && isActive && document.activeElement === document.body) titleRef.current?.focus({ preventScroll: true });
  }, [acting, isActive]);

  return (
    <div className={styles.root}>
      <div className={styles.inner}>
        <header className={styles.header}>
          <h2 ref={titleRef} tabIndex={-1} className={styles.title}>
            {folderCopy.title}
          </h2>
          <p className={styles.lead}>{folderCopy.lead}</p>
        </header>
        {loadError ? (
          <ErrorNotice
            error={loadError}
            actions={<Button onPress={folder.refresh}>{folderCopy.retryLoading}</Button>}
          />
        ) : null}
        {view === null && loadError === null ? (
          <output className={styles.loading}>{folderCopy.loading}</output>
        ) : null}
        {view ? <FolderPanel view={view} folder={folder} /> : null}
        {view ? <AiPanel ai={view.ai} folder={folder} /> : null}
        {actionError ? <ErrorNotice error={actionError} /> : null}
        {view?.report ? <Report key={view.folder} report={view.report} types={view.document_types} folder={folder} /> : null}
      </div>
    </div>
  );
}

/** Keyed by the folder: a name being typed or an open dialog belongs to that folder alone. */
function Report({
  report,
  types,
  folder,
}: Readonly<{ report: FolderReport; types: FolderView['document_types']; folder: FolderModel }>) {
  const { acting, run } = folder;
  const waiting = report.waiting.filter((file) => file.note !== '');
  const aboutLabels = report.questions.filter(isLabelQuestion);
  const questions = report.questions.filter((question) => !isLabelQuestion(question));
  const canRetry = report.not_loaded.filter((file) => file.can_retry);
  return (
    <>
      {isEmpty(report) ? (
        <div className={styles.empty}>
          <p className={styles.emptyTitle}>{folderCopy.empty.title}</p>
          <p className={styles.note}>{folderCopy.empty.body}</p>
          <p className={styles.note}>{folderCopy.empty.sample}</p>
        </div>
      ) : null}

      <Section title={sectionCopy.questions} count={questions.length + (aboutLabels.length > 0 ? 1 : 0)}>
        <div className={styles.questions}>
          {questions.map((question) => (
            <QuestionCard
              key={question.id}
              question={question}
              isPending={acting}
              onAnswer={(answer) => void run((place) => answerQuestion(place, answer))}
            />
          ))}
          {aboutLabels.length > 0 ? (
            <LabelChecklist
              questions={aboutLabels}
              isPending={acting}
              onAnswer={(answers) => void run((place) => answerLabels(place, answers))}
            />
          ) : null}
        </div>
      </Section>

      <Section title={sectionCopy.tables} count={report.tables.length}>
        <ul className={styles.list}>
          {report.tables.map((table) => (
            <TableItem key={table.name} table={table} folder={folder} />
          ))}
        </ul>
      </Section>

      <Section title={sectionCopy.documents} count={report.documents.length}>
        <ul className={styles.list}>
          {report.documents.map((file) => (
            <DocumentItem key={file.path} file={file} types={types} folder={folder} />
          ))}
        </ul>
      </Section>

      <Section
        title={sectionCopy.notLoaded}
        count={report.not_loaded.length}
        action={
          canRetry.length > 1 ? (
            <Button variant="quiet" isPending={acting} onPress={() => void run((place) => retryFiles(place, []))}>
              {listCopy.retryAll}
            </Button>
          ) : null
        }
      >
        <ul className={styles.list}>
          {report.not_loaded.map((file) => (
            <FileItem key={file.path} name={shownName(file.path)} note={file.note}>
              {file.can_retry ? (
                <Button
                  variant="quiet"
                  isPending={acting}
                  aria-label={listCopy.retryLabel(shownName(file.path))}
                  onPress={() => void run((place) => retryFiles(place, [file.path]))}
                >
                  {listCopy.retry}
                </Button>
              ) : null}
            </FileItem>
          ))}
        </ul>
      </Section>

      <Section title={sectionCopy.waiting} count={waiting.length}>
        <FileList files={waiting} />
      </Section>

      <FolderDetails report={report} folder={folder} />
    </>
  );
}
