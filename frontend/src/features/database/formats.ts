import { AppError, fileTooLargeError, unsupportedFileError } from '../../lib/errors.ts';
import { checkFile, fileExtension, formatBytes, MAX_UPLOAD_BYTES } from '../../lib/files.ts';
import { suggestTabForExtension, TAB_EXTENSIONS } from '../../lib/tabFormats.ts';
import { databaseErrorCopy } from './copy.ts';

/** Supported extensions for table upload (matches `src/autoetl/ui/server.py`). */
export const DATABASE_EXTENSIONS = TAB_EXTENSIONS.database;

export const SUPPORTED_FORMATS_LABEL = 'CSV(.csv)·TSV(.tsv)·엑셀(.xlsx)';

export const MAX_TOTAL_UPLOAD_BYTES = MAX_UPLOAD_BYTES;

/** Validates a single dropped or picked file before reading/sending. */
export function checkDatabaseFile(file: { name: string; size: number }): AppError | null {
  const checked = checkFile(file, { allowedExtensions: DATABASE_EXTENSIONS, maxBytes: MAX_TOTAL_UPLOAD_BYTES });
  if (!checked.ok) {
    if (checked.reason === 'extension') {
      const base = unsupportedFileError(checked.extension, {
        supported: SUPPORTED_FORMATS_LABEL,
        suggestedTab: suggestTabForExtension(checked.extension, 'database'),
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
      ...databaseErrorCopy.emptyFile(file.name),
    });
  }
  return null;
}

/** Summarizes files skipped out of a mixed upload while keeping readable files. */
export function buildRejectedFilesError(
  rejected: ReadonlyArray<{ name: string; error: AppError }>,
  acceptedCount: number,
): AppError {
  const first = rejected[0]!;
  const names = rejected.map((r) => r.name);
  const hasXls = rejected.some((r) => extensionOf(r.name) === '.xls');
  const nameSummary =
    names.length <= 2 ? names.join(', ') : `${names.slice(0, 2).join(', ')} 외 ${names.length - 2}개`;
  const what =
    acceptedCount > 0
      ? `넣은 파일 중 ${rejected.length}개(${nameSummary})는 빼고 나머지 ${acceptedCount}개를 열었어요`
      : first.error.what;
  const why = rejected.map((r) => `${r.name}: ${r.error.why.replace(`${r.name}: `, '')}`).join(' / ');
  const suggestedTab = rejected.find((r) => suggestTabForExtension(extensionOf(r.name), 'database') !== null);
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
  maxBytes: number = MAX_TOTAL_UPLOAD_BYTES,
): AppError | null {
  const total = files.reduce((sum, item) => sum + (Number.isFinite(item.size) ? item.size : 0), 0);
  if (total > maxBytes) {
    return fileTooLargeError(formatBytes(total), formatBytes(maxBytes));
  }
  return null;
}

/** Human-readable label for source file kind. */
export function formatKindLabel(sourceKind: string): string {
  switch (sourceKind.toLowerCase()) {
    case 'csv':
      return 'CSV';
    case 'tsv':
      return 'TSV';
    case 'xlsx':
    case 'xlsx_sheet':
      return '엑셀';
    default:
      return sourceKind ? sourceKind.toUpperCase() : '표 파일';
  }
}

export function extensionOf(name: string): string {
  return fileExtension(name);
}
