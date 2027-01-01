import { useId, useState } from 'react';
import { Button } from '../../components/index.ts';
import type { FolderQuestion } from './api.ts';
import { labelCopy } from './copy.ts';
import styles from './FolderTab.module.css';
import { chosenLabels, labelRows, type LabelRow } from './view.ts';

/** A long list is confirmed a part at a time, so nothing is confirmed unseen. */
const ROWS_AT_ONCE = 20;

export interface LabelChecklistProps {
  /** The questions about types and dates of documents. */
  questions: readonly FolderQuestion[];
  isPending: boolean;
  /** The answers by the questions' ids. */
  onAnswer: (answers: Readonly<Record<string, string>>) => void;
}

/** What the AI suggested for the documents, to be confirmed or corrected all at once. */
export function LabelChecklist({ questions, isPending, onAnswer }: Readonly<LabelChecklistProps>) {
  const [edits, setEdits] = useState<Readonly<Record<string, string>>>({});
  const titleId = useId();
  const rows = labelRows(questions);
  const shown = rows.slice(0, ROWS_AT_ONCE);
  const { answers, count } = chosenLabels(shown, edits);
  const isSuggested = questions.some((question) => question.suggested_by === 'ai');
  return (
    <section aria-labelledby={titleId} className={styles.question}>
      <p id={titleId} className={styles.name}>
        {labelCopy.title(rows.length)}
      </p>
      <p className={styles.note}>{isSuggested ? labelCopy.hint : labelCopy.hintUnsure}</p>
      <ul className={styles.labelRows}>
        {shown.map((row) => (
          <Row
            key={row.path}
            row={row}
            edits={edits}
            onEdit={(id, value) => setEdits((current) => ({ ...current, [id]: value }))}
          />
        ))}
      </ul>
      {rows.length > shown.length ? (
        <p className={styles.note}>{labelCopy.later(rows.length - shown.length)}</p>
      ) : null}
      <div className={styles.buttons}>
        <Button isPending={isPending} isDisabled={count === 0} onPress={() => onAnswer(answers)}>
          {labelCopy.use(count)}
        </Button>
      </div>
    </section>
  );
}

function Row({
  row,
  edits,
  onEdit,
}: Readonly<{
  row: LabelRow;
  edits: Readonly<Record<string, string>>;
  onEdit: (id: string, value: string) => void;
}>) {
  const { name, type, date } = row;
  return (
    <li className={styles.labelRow}>
      <span className={styles.name}>{name}</span>
      <div className={styles.labelFields}>
        {type ? (
          <select
            className={styles.select}
            aria-label={labelCopy.typeOf(name)}
            value={edits[type.id] ?? type.suggested}
            onChange={(event) => onEdit(type.id, event.target.value)}
          >
            {type.suggested ? null : <option value="">{labelCopy.choose}</option>}
            {type.choices.map((choice) => (
              <option key={choice.value} value={choice.value}>
                {choice.label}
              </option>
            ))}
          </select>
        ) : null}
        {date ? (
          <input
            type="date"
            className={styles.select}
            aria-label={labelCopy.dateOf(name)}
            value={edits[date.id] ?? date.suggested}
            onChange={(event) => onEdit(date.id, event.target.value)}
          />
        ) : null}
      </div>
    </li>
  );
}
