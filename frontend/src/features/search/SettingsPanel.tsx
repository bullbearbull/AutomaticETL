import { useEffect, useId, useRef, useState } from 'react';
import { Button, Details } from '../../components/index.ts';
import type { DocumentTypeSelection, RerankerKind } from './api.ts';
import { settingsCopy } from './copy.ts';
import type { SearchSettings } from './state.ts';
import styles from './SettingsPanel.module.css';

export interface SettingsPanelProps {
  settings: SearchSettings;
  onChange: (patch: Partial<SearchSettings>) => void;
  docType: DocumentTypeSelection;
  onDocTypeChange: (docType: DocumentTypeSelection) => void;
  isExpanded: boolean;
  onExpandedChange: (isExpanded: boolean) => void;
  disabled?: boolean;
  modelPathError?: string | null;
  onSwitchToFastSearch?: () => void;
  hasUnappliedChanges?: boolean;
  onReSearch?: () => void;
}

/**
 * Folded advanced search settings (`세부 설정`): document type selection,
 * result count, same-meaning synonyms, and optional local ONNX reranker.
 */
export function SettingsPanel({
  settings,
  onChange,
  docType,
  onDocTypeChange,
  isExpanded,
  onExpandedChange,
  disabled = false,
  modelPathError = null,
  onSwitchToFastSearch,
  hasUnappliedChanges = false,
  onReSearch,
}: Readonly<SettingsPanelProps>) {
  const [topKDraft, setTopKDraft] = useState(String(settings.topK));
  const [topKClampedNote, setTopKClampedNote] = useState<string | null>(null);
  const lastCommittedTopKRef = useRef<number | null>(null);
  const docTypeId = useId();
  const docTypeDescId = useId();
  const topKId = useId();
  const topKDescId = useId();
  const synonymsId = useId();
  const synonymsDescId = useId();
  const rerankerId = useId();
  const modelId = useId();
  const modelDescId = useId();
  const modelErrId = useId();

  useEffect(() => {
    setTopKDraft(String(settings.topK));
    if (lastCommittedTopKRef.current === settings.topK) {
      lastCommittedTopKRef.current = null;
      return;
    }
    setTopKClampedNote(null);
  }, [settings.topK]);

  const commitTopK = () => {
    const trimmed = topKDraft.trim();
    if (!trimmed) {
      setTopKDraft(String(settings.topK));
      setTopKClampedNote(null);
      return;
    }
    const raw = Number(trimmed);
    const clamped = Number.isFinite(raw) ? Math.max(1, Math.min(20, Math.trunc(raw))) : settings.topK;
    setTopKDraft(String(clamped));
    let note: string | null = null;
    if (Number.isFinite(raw)) {
      if (raw < 1 || raw > 20) {
        note = settingsCopy.topK.clampedNote(clamped);
      } else if (!Number.isInteger(raw)) {
        note = settingsCopy.topK.roundedNote(clamped);
      }
    }
    setTopKClampedNote(note);
    if (clamped !== settings.topK) {
      lastCommittedTopKRef.current = clamped;
      onChange({ topK: clamped });
    }
  };

  return (
    <Details
      summary={settingsCopy.heading}
      isExpanded={isExpanded}
      onExpandedChange={onExpandedChange}
      className={styles.details}
    >
      <div className={styles.panel}>
        <div className={styles.field}>
          <label htmlFor={docTypeId} className={styles.label}>
            {settingsCopy.docType.label}
          </label>
          <select
            id={docTypeId}
            value={docType}
            disabled={disabled}
            aria-describedby={docTypeDescId}
            onChange={(e) => onDocTypeChange(e.target.value as DocumentTypeSelection)}
            className={styles.select}
          >
            {settingsCopy.docType.options.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
          <span id={docTypeDescId} className={styles.description}>
            {settingsCopy.docType.description}
          </span>
        </div>

        <div className={styles.field}>
          <label htmlFor={topKId} className={styles.label}>
            {settingsCopy.topK.label}
          </label>
          <input
            id={topKId}
            type="number"
            min={1}
            max={20}
            value={topKDraft}
            disabled={disabled}
            aria-describedby={topKDescId}
              onChange={(e) => {
              const next = e.target.value;
              setTopKDraft(next);
              setTopKClampedNote(null);
              const trimmed = next.trim();
              if (/^\d+$/.test(trimmed)) {
                const parsed = Number(trimmed);
                if (parsed >= 1 && parsed <= 20) {
                  onChange({ topK: parsed });
                }
              }
            }}
            onBlur={commitTopK}
            className={styles.input}
          />
          <span id={topKDescId} className={styles.description}>
            {settingsCopy.topK.description}
          </span>
          {topKClampedNote ? (
            <output className={styles.fieldNote}>
              {topKClampedNote}
            </output>
          ) : null}
        </div>

        <div className={styles.field}>
          <label htmlFor={synonymsId} className={styles.label}>
            {settingsCopy.synonyms.label}
          </label>
          <input
            id={synonymsId}
            type="text"
            value={settings.synonyms}
            disabled={disabled}
            aria-describedby={synonymsDescId}
            placeholder={settingsCopy.synonyms.placeholder}
            onChange={(e) => onChange({ synonyms: e.target.value })}
            className={styles.input}
          />
          <span id={synonymsDescId} className={styles.description}>
            {settingsCopy.synonyms.description}
          </span>
        </div>

        <div className={styles.field}>
          <label htmlFor={rerankerId} className={styles.label}>
            {settingsCopy.reranker.label}
          </label>
          <select
            id={rerankerId}
            value={settings.reranker}
            disabled={disabled}
            onChange={(e) => onChange({ reranker: e.target.value as RerankerKind })}
            className={styles.select}
          >
            {settingsCopy.reranker.options.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        </div>

        {settings.reranker === 'onnx' ? (
          <div className={styles.field}>
            <label htmlFor={modelId} className={styles.label}>
              {settingsCopy.rerankerModel.label}
            </label>
            <input
              id={modelId}
              type="text"
              value={settings.rerankerModel}
              disabled={disabled}
              aria-invalid={modelPathError ? true : undefined}
              aria-describedby={modelPathError ? `${modelErrId} ${modelDescId}` : modelDescId}
              placeholder={settingsCopy.rerankerModel.placeholder}
              onChange={(e) => onChange({ rerankerModel: e.target.value })}
              className={`${styles.input} ${modelPathError ? styles.inputInvalid : ''}`}
            />
            {modelPathError ? (
              <div id={modelErrId} role="alert" className={styles.modelErrorBox}>
                <p className={styles.fieldError}>{modelPathError}</p>
                {onSwitchToFastSearch ? (
                  <Button variant="quiet" isDisabled={disabled} onPress={onSwitchToFastSearch}>
                    {settingsCopy.rerankerModel.switchToFast}
                  </Button>
                ) : null}
              </div>
            ) : null}
            <span id={modelDescId} className={styles.description}>
              {settingsCopy.rerankerModel.description}
            </span>
          </div>
        ) : null}

        {hasUnappliedChanges && onReSearch ? (
          <div className={styles.reSearchNotice}>
            <p>{settingsCopy.changedNotice}</p>
            <Button variant="secondary" isDisabled={disabled} onPress={onReSearch}>
              {settingsCopy.applyAndSearch}
            </Button>
          </div>
        ) : null}
      </div>
    </Details>
  );
}
