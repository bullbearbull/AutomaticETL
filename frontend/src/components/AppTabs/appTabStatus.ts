/** The activity badge values a tab can show (`AppTabStatus`). */
export type TabStatus = 'idle' | 'busy' | 'done' | 'error';

/**
 * Background activity badge for a tab: an error outranks finished work, which
 * outranks running work, and nothing running or finished reads as idle.
 */
export function activityStatus(busy: boolean, error: boolean, done: boolean): TabStatus {
  if (busy) return 'busy';
  if (error) return 'error';
  if (done) return 'done';
  return 'idle';
}

/** The glyph shown in a non-selected tab's status badge. */
export function activityBadge(status: TabStatus): string {
  if (status === 'busy') return '◐';
  if (status === 'done') return '✓';
  return '!';
}
