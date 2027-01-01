import { useId, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import { Button } from '../../components/index.ts';
import type { FolderQuestion } from './api.ts';
import { labelCopy } from './copy.ts';
import styles from './FolderTab.module.css';
import { chosenLabels, labelRows, type LabelRow } from './view.ts';

/** A long list shows a part at a time, and only what is shown is confirmed. */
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
  const [most, setMost] = useState(ROWS_AT_ONCE);
  const list = useRef<HTMLUListElement>(null);
  const titleId = useId();
  const rows = labelRows(questions);
  const shown = rows.slice(0, most);
  const { answers, count } = chosenLabels(shown, edits);
  const isSuggested = questions.some((question) => question.suggested_by === 'ai');
  const showMore = () => {
    flushSync(() => setMost(shown.length + ROWS_AT_ONCE));
    // The button may be gone now, and the user goes on with the first new row.
    list.current?.children[shown.length]?.querySelector<HTMLElement>('select, input')?.focus();
  };
  return (
    <section aria-labelledby={titleId} className={styles.question}>
      <p id={titleId} className={styles.name}>
        {labelCopy.title(rows.length)}
      </p>
      <p className={styles.note}>{isSuggested ? labelCopy.hint : labelCopy.hintUnsure}</p>
      <ul ref={list} className={styles.labelRows}>
        {shown.map((row) => (
          <Row
            key={row.path}
            row={row}
            edits={edits}
            onEdit={(id, value) => setEdits((current) => ({ ...current, [id]: value }))}
          />
        ))}
      </ul>
      <div className={styles.buttons}>
        <Button isPending={isPending} isDisabled={count === 0} onPress={() => onAnswer(answers)}>
          {labelCopy.use(count)}
        </Button>
        {rows.length > shown.length ? (
          <Button variant="quiet" onPress={showMore}>
            {labelCopy.more(rows.length - shown.length)}
          </Button>
        ) : null}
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
