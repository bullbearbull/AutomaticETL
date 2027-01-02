/** What the folder tab shows for a state of the folder. Plain functions, no React. */
import type {
  AiChoice,
  AiOffer,
  DocumentFix,
  FolderAi,
  FolderChoice,
  FolderDocument,
  FolderQuestion,
  FolderReport,
  FolderTable,
  FolderView,
  OfferedDownload,
  OfferedModel,
  TableFix,
} from './api.ts';
import { aiCopy, folderStatusCopy, labelCopy, listCopy, questionCopy } from './copy.ts';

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
  const { kind, items, subject, title, about } = question;
  if (kind === 'join') return { title: questionCopy.join.title(items.length), hint: questionCopy.join.hint };
  if (kind === 'form') {
    return { title: questionCopy.form.title(shownName(subject)), hint: questionCopy.form.hint };
  }
  if (kind === 'gone') return { title: questionCopy.gone.title(items.length), hint: questionCopy.gone.hint };
  if (kind === 'mask') return { title: questionCopy.mask.title(about), hint: questionCopy.mask.hint };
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
    ...hiddenLines(table),
    ...(table.held_rows > 0 ? [listCopy.held(table.held_rows)] : []),
  ];
}

/** Columns no rule hides, by who chose to hide them. */
function hiddenLines(table: FolderTable): string[] {
  const hiddenBy = (maker: string) =>
    table.columns.filter((column) => column.hidden_by === maker).map((column) => column.name);
  const byAi = hiddenBy('ai');
  const byUser = hiddenBy('user');
  return [
    ...(byAi.length > 0 ? [labelCopy.hiddenByAi(byAi.join(', '))] : []),
    ...(byUser.length > 0 ? [labelCopy.hiddenByUser(byUser.join(', '))] : []),
  ];
}

const SHOWN_COLUMNS = 6;

/** The readable names of a table's columns in one line, and whether the AI gave any of them. */
export function columnsLine(table: FolderTable): { names: string; byAi: boolean } | null {
  const named = table.columns.filter((column) => column.label !== null);
  if (named.length === 0) return null;
  const names = named
    .slice(0, SHOWN_COLUMNS)
    .map((column) => `${column.name}(${column.label?.value})`)
    .join(', ');
  const more = named.length - SHOWN_COLUMNS;
  return {
    names: more > 0 ? labelCopy.moreColumns(names, more) : names,
    byAi: named.some((column) => column.label?.made_by === 'ai'),
  };
}

// Types and dates of documents

/** One document of the checklist with what is asked about it. */
export interface LabelRow {
  path: string;
  name: string;
  type: FolderQuestion | null;
  date: FolderQuestion | null;
}

export function isLabelQuestion(question: FolderQuestion): boolean {
  return question.kind === 'type' || question.kind === 'date';
}

/** Brings the questions about one document together, in the server's order. */
export function labelRows(questions: readonly FolderQuestion[]): LabelRow[] {
  const rows = new Map<string, LabelRow>();
  for (const question of questions) {
    const { kind, subject, about } = question;
    if (kind !== 'type' && kind !== 'date') continue;
    const row = rows.get(subject) ?? { path: subject, name: about, type: null, date: null };
    rows.set(subject, { ...row, [kind]: question });
  }
  return [...rows.values()];
}

/** What to send for the rows: a type that was not chosen is left out, an empty date means no date. */
export function chosenLabels(
  rows: readonly LabelRow[],
  edits: Readonly<Record<string, string>>,
): { answers: Record<string, string>; count: number } {
  const answers: Record<string, string> = {};
  let count = 0;
  for (const { type, date } of rows) {
    const kind = type ? (edits[type.id] ?? type.suggested) : '';
    if (type && kind) answers[type.id] = kind;
    if (date) answers[date.id] = (edits[date.id] ?? date.suggested) || NO_DATE;
    if (kind || date) count += 1;
  }
  return { answers, count };
}

const NO_DATE = 'none';

export interface DocumentLabels {
  /** A value of the server's `document_types`, or an empty text. */
  type: string;
  date: string;
}

