/**
 * API client and defensive normalizers for `GET /api/doctor` (the same report
 * `autoetl doctor` prints) and the same-name baseline setting that lives in
 * the file history (`GET /api/history`, `POST /api/history/policy`). The
 * screen works from the responses as the server sends them; nothing here adds
 * or renames fields.
 */
import { getJson, postJson, type RequestOptions } from '../../api/http.ts';
import { isAppError } from '../../lib/errors.ts';
import { isHistoryPolicy, parseHistoryPolicy, type HistoryPolicy } from '../../lib/historyPolicy.ts';

export interface DoctorCheck {
  name: string;
  category: string;
  available: boolean;
  detail: string;
  install_hint: string;
}

export interface DoctorReport {
  version: string;
  python_version: string;
  platform: string;
  supported_extensions: string[];
  checks: DoctorCheck[];
}

/** Whether "not available" means a core feature is missing or merely optional. */
export type CheckTone = 'available' | 'coreMissing' | 'optionalMissing';

function asString(value: unknown): string {
  return typeof value === 'string' ? value : '';
}

function asRecord(value: unknown): Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function normalizeCheck(value: unknown, index: number): DoctorCheck {
  const raw = asRecord(value);
  return {
    name: asString(raw.name).trim() || `기능 ${index + 1}`,
    category: asString(raw.category).trim(),
    // Only a real `true` counts as available: a missing field must not look
    // like a working feature.
    available: raw.available === true,
    detail: asString(raw.detail),
    install_hint: asString(raw.install_hint),
  };
}

/** Reads any JSON body into a full DoctorReport; missing or wrong fields become empty values. */
export function normalizeDoctorReport(payload: unknown): DoctorReport {
  const raw = asRecord(payload);
  const extensions = Array.isArray(raw.supported_extensions) ? raw.supported_extensions : [];
  const checks = Array.isArray(raw.checks) ? raw.checks : [];
  return {
    version: asString(raw.version),
    python_version: asString(raw.python_version),
    platform: asString(raw.platform),
    supported_extensions: extensions
      .filter((ext): ext is string => typeof ext === 'string' && ext.trim() !== '')
      .map((ext) => ext.trim()),
    checks: checks.map(normalizeCheck),
  };
}

/**
 * A check that is missing is "아직 안 돼요" only for a core parser; optional
 * backends and the document index say "없어도 돼요", and a category this
 * screen does not know is treated as optional so it never looks like a
 * broken core.
 */
export function checkTone(check: DoctorCheck): CheckTone {
  if (check.available) return 'available';
  return check.category === 'core_parser' ? 'coreMissing' : 'optionalMissing';
}

/** Fetches the installation status. */
export async function fetchDoctorReport(options: RequestOptions = {}): Promise<DoctorReport> {
  const payload = await getJson<unknown>('/api/doctor', options);
  return normalizeDoctorReport(payload);
}

/** The baseline choice as `GET /api/history` reports it under `settings`. */
export interface HistoryPolicyListing {
  policy: HistoryPolicy;
}

/**
 * Reads only the setting from `GET /api/history`: a body without a known
 * value means the server keeps its own default (`latest`).
 */
export function normalizeHistoryPolicyListing(payload: unknown): HistoryPolicyListing {
  const raw = asRecord(payload);
  const settings = asRecord(raw.settings);
  // `GET /api/history` reports the value under `settings`; a body that only
  // carries it next to `names` is read from there.
  const value = Object.keys(settings).length > 0 ? settings.policy : raw.policy;
  return { policy: parseHistoryPolicy(value) };
}

/** Reads the saved baseline from `GET /api/history`. */
export async function fetchHistoryPolicy(
  options: RequestOptions = {},
): Promise<HistoryPolicyListing> {
  return normalizeHistoryPolicyListing(await getJson<unknown>('/api/history', options));
}

/**
 * Saves the baseline (`POST /api/history/policy`). The answer's `policy` is
 * the value the server kept; a missing answer value falls back to the one
 * sent, because the server only stores the two known values.
 */
export async function saveHistoryPolicy(
  policy: HistoryPolicy,
  options: RequestOptions = {},
): Promise<HistoryPolicy> {
  const payload = asRecord(await postJson<unknown>('/api/history/policy', { policy }, options));
  return isHistoryPolicy(payload.policy) ? payload.policy : policy;
}

/** What went wrong with a baseline read or save, and whether it stops the choice. */
export function historyPolicyFailure(error: unknown): {
  kind: 'forbidden' | 'conflict' | 'unknown';
  unavailable: boolean;
} {
  const status = isAppError(error) ? error.status : undefined;
  if (status === 403) return { kind: 'forbidden', unavailable: true };
  if (status === 409) return { kind: 'conflict', unavailable: true };
  return { kind: 'unknown', unavailable: false };
}
