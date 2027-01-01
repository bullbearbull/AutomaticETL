import { useEffect, useId, useState } from 'react';
import { Input, Label, Text, TextField } from 'react-aria-components';
import { Button, Details, ErrorNotice, Icon } from '../../components/index.ts';
import { isAbortError, toAppError, type AppError } from '../../lib/errors.ts';
import { askAiAgain, dropAi, offerAi, startAi, type AiChoice, type AiOffer, type FolderAi } from './api.ts';
import { aiCopy } from './copy.ts';
import styles from './FolderTab.module.css';
import type { FolderModel } from './useFolder.ts';
import { aiLine, modelText, offeredModels } from './view.ts';

/** The AI on this computer that puts labels on: whether to use one, which, and what it is doing. */
export function AiPanel({ ai, folder }: Readonly<{ ai: FolderAi; folder: FolderModel }>) {
  const { acting, run } = folder;
  const [choosing, setChoosing] = useState(false);
  const isOff = ai.state === 'off';
  const isOffered = isOff && !ai.decided;
  const isOpen = choosing || isOffered;
  const skip = isOffered ? { onSkip: () => void run(() => dropAi()) } : {};
  return (
    <section className={styles.panel} aria-labelledby="folder-ai">
      <div className={styles.panelBody}>
        <div className={isOffered ? undefined : styles.sectionHead}>
          <h3 id="folder-ai" className={styles.heading}>
            {aiCopy.heading}
          </h3>
          {isOffered ? null : (
            <Button variant="quiet" aria-expanded={choosing} onPress={() => setChoosing((open) => !open)}>
              {isOff ? aiCopy.turnOn : aiCopy.change}
            </Button>
          )}
        </div>
        {isOffered ? <p className={styles.note}>{aiCopy.lead}</p> : null}
        {isOff && !isOpen ? <p className={styles.note}>{aiCopy.off}</p> : null}
        {isOff ? null : <AiWork ai={ai} folder={folder} />}
        {isOpen ? (
          <AiChooser
            current={ai.model}
            isPending={acting}
            onUse={async (choice) => {
              if (await run(() => startAi(choice))) setChoosing(false);
            }}
            {...skip}
          />
        ) : null}
      </div>
    </section>
  );
}

function AiWork({ ai, folder }: Readonly<{ ai: FolderAi; folder: FolderModel }>) {
  const { acting, run } = folder;
  const line = aiLine(ai);
  return (
    <>
      <p className={styles.path}>{ai.model}</p>
      {/* Not a live region: it changes with every document the AI is asked about. */}
      <p className={`${styles.aiLine} tabular-nums`}>
        {line.isBusy ? <Icon name="spinner" className={styles.aiIcon} /> : null}
        <span>{line.message}</span>
      </p>
      {ai.notice ? <p className={styles.notice}>{ai.notice}</p> : null}
      <div className={styles.buttons}>
        {ai.state === 'stopped' ? (
          <Button isPending={acting} onPress={() => void run(() => askAiAgain())}>
            {aiCopy.retry}
          </Button>
        ) : null}
        <Button isPending={acting} onPress={() => void run(() => dropAi())}>
          {aiCopy.stop}
        </Button>
      </div>
    </>
  );
}

interface AiChooserProps {
  /** The model in use, or an empty text. */
  current: string;
  isPending: boolean;
  onUse: (choice: AiChoice) => Promise<void>;
  /** Given while the user has not said yet whether to use an AI at all. */
  onSkip?: () => void;
}

