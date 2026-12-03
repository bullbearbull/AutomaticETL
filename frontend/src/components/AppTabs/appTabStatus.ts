/** The activity badge values a tab can show (`AppTabStatus`). */
export type AppTabStatus = 'idle' | 'busy' | 'done' | 'error';

/**
 * Background activity badge for a tab: running work outranks an error, which
 * outranks finished work, and nothing running or finished reads as idle.
 */
export function activityStatus(busy: boolean, error: boolean, done: boolean): AppTabStatus {
  if (busy) return 'busy';
  if (error) return 'error';
  if (done) return 'done';
  return 'idle';
}

/** The glyph shown in a non-selected tab's status badge. */
export function activityBadge(status: AppTabStatus): string {
  if (status === 'busy') return '◐';
  if (status === 'done') return '✓';
  return '!';
}
