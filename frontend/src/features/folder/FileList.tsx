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

export interface FileItemProps {
  name: string;
  /** The line under the name. */
  note?: string;
  /** A button at the right end. */
  children?: ReactNode;
}

/** One line of a list: a name, something about it, and what can be done with it. */
export function FileItem({ name, note = '', children = null }: Readonly<FileItemProps>) {
  return (
    <li className={styles.fileItem}>
      <div className={styles.fileText}>
        <span className={styles.name}>{name}</span>
        {note ? <span className={styles.note}>{note}</span> : null}
      </div>
      {children}
    </li>
  );
}

/** Files by their path in the folder, each with the server's note about it. */
export function FileList({ files }: Readonly<{ files: readonly FolderFile[] }>) {
  return (
    <ul className={styles.list}>
      {files.map((file) => (
        <FileItem key={file.path} name={shownName(file.path)} note={file.note} />
      ))}
    </ul>
  );
}