export function documentLabels(file: FolderDocument, types: readonly FolderChoice[]): DocumentLabels {
  const type = types.find((one) => one.label === file.type?.value);
  return { type: type?.value ?? '', date: file.date?.value ?? '' };
}

/** Only what the user changed, or null when nothing was. */
export function documentFix(file: FolderDocument, now: DocumentLabels, written: DocumentLabels): DocumentFix | null {
  const fix: DocumentFix = {
    path: file.path,
    ...(written.type && written.type !== now.type ? { type: written.type } : {}),
    ...(written.date === now.date ? {} : { date: written.date || NO_DATE }),
  };
  return fix.type || fix.date ? fix : null;
}

// Names of tables and columns

export interface TableLabels {
  name: string;
  columns: Readonly<Record<string, { name: string; isHidden: boolean }>>;
}

export function tableLabels(table: FolderTable): TableLabels {
  return {
    name: table.label?.value ?? '',
    columns: Object.fromEntries(
      table.columns.map((column) => [column.name, { name: column.label?.value ?? '', isHidden: column.is_hidden }]),
    ),
  };
}

/** One request for each thing the user changed. A name that was emptied stays as it was. */
export function tableFixes(table: FolderTable, now: TableLabels, written: TableLabels): TableFix[] {
  const fixes: TableFix[] = [];
  const name = written.name.trim();
  if (name && name !== now.name) fixes.push({ table: table.name, name });
  for (const [column, before] of Object.entries(now.columns)) {
    const after = written.columns[column] ?? before;
    const called = after.name.trim();
    const isRenamed = called !== '' && called !== before.name;
    const isSwitched = after.isHidden !== before.isHidden;
    if (!isRenamed && !isSwitched) continue;
    fixes.push({
      table: table.name,
      column,
      ...(isRenamed ? { name: called } : {}),
      ...(isSwitched ? { hide: after.isHidden } : {}),
    });
  }
  return fixes;
}

// The AI on this computer

/** A size in the units the makers of models use (1000-based), such as `3.3GB`. */
export function sizeText(bytes: number): string {
  return `${(bytes / 1e9).toFixed(1)}GB`;
}

/** What the AI is doing, in one line. */
export function aiLine(ai: FolderAi): { message: string; isBusy: boolean } {
  const { state, asking, getting } = ai;
  if (state === 'getting' && getting) {
    const { done_bytes: done, total_bytes: total } = getting;
    const percent = Math.floor((done / total) * 100);
    return { message: aiCopy.getting(sizeText(done), sizeText(total), percent), isBusy: true };
  }
  if (state === 'asking' && asking) {
    return { message: aiCopy.asking(asking.about, asking.number, asking.total), isBusy: true };
  }
  return { message: state === 'stopped' ? aiCopy.stopped : aiCopy.ready, isBusy: false };
}

export interface OfferedChoice {
  /** Tells the models of all servers apart. */
  key: string;
  choice: AiChoice;
  model: OfferedModel;
  isSuggested: boolean;
}

/** The models of every running server in one list. */
export function offeredModels(offer: AiOffer): OfferedChoice[] {
  const { servers, suggested } = offer;
  return servers.flatMap(({ url, models }) =>
    models.map((model) => ({
      key: `${url} ${model.name}`,
      choice: { url, model: model.name },
      model,
      isSuggested: suggested?.url === url && suggested.model === model.name,
    })),
  );
}

/** A model with its size. */
export function modelText({ name, size_bytes: size }: OfferedModel): string {
  return size > 0 ? aiCopy.sized(name, sizeText(size)) : name;
}

/** A model to download, with what is still to come and whether it fits this computer. */
export function downloadText({ name, left_bytes: left, is_suggested: isSuggested }: OfferedDownload): string {
  const notes = [left > 0 ? aiCopy.sizeToGet(sizeText(left)) : aiCopy.isHere, isSuggested ? aiCopy.fits : ''];
  return aiCopy.sized(name, notes.filter(Boolean).join(', '));
}
