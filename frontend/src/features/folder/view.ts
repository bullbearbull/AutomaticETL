/** What the folder tab shows for a state of the folder. Plain functions, no React. */
import type { FolderQuestion, FolderReport, FolderTable, FolderView } from './api.ts';
import { folderStatusCopy, listCopy, questionCopy } from './copy.ts';

/**
 * A file's name for the screen. A Mac stores Hangul in pieces that some fonts
 * show apart. Requests send the name as the server gave it.
 */
export function shownName(path: string): string {
  return path.normalize('NFC');
}

export interface StatusLine {
  message: string;
  /** One of the StatusBar's tones. */
  tone: 'idle' | 'busy' | 'warning';
}

/**
 * One line on what is happening with the folder right now. `acting` is true
 * while something the user asked for waits for the file being read.
 */
export function statusLine(view: FolderView, acting = false): StatusLine {
  const { state, reading, changing } = view;
  if (state === 'reading' && reading !== null) {
    const { path, number, total } = reading;
    const message = acting ? folderStatusCopy.askedWhileReading(path) : folderStatusCopy.reading(path, number, total);
    return { message, tone: 'busy' };
  }
  if (state === 'starting' || state === 'reading') return { message: folderStatusCopy.starting, tone: 'busy' };
  if (state === 'missing') return { message: folderStatusCopy.missing, tone: 'warning' };
  if (state === 'stopped') return { message: folderStatusCopy.stopped, tone: 'warning' };
  if (state === 'busy') return { message: folderStatusCopy.busy, tone: 'idle' };
  if (changing.length > 0) return { message: folderStatusCopy.changing(changing.length), tone: 'busy' };
  return { message: folderStatusCopy.ready, tone: 'idle' };
}

/** True when nothing has been put in and there is nothing to say about any file. */
export function isEmpty(report: FolderReport): boolean {
  const lists = [report.tables, report.documents, report.questions, report.not_loaded, report.waiting];
  return lists.every((list) => list.length === 0);
}

/** The question and what the answer means. A kind added later keeps the server's own sentence. */
export function questionText(question: FolderQuestion): { title: string; hint: string } {
  const { kind, items, subject, title } = question;
  if (kind === 'join') return { title: questionCopy.join.title(items.length), hint: questionCopy.join.hint };
  if (kind === 'form') {
    return { title: questionCopy.form.title(shownName(subject)), hint: questionCopy.form.hint };
  }
  if (kind === 'gone') return { title: questionCopy.gone.title(items.length), hint: questionCopy.gone.hint };
  return { title, hint: '' };
}

/** One thing the question is about: a sheet of a workbook, or a file. */
export function questionItem(kind: FolderQuestion['kind'], item: string): string {
  return kind === 'form' ? questionCopy.form.sheet(item) : shownName(item);
}

/** The lines under a table's name: its size, files, hidden columns and set-aside rows. */
export function tableLines(table: FolderTable): string[] {
  const [first = '', ...others] = table.files;
  const files = others.length > 0 ? listCopy.moreFiles(first, others.length) : first;
  return [
    `${listCopy.rows(table.rows)} · ${files}`,
    ...(table.masked_columns.length > 0 ? [listCopy.masked(table.masked_columns.join(', '))] : []),
    ...(table.held_rows > 0 ? [listCopy.held(table.held_rows)] : []),
  ];
}
