import { useRef, useState, type ReactNode } from 'react';
import { Button } from '../../components/index.ts';
import type { LabelTag } from './api.ts';
import { labelCopy } from './copy.ts';
import styles from './FolderTab.module.css';

/** Labels in one line, each with a mark when the AI put it on. */
export function Tags({ tags }: Readonly<{ tags: readonly (LabelTag | null)[] }>) {
  const found = tags.filter((tag) => tag !== null);
  if (found.length === 0) return null;
  return (
    <span className={styles.tags}>
      {found.map((tag) => (
        <span key={tag.value} className={styles.tag}>
          {tag.value}
          {tag.made_by === 'ai' ? <ByAi /> : null}
        </span>
      ))}
    </span>
  );
}

export function ByAi() {
  return (
    <>
      {' '}
      <span className={styles.byAi}>{labelCopy.byAi}</span>
    </>
  );
}

/**
 * What is written in a form, next to what its fields held when it was opened.
 * The AI may put a label on meanwhile; that is not a change the user made.
 */
export function useWritten<T>(now: T) {
  const [{ opened, written }, setForm] = useState({ opened: now, written: now });
  return {
    opened,
    written,
    write: (next: T) => setForm({ opened, written: next }),
    open: () => setForm({ opened: now, written: now }),
  };
}

export interface FixableItemProps {
  name: string;
  /** What is shown under the name. */
  children: ReactNode;
  /** The fields; shown after [고치기] is pressed. */
  fields: ReactNode;
  /** What a correction changes besides this item. */
  hint: string;
  isPending: boolean;
  /** Saves what was changed and resolves to whether that worked. */
  onSave: () => Promise<boolean>;
  /** Sets the fields to what is known now. */
  onOpen: () => void;
}

/** One line of a list whose labels can be corrected in place. */
export function FixableItem({
  name,
  children,
  fields,
  hint,
  isPending,
  onSave,
  onOpen,
}: Readonly<FixableItemProps>) {
  const [isOpen, setOpen] = useState(false);
  const toggle = useRef<HTMLDivElement>(null);
  const close = () => {
    // The pressed button goes away with the form, so the keyboard goes back to [고치기].
    toggle.current?.querySelector('button')?.focus();
    setOpen(false);
  };
  return (
    <li className={styles.item}>
      <div className={styles.itemHead}>
        <div className={styles.fileText}>
          <span className={styles.name}>{name}</span>
          {children}
        </div>
        <div ref={toggle}>
          <Button
            variant="quiet"
            aria-expanded={isOpen}
            aria-label={labelCopy.fixOf(name)}
            onPress={() => {
              if (!isOpen) onOpen();
              setOpen(!isOpen);
            }}
          >
            {labelCopy.fix}
          </Button>
        </div>
      </div>
      {isOpen ? (
        <form
          className={styles.fixForm}
          aria-label={labelCopy.fixOf(name)}
          onSubmit={(event) => {
            event.preventDefault();
            if (isPending) return;
            void onSave().then((done) => {
              if (done) close();
            });
          }}
        >
          {fields}
          <p className={styles.note}>{hint}</p>
          <div className={styles.buttons}>
            <Button type="submit" isPending={isPending}>
              {labelCopy.save}
            </Button>
            <Button variant="quiet" onPress={close}>
              {labelCopy.cancel}
            </Button>
          </div>
        </form>
      ) : null}
    </li>
  );
}
