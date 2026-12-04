/**
 * Sample files the demo can put into a tab. All are made-up practice files
 * (frontend/demo-public/samples/); the names on disk are ASCII so the paths
 * stay the same on every OS, and each file gets its Korean name in the tab.
 */
import { SAMPLES_PATH } from './config.ts';

export type SampleTabId = 'extract' | 'database' | 'search';

export interface SampleFile {
  /** File name under samples/. */
  path: string;
  /** The name the tab shows. */
  name: string;
  type: string;
}

const PDF = 'application/pdf';
const DOCX = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document';
const CSV = 'text/csv';

export const sampleTabs: readonly SampleTabId[] = ['extract', 'database', 'search'];

export const samplesByTab: Record<SampleTabId, readonly SampleFile[]> = {
  extract: [{ path: 'support-report.pdf', name: '고객상담_운영보고서.pdf', type: PDF }],
  database: [
    { path: 'branches.csv', name: '지점.csv', type: CSV },
    { path: 'customers.csv', name: '고객.csv', type: CSV },
    { path: 'orders.csv', name: '주문.csv', type: CSV },
  ],
  search: [
    { path: 'privacy-guideline.pdf', name: '개인정보_처리지침.pdf', type: PDF },
    { path: 'records-rules.docx', name: '문서관리_규정.docx', type: DOCX },
    { path: 'travel-expense-rules.docx', name: '출장비_지급규정.docx', type: DOCX },
  ],
};

/** Downloads `samples` from the page's samples/ folder as `File`s. */
export async function loadSampleFiles(
  samples: readonly SampleFile[],
  pageUrl: string,
  fetchImpl: typeof fetch,
): Promise<File[]> {
  return Promise.all(
    samples.map(async (sample) => {
      const response = await fetchImpl(new URL(`${SAMPLES_PATH}${sample.path}`, pageUrl));
      if (!response.ok) throw new Error(`${sample.path}: HTTP ${response.status}`);
      const blob = await response.blob();
      return new File([blob], sample.name, { type: sample.type });
    }),
  );
}
