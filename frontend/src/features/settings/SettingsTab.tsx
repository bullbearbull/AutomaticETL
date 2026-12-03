import { useCallback, useEffect, useRef, useState } from 'react';
import type { TabProps } from '../../app/TabContent.tsx';
import { Button, ConfirmDialog, Details, ErrorNotice, TrustBadge } from '../../components/index.ts';
import { AppError, isAppError, isAbortError } from '../../lib/errors.ts';
import { clearTabMemory } from '../../lib/tabMemory.ts';
import { checkTone, fetchDoctorReport, type DoctorCheck, type DoctorReport } from './api.ts';
import { actionCopy, settingsCopy } from './copy.ts';
import styles from './SettingsTab.module.css';

type LoadState =
  | { status: 'loading' }
  | { status: 'ready'; report: DoctorReport }
  | { status: 'error'; error: AppError };

/** What sits under the header: a waiting line, a notice and retry, or the report. */
function SettingsBody({ state, onRetry }: Readonly<{ state: LoadState; onRetry: () => void }>) {
  if (state.status === 'loading') {
    return (
      <p role="status" className={styles.loading}>
        {settingsCopy.loading}
      </p>
    );
  }
  if (state.status === 'error') {
    return (
      <ErrorNotice
        error={state.error}
        actions={<Button onPress={onRetry}>{settingsCopy.retry}</Button>}
      />
    );
  }
  return <ReportView report={state.report} onRefresh={onRetry} />;
}

/**
 * Entry of the "settings" tab: what this computer can do, read from
 * `GET /api/doctor`. Each check becomes one action ("한글(HWP) 파일 읽기:
 * 가능"); the server's own words go under 자세히.
 */
export default function SettingsTab({
  onClearTabMemory,
}: Readonly<Pick<TabProps, 'onClearTabMemory'>> = {}) {
  const [state, setState] = useState<LoadState>({ status: 'loading' });
  const [clearDialogOpen, setClearDialogOpen] = useState(false);
  const [memoryCleared, setMemoryCleared] = useState(false);
  const controllerRef = useRef<AbortController | null>(null);

  const load = useCallback(() => {
    controllerRef.current?.abort();
    const controller = new AbortController();
    controllerRef.current = controller;
    setState({ status: 'loading' });
    fetchDoctorReport({ signal: controller.signal }).then(
      (report) => {
        if (!controller.signal.aborted) setState({ status: 'ready', report });
      },
      (error: unknown) => {
        if (controller.signal.aborted || isAbortError(error)) return;
        setState({ status: 'error', error: toAppError(error) });
      },
    );
  }, []);

  useEffect(() => {
    load();
    return () => controllerRef.current?.abort();
  }, [load]);

  return (
    <div className={styles.root}>
      <div className={styles.inner}>
        <header className={styles.header}>
          <h2 className={styles.title}>{settingsCopy.title}</h2>
          <p className={styles.lead}>{settingsCopy.lead}</p>
          <TrustBadge />
        </header>
        <SettingsBody state={state} onRetry={load} />

        <section className={styles.memorySection} aria-labelledby="settings-memory">
          <h3 id="settings-memory" className={styles.heading}>
            {settingsCopy.memory.heading}
          </h3>
          <p className={styles.summary}>{settingsCopy.memory.description}</p>
          <div className={styles.memoryActions}>
            <Button
              variant="secondary"
              onPress={() => {
                setMemoryCleared(false);
                setClearDialogOpen(true);
              }}
            >
              {settingsCopy.memory.clearButton}
            </Button>
          </div>
          {memoryCleared ? (
            <output className={styles.clearedNotice}>{settingsCopy.memory.clearedNotice}</output>
          ) : null}
        </section>

        <ConfirmDialog
          isOpen={clearDialogOpen}
          onOpenChange={setClearDialogOpen}
          title={settingsCopy.memory.dialogTitle}
          actions={[
            {
              label: settingsCopy.memory.dialogConfirm,
              primary: true,
              onAction: () => {
                const cleared = onClearTabMemory ? onClearTabMemory() : clearTabMemory();
                setMemoryCleared(cleared);
              },
            },
          ]}
        >
          <p className={styles.summary}>{settingsCopy.memory.dialogBody}</p>
        </ConfirmDialog>
      </div>
    </div>
  );
}

