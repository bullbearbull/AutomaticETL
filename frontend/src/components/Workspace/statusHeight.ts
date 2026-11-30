/**
 * The custom property a tab sets on its root to the measured height of its
 * own status line. Each tab renders that line below the workspace, outside
 * it, so Workspace.module.css reads this property to lift its sticky bottom
 * row (the export bar) above the line instead of covering it.
 *
 * The tabs measure the line themselves because it stays mounted on the start
 * screen too; the key is that all three tabs use the same name.
 */
export const tabStatusHeight = '--tab-status-height';
