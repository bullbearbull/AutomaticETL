import { useId, useRef, useState, type ReactNode } from 'react';
import { fileStorageCopy } from '../../copy/fileHistory.ts';
import { Button } from '../Button/Button.tsx';
import { Icon } from '../Icon/Icon.tsx';
import { StorageNote } from '../StorageNote/StorageNote.tsx';
import { VisuallyHidden } from '../VisuallyHidden/VisuallyHidden.tsx';
import type { HistoryRow, HistoryRowVersion } from '../../lib/historyList.ts';
import styles from './FileHistoryList.module.css';

/** The text each row shows; the tab owns the wording (`copy.ts`). */
export interface FileHistoryListCopy {
  setUnavailableText: string;
  expandLabel: (name: string, count: number) => string;
  collapseLabel: (name: string) => string;
  versionsLabel: (count: number) => string;
  latestTag: string;
  baselineTag: string;
  insertDate: (dateText: string) => string;
  /** The Set box label of one version, starting with its visible text. */
  setLabel: (name: string, dateText: string, isSet: boolean) => string;
  setButton: string;
  unsetButton: string;
}

export interface FileHistoryListProps {
  heading: ReactNode;
  /** Small text next to the heading (for example the total size). */
  meta: ReactNode;
  rows: readonly HistoryRow[];
  /**
   * Press a version's Set box. `next` is the box state the user asked for.
   * The list reports the press; the tab calls the server and changes the rows.
   */
  onToggleSet: (press: { name: string; versionId: string; next: boolean }) => void;
  /** Names whose versions are open. */
  expandedKeys: ReadonlySet<string>;
  onToggleExpanded: (key: string) => void;
  /** Takes one on-screen version out of the list. */
  onRemoveVersion: (fileId: string) => void;
  removeButton: string;
  /** The last list change, read out by screen readers. */
  liveMessage: string | null;
  /** True while the tab is busy (the DB tab: saving): no version may leave or change then. */
  disabled?: boolean;
  /**
   * Why a version could not be read, by its on-screen file id. The row says
   * so, and drops the notes about using the file as the baseline.
   */
  problems?: ReadonlyMap<string, string>;
  copy: FileHistoryListCopy;
}

const NO_PROBLEMS: ReadonlyMap<string, string> = new Map();

/**
 * A tab's "넣은 파일" list, one row per file name:
 * - the version the tab's requests use, with a 최신 tag and its insert time,
 * - the name's versions folded under it, newest first, each with a Set box,
 * - a note for a version that is only on screen and cannot be set yet.
 *
 * A name with only one version still shows that version's Set box, so a pin
 * left on the last version can be cleared and a single stored version can be
 * set before the next one arrives.
 *
 * Everything is a native button or checkbox, so Enter/Space expand and set,
 * and screen readers hear the name, the insert time and the checked state.
 */
export function FileHistoryList({
  heading,
  meta,
  rows,
  onToggleSet,
  expandedKeys,
  onToggleExpanded,
  onRemoveVersion,
  removeButton,
  liveMessage,
  disabled = false,
  problems = NO_PROBLEMS,
  copy,
}: Readonly<FileHistoryListProps>) {
  const headingId = useId();
  // Shown once something listed is really stored; a PC that cannot keep
  // history has nothing left to delete.
  const hasStored = rows.some((row) => row.versions.some((version) => version.serverId !== null));
  const actions = { onToggleSet, onToggleExpanded, onRemoveVersion, removeButton, disabled };
  return (
    <div className={styles.root}>
      <div className={styles.sectionHeader}>
        <h2 id={headingId} className={styles.heading}>
          {heading}
        </h2>
        {meta ? <span className={`${styles.meta} tabular-nums`}>{meta}</span> : null}
      </div>

      {rows.length > 0 ? (
        <ul aria-labelledby={headingId} className={styles.list}>
          {rows.map((row) => (
            <NameRow
              key={row.key}
              row={row}
              isExpanded={expandedKeys.has(row.key)}
              actions={actions}
              problems={problems}
              copy={copy}
            />
          ))}
        </ul>
      ) : null}
      {hasStored ? <StorageNote text={fileStorageCopy.inList} /> : null}
      <VisuallyHidden>
        <span role="status" aria-live="polite">
          {liveMessage ?? ''}
        </span>
      </VisuallyHidden>
    </div>
  );
}

