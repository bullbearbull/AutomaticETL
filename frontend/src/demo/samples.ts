/**
 * The demo strip's sample buttons: the practice files every start screen
 * offers (src/lib/samples.ts), plus a scanned page that shows reading text on
 * scans in the browser (frontend/demo-public/samples/).
 */
import { samplesByTab, type SampleFile } from '../lib/samples.ts';
import type { FileTabId } from '../lib/tabFormats.ts';

export { loadSampleFiles, type SampleFile } from '../lib/samples.ts';

export type SampleTabId = FileTabId;

/** A sample button: `scan` puts a scanned PDF into the extract tab. */
export type SampleSetId = SampleTabId | 'scan';

/** The sample buttons, in the order the demo strip shows them. */
export const sampleSets: readonly SampleSetId[] = ['extract', 'scan', 'database', 'search'];

/** The tab each sample button opens. */
export const sampleTabOf: Record<SampleSetId, SampleTabId> = {
  extract: 'extract',
  scan: 'extract',
  database: 'database',
  search: 'search',
};

export const samplesBySet: Record<SampleSetId, readonly SampleFile[]> = {
  ...samplesByTab,
  // Page 1 of support-report.pdf printed and scanned (an image only, no text layer).
  scan: [{ path: 'support-report-scan.pdf', name: '고객상담_운영보고서_스캔본.pdf', type: 'application/pdf' }],
};
