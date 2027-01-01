import { useId, useState } from 'react';
import { Input, Label, TextField } from 'react-aria-components';
import { Button, Details } from '../../components/index.ts';
import type { FolderChoice, FolderQuestion, QuestionAnswer } from './api.ts';
import { choiceLabels, questionCopy } from './copy.ts';
import styles from './FolderTab.module.css';
import { questionItem, questionText } from './view.ts';

const SHOWN_ITEMS = 5;

export interface QuestionCardProps {
  question: FolderQuestion;
  /** True while a request runs; a press does nothing then. */
  isPending: boolean;
  onAnswer: (answer: QuestionAnswer) => void;
}

/** One thing only the user can decide, with a button for each answer. */
export function QuestionCard({ question, isPending, onAnswer }: Readonly<QuestionCardProps>) {
  const [name, setName] = useState(question.suggested_name);
  const titleId = useId();
  const { title, hint } = questionText(question);
  const first = question.items.slice(0, SHOWN_ITEMS);
  const rest = question.items.slice(SHOWN_ITEMS);
  return (
    <section aria-labelledby={titleId} className={styles.question}>
      <p id={titleId} className={styles.name}>
        {title}
      </p>
      <Items kind={question.kind} items={first} />
      {rest.length > 0 ? (
        <Details summary={questionCopy.more(rest.length)}>
          <Items kind={question.kind} items={rest} />
        </Details>
      ) : null}
      {hint ? <p className={styles.note}>{hint}</p> : null}
      {question.kind === 'join' ? (
        <TextField value={name} onChange={setName} className={styles.field}>
          <Label className={styles.label}>{questionCopy.join.name}</Label>
          <Input className={`${styles.input} ${styles.nameInput}`} autoComplete="off" spellCheck={false} />
        </TextField>
      ) : null}
      <div className={styles.buttons}>
        {question.choices.map((choice) => (
          <Button
            key={choice.value}
            isPending={isPending}
            aria-describedby={titleId}
            onPress={() =>
              onAnswer({
                id: question.id,
                choice: choice.value,
                ...(choice.value === 'together' ? { name } : {}),
                // Only what this card lists: a file that went missing a moment ago is asked about next.
                ...(question.kind === 'gone' ? { items: question.items } : {}),
              })
            }
          >
            {choiceText(question, choice)}
          </Button>
        ))}
      </div>
    </section>
  );
}

function choiceText(question: FolderQuestion, choice: FolderChoice): string {
  const label = choiceLabels[choice.value] ?? choice.label;
  return choice.value === question.suggested ? questionCopy.suggested(label) : label;
}

function Items({ kind, items }: Readonly<Pick<FolderQuestion, 'kind' | 'items'>>) {
  return (
    <ul className={styles.questionItems}>
      {items.map((item) => (
        <li key={item}>{questionItem(kind, item)}</li>
      ))}
    </ul>
  );
}
