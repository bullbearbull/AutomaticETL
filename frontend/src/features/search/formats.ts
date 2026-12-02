import { AppError, fileTooLargeError, unsupportedFileError } from '../../lib/errors.ts';
import { checkFile, fileExtension, formatBytes, MAX_UPLOAD_BYTES } from '../../lib/files.ts';
import { suggestTabForExtension, TAB_EXTENSIONS } from '../../lib/tabFormats.ts';
import { searchErrorCopy } from './copy.ts';

/** Supported document formats for `/api/docindex/build` (`supported_extensions()`). */
export const SEARCH_EXTENSIONS = TAB_EXTENSIONS.search;

export const SUPPORTED_DOCUMENTS_LABEL =
  'PDF · 한글(HWP·HWPX) · 워드(DOC·DOCX) · 파워포인트(PPT·PPTX) · 엑셀(XLSX)';

export type SearchPageUnit = '쪽' | '슬라이드' | '시트';

/** Validates a single dropped or picked document before reading/sending. */
export function checkSearchFile(file: { name: string; size: number }): AppError | null {
  const checked = checkFile(file, {
    allowedExtensions: SEARCH_EXTENSIONS,
    maxBytes: MAX_UPLOAD_BYTES,
  });
  if (!checked.ok) {
    if (checked.reason === 'extension') {
      const base = unsupportedFileError(checked.extension, {
        supported: SUPPORTED_DOCUMENTS_LABEL,
        suggestedTab: suggestTabForExtension(checked.extension, 'search'),
        detail: `${file.name} (${checked.extension || '확장자 없음'})`,
      });
      return new AppError({
        kind: base.kind,
        what: base.what,
        why: `${file.name}: ${base.why}`,
        how: base.how,
        detail: base.detail,
      });
    }
    return fileTooLargeError(formatBytes(checked.size), formatBytes(checked.maxBytes));
  }
  if (file.size === 0) {
    return new AppError({
      kind: 'unreadable',
      ...searchErrorCopy.emptyFile(file.name),
    });
  }
  return null;
}

/** Summarizes skipped files in a mixed document upload while loading readable ones. */
export function buildRejectedSearchFilesError(
  rejected: ReadonlyArray<{ name: string; error: AppError }>,
  acceptedCount: number,
): AppError {
  const first = rejected[0]!;
  const names = rejected.map((r) => r.name);
  const hasXls = rejected.some((r) => fileExtension(r.name).toLowerCase() === '.xls');
  const nameSummary =
    names.length <= 2 ? names.join(', ') : `${names.slice(0, 2).join(', ')} 외 ${names.length - 2}개`;
  const what =
    acceptedCount > 0
      ? `넣은 문서 중 ${rejected.length}개(${nameSummary})는 빼고 나머지 ${acceptedCount}개를 준비했어요`
      : first.error.what;
  const why = rejected
    .map((r) => {
      const trimmedWhy = r.error.why.replace(`${r.name}: `, '');
      return trimmedWhy.includes(r.name) ? trimmedWhy : `${r.name}: ${trimmedWhy}`;
    })
    .join(' / ');
  const suggestedTab = rejected.find(
    (r) => suggestTabForExtension(fileExtension(r.name), 'search') !== null,
  );
  const how = hasXls
    ? '구형 엑셀(.xls)은 엑셀에서 .xlsx로 다시 저장한 뒤 넣어 주세요. 다른 파일로 바꾸려면 [다른 파일 넣기]를 눌러 주세요.'
    : (suggestedTab?.error.how ?? first.error.how);
  const detail = rejected
    .map((r) => `[${r.name}] ${r.error.what} — ${r.error.why}${r.error.detail ? ` (${r.error.detail})` : ''}`)
    .join('\n');
  return new AppError({
    kind: hasXls || rejected.some((r) => r.error.kind === 'unsupportedFile') ? 'unsupportedFile' : first.error.kind,
    what,
    why,
    how,
    detail,
  });
}

/** Validates combined upload size against the server's 50MB total limit. */
export function checkCombinedUploadSize(
  files: ReadonlyArray<{ size: number }>,
  maxBytes: number = MAX_UPLOAD_BYTES,
): AppError | null {
  const total = files.reduce((sum, item) => sum + (Number.isFinite(item.size) ? item.size : 0), 0);
  if (total > maxBytes) {
    return fileTooLargeError(formatBytes(total), formatBytes(maxBytes));
  }
  return null;
}

/** Extracts the display file name from a full or relative path. */
export function baseFileName(sourcePath: string): string {
  const name = sourcePath.split(/[\\/]/).pop() ?? '';
  return name || sourcePath;
}

/** True for reflowable Word formats whose page numbers are estimated. */
export function isApproxPageFormat(formatOrName: string): boolean {
  const cleaned = formatOrName.startsWith('.')
    ? formatOrName.slice(1).toLowerCase()
    : formatOrName.includes('.')
      ? fileExtension(formatOrName).slice(1).toLowerCase()
      : formatOrName.toLowerCase();
  return cleaned === 'doc' || cleaned === 'docx';
}

/** Returns the human-readable page unit matching the document format or file extension. */
export function pageUnitFor(formatOrName: string): SearchPageUnit {
  const cleaned = formatOrName.startsWith('.')
    ? formatOrName.slice(1).toLowerCase()
    : formatOrName.includes('.')
      ? fileExtension(formatOrName).slice(1).toLowerCase()
      : formatOrName.toLowerCase();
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
