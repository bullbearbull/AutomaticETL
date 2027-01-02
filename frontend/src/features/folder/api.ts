/** The folder tab's requests (`/api/folder*`) and the shapes the server answers with. */
import { getJson, postJson, type RequestOptions } from '../../api/http.ts';
import { AppError, isAppError } from '../../lib/errors.ts';
import { folderCopy } from './copy.ts';

/** `starting` before the first look, `stopped` when the folder cannot be looked at. */
export type FolderState = 'starting' | 'ready' | 'reading' | 'busy' | 'missing' | 'stopped';

/** Who put a label on: a fixed rule, the AI on this computer, or the user. */
export type LabelMaker = 'rule' | 'ai' | 'user';

/** A label on a document, a table or a column, in words for the screen. */
export interface LabelTag {
  value: string;
  made_by: LabelMaker;
}

/** A column with a readable name of its own, or one hidden by a label. */
export interface FolderColumn {
  name: string;
  label: LabelTag | null;
  is_hidden: boolean;
  /** Who chose to hide it, for a column no rule hides. */
  hidden_by: LabelMaker | null;
}

export interface FolderTable {
  name: string;
  files: readonly string[];
  rows: number;
  /** Rows that did not fit the table and were set aside. */
  held_rows: number;
  masked_columns: readonly string[];
  label: LabelTag | null;
  columns: readonly FolderColumn[];
}

export interface FolderFile {
  /** As it is on the disk; also names the file in a request. */
  path: string;
  note: string;
  can_retry: boolean;
}

/** A document in the index; a type or a date nobody settled yet is null. */
export interface FolderDocument extends FolderFile {
  type: LabelTag | null;
  /** As `2031-03-05`. */
  date: LabelTag | null;
}

export type QuestionKind = 'join' | 'form' | 'gone' | 'mask' | 'type' | 'date';

export interface FolderChoice {
  value: string;
  label: string;
}

export interface FolderQuestion {
  /** Names the question in the answer. */
  id: string;
  kind: QuestionKind;
  /** The file for a `form` question. */
  subject: string;
  title: string;
  items: readonly string[];
  choices: readonly FolderChoice[];
  suggested_name: string;
  /** The answer that is suggested, and by whom; both empty without one. */
  suggested: string;
  suggested_by: '' | 'rule' | 'ai';
  /** The document or the column the question is about, in words for the screen. */
  about: string;
}

export interface FolderAnswer {
  id: string;
  choice: string;
  tables: readonly string[];
}

export interface FolderReport {
  data_db: string;
  documents_db: string;
  tables: readonly FolderTable[];
  documents: readonly FolderDocument[];
  questions: readonly FolderQuestion[];
  not_loaded: readonly FolderFile[];
  waiting: readonly FolderFile[];
  copies: readonly FolderFile[];
  kept: readonly FolderFile[];
  answers: readonly FolderAnswer[];
}

/** The AI on this computer that puts labels on in the background. */
export interface FolderAi {
  state: 'off' | 'getting' | 'ready' | 'asking' | 'stopped';
  model: string;
  /** False until the user has said once whether to use an AI. */
  decided: boolean;
  asking: { about: string; number: number; total: number } | null;
  /** How much of the AI is on this computer already. */
  getting: { done_bytes: number; total_bytes: number } | null;
  /** Size of the downloaded files that are not in use. */
  spare_bytes: number;
  /** Why it stopped. */
  notice: string;
}

export interface OfferedModel {
  name: string;
  /** 0 when the server does not say. */
  size_bytes: number;
  /** False for a model that only suggests types and dates of documents. */
  is_full: boolean;
}

export interface OfferedServer {
  title: string;
  url: string;
  models: readonly OfferedModel[];
  /** Models left out because they run on the internet. */
  cloud_models: number;
}

export interface AiChoice {
  url: string;
  model: string;
}

/** A model this program can download and run by itself. */
export interface OfferedDownload {
  name: string;
  /** What is still to be downloaded; 0 when everything is here. */
  left_bytes: number;
  is_full: boolean;
  /** Fits the memory of this computer. */
  is_suggested: boolean;
}

/** The AI servers running on this computer and which model fits its memory. */
export interface AiOffer {
  servers: readonly OfferedServer[];
  suggested: AiChoice | null;
  advice: { title: string; ollama_name: string };
  /** Empty on a computer no downloaded AI can run on. */
  downloads: readonly OfferedDownload[];
}

