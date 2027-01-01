/** The folder tab's requests (`/api/folder*`) and the shapes the server answers with. */
import { getJson, postJson, type RequestOptions } from '../../api/http.ts';
import { AppError, isAppError } from '../../lib/errors.ts';
import { folderCopy } from './copy.ts';

/** `starting` before the first look, `stopped` when the folder cannot be looked at. */
export type FolderState = 'starting' | 'ready' | 'reading' | 'busy' | 'missing' | 'stopped';

export interface FolderTable {
  name: string;
  files: readonly string[];
  rows: number;
  /** Rows that did not fit the table and were set aside. */
  held_rows: number;
  masked_columns: readonly string[];
}

export interface FolderFile {
  /** As it is on the disk; also names the file in a request. */
  path: string;
  note: string;
  can_retry: boolean;
}

export type QuestionKind = 'join' | 'form' | 'gone';

export interface FolderQuestion {
  /** Names the question in the answer. */
  id: string;
  kind: QuestionKind;
  /** The file for a `form` question. */
  subject: string;
  title: string;
  items: readonly string[];
  choices: readonly { value: string; label: string }[];
  suggested_name: string;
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
  documents: readonly FolderFile[];
  questions: readonly FolderQuestion[];
  not_loaded: readonly FolderFile[];
  waiting: readonly FolderFile[];
  copies: readonly FolderFile[];
  kept: readonly FolderFile[];
  answers: readonly FolderAnswer[];
}

export interface FolderView {
  folder: string;
  is_default: boolean;
  state: FolderState;
  reading: { path: string; number: number; total: number } | null;
  notice: string;
  /** Files that are still being copied into the folder. */
  changing: readonly string[];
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
 * Asks the server to do one thing with the folder and returns the folder as it
 * is afterwards. The server refuses with a sentence made for the user (422),
 * so that sentence is the reason shown here.
 */
async function act(action: string, body: unknown, options: RequestOptions): Promise<FolderView> {
  try {
    return await postJson<FolderView>(`/api/folder/${action}`, body, options);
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
