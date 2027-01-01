import { useId, type ReactNode } from 'react';
import type { FolderFile } from './api.ts';
import styles from './FolderTab.module.css';
import { shownName } from './view.ts';

export interface SectionProps {
  title: string;
  /** Shown after the title; a section with nothing in it is left out. */
  count: number;
  /** A button for the whole list, at the right end of the title line. */
  action?: ReactNode;
  children: ReactNode;
}

/** One titled list of the tab. */
export function Section({ title, count, action = null, children }: Readonly<SectionProps>) {
  const id = useId();
  if (count === 0) return null;
  return (
    <section className={styles.section} aria-labelledby={id}>
      <div className={styles.sectionHead}>
        <h3 id={id} className={styles.heading}>
          {title} <span className="tabular-nums">{count.toLocaleString('ko-KR')}</span>
        </h3>
        {action}
      </div>
      {children}
    </section>
  );
}

export interface FileListProps {
  files: readonly FolderFile[];
  /** The line under a file's name. Defaults to the server's note. */
  note?: (file: FolderFile) => string;
  action?: (file: FolderFile) => ReactNode;
}

/** Files by their path in the folder, each with a line about it and a button. */
export function FileList({ files, note = (file) => file.note, action }: Readonly<FileListProps>) {
  return (
    <ul className={styles.list}>
      {files.map((file) => (
        <li key={file.path} className={styles.fileItem}>
          <div className={styles.fileText}>
            <span className={styles.name}>{shownName(file.path)}</span>
            {note(file) ? <span className={styles.note}>{note(file)}</span> : null}
          </div>
          {action?.(file)}
        </li>
      ))}
    </ul>
  );
}
