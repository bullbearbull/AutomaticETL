import { useEffect, useState } from 'react';
import { tabLabels } from '../copy/common.ts';
import { hashForTab } from '../app/tabAddress.ts';
import { Button, Icon, type IconName } from '../components/index.ts';
import { INSTALL_PAGE } from './config.ts';
import { demoCopy } from './copy.ts';
import type { EngineClient, EngineStatus } from './engineClient.ts';
import type { OcrStatus, OcrStatusStore } from './ocr/status.ts';
import { loadSampleFiles, samplesBySet, sampleSets, sampleTabOf, type SampleSetId, type SampleTabId } from './samples.ts';
import styles from './DemoBanner.module.css';

/** How long to wait for a tab to open and show its file input. */
const INPUT_WAIT_MS = 10_000;
const INPUT_POLL_MS = 100;

type Tone = 'busy' | 'done' | 'error';

const toneOf: Record<EngineStatus['state'], Tone> = { loading: 'busy', ready: 'done', failed: 'error' };
const toneIcon: Record<Tone, IconName> = { busy: 'spinner', done: 'check', error: 'error' };

function statusText(status: EngineStatus): string {
  if (status.state === 'ready') return demoCopy.ready;
  if (status.state === 'failed') return demoCopy.failed;
  return demoCopy.loading[status.phase];
}

/** The scan-reading line, or null when nothing is being read. */
function ocrText(status: OcrStatus): string | null {
  if (status.state === 'preparing') return demoCopy.ocr.preparing(status.megabytes);
  if (status.state === 'reading') {
    return demoCopy.ocr.reading(status.done + 1, status.total, demoCopy.ocr.backend[status.backend]);
  }
  return null;
}

/** The file input of the open tab, once the tab `tab` is the open one. */
function openTabFileInput(tab: SampleTabId): HTMLInputElement | null {
  const selected = document.querySelector('[role="tab"][aria-selected="true"]');
  if (selected?.textContent?.trim() !== tabLabels[tab]) return null;
  for (const panel of document.querySelectorAll<HTMLElement>('[role="tabpanel"]')) {
    if (panel.hidden || panel.inert) continue;
    const input = panel.querySelector<HTMLInputElement>('input[type="file"]:not([disabled])');
    if (input) return input;
  }
  return null;
}

function waitForFileInput(tab: SampleTabId): Promise<HTMLInputElement | null> {
  const deadline = Date.now() + INPUT_WAIT_MS;
  return new Promise((resolve) => {
    const check = () => {
      const input = openTabFileInput(tab);
      if (input || Date.now() >= deadline) resolve(input);
      else window.setTimeout(check, INPUT_POLL_MS);
    };
    check();
  });
}

/** Puts `files` into `input` as if they had been picked, so the tab's own handler runs. */
function putFiles(input: HTMLInputElement, files: File[]) {
  const transfer = new DataTransfer();
  for (const file of files) transfer.items.add(file);
  input.files = transfer.files;
  input.dispatchEvent(new Event('change', { bubbles: true }));
}

/** The strip above the app: what the demo is, the engine's state, scan reading and the sample files. */
export function DemoBanner({ engine, ocr }: Readonly<{ engine: EngineClient; ocr: OcrStatusStore }>) {
  const [status, setStatus] = useState<EngineStatus>(() => engine.status());
  const [ocrStatus, setOcrStatus] = useState<OcrStatus>(() => ocr.get());
  const [sampleNotice, setSampleNotice] = useState<string | null>(null);
  const [busySet, setBusySet] = useState<SampleSetId | null>(null);

  useEffect(() => {
    setStatus(engine.status());
    return engine.subscribe(setStatus);
  }, [engine]);

  useEffect(() => {
    setOcrStatus(ocr.get());
    return ocr.subscribe(setOcrStatus);
  }, [ocr]);

  const putSamples = async (set: SampleSetId) => {
    const tab = sampleTabOf[set];
    setSampleNotice(null);
    setBusySet(set);
    try {
      const filesPromise = loadSampleFiles(samplesBySet[set], document.baseURI, (input, init) => fetch(input, init));
      if (window.location.hash !== hashForTab(tab)) window.location.hash = hashForTab(tab);
      const [files, input] = await Promise.all([filesPromise, waitForFileInput(tab)]);
      if (input === null) {
        setSampleNotice(demoCopy.sampleNoInput);
        return;
      }
      putFiles(input, files);
    } catch {
      setSampleNotice(demoCopy.sampleFailed);
    } finally {
      setBusySet(null);
    }
  };

  const tone = toneOf[status.state];
  const reading = ocrText(ocrStatus);

  return (
    <section className={styles.banner} aria-label={demoCopy.regionLabel}>
      <div className={styles.text}>
        <p className={styles.lead}>
          <span className={styles.badge}>{demoCopy.badge}</span> {demoCopy.lead}
        </p>
        <p className={styles.limits}>
          {demoCopy.limits}{' '}
          <a className={styles.link} href={INSTALL_PAGE}>
            {demoCopy.install}
          </a>
        </p>
      </div>
      <div className={styles.actions}>
        <div className={styles.statusRow}>
          <output className={styles.status} data-tone={tone}>
            <Icon name={toneIcon[tone]} />
            <span>{statusText(status)}</span>
          </output>
          {status.state === 'failed' ? (
            <Button onPress={() => window.location.reload()}>{demoCopy.reload}</Button>
          ) : null}
        </div>
        {reading ? (
          <output className={styles.status} data-tone="busy">
            <Icon name="spinner" />
            <span>{reading}</span>
          </output>
        ) : null}
        <div className={styles.samples}>
          {sampleSets.map((set) => (
            <Button key={set} isDisabled={busySet !== null} onPress={() => void putSamples(set)}>
              {demoCopy.sampleButton[set]}
            </Button>
          ))}
        </div>
        {sampleNotice ? (
          <p className={styles.notice} role="alert">
            {sampleNotice}
          </p>
        ) : null}
      </div>
    </section>
  );
}