function toAppError(error: unknown): AppError {
  if (isAppError(error)) return error;
  const copy = settingsCopy.error;
  return new AppError({ kind: 'server', ...copy, detail: error instanceof Error ? error.message : undefined });
}

/** The loaded report, split into actions and others. */
export function ReportView({ report, onRefresh }: Readonly<{ report: DoctorReport; onRefresh: () => void }>) {
  const actions = report.checks.filter((check) => actionCopy[check.name] !== undefined);
  const others = report.checks.filter((check) => actionCopy[check.name] === undefined);

  return (
    <div className={styles.report}>
      <div className={styles.toolbar}>
        <p className={styles.summary}>
          {settingsCopy.extras.version(report.version || '?')}
          {report.python_version ? ` · ${settingsCopy.extras.python(report.python_version)}` : ''}
        </p>
        <Button variant="secondary" onPress={onRefresh}>
          {settingsCopy.refresh}
        </Button>
      </div>

      <p className={styles.summary}>
        {report.supported_extensions.length > 0
          ? settingsCopy.extras.formats(report.supported_extensions.join(' · '))
          : settingsCopy.extras.formatsEmpty}
      </p>

      {report.checks.length === 0 ? (
        <p className={styles.empty}>{settingsCopy.extras.empty}</p>
      ) : (
        <>
          {actions.length > 0 ? (
            <section className={styles.section} aria-labelledby="settings-actions">
              <h3 id="settings-actions" className={styles.heading}>
                {settingsCopy.actionsHeading}
              </h3>
              <CheckList checks={actions} />
            </section>
          ) : null}
          {others.length > 0 ? (
            <section className={styles.section} aria-labelledby="settings-others">
              <h3 id="settings-others" className={styles.heading}>
                {settingsCopy.othersHeading}
              </h3>
              <CheckList checks={others} />
            </section>
          ) : null}
        </>
      )}

      {report.platform ? (
        <p className={styles.footnote}>{settingsCopy.extras.platform(report.platform)}</p>
      ) : null}
    </div>
  );
}

function CheckList({ checks }: Readonly<{ checks: readonly DoctorCheck[] }>) {
  return (
    <ul className={styles.list}>
      {checks.map((check, index) => (
        <CheckItem key={`${check.name}-${index}`} check={check} />
      ))}
    </ul>
  );
}

function CheckItem({ check }: Readonly<{ check: DoctorCheck }>) {
  const action = actionCopy[check.name];
  const tone = checkTone(check);
  const stateText =
    tone === 'available' ? (action?.done ?? settingsCopy.state.available) : settingsCopy.state[tone];

  return (
    <li className={styles.item}>
      <p className={styles.line}>
        <span className={styles.actionName}>{action?.label ?? check.name}</span>
        <span className={styles.separator} aria-hidden="true">
          :
        </span>
        <span className={styles[tone]}>{stateText}</span>
      </p>
      <Details className={styles.details}>
        <dl className={styles.dl}>
          <div>
            <dt>{settingsCopy.fields.name}</dt>
            <dd>{check.name}</dd>
          </div>
          <div>
            <dt>{settingsCopy.fields.category}</dt>
            <dd>{check.category || settingsCopy.extras.unknown}</dd>
          </div>
          <div>
            <dt>{settingsCopy.fields.detail}</dt>
            <dd>{check.detail || settingsCopy.extras.detailMissing}</dd>
          </div>
          {check.install_hint ? (
            <div>
              <dt>{settingsCopy.fields.installHint}</dt>
              <dd>{settingsCopy.extras.installHint(check.install_hint)}</dd>
            </div>
          ) : null}
        </dl>
      </Details>
    </li>
  );
}
