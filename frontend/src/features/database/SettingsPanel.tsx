import { useId } from 'react';
import { Checkbox } from 'react-aria-components';
import { Button, Details, Icon } from '../../components/index.ts';
import type { DbEngine, MaskingKeyStatus, OrphanPolicy } from './api.ts';
import { maskingKeyCopy, settingsCopy } from './copy.ts';
import type { DatabaseSettings } from './state.ts';
import styles from './SettingsPanel.module.css';

export interface SettingsPanelProps {
  settings: DatabaseSettings;
  onChange: (patch: Partial<DatabaseSettings>) => void;
  isExpanded: boolean;
  onExpandedChange: (isExpanded: boolean) => void;
  disabled?: boolean;
  maskingKeyStatus?: MaskingKeyStatus | null;
  maskingKeyAvailable?: boolean;
  backingUpKey?: boolean;
  keyBackupFeedback?: { text: string; ok: boolean } | null;
  onBackupKey?: () => void;
}

/** The status line under the masking-key heading: there is a key, none could be read, or there is none. */
function maskingKeyDescription(hasKey: boolean, keyStatusUnavailable: boolean): string {
  if (hasKey) return maskingKeyCopy.settingsDescriptionAvailable;
  if (keyStatusUnavailable) return maskingKeyCopy.settingsDescriptionUnavailable;
  return maskingKeyCopy.settingsDescriptionEmpty;
}

/**
 * Folded advanced settings for the DB tab (`세부 설정`). All defaults match
 * the backend engine defaults (`sqlite`, `quarantine`, `decomposeStrings=true`,
 * `nameStyle=original`).
 */
export function SettingsPanel({
  settings,
  onChange,
  isExpanded,
  onExpandedChange,
  disabled = false,
  maskingKeyStatus = null,
  maskingKeyAvailable = false,
  backingUpKey = false,
  keyBackupFeedback = null,
  onBackupKey,
}: Readonly<SettingsPanelProps>) {
  const engineId = useId();
  const engineDescId = useId();
  const orphanId = useId();
  const orphanDescId = useId();
  const notesId = useId();
  const notesDisabled = disabled || !settings.includeManagementTables;
  const hasKey = maskingKeyAvailable || maskingKeyStatus?.exists === true;
  const keyStatusUnavailable = !hasKey && maskingKeyStatus?.unavailable === true;
  const engineOption = settingsCopy.dbEngine.options.find((opt) => opt.value === settings.dbEngine);
  const orphanOption = settingsCopy.orphanPolicy.options.find((opt) => opt.value === settings.orphanPolicy);

  return (
    <Details
      summary={settingsCopy.heading}
      isExpanded={isExpanded}
      onExpandedChange={onExpandedChange}
      className={styles.details}
    >
      <div className={styles.panel}>
        <div className={styles.field}>
          <label htmlFor={engineId} className={styles.label}>
            {settingsCopy.dbEngine.label}
          </label>
          <select
            id={engineId}
            value={settings.dbEngine}
            disabled={disabled}
            aria-describedby={engineOption ? engineDescId : undefined}
            onChange={(e) => onChange({ dbEngine: e.target.value as DbEngine })}
            className={styles.select}
          >
            {settingsCopy.dbEngine.options.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
          {engineOption ? (
            <span id={engineDescId} className={styles.description}>
              {engineOption.hint}
            </span>
          ) : null}
        </div>

        <div className={styles.field}>
          <label htmlFor={orphanId} className={styles.label}>
            {settingsCopy.orphanPolicy.label}
          </label>
          <select
            id={orphanId}
            value={settings.orphanPolicy}
            disabled={disabled}
            aria-describedby={orphanOption ? orphanDescId : undefined}
            onChange={(e) => onChange({ orphanPolicy: e.target.value as OrphanPolicy })}
            className={styles.select}
          >
            {settingsCopy.orphanPolicy.options.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
          {orphanOption ? (
            <span id={orphanDescId} className={styles.description}>
              {orphanOption.hint}
            </span>
          ) : null}
        </div>

        <div className={styles.checks}>
          <ToggleOption
            checked={settings.decomposeStrings}
            disabled={disabled}
            onChange={(val) => onChange({ decomposeStrings: val })}
            label={settingsCopy.decomposeStrings.label}
            description={settingsCopy.decomposeStrings.description}
          />
          <ToggleOption
            checked={settings.nameStyle === 'english'}
            disabled={disabled}
            onChange={(val) => onChange({ nameStyle: val ? 'english' : 'original' })}
            label={settingsCopy.nameStyle.label}
            description={settingsCopy.nameStyle.description}
          />
          <ToggleOption
            checked={settings.includeAuditColumns}
            disabled={disabled}
            onChange={(val) => onChange({ includeAuditColumns: val })}
            label={settingsCopy.includeAuditColumns.label}
            description={settingsCopy.includeAuditColumns.description}
          />
          <ToggleOption
            checked={settings.includeManagementTables}
            disabled={disabled}
            onChange={(val) => onChange({ includeManagementTables: val })}
            label={settingsCopy.includeManagementTables.label}
            description={settingsCopy.includeManagementTables.description}
          />
        </div>

        <div className={styles.field}>
          <label htmlFor={notesId} className={styles.label}>
            {settingsCopy.notes.label}
          </label>
          <input
            id={notesId}
            type="text"
            value={settings.notes}
            disabled={notesDisabled}
            onChange={(e) => onChange({ notes: e.target.value })}
            placeholder={settingsCopy.notes.placeholder}
            className={styles.input}
          />
          <span className={styles.description}>
            {settings.includeManagementTables
              ? settingsCopy.notes.description
              : settingsCopy.notes.disabledDescription}
          </span>
        </div>

        {onBackupKey ? (
          <div className={styles.field}>
            <span className={styles.label}>{maskingKeyCopy.settingsHeading}</span>
            <span className={styles.description}>
              {maskingKeyDescription(hasKey, keyStatusUnavailable)}
            </span>
            {hasKey ? (
              <div className={styles.backupActions}>
                <Button
                  isPending={backingUpKey}
                  isDisabled={disabled || backingUpKey}
                  onPress={onBackupKey}
                >
                  {maskingKeyCopy.backupButton}
                </Button>
              </div>
            ) : null}
            {hasKey && maskingKeyStatus?.hasPermissionWarning ? (
              <output className={styles.feedbackWarn}>
                {maskingKeyCopy.permissionWarningNotice}
              </output>
            ) : null}
            {keyBackupFeedback ? (
              <output className={keyBackupFeedback.ok ? styles.feedbackOk : styles.feedbackWarn}>
                {keyBackupFeedback.text}
              </output>
            ) : null}
          </div>
        ) : null}
      </div>
    </Details>
  );
}

function ToggleOption({
  checked,
  disabled = false,
  onChange,
  label,
  description,
}: Readonly<{
  checked: boolean;
  disabled?: boolean;
  onChange: (checked: boolean) => void;
  label: string;
  description: string;
}>) {
  const descriptionId = useId();
  return (
    <div className={styles.toggleField}>
      <Checkbox
        isSelected={checked}
        isDisabled={disabled}
        aria-describedby={descriptionId}
        onChange={onChange}
        className={styles.toggle}
      >
        {({ isSelected }) => (
          <>
            <span className={styles.box} aria-hidden="true">
              {isSelected ? <Icon name="check" /> : null}
            </span>
            <span className={styles.toggleLabel}>{label}</span>
          </>
        )}
      </Checkbox>
      <span id={descriptionId} className={styles.toggleDescription}>
        {description}
      </span>
    </div>
  );
}
