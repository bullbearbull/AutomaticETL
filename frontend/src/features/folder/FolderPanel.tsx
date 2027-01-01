import { useState } from 'react';
import { Input, Label, Text, TextField } from 'react-aria-components';
import { Button, StatusBar } from '../../components/index.ts';
import { chooseFolder, openFolder, type FolderView } from './api.ts';
import { folderCopy } from './copy.ts';
import styles from './FolderTab.module.css';
import type { FolderModel } from './useFolder.ts';
import { statusLine } from './view.ts';

/** The folder in use, the button that opens it, and what is happening with it. */
export function FolderPanel({ view, folder }: Readonly<{ view: FolderView; folder: FolderModel }>) {
  const { acting, run } = folder;
  const [changing, setChanging] = useState(false);
  const status = statusLine(view, acting);
  return (
    <section className={styles.panel} aria-labelledby="folder-place">
      <div className={styles.panelBody}>
        <h3 id="folder-place" className={styles.heading}>
          {folderCopy.folderHeading}
        </h3>
        <p className={styles.path}>{view.folder}</p>
        <div className={styles.buttons}>
          <Button variant="primary" isPending={acting} onPress={() => void run(() => openFolder())}>
            {folderCopy.open}
          </Button>
          <Button aria-expanded={changing} onPress={() => setChanging((open) => !open)}>
            {folderCopy.change}
          </Button>
        </div>
        {changing ? <FolderPicker view={view} folder={folder} onDone={() => setChanging(false)} /> : null}
        {view.notice ? <p className={styles.notice}>{view.notice}</p> : null}
      </div>
      <StatusBar message={status.message} tone={status.tone} />
    </section>
  );
}

function FolderPicker({
  view,
  folder,
  onDone,
}: Readonly<{ view: FolderView; folder: FolderModel; onDone: () => void }>) {
  const { acting, run } = folder;
  const [written, setWritten] = useState('');
  const use = async (path: string) => {
    if (await run(() => chooseFolder(path))) onDone();
  };
  return (
    <form
      className={styles.picker}
      onSubmit={(event) => {
        event.preventDefault();
        if (written.trim() !== '' && !acting) void use(written);
      }}
    >
      <TextField value={written} onChange={setWritten} autoFocus className={styles.field}>
        <Label className={styles.label}>{folderCopy.picker.label}</Label>
        <Input className={styles.input} autoComplete="off" spellCheck={false} />
        <Text slot="description" className={styles.note}>
          {folderCopy.picker.hint}
        </Text>
      </TextField>
      <div className={styles.buttons}>
        <Button type="submit" isPending={acting} isDisabled={written.trim() === ''}>
          {folderCopy.picker.use}
        </Button>
        {view.is_default ? null : (
          <Button variant="quiet" isPending={acting} onPress={() => void use('')}>
            {folderCopy.picker.useDefault}
          </Button>
        )}
      </div>
    </form>
  );
}
