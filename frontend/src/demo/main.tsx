/**
 * Entry of the in-browser demo (demo.html). It answers the screen's `/api/*`
 * requests with the Python engine running in a worker, then shows the same
 * App as `autoetl ui`, with a strip on top that explains the demo.
 */
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import '../styles/tokens.css';
import '../styles/base.css';
import { App } from '../app/App.tsx';
import { tabIds } from '../copy/common.ts';
import { KeepsFilesContext } from '../lib/keepsFiles.ts';
import { createDemoFetch } from './bridge.ts';
import { WHEEL_MANIFEST_PATH } from './config.ts';
import { demoCopy } from './copy.ts';
import { DemoBanner } from './DemoBanner.tsx';
import { createEngineClient, type EngineClient } from './engineClient.ts';
import { readManifest } from './manifest.ts';
import { createBrowserScanReader } from './ocr/browser.ts';
import { createOcrStatus } from './ocr/status.ts';
import { withScanReading } from './scanReading.ts';
import EngineWorker from './worker.ts?worker&inline';

const realFetch = globalThis.fetch.bind(globalThis);
// The worker's code is built into this file and started from a blob. A blob worker
// takes the page's Content-Security-Policy (a worker started from a file would not),
// so the engine cannot connect to another site or start a worker that could.
const worker = new EngineWorker({ name: 'autoetl-engine' });
const engine = createEngineClient(worker);
// Scanned pages are read in this browser after the engine marks them (see scanReading.ts).
const ocrStatus = createOcrStatus();
const readScans = createBrowserScanReader(realFetch, ocrStatus);
globalThis.fetch = createDemoFetch(withScanReading(engine.request, readScans), realFetch, window.location.origin);

async function startEngine(client: EngineClient) {
  try {
    const response = await realFetch(new URL(WHEEL_MANIFEST_PATH, document.baseURI));
    if (!response.ok) {
      client.fail(demoCopy.manifestFailed(response.status));
      return;
    }
    const files = readManifest(await response.json(), new URL(WHEEL_MANIFEST_PATH, document.baseURI).href);
    client.start({ type: 'init', ...files });
  } catch (error) {
    client.fail(error instanceof Error ? error.message : String(error));
  }
}

// A page in the browser has no folder on this computer to look after.
const demoTabs = tabIds.filter((id) => id !== 'folder');

const root = document.getElementById('root');
if (root) {
  createRoot(root).render(
    <StrictMode>
      <DemoBanner engine={engine} ocr={ocrStatus} />
      <KeepsFilesContext value={false}>
        <App tabs={demoTabs} />
      </KeepsFilesContext>
    </StrictMode>,
  );
}

await startEngine(engine);