/** The callbacks a row needs. */
interface RowActions {
  onToggleSet: FileHistoryListProps['onToggleSet'];
  onToggleExpanded: (key: string) => void;
  onRemoveVersion: (fileId: string) => void;
  removeButton: string;
  disabled: boolean;
}

/** Says that a version could not be read, and why in short. */
function ProblemNote({ text }: Readonly<{ text: string }>) {
  return (
    <p className={styles.problem} data-file-problem>
      <Icon name="error" className={styles.problemIcon} />
      <span>{text}</span>
    </p>
  );
}

/** One name: the shown version, then its versions when open. */
function NameRow({ row, isExpanded, actions, problems, copy }: Readonly<{
  row: HistoryRow;
  isExpanded: boolean;
  actions: RowActions;
  problems: ReadonlyMap<string, string>;
  copy: FileHistoryListCopy;
}>) {
  const baseline = row.versions.find((version) => version.isBaseline);
  const problem = baseline === undefined ? undefined : problems.get(baseline.fileId);
  // A file that could not be read and was never stored has no period to use it for.
  const hasPeriod = problem === undefined || baseline?.serverId !== null;
  return (
    <li className={styles.row} data-file-history-row>
      <div className={styles.header}>
        <NameButton row={row} isExpanded={isExpanded} actions={actions} copy={copy} />
        {row.baselineIsLatest ? <span className={styles.latest}>{copy.latestTag}</span> : null}
      </div>
      {problem === undefined ? null : <ProblemNote text={problem} />}
      <p className={`${styles.insertDate} tabular-nums`}>{copy.insertDate(row.baselineDateText)}</p>
      {hasPeriod ? <p className={styles.period}>{row.baselinePeriodText}</p> : null}
      <RowVersions
        row={row}
        baseline={baseline}
        isExpanded={isExpanded}
        actions={actions}
        problems={problems}
        copy={copy}
      />
    </li>
  );
}

/** The row's versions: the open list, or the one version's own Set box. */
function RowVersions({ row, baseline, isExpanded, actions, problems, copy }: Readonly<{
  row: HistoryRow;
  baseline: HistoryRowVersion | undefined;
  isExpanded: boolean;
  actions: RowActions;
  problems: ReadonlyMap<string, string>;
  copy: FileHistoryListCopy;
}>) {
  if (row.versions.length > 1) {
    if (!isExpanded) return null;
    return <VersionList row={row} actions={actions} problems={problems} copy={copy} />;
  }
  if (!baseline) return null;
  // The only version still shows its Set box: a pin left on it after the
  // other versions left can be cleared, and a single stored version can
  // be set before the next one arrives.
  return (
    <ul className={styles.versionList}>
      <li className={styles.version} data-file-history-version>
        <SetControl
          row={row}
          version={baseline}
          isUnread={problems.has(baseline.fileId)}
          actions={actions}
          copy={copy}
        />
        <RemoveButton version={baseline} actions={actions} />
      </li>
    </ul>
  );
}

/** The name, which expands the versions when the name has more than one. */
function NameButton({ row, isExpanded, actions, copy }: Readonly<{
  row: HistoryRow;
  isExpanded: boolean;
  actions: Pick<RowActions, 'onToggleExpanded'>;
  copy: Pick<FileHistoryListCopy, 'expandLabel' | 'collapseLabel'>;
}>) {
  if (row.versions.length <= 1) return <span className={styles.name}>{row.name}</span>;
  return (
    <Button
      variant="quiet"
      className={styles.nameButton}
      aria-expanded={isExpanded}
      aria-label={isExpanded ? copy.collapseLabel(row.name) : copy.expandLabel(row.name, row.versions.length)}
      onPress={() => actions.onToggleExpanded(row.key)}
    >
      <span className={styles.chevron} data-open={isExpanded || undefined} aria-hidden="true" />
      <span className={styles.name}>{row.name}</span>
    </Button>
  );
}

/** Takes one version out of the list, the same way the old file list did. */
function RemoveButton({ version, actions }: Readonly<{
  version: HistoryRowVersion;
  actions: Pick<RowActions, 'onRemoveVersion' | 'removeButton' | 'disabled'>;
}>) {
  return (
    <Button
      variant="quiet"
      className={styles.removeButton}
      isDisabled={actions.disabled}
      aria-label={version.removeLabel}
      onPress={() => actions.onRemoveVersion(version.fileId)}
    >
      {actions.removeButton}
    </Button>
  );
}

