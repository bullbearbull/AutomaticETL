import { useId } from 'react';
import { correctDocument, type FolderChoice, type FolderDocument } from './api.ts';
import { labelCopy } from './copy.ts';
import { FixableItem, Tags, useWritten } from './FixForm.tsx';
import styles from './FolderTab.module.css';
import type { FolderModel } from './useFolder.ts';
import { documentFix, documentLabels, shownName } from './view.ts';

/** A document with its type and date, which the user can correct. */
export function DocumentItem({
  file,
  types,
  folder,
}: Readonly<{ file: FolderDocument; types: readonly FolderChoice[]; folder: FolderModel }>) {
  const { acting, run } = folder;
  const { opened, written, write, open } = useWritten(documentLabels(file, types));
  const typeId = useId();
  const dateId = useId();
  const save = () => {
    const fix = documentFix(file, opened, written);
    return fix ? run((place) => correctDocument(place, fix)) : Promise.resolve(true);
  };
  return (
    <FixableItem
      name={shownName(file.path)}
      hint={labelCopy.documentHint}
      isPending={acting}
      onSave={save}
      onOpen={open}
      fields={
        <div className={styles.fixFields}>
          <div className={styles.field}>
            <label htmlFor={typeId} className={styles.label}>
              {labelCopy.type}
            </label>
            <select
              id={typeId}
              className={styles.select}
              value={written.type}
              onChange={(event) => write({ ...written, type: event.target.value })}
            >
              {opened.type ? null : <option value="">{labelCopy.noType}</option>}
              {types.map((one) => (
                <option key={one.value} value={one.value}>
                  {one.label}
                </option>
              ))}
            </select>
          </div>
          <div className={styles.field}>
            <label htmlFor={dateId} className={styles.label}>
              {labelCopy.date}
            </label>
            <input
              id={dateId}
              type="date"
              className={styles.select}
              value={written.date}
              onChange={(event) => write({ ...written, date: event.target.value })}
            />
          </div>
        </div>
      }
    >
      <Tags tags={[file.type, file.date]} />
      {file.note ? <span className={styles.note}>{file.note}</span> : null}
    </FixableItem>
  );
}
