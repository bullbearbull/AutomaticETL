import { useEffect, useState } from 'react';
import { tabLabels } from '../copy/common.ts';
import { hashForTab } from '../app/tabAddress.ts';
import { Button, Icon, VisuallyHidden, type IconName } from '../components/index.ts';
import { PROJECT_URL } from './config.ts';
import { demoCopy } from './copy.ts';
import type { EngineClient, EngineStatus } from './engineClient.ts';
import { loadSampleFiles, samplesByTab, sampleTabs, type SampleTabId } from './samples.ts';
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

/** The strip above the app: what the demo is, the engine's state and the sample files. */
export function DemoBanner({ engine }: Readonly<{ engine: EngineClient }>) {
  const [status, setStatus] = useState<EngineStatus>(() => engine.status());
  const [sampleNotice, setSampleNotice] = useState<string | null>(null);
  const [busyTab, setBusyTab] = useState<SampleTabId | null>(null);

  useEffect(() => {
    setStatus(engine.status());
    return engine.subscribe(setStatus);
  }, [engine]);

  const putSamples = async (tab: SampleTabId) => {
    setSampleNotice(null);
    setBusyTab(tab);
    try {
      const filesPromise = loadSampleFiles(samplesByTab[tab], document.baseURI, (input, init) => fetch(input, init));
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
      setBusyTab(null);
    }
  };

  const tone = toneOf[status.state];

  return (
    <section className={styles.banner} aria-label={demoCopy.regionLabel}>
      <div className={styles.text}>
        <p className={styles.lead}>
          <span className={styles.badge}>{demoCopy.badge}</span> {demoCopy.lead}
        </p>
        <p className={styles.limits}>
          {demoCopy.limits}{' '}
          <a className={styles.link} href={PROJECT_URL} target="_blank" rel="noopener noreferrer">
            {demoCopy.install}
            <Icon name="external" />
            <VisuallyHidden>{demoCopy.installHint}</VisuallyHidden>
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
        <div className={styles.samples}>
          {sampleTabs.map((tab) => (
            <Button key={tab} isDisabled={busyTab !== null} onPress={() => void putSamples(tab)}>
              {demoCopy.sampleButton[tab]}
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