/** The name's versions, newest first. */
function VersionList({ row, actions, problems, copy }: Readonly<{
  row: HistoryRow;
  actions: RowActions;
  problems: ReadonlyMap<string, string>;
  copy: FileHistoryListCopy;
}>) {
  const label = copy.versionsLabel(row.versions.length);
  return (
    <div className={styles.versions}>
      <p className={styles.versionsTitle}>{label}</p>
      <ul className={styles.versionList} aria-label={label}>
        {row.versions.map((version) => {
          const problem = problems.get(version.fileId);
          const isUnread = problem !== undefined;
          return (
            <li key={version.id} className={styles.version} data-file-history-version>
              <span className={`${styles.versionDate} tabular-nums`}>
                {copy.insertDate(version.dateText)}
              </span>
              {/* The row above already gives the shown version's reason. */}
              {isUnread && !version.isBaseline ? <ProblemNote text={problem} /> : null}
              {isUnread && version.serverId === null ? null : (
                <span className={styles.versionPeriod}>{version.periodText}</span>
              )}
              {version.isSet ? <span className={styles.baseline}>{copy.baselineTag}</span> : null}
              <SetControl row={row} version={version} isUnread={isUnread} actions={actions} copy={copy} />
              <RemoveButton version={version} actions={actions} />
            </li>
          );
        })}
      </ul>
    </div>
  );
}

/**
 * The Set control of one version: its checkbox, or the note that it cannot be
 * set yet. A version with no server id is only on screen, so it has nothing
 * to pin. A file that could not be read (`isUnread`) shows no such note: it is
 * not waiting to be stored.
 */
function SetControl({ row, version, isUnread, actions, copy }: Readonly<{
  row: HistoryRow;
  version: HistoryRowVersion;
  isUnread: boolean;
  actions: Pick<RowActions, 'onToggleSet' | 'disabled'>;
  copy: Pick<FileHistoryListCopy, 'setLabel' | 'setButton' | 'unsetButton' | 'setUnavailableText'>;
}>) {
  if (version.serverId === null) {
    if (isUnread) return null;
    return <span className={styles.unavailable}>{copy.setUnavailableText}</span>;
  }
  return <SetCheckbox row={row} version={version} actions={actions} copy={copy} />;
}

/**
 * The Set box of one version: a native checkbox, so Enter/Space work and the
 * checked state is announced. While the server answers it shows the requested
 * state; when the row settles on another state the request failed, so it
 * goes back to what the server reports.
 *
 * While the server answers, or the tab works with the new baseline, a press
 * does nothing. The box is only marked `aria-disabled` then: a disabled box
 * would drop the keyboard focus right after the press.
 */
function SetCheckbox({ row, version, actions, copy }: Readonly<{
  row: HistoryRow;
  version: HistoryRowVersion;
  actions: Pick<RowActions, 'onToggleSet' | 'disabled'>;
  copy: Pick<FileHistoryListCopy, 'setLabel' | 'setButton' | 'unsetButton'>;
}>) {
  // The state shown between a press and the row changing; null when the box
  // just follows the rows.
  const [asked, setAsked] = useState<boolean | null>(null);
  const seen = useRef(row.pressSeq);
  if (seen.current !== row.pressSeq) {
    // The press settled: the box follows the rows again, whether the server
    // kept the new pin or refused it.
    seen.current = row.pressSeq;
    if (asked !== null) setAsked(null);
  }
  const checked = asked ?? version.isSet;
  const serverId = version.serverId ?? version.id;
  const locked = row.setBusy || actions.disabled;
  return (
    <label className={styles.setChoice} data-pending={asked !== null || undefined}>
      <input
        type="checkbox"
        checked={checked}
        aria-disabled={locked || undefined}
        aria-label={copy.setLabel(row.name, version.dateText, checked)}
        onChange={() => {
          if (locked) return;
          const next = !checked;
          setAsked(next);
          actions.onToggleSet({ name: row.name, versionId: serverId, next });
        }}
      />
      <span className={styles.setIcon} aria-hidden="true">
        <Icon name={checked ? 'lock' : 'check'} />
      </span>
      <span>{checked ? copy.unsetButton : copy.setButton}</span>
    </label>
  );
}