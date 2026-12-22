import { useContext } from 'react';
import { KeepsFilesContext } from '../../lib/keepsFiles.ts';
import styles from './StorageNote.module.css';

export interface StorageNoteProps {
  /** Where the files are kept and how to delete them (`copy/fileHistory.ts`). */
  text: string;
}

/** Says that added files stay on this PC. The demo keeps none, so it shows nothing. */
export function StorageNote({ text }: Readonly<StorageNoteProps>) {
  if (!useContext(KeepsFilesContext)) return null;
  return <p className={styles.note}>{text}</p>;
}
