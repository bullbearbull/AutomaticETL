import { useState, type ReactNode, type Ref } from 'react';
import { sampleCopy } from '../../copy/common.ts';
import { fileStorageCopy } from '../../copy/fileHistory.ts';
import { toAppError } from '../../lib/errors.ts';
import { loadSampleFiles, SAMPLE_NAME_PREFIX, type SampleFile } from '../../lib/samples.ts';
import { Button } from '../Button/Button.tsx';
import { ErrorNotice, type ErrorNoticeContent } from '../ErrorNotice/ErrorNotice.tsx';
import { FileDropZone } from '../FileDropZone/FileDropZone.tsx';
import { StorageNote } from '../StorageNote/StorageNote.tsx';
import styles from './StartScreen.module.css';

/** Headline, drop zone, and folded settings shown before any file is added. */
export interface StartScreenProps {
  /** Focus lands here when the last file leaves the list. */
  headingRef: Ref<HTMLHeadingElement>;
  onFiles: (files: File[]) => void;
  /** The practice files [예제로 해보기] adds, as if the user had picked them. */
  samples: readonly SampleFile[];
  /** Headline text and the two hint lines under the drop zone button. */
  copy: { title: string; lead: string; formats: string; limits: string };
  /** The 세부 설정 panel, shared with the workspace. */
  settings: ReactNode;
  /** A problem to know about before adding files, shown above the drop zone. */
  problem?: ErrorNoticeContent | null;
  /** Extra content between the drop zone and 세부 설정 (e.g. the DB purpose selector). */
  children?: ReactNode;
}

export function StartScreen({
  headingRef,
  onFiles,
  samples,
  copy,
  settings,
  problem = null,
  children,
}: Readonly<StartScreenProps>) {
  const [loading, setLoading] = useState(false);
  const [sampleProblem, setSampleProblem] = useState<ErrorNoticeContent | null>(null);

  const addSamples = async () => {
    setSampleProblem(null);
    setLoading(true);
    try {
      const files = await loadSampleFiles(
        samples,
        // The page also opens at `/`, but its files are always under the build's base (/next/).
        new URL(import.meta.env.BASE_URL, document.baseURI).href,
        (input, init) => fetch(input, init),
        SAMPLE_NAME_PREFIX,
      );
      onFiles(files);
    } catch (error) {
      setSampleProblem(toAppError(error));
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className={styles.root}>
      <div className={styles.inner}>
        <header className={styles.header}>
          <h2 ref={headingRef} tabIndex={-1} className={styles.title}>
            {copy.title}
          </h2>
          <p className={styles.lead}>{copy.lead}</p>
        </header>
        {problem ? <ErrorNotice error={problem} /> : null}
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
        <div className={styles.samples}>
          <Button isDisabled={loading} onPress={() => void addSamples()}>
            {loading ? sampleCopy.loading : sampleCopy.button}
          </Button>
          <p className={styles.samplesHint}>{sampleCopy.hint}</p>
        </div>
        {sampleProblem ? <ErrorNotice error={sampleProblem} /> : null}
        {children}
        <div className={styles.settings}>{settings}</div>
      </div>
    </div>
  );
}
