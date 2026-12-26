import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import {
  Button,
  ConfirmDialog,
  Details,
  ErrorNotice,
  type ErrorNoticeContent,
} from '../../components/index.ts';
import { isAbortError, isAppError } from '../../lib/errors.ts';
import { formatInsertDate } from '../../lib/fileHistory.ts';
import { keepSearchVersionEdits } from '../../lib/searchVersionEdits.ts';
import {
  announceHistoryChanged,
  canClearAll,
  closeDeleteDialog,
  countVersions,
  deleteAllDialog,
  deletedNoticeFor,
  deletePlanFor,
  failureNotice,
  formatStorageSize,
  historyStorageFailure,
  isPinnedVersion,
  unavailableNotice,
  usageText,
  versionDeleteDialog,
  type DeleteDialog,
} from './historyStorage.ts';
import {
  deleteAllHistory,
  deleteHistoryVersion,
  fetchHistoryListing,
  fetchHistoryUsage,
  type HistoryListing,
  type HistoryNameGroup,
  type HistoryUsage,
  type HistoryVersion,
} from './historyStorageApi.ts';
import { historyStorageCopy as copy } from './historyStorageCopy.ts';
import styles from './HistoryStorageSection.module.css';

const HEADING_ID = 'settings-history-storage';

type LoadPhase = 'loading' | 'ready' | 'error';
type Unavailable = 'forbidden' | 'conflict';

function errorDetail(error: unknown): string | undefined {
  return isAppError(error) ? error.detail : undefined;
}

function loadErrorNotice(
  unavailable: Unavailable | null,
  loadError: ErrorNoticeContent | null,
): ErrorNoticeContent {
  if (unavailable !== null) return unavailableNotice(unavailable);
  if (loadError !== null) return loadError;
  return failureNotice('unknown');
}

/**
 * The settings tab's "이 PC에 남긴 파일 기록" section: how much space the
 * stored file originals use (`GET /api/history/usage`), the stored versions
 * by name (`GET /api/history`), and deleting one version
 * (`POST /api/history/delete`) or all of them (`POST /api/history/delete-all`)
 * after a confirmation. Every delete asks first through the shared
 * ConfirmDialog (focus starts on its first button, Esc cancels) and tells the
 * other tabs with `autoetl:history-changed` once the server accepts it.
 */
