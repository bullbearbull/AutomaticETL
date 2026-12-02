import type { AppError } from '../../lib/errors.ts';
import { fileExtension, MAX_UPLOAD_BYTES } from '../../lib/files.ts';
import {
  checkTotalUploadBytes,
  summarizeRejectedUploadFiles,
  TAB_EXTENSIONS,
  validateTabUploadFile,
} from '../../lib/tabFormats.ts';
import { databaseErrorCopy } from './copy.ts';

/** Supported extensions for table upload (matches `src/autoetl/ui/server.py`). */
export const DATABASE_EXTENSIONS = TAB_EXTENSIONS.database;

export const SUPPORTED_FORMATS_LABEL = 'CSV(.csv)·TSV(.tsv)·엑셀(.xlsx)';

export const MAX_TOTAL_UPLOAD_BYTES = MAX_UPLOAD_BYTES;

/** Validates a single dropped or picked file before reading/sending. */
export function checkDatabaseFile(file: { name: string; size: number }): AppError | null {
  return validateTabUploadFile(file, {
    currentTab: 'database',
    supportedLabel: SUPPORTED_FORMATS_LABEL,
    maxBytes: MAX_TOTAL_UPLOAD_BYTES,
    emptyError: databaseErrorCopy.emptyFile,
  });
}

/** Summarizes files skipped out of a mixed upload while keeping readable files. */
export function buildRejectedFilesError(
  rejected: ReadonlyArray<{ name: string; error: AppError }>,
  acceptedCount: number,
): AppError {
  return summarizeRejectedUploadFiles(rejected, acceptedCount, {
    currentTab: 'database',
    skippedWhat: (rejectedCount, nameSummary, keptCount) =>
      `넣은 파일 중 ${rejectedCount}개(${nameSummary})는 빼고 나머지 ${keptCount}개를 열었어요`,
  });
}

/** Validates combined upload size against the server's 50MB total limit. */
export function checkCombinedUploadSize(
  files: ReadonlyArray<{ size: number }>,
  maxBytes: number = MAX_TOTAL_UPLOAD_BYTES,
): AppError | null {
  return checkTotalUploadBytes(files, maxBytes);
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
