import type { AppError } from '../../lib/errors.ts';
import { fileExtension, MAX_UPLOAD_BYTES } from '../../lib/files.ts';
import {
  checkTotalUploadBytes,
  summarizeRejectedUploadFiles,
  TAB_EXTENSIONS,
  validateTabUploadFile,
} from '../../lib/tabFormats.ts';
import { searchErrorCopy } from './copy.ts';

/** Supported document formats for `/api/docindex/build` (`supported_extensions()`). */
export const SEARCH_EXTENSIONS = TAB_EXTENSIONS.search;

export const SUPPORTED_DOCUMENTS_LABEL =
  'PDF · 한글(HWP·HWPX) · 워드(DOC·DOCX) · 파워포인트(PPT·PPTX) · 엑셀(XLSX)';

export type SearchPageUnit = '쪽' | '슬라이드' | '시트';

type SearchDocFormat = 'pdf' | 'hwp' | 'word' | 'powerpoint' | 'excel';

/** The format a bare extension stands for, or `'pdf'` when it is not a document format. */
function docFormatForExtension(extension: string): SearchDocFormat {
  switch (extension) {
    case 'hwp':
    case 'hwpx':
      return 'hwp';
    case 'doc':
    case 'docx':
      return 'word';
    case 'ppt':
    case 'pptx':
      return 'powerpoint';
    case 'xlsx':
      return 'excel';
    default:
      return 'pdf';
  }
}

/**
 * The format a file name, dotted extension or bare extension stands for.
 * When it is not a known document format the answer is `pdf`, so a bare
 * extension is not parsed again as a file name.
 */
export function docFormatFor(formatOrName: string): SearchDocFormat {
  return docFormatForExtension(normalizeFormatKey(formatOrName));
}

/** Validates a single dropped or picked document before reading/sending. */
export function checkSearchFile(file: { name: string; size: number }): AppError | null {
  return validateTabUploadFile(file, {
    currentTab: 'search',
    supportedLabel: SUPPORTED_DOCUMENTS_LABEL,
    maxBytes: MAX_UPLOAD_BYTES,
    emptyError: searchErrorCopy.emptyFile,
  });
}

/** Summarizes skipped files in a mixed document upload while loading readable ones. */
export function buildRejectedSearchFilesError(
  rejected: ReadonlyArray<{ name: string; error: AppError }>,
  acceptedCount: number,
): AppError {
  return summarizeRejectedUploadFiles(rejected, acceptedCount, {
    currentTab: 'search',
    skippedWhat: (rejectedCount, nameSummary, keptCount) =>
      `넣은 문서 중 ${rejectedCount}개(${nameSummary})는 빼고 나머지 ${keptCount}개를 준비했어요`,
  });
}

/** Validates combined upload size against the server's 50MB total limit. */
export function checkCombinedUploadSize(
  files: ReadonlyArray<{ size: number }>,
  maxBytes: number = MAX_UPLOAD_BYTES,
): AppError | null {
  return checkTotalUploadBytes(files, maxBytes);
}

/** Extracts the display file name from a full or relative path. */
export function baseFileName(sourcePath: string): string {
  const name = sourcePath.split(/[\\/]/).pop() ?? '';
  return name || sourcePath;
}

/** A bare extension (`docx`), a dotted one (`.docx`) or a file name (`a.docx`), lower-cased. */
function normalizeFormatKey(formatOrName: string): string {
  if (formatOrName.startsWith('.')) return formatOrName.slice(1).toLowerCase();
  if (formatOrName.includes('.')) return fileExtension(formatOrName).slice(1).toLowerCase();
  return formatOrName.toLowerCase();
}

/** True for reflowable Word formats whose page numbers are estimated. */
export function isApproxPageFormat(formatOrName: string): boolean {
  const cleaned = normalizeFormatKey(formatOrName);
  return cleaned === 'doc' || cleaned === 'docx';
}

/** Returns the human-readable page unit matching the document format or file extension. */
export function pageUnitFor(formatOrName: string): SearchPageUnit {
  const cleaned = normalizeFormatKey(formatOrName);
  if (cleaned === 'ppt' || cleaned === 'pptx') return '슬라이드';
  if (cleaned === 'xlsx') return '시트';
  return '쪽';
}

/** Formats a single page (`3쪽`, `약 3쪽`) or span (`3–5쪽`, `약 3–5쪽`). */
export function formatPageRange(
  start: number,
  end: number,
  unit: SearchPageUnit = '쪽',
  approximate = false,
): string {
  const safeStart = Math.max(1, Math.trunc(start));
  const safeEnd = Math.max(safeStart, Math.trunc(end));
  const range = safeEnd > safeStart ? `${safeStart}–${safeEnd}${unit}` : `${safeStart}${unit}`;
  return approximate ? `약 ${range}` : range;
}
