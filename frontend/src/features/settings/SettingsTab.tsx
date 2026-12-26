import { useCallback, useEffect, useId, useRef, useState } from 'react';
import { Label, Radio, RadioGroup } from 'react-aria-components';
import type { TabProps } from '../../app/TabContent.tsx';
import { Button, ConfirmDialog, Details, ErrorNotice, TrustBadge } from '../../components/index.ts';
import { AppError, isAppError, isAbortError } from '../../lib/errors.ts';
import {
  announcePickedPolicy,
  initialPolicyView,
  isHistoryPolicy,
  loadPolicyResult,
  pickPolicy,
  revertedPolicy,
  savedPolicy,
  type HistoryPolicy,
  type HistoryPolicyModel,
} from '../../lib/historyPolicy.ts';
import { readableExtensions } from '../../lib/tabFormats.ts';
import { clearTabMemory } from '../../lib/tabMemory.ts';
import {
  checkTone,
  fetchDoctorReport,
  fetchHistoryPolicy,
  historyPolicyFailure,
  saveHistoryPolicy,
  type DoctorCheck,
  type DoctorReport,
} from './api.ts';
import { actionCopy, settingsCopy } from './copy.ts';
import { HistoryStorageSection } from './HistoryStorageSection.tsx';
import styles from './SettingsTab.module.css';

type LoadState =
  | { status: 'loading' }
  | { status: 'ready'; report: DoctorReport }
  | { status: 'error'; error: AppError };