export function HistoryStorageSection({ isActive = true }: Readonly<{ isActive?: boolean }> = {}) {
  const [phase, setPhase] = useState<LoadPhase>('loading');
  const [usage, setUsage] = useState<HistoryUsage | null>(null);
  const [listing, setListing] = useState<HistoryListing | null>(null);
  const [unavailable, setUnavailable] = useState<Unavailable | null>(null);
  const [loadError, setLoadError] = useState<ErrorNoticeContent | null>(null);
  const [actionError, setActionError] = useState<ErrorNoticeContent | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [dialog, setDialog] = useState<DeleteDialog | null>(null);
  const [busy, setBusy] = useState(false);
  const controllerRef = useRef<AbortController | null>(null);
  const headingRef = useRef<HTMLHeadingElement>(null);

  const handleFailure = useCallback((error: unknown): void => {
    const failure = historyStorageFailure(error);
    if (failure.unavailable) {
      setUnavailable(failure.kind);
      setDialog(closeDeleteDialog());
      return;
    }
    setActionError(failureNotice(failure.kind, errorDetail(error)));
  }, []);

  const load = useCallback(() => {
    controllerRef.current?.abort();
    const controller = new AbortController();
    controllerRef.current = controller;
    setPhase('loading');
    setUnavailable(null);
    setLoadError(null);
    setActionError(null);
    Promise.all([
      fetchHistoryUsage({ signal: controller.signal }),
      fetchHistoryListing({ signal: controller.signal }),
    ]).then(
      ([nextUsage, nextListing]) => {
        if (controller.signal.aborted) return;
        setUsage(nextUsage);
        setListing(nextListing);
        setPhase('ready');
      },
      (error: unknown) => {
        if (controller.signal.aborted || isAbortError(error)) return;
        const failure = historyStorageFailure(error);
        if (failure.unavailable) {
          setUnavailable(failure.kind);
        } else {
          setLoadError(failureNotice(failure.kind, errorDetail(error)));
        }
        setPhase('error');
      },
    );
  }, []);

  useEffect(() => {
    load();
    return () => controllerRef.current?.abort();
  }, [load]);

  // The settings tab stays mounted while another tab is open, and files added
  // there are stored meanwhile: coming back reads the usage and list again.
  // A delete or its confirmation in progress is left alone.
  const wasActiveRef = useRef(isActive);
  useEffect(() => {
    const cameBack = isActive && !wasActiveRef.current;
    wasActiveRef.current = isActive;
    if (cameBack && !busy && dialog === null) load();
  }, [isActive, load, busy, dialog]);

  // The delete buttons are off while a delete runs, and the pressed one may be
  // gone after it, so the keyboard focus would start over at the page top.
  const wasBusyRef = useRef(busy);
  useEffect(() => {
    const ended = wasBusyRef.current && !busy;
    wasBusyRef.current = busy;
    if (ended && isActive && document.activeElement === document.body) headingRef.current?.focus();
  }, [busy, isActive]);

  const runDelete = useCallback(
    async (target: DeleteDialog) => {
      const plan = deletePlanFor(target);
      if (plan === null) return;
      const deletedNotice = deletedNoticeFor(target);
      setBusy(true);
      setActionError(null);
      setNotice(null);
      try {
        if (plan.kind === 'version') await deleteHistoryVersion(plan.versionId);
        else await deleteAllHistory();
      } catch (error: unknown) {
        handleFailure(error);
        setBusy(false);
        return;
      }
      // The dates and type set by hand for a deleted version go with its record.
      keepSearchVersionEdits((id) => plan.kind === 'version' && id !== plan.versionId);
      announceHistoryChanged();
      try {
        const [nextUsage, nextListing] = await Promise.all([
          fetchHistoryUsage(),
          fetchHistoryListing(),
        ]);
        setUsage(nextUsage);
        setListing(nextListing);
        setNotice(deletedNotice);
        setPhase('ready');
      } catch (error: unknown) {
        handleFailure(error);
      } finally {
        setBusy(false);
      }
    },
    [handleFailure],
  );

  const actionsDisabled = unavailable !== null || busy;

  const openVersionDelete = (group: HistoryNameGroup, version: HistoryVersion) => {
    if (actionsDisabled) return;
    setActionError(null);
    setNotice(null);
    setDialog(versionDeleteDialog(group, version));
  };

  const openDeleteAll = () => {
    if (actionsDisabled || usage === null || listing === null) return;
    setActionError(null);
    setNotice(null);
    setDialog(deleteAllDialog(listing, usage));
  };

  let content: ReactNode;
  if (phase === 'loading') {
    content = <output className={styles.status}>{copy.loading}</output>;
  } else if (phase === 'error') {
    content = (
      <ErrorNotice
        error={loadErrorNotice(unavailable, loadError)}
        actions={
          unavailable === null ? (
            <Button variant="secondary" onPress={load}>
              {copy.retry}
            </Button>
          ) : (
            <Button variant="secondary" isDisabled>
              {copy.deleteAllButton}
            </Button>
          )
        }
      />
    );
  } else if (usage !== null && listing !== null) {
    content = (
      <ReadyContent
        usage={usage}
        listing={listing}
        unavailable={unavailable}
        error={actionError}
        notice={notice}
        disabled={actionsDisabled}
        onDeleteVersion={openVersionDelete}
        onDeleteAll={openDeleteAll}
      />
    );
  } else {
    content = null;
  }

  return (
    <section className={styles.section} aria-labelledby={HEADING_ID}>
      <h3 ref={headingRef} id={HEADING_ID} tabIndex={-1} className={styles.heading}>
        {copy.heading}
      </h3>
      <p className={styles.description}>{copy.description}</p>

      {content}

      <DeleteConfirmDialog
        dialog={dialog}
        onDismiss={() => setDialog(closeDeleteDialog())}
        onConfirm={(target) => {
          void runDelete(target);
        }}
      />
    </section>
  );
}

/** The shared confirm dialog for one delete: first button focused, Esc cancels. */
function DeleteConfirmDialog({
  dialog,
  onDismiss,
  onConfirm,
}: Readonly<{
  dialog: DeleteDialog | null;
  onDismiss: () => void;
  onConfirm: (dialog: DeleteDialog) => void;
}>) {
  const content = dialog?.content ?? null;
  const actions =
    dialog === null || content === null
      ? []
      : [
          {
            label: content.confirmLabel,
            primary: true,
            onAction: () => onConfirm(dialog),
          },
        ];
  return (
    <ConfirmDialog
      isOpen={dialog !== null}
      onOpenChange={(open) => {
        if (!open) onDismiss();
      }}
      title={content?.title ?? ''}
      actions={actions}
    >
      {content === null ? null : (
        <>
          <p className={styles.dialogText}>{content.body}</p>
          {content.pinNote === null ? null : (
            <p className={styles.dialogText}>{content.pinNote}</p>
          )}
        </>
      )}
    </ConfirmDialog>
  );
}

