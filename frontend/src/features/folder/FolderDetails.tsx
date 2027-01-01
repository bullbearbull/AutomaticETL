import { useState } from 'react';
import { Button, ConfirmDialog, Details } from '../../components/index.ts';
import { answerQuestion, rebuildFolder, type FolderAnswer, type FolderReport } from './api.ts';
import { choiceLabels, listCopy, placesCopy, sectionCopy } from './copy.ts';
import { FileList, Section } from './FileList.tsx';
import styles from './FolderTab.module.css';
import type { FolderModel } from './useFolder.ts';
import { shownName } from './view.ts';

/** The question about files that left the folder keeps one id, also when nothing is asked. */
const GONE_ID = 'gone';

/** What most people never need: copies, kept files, earlier answers and where the DB is. */
export function FolderDetails({ report, folder }: Readonly<{ report: FolderReport; folder: FolderModel }>) {
  const { acting, run } = folder;
  const [asking, setAsking] = useState(false);
  return (
    <Details className={styles.details}>
      <div className={styles.detailsBody}>
        <Section title={sectionCopy.copies} count={report.copies.length}>
          <FileList files={report.copies} note={(file) => listCopy.copyOf(file.note)} />
        </Section>

        <Section title={sectionCopy.kept} count={report.kept.length}>
          <FileList
            files={report.kept}
            action={(file) => (
              <Button
                variant="quiet"
                isPending={acting}
                aria-label={listCopy.removeLabel(shownName(file.path))}
                onPress={() =>
                  void run(() => answerQuestion({ id: GONE_ID, choice: 'remove', items: [file.path] }))
                }
              >
                {listCopy.remove}
              </Button>
            )}
          />
        </Section>

        <Section title={sectionCopy.answers} count={report.answers.length}>
          <ul className={styles.list}>
            {report.answers.map((answer) => (
              <AnswerItem
                key={answer.id}
                answer={answer}
                isPending={acting}
                onChange={(choice) => void run(() => answerQuestion({ id: answer.id, choice }))}
              />
            ))}
          </ul>
        </Section>

        <section className={styles.section} aria-labelledby="folder-places">
          <h3 id="folder-places" className={styles.heading}>
            {sectionCopy.places}
          </h3>
          <dl className={styles.places}>
            <dt>{placesCopy.data}</dt>
            <dd>{report.data_db}</dd>
            <dt>{placesCopy.documents}</dt>
            <dd>{report.documents_db}</dd>
          </dl>
          <div className={styles.buttons}>
            <Button isPending={acting} onPress={() => setAsking(true)}>
              {placesCopy.rebuild}
            </Button>
          </div>
        </section>
      </div>
      <ConfirmDialog
        isOpen={asking}
        onOpenChange={setAsking}
        title={placesCopy.rebuildTitle}
        actions={[
          { label: placesCopy.rebuild, primary: true, onAction: () => void run(rebuildFolder) },
        ]}
      >
        <p className={styles.note}>{placesCopy.rebuildBody}</p>
      </ConfirmDialog>
    </Details>
  );
}

function AnswerItem({
  answer,
  isPending,
  onChange,
}: Readonly<{ answer: FolderAnswer; isPending: boolean; onChange: (choice: string) => void }>) {
  const joined = answer.choice === 'together';
  const other = joined ? 'apart' : 'together';
  const label = choiceLabels[other] ?? other;
  const tables = answer.tables.join(', ');
  return (
    <li className={styles.fileItem}>
      <div className={styles.fileText}>
        <span className={styles.name}>{tables}</span>
        <span className={styles.note}>{joined ? listCopy.joined : listCopy.apart}</span>
      </div>
      <Button
        variant="quiet"
        isPending={isPending}
        aria-label={listCopy.changeLabel(tables, label)}
        onPress={() => onChange(other)}
      >
        {label}
      </Button>
    </li>
  );
}