export interface FolderView {
  folder: string;
  is_default: boolean;
  state: FolderState;
  reading: { path: string; number: number; total: number } | null;
  notice: string;
  /** Files that are still being copied into the folder. */
  changing: readonly string[];
  ai: FolderAi;
  document_types: readonly FolderChoice[];
  report: FolderReport | null;
}

export interface QuestionAnswer {
  id: string;
  choice: string;
  name?: string;
  items?: readonly string[];
}

export function fetchFolder(options: RequestOptions = {}): Promise<FolderView> {
  return getJson<FolderView>('/api/folder', options);
}

/**
 * Asks the server to do one thing with the folder and returns what it answers,
 * the folder as it is afterwards unless said otherwise. The server refuses with a sentence made for the user (422),
 * so that sentence is the reason shown here.
 */
async function act<T = FolderView>(action: string, body: unknown, options: RequestOptions): Promise<T> {
  try {
    return await postJson<T>(`/api/folder/${action}`, body, options);
  } catch (error) {
    if (!isAppError(error) || error.status !== 422) throw error;
    const why = (error.detail ?? '').replace(/^HTTP 422 · /, '');
    throw new AppError({ kind: 'request', ...folderCopy.refused, why, status: 422 });
  }
}

/*
 * `folder` is the folder the user was looking at. The server refuses when
 * another window or a command has switched to a different one meanwhile.
 */

export function answerQuestion(
  folder: string,
  answer: QuestionAnswer,
  options: RequestOptions = {},
): Promise<FolderView> {
  return act('answer', { folder, ...answer }, options);
}

/** Reads the files again; an empty list means every file that could not be put in. */
export function retryFiles(
  folder: string,
  paths: readonly string[],
  options: RequestOptions = {},
): Promise<FolderView> {
  return act('retry', { folder, paths }, options);
}

/** Uses another folder; an empty text goes back to the default one. */
export function chooseFolder(folder: string, options: RequestOptions = {}): Promise<FolderView> {
  return act('choose', { folder }, options);
}

export function openFolder(options: RequestOptions = {}): Promise<FolderView> {
  return act('open', {}, options);
}

export function rebuildFolder(folder: string, options: RequestOptions = {}): Promise<FolderView> {
  return act('rebuild', { folder }, options);
}

/** Answers questions about types and dates of documents together: the answer by the question's id. */
export function answerLabels(
  folder: string,
  answers: Readonly<Record<string, string>>,
  options: RequestOptions = {},
): Promise<FolderView> {
  return act('answer-labels', { folder, answers }, options);
}

export interface DocumentFix {
  path: string;
  /** A value of `document_types`. */
  type?: string;
  /** `none` for a document without a date. */
  date?: string;
}

export function correctDocument(
  folder: string,
  fix: DocumentFix,
  options: RequestOptions = {},
): Promise<FolderView> {
  return act('correct-document', { folder, ...fix }, options);
}

export interface TableFix {
  table: string;
  /** Without one the name is for the table itself. */
  column?: string;
  name?: string;
  hide?: boolean;
}

export function correctTable(folder: string, fix: TableFix, options: RequestOptions = {}): Promise<FolderView> {
  return act('correct-table', { folder, ...fix }, options);
}

/** Looks for AI servers on this computer; `url` is one more address to look at. */
export function offerAi(url = '', options: RequestOptions = {}): Promise<AiOffer> {
  return act<AiOffer>('offer-ai', { url }, options);
}

export function startAi(choice: AiChoice, options: RequestOptions = {}): Promise<FolderView> {
  return act('use-ai', choice, options);
}

/** Downloads a model and uses it from then on; one that is here already is used at once. */
export function getAi(model: string, options: RequestOptions = {}): Promise<FolderView> {
  return act('get-ai', { model }, options);
}

/** Removes the downloaded files that are not in use. */
export function removeAiFiles(options: RequestOptions = {}): Promise<FolderView> {
  return act('remove-ai-files', {}, options);
}

/** Stops using an AI, or says that none is wanted. Labels stay as they are. */
export function dropAi(options: RequestOptions = {}): Promise<FolderView> {
  return act('drop-ai', {}, options);
}

export function askAiAgain(options: RequestOptions = {}): Promise<FolderView> {
  return act('ask-ai-again', {}, options);
}