interface ReadyContentProps {
  usage: HistoryUsage;
  listing: HistoryListing;
  unavailable: Unavailable | null;
  error: ErrorNoticeContent | null;
  notice: string | null;
  disabled: boolean;
  onDeleteVersion: (group: HistoryNameGroup, version: HistoryVersion) => void;
  onDeleteAll: () => void;
}

function ReadyContent({
  usage,
  listing,
  unavailable,
  error,
  notice,
  disabled,
  onDeleteVersion,
  onDeleteAll,
}: Readonly<ReadyContentProps>) {
  const total = countVersions(listing);
  return (
    <>
      {unavailable !== null ? <ErrorNotice error={unavailableNotice(unavailable)} /> : null}
      {error !== null ? <ErrorNotice error={error} /> : null}
      <UsageSummary usage={usage} disabled={disabled} />
      {listing.broken_index_copies > 0 ? <p className={styles.empty}>{copy.listBroken}</p> : null}
      {total === 0 && listing.broken_index_copies === 0 ? (
        <p className={styles.empty}>{copy.empty}</p>
      ) : null}
      {total === 0 ? null : (
        <div className={styles.groups}>
          {listing.names.map((group) => (
            <NameGroup
              key={group.name_key}
              group={group}
              disabled={disabled}
              onDeleteVersion={onDeleteVersion}
            />
          ))}
        </div>
      )}
      <div className={styles.actions}>
        <Button
          variant="secondary"
          isDisabled={disabled || !canClearAll(listing, usage)}
          onPress={onDeleteAll}
        >
          {copy.deleteAllButton}
        </Button>
      </div>
      {notice === null ? null : <output className={styles.notice}>{notice}</output>}
    </>
  );
}

function UsageSummary({
  usage,
  disabled,
}: Readonly<{ usage: HistoryUsage; disabled: boolean }>) {
  const [message, setMessage] = useState<string | null>(null);
  const timer = useRef<number | null>(null);

  useEffect(
    () => () => {
      if (timer.current !== null) window.clearTimeout(timer.current);
    },
    [],
  );

  const copyPath = async () => {
    if (timer.current !== null) window.clearTimeout(timer.current);
    setMessage(null);
    try {
      if (!navigator.clipboard) throw new Error('clipboard unavailable');
      await navigator.clipboard.writeText(usage.path);
      setMessage(copy.copiedPath);
    } catch {
      setMessage(copy.copyPathFailed);
    }
    timer.current = window.setTimeout(() => setMessage(null), 5000);
  };

  return (
    <div className={styles.usage}>
      <p className={styles.usageLine}>
        <span className={styles.usageLabel}>{copy.usageLabel}</span>
        <span className="tabular-nums">{usageText(usage)}</span>
      </p>
      <Details summary={copy.detailsSummary} className={styles.details}>
        <dl className={styles.fields}>
          <div>
            <dt>{copy.pathLabel}</dt>
            <dd className={styles.path}>{usage.path || copy.pathUnknown}</dd>
          </div>
        </dl>
        <Button
          variant="secondary"
          isDisabled={disabled || usage.path === ''}
          onPress={() => {
            void copyPath();
          }}
        >
          {copy.copyPathButton}
        </Button>
        {message === null ? null : <output className={styles.copyNotice}>{message}</output>}
      </Details>
    </div>
  );
}

function NameGroup({
  group,
  disabled,
  onDeleteVersion,
}: Readonly<{
  group: HistoryNameGroup;
  disabled: boolean;
  onDeleteVersion: (group: HistoryNameGroup, version: HistoryVersion) => void;
}>) {
  return (
    <div className={styles.group} data-history-storage-name>
      <h4 className={styles.groupName}>{group.name}</h4>
      <ul className={styles.versionList}>
        {group.versions.map((version) => {
          const dateText = formatInsertDate(version.insert_date_ms);
          return (
            <li
              key={version.version_id}
              className={styles.version}
              data-history-storage-version
            >
              <span className={`${styles.versionMeta} tabular-nums`}>
                {copy.versionMeta(dateText, formatStorageSize(version.size))}
              </span>
              {isPinnedVersion(group, version.version_id) ? (
                <span className={styles.pinned}>{copy.pinnedTag}</span>
              ) : null}
              <Button
                variant="quiet"
                className={styles.deleteButton}
                isDisabled={disabled}
                aria-label={copy.deleteVersionLabel(group.name, dateText)}
                onPress={() => onDeleteVersion(group, version)}
              >
                {copy.deleteVersionButton}
              </Button>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

