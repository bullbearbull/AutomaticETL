/**
 * Made-up practice files (frontend/public/samples/, shipped with the screen).
 * The names on disk are ASCII so the paths stay the same on every OS, and
 * each file gets its Korean name in the tab.
 */
import { errorFromResponse } from './errors.ts';
import type { FileTabId } from './tabFormats.ts';

/** Where the files are, relative to the built page's files. */
export const SAMPLES_PATH = 'samples/';

/**
 * Put before the names on the start screens. Files are kept by name as
 * versions of one file, so a practice 고객.csv must not join the user's own.
 */
export const SAMPLE_NAME_PREFIX = '예제_';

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

export const samplesByTab: Record<FileTabId, readonly SampleFile[]> = {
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

/** Downloads `samples` from the samples/ folder under `baseUrl` as `File`s. Throws an `AppError`. */
export async function loadSampleFiles(
  samples: readonly SampleFile[],
  baseUrl: string,
  fetchImpl: typeof fetch,
  namePrefix = '',
): Promise<File[]> {
  return Promise.all(
    samples.map(async (sample) => {
      const response = await fetchImpl(new URL(`${SAMPLES_PATH}${sample.path}`, baseUrl));
      if (!response.ok) throw errorFromResponse(response.status, sample.path);
      const blob = await response.blob();
      return new File([blob], `${namePrefix}${sample.name}`, { type: sample.type });
    }),
  );
}