/** What sits under the header: a waiting line, a notice and retry, or the report. */
function SettingsBody({ state, onRetry }: Readonly<{ state: LoadState; onRetry: () => void }>) {
  if (state.status === 'loading') {
    return (
      <output className={styles.loading}>
        {settingsCopy.loading}
      </output>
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
 * `GET /api/doctor`, and the baseline version a same-name file uses, read
 * from and saved to the shared file history (`GET /api/history`,
 * `POST /api/history/policy`). Each check becomes one action ("한글(HWP) 파일
 * 읽기: 가능"); the server's own words go under 자세히.
 */
export default function SettingsTab({
  onClearTabMemory,
  isActive,
}: Readonly<Pick<TabProps, 'onClearTabMemory' | 'isActive'>> = {}) {
  const [state, setState] = useState<LoadState>({ status: 'loading' });
  const [clearDialogOpen, setClearDialogOpen] = useState(false);
  const [memoryCleared, setMemoryCleared] = useState(false);
  const [policy, setPolicy] = useState<HistoryPolicyModel>(
    initialPolicyView,
  );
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

        <BaselinePolicySection model={policy} onModel={setPolicy} />
        <HistoryStorageSection isActive={isActive} />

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

const BASELINE_SECTION_ID = 'settings-baseline';

/** The tab state the choice applies: only the same-name policy part. */
type PolicyModel = HistoryPolicyModel;
type PolicyParams = Readonly<{ model: PolicyModel; onModel: (next: PolicyModel) => void }>;

/** Reads the saved baseline (`GET /api/history`) once the section opens. */
function usePolicyLoad(params: PolicyParams): void {
  const latest = useRef(params);
  latest.current = params;
  useEffect(() => {
    const controller = new AbortController();
    const answered = { done: false };
    const settle = (read: (model: PolicyModel) => PolicyModel) => {
      if (answered.done || controller.signal.aborted) return;
      answered.done = true;
      latest.current.onModel(read(latest.current.model));
    };
    fetchHistoryPolicy({ signal: controller.signal }).then(
      (listing) => settle((model) => loadPolicyResult(model, listing)),
      (error: unknown) => {
        if (isAbortError(error)) return;
        settle((model) => loadPolicyResult(model, { error: historyPolicyFailure(error).kind }));
      },
    );
    return () => controller.abort();
    // Read once: the section is mounted for the whole time the tab is open.
  }, []);
}

/**
 * Saves one press. The screen shows the chosen value at once; the answer
 * keeps it, or a refusal shows the reason (403·409 stop the choice). The
 * latest model is read from a ref, so two quick presses never save one value
 * over an answer for the other.
 */
function usePolicySave(params: PolicyParams): (wanted: HistoryPolicy) => void {
  const latest = useRef(params);
  latest.current = params;
  const saveSeq = useRef(0);
  const closed = useRef(false);
  useEffect(() => {
    // Development StrictMode runs this setup twice; the second run reopens it.
    closed.current = false;
    return () => {
      closed.current = true;
    };
  }, []);
  return (wanted: HistoryPolicy) => {
    const current = latest.current;
    const next = pickPolicy(current.model, wanted);
    if (next === current.model) return;
    current.onModel(next);
    saveSeq.current += 1;
    const seq = saveSeq.current;
    saveHistoryPolicy(wanted).then(
      (kept) => {
        if (closed.current) return;
        // The DB tab lists the new baseline at once, one announce per press.
        announcePickedPolicy(kept);
        if (seq !== saveSeq.current) return;
        latest.current.onModel(savedPolicy(latest.current.model, kept));
      },
      (error: unknown) => {
        if (closed.current || seq !== saveSeq.current) return;
        latest.current.onModel(revertedPolicy(latest.current.model, wanted, historyPolicyFailure(error)));
      },
    );
  };
}

/**
 * The same-name baseline choice: the version a name without a Set version
 * uses (`latest` is the server's default). A press saves at once
 * (`POST /api/history/policy`) and tells the DB tab, so its list shows the
 * same baseline; a 403·409 switches the choice off with the reason.
 */
function BaselinePolicySection(params: PolicyParams) {
  const { model } = params;
  usePolicyLoad(params);
  const choose = usePolicySave(params);
  const describedById = useId();
  const hintId = (value: HistoryPolicy) => `${describedById}-${value}`;
  const saveFailed = model.attempt?.status === 'failed' && model.attempt.unavailable;
  const readStopped = model.loadError !== null && model.unavailable;
  const choosing = model.loading || model.attempt?.status === 'saving';
  return (
    <section className={styles.baselineSection} aria-labelledby={BASELINE_SECTION_ID}>
      <h3 id={BASELINE_SECTION_ID} className={styles.heading}>
        {settingsCopy.baseline.heading}
      </h3>
      <p className={styles.summary}>{settingsCopy.baseline.description}</p>

      <RadioGroup
        value={model.shown}
        isDisabled={model.state === null || model.unavailable || choosing}
        aria-describedby={describedById}
        onChange={pickChoice(choose)}
        className={styles.policyGroup}
      >
        <Label className={styles.visuallyHidden}>{settingsCopy.baseline.heading}</Label>
        <div className={styles.policyOptions}>
          {settingsCopy.baseline.options.map((option) => (
            // A radio cannot carry this screen's own class: React Aria replaces
            // the radio's inline style on every state change. So the box the
            // user sees sits around it, with the radio and the look side by
            // side, and the radio covers the whole box for a press anywhere.
            <span
              key={option.value}
              className={styles.policySlot}
              data-policy-option={option.value}
              data-selected={model.shown === option.value || undefined}
              data-disabled={model.state === null || model.unavailable || choosing || undefined}
            >
              <span className={styles.policyHit}>
                <Radio
                  value={option.value}
                  aria-label={option.label}
                  aria-describedby={`${describedById} ${hintId(option.value)}`}
                />
              </span>
              <span className={styles.policyIndicator} aria-hidden="true" />
              <span className={styles.policyText}>
                <span className={styles.policyLabel}>{option.label}</span>
                <span id={hintId(option.value)} className={styles.policyHint}>
                  {option.hint}
                </span>
              </span>
            </span>
          ))}
        </div>
      </RadioGroup>
      <span id={describedById} className={styles.summary}>
        {settingsCopy.baseline.fixedNote}
      </span>

      <PolicyStatus model={model} />
      {saveFailed ? <ErrorNotice error={cannotSaveNotice(model.kept)} /> : null}
      {readStopped ? <ErrorNotice error={settingsCopy.baseline.unavailable} /> : null}
      <Details summary={settingsCopy.baseline.detailsSummary} className={styles.policyDetails}>
        <p className={styles.summary}>{settingsCopy.baseline.fixedDetails}</p>
      </Details>
    </section>
  );
}

/** The label the options show for `value`, so notes name the choice as the user sees it. */
function policyLabel(value: HistoryPolicy): string {
  const option = settingsCopy.baseline.options.find((entry) => entry.value === value);
  return option?.label ?? '';
}

/** The radio group reports a string; only the two known values reach the save. */
function pickChoice(choose: (wanted: HistoryPolicy) => void): (value: string) => void {
  return (value: string) => {
    if (isHistoryPolicy(value)) choose(value);
  };
}

/** The refusal notice; `kept` is the value the server still holds. */
function cannotSaveNotice(kept: HistoryPolicy | null) {
  const copy = settingsCopy.baseline.cannotSave;
  return {
    what: copy.what,
    why: copy.why,
    how: copy.how,
    ...(kept === null ? {} : { detail: copy.kept(policyLabel(kept)) }),
  };
}

/** The line under the options: loading, saving, the saved change, or the refusal's kept value. */
function PolicyStatus({ model }: Readonly<{ model: PolicyModel }>) {
  if (model.loading) {
    return <output className={styles.policyStatus}>{settingsCopy.baseline.loading}</output>;
  }
  if (model.attempt?.status === 'saving') {
    return <output className={styles.policyStatus}>{settingsCopy.baseline.saving}</output>;
  }
  if (model.note?.kind === 'kept') {
    return (
      <output className={styles.policyNotice}>
        {settingsCopy.baseline.kept(policyLabel(model.note.policy))}
      </output>
    );
  }
  if (model.note?.kind === 'cannotSave') {
    return (
      <output className={styles.policyNotice}>
        {settingsCopy.baseline.cannotSave.kept(policyLabel(model.note.policy))}
      </output>
    );
  }
  if (model.loadError !== null && !model.unavailable) {
    return <output className={styles.policyNotice}>{settingsCopy.baseline.loadFailed}</output>;
  }
  return null;
}

/** The report could not be read: the server's own text goes under 자세히. */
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
          ? settingsCopy.extras.formats(readableExtensions(report.supported_extensions).join(' · '))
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