/** Looks for the AI servers that are running and lets the user take one of their models. */
function AiChooser({ current, isPending, onUse, onSkip }: Readonly<AiChooserProps>) {
  const [address, setAddress] = useState('');
  const [round, setRound] = useState(0);
  const [offer, setOffer] = useState<AiOffer | null>(null);
  const [trouble, setTrouble] = useState<AppError | null>(null);
  const [picked, setPicked] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    const look = async () => {
      try {
        setOffer(await offerAi(address, { signal: controller.signal }));
        setTrouble(null);
      } catch (error) {
        if (!controller.signal.aborted && !isAbortError(error)) setTrouble(toAppError(error));
      }
    };
    void look();
    return () => controller.abort();
  }, [address, round]);

  const lookAgain = () => {
    setOffer(null);
    setTrouble(null);
    setRound((count) => count + 1);
  };
  const models = offer ? offeredModels(offer) : [];
  const chosen =
    models.find((one) => one.key === picked) ??
    models.find((one) => one.choice.model === current) ??
    models.find((one) => one.isSuggested) ??
    models[0];
  const isLooking = offer === null && trouble === null;
  return (
    <div className={styles.picker}>
      {isLooking ? <output className={styles.note}>{aiCopy.looking}</output> : null}
      {trouble ? <ErrorNotice error={trouble} /> : null}
      {offer ? <AiFound offer={offer} isFirst={onSkip !== undefined} /> : null}
      {chosen ? <ModelSelect models={models} chosen={chosen} onPick={setPicked} /> : null}
      <div className={styles.buttons}>
        {chosen ? (
          <Button isPending={isPending} onPress={() => void onUse(chosen.choice)}>
            {aiCopy.use}
          </Button>
        ) : (
          <Button isPending={isLooking} onPress={lookAgain}>
            {aiCopy.again}
          </Button>
        )}
        {onSkip ? (
          <Button variant="quiet" isPending={isPending} onPress={onSkip}>
            {aiCopy.skip}
          </Button>
        ) : null}
      </div>
      <Details summary={aiCopy.otherAddress}>
        <AddressForm
          onFind={(written) => {
            setAddress(written);
            lookAgain();
          }}
        />
      </Details>
    </div>
  );
}

/** What was found, in words. */
function AiFound({ offer, isFirst }: Readonly<{ offer: AiOffer; isFirst: boolean }>) {
  const servers = offer.servers.filter((server) => server.models.length > 0);
  const cloud = offer.servers.reduce((sum, server) => sum + server.cloud_models, 0);
  const names = servers.map((server) => server.title).join(', ');
  return (
    <>
      {names && isFirst ? <p>{aiCopy.found(names)}</p> : null}
      {names ? null : (
        <>
          <p className={styles.note}>{aiCopy.none}</p>
          <p className={styles.note}>{aiCopy.advice(offer.advice.title)}</p>
        </>
      )}
      {cloud > 0 ? <p className={styles.note}>{aiCopy.cloud(cloud)}</p> : null}
    </>
  );
}

type Offered = ReturnType<typeof offeredModels>[number];

function ModelSelect({
  models,
  chosen,
  onPick,
}: Readonly<{ models: readonly Offered[]; chosen: Offered; onPick: (key: string) => void }>) {
  const id = useId();
  const noteId = useId();
  return (
    <div className={styles.field}>
      <label htmlFor={id} className={styles.label}>
        {aiCopy.model}
      </label>
      <select
        id={id}
        className={`${styles.select} ${styles.nameInput}`}
        value={chosen.key}
        aria-describedby={noteId}
        onChange={(event) => onPick(event.target.value)}
      >
        {models.map((one) => (
          <option key={one.key} value={one.key}>
            {modelText(one.model)}
          </option>
        ))}
      </select>
      <p id={noteId} className={styles.note}>
        {chosen.model.is_full ? aiCopy.full : aiCopy.small}
      </p>
    </div>
  );
}

function AddressForm({ onFind }: Readonly<{ onFind: (written: string) => void }>) {
  const [written, setWritten] = useState('');
  return (
    <form
      className={styles.fixForm}
      onSubmit={(event) => {
        event.preventDefault();
        if (written.trim() !== '') onFind(written.trim());
      }}
    >
      <TextField value={written} onChange={setWritten} className={styles.field}>
        <Label className={styles.label}>{aiCopy.address}</Label>
        <Input className={`${styles.input} ${styles.nameInput}`} autoComplete="off" spellCheck={false} />
        <Text slot="description" className={styles.note}>
          {aiCopy.addressHint}
        </Text>
      </TextField>
      <div className={styles.buttons}>
        <Button type="submit" isDisabled={written.trim() === ''}>
          {aiCopy.find}
        </Button>
      </div>
    </form>
  );
}
