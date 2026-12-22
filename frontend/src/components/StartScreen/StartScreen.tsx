import type { ReactNode, Ref } from 'react';
import { fileStorageCopy } from '../../copy/fileHistory.ts';
import { FileDropZone } from '../FileDropZone/FileDropZone.tsx';
import { StorageNote } from '../StorageNote/StorageNote.tsx';
import styles from './StartScreen.module.css';

/** Headline, drop zone, and folded settings shown before any file is added. */
export interface StartScreenProps {
  /** Focus lands here when the last file leaves the list. */
  headingRef: Ref<HTMLHeadingElement>;
  onFiles: (files: File[]) => void;
  /** Headline text and the two hint lines under the drop zone button. */
  copy: { title: string; lead: string; formats: string; limits: string };
  /** The 세부 설정 panel, shared with the workspace. */
  settings: ReactNode;
  /** Extra content between the drop zone and 세부 설정 (e.g. the DB purpose selector). */
  children?: ReactNode;
}

export function StartScreen({ headingRef, onFiles, copy, settings, children }: Readonly<StartScreenProps>) {
  return (
    <div className={styles.root}>
      <div className={styles.inner}>
        <header className={styles.header}>
          <h2 ref={headingRef} tabIndex={-1} className={styles.title}>
            {copy.title}
          </h2>
          <p className={styles.lead}>{copy.lead}</p>
        </header>
        <div className={styles.drop}>
          <FileDropZone
            onFiles={onFiles}
            hint={
              <>
                <span className={styles.hintLine}>{copy.formats}</span>
                <span className={styles.hintLine}>{copy.limits}</span>
              </>
            }
          />
          <StorageNote text={fileStorageCopy.beforeAdd} />
        </div>
        {children}
        <div className={styles.settings}>{settings}</div>
      </div>
    </div>
  );
}
