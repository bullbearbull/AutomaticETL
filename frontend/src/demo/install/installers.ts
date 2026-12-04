/**
 * What the install page offers to download, and which installer fits the
 * visitor's computer. Each GitHub release carries the installers under fixed
 * file names, so `releases/latest/download/<file>` always gives the newest
 * one and the page needs no change per release. Until a release carries
 * them, INSTALLERS stays empty and the page says they are on the way.
 */
import { PROJECT_URL } from '../config.ts';

export type Platform = 'mac' | 'windows' | 'other';

export interface Installer {
  platform: Exclude<Platform, 'other'>;
  /** The file name on every release, for example AutoETL-mac.dmg. */
  file: string;
}

export const RELEASES_URL = `${PROJECT_URL}/releases`;

/** The command that installs the current version without an installer. */
export const PIP_INSTALL_COMMAND = `pip install git+${PROJECT_URL}.git`;

/** The command that opens the screen once installed. */
export const OPEN_SCREEN_COMMAND = 'autoetl ui';

/** Empty until a release carries the installers (see the top of this file). */
export const INSTALLERS: readonly Installer[] = [];

/** Where the newest release's copy of `file` is downloaded from. */
export function installerUrl(file: string): string {
  return `${RELEASES_URL}/latest/download/${encodeURIComponent(file)}`;
}

/**
 * The visitor's system, from `navigator.userAgentData.platform` when the
 * browser has it and the user agent string otherwise. Phones and tablets are
 * 'other': the installers are for computers.
 */
export function platformOf(userAgent: string, uaPlatform = ''): Platform {
  const text = `${uaPlatform} ${userAgent}`;
  if (/iPhone|iPad|iPod|Android/i.test(text)) return 'other';
  if (/\bmac/i.test(text)) return 'mac';
  if (/\bWindows\b|\bWin(32|64)\b/i.test(text)) return 'windows';
  return 'other';
}

/** The installers, the one for `platform` first. */
export function installersFor(platform: Platform, installers: readonly Installer[] = INSTALLERS): Installer[] {
  return [...installers].sort((a, b) => Number(b.platform === platform) - Number(a.platform === platform));
}
