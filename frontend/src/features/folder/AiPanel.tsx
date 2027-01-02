import { useEffect, useId, useState } from 'react';
import { Input, Label, Text, TextField } from 'react-aria-components';
import { Button, Details, ErrorNotice, Icon } from '../../components/index.ts';
import { isAbortError, toAppError, type AppError } from '../../lib/errors.ts';
import {
  askAiAgain,
  dropAi,
  getAi,
  offerAi,
  removeAiFiles,
  startAi,
  type AiChoice,
  type AiOffer,
  type FolderAi,
  type OfferedDownload,
} from './api.ts';
import { aiCopy } from './copy.ts';
import styles from './FolderTab.module.css';
import type { FolderModel } from './useFolder.ts';
import { aiLine, downloadText, modelText, offeredModels, sizeText } from './view.ts';

/** The AI on this computer that puts labels on: whether to use one, which, and what it is doing. */
export function AiPanel({ ai, folder }: Readonly<{ ai: FolderAi; folder: FolderModel }>) {
  const { acting, run } = folder;
  const [choosing, setChoosing] = useState(false);
  const isOff = ai.state === 'off';
  const isUndecided = isOff && !ai.decided;
  const finder = useAiFinder(choosing || isUndecided, ai.spare_bytes > 0);
  // One that is running already is offered without being asked for; a download is not.
  const isOffered = isUndecided && finder.offer !== null && offeredModels(finder.offer).length > 0;
  const skip = async () => {
    if (await run(() => dropAi())) setChoosing(false);
  };
  const skipping = isUndecided ? { onSkip: skip } : {};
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
        {isUndecided ? <p className={styles.note}>{aiCopy.lead}</p> : null}
        {isOff && !isUndecided && !choosing ? <p className={styles.note}>{aiCopy.off}</p> : null}
        {isOff ? null : <AiWork ai={ai} folder={folder} />}
        {ai.spare_bytes > 0 && !ai.getting ? <SpareFiles size={ai.spare_bytes} folder={folder} /> : null}
        {choosing || isOffered ? (
          <AiChooser
            finder={finder}
            current={ai.model}
            isPending={acting}
            onUse={async (choice) => {
              if (await run(() => startAi(choice))) setChoosing(false);
            }}
            onGet={async (model) => {
              if (await run(() => getAi(model))) setChoosing(false);
            }}
            {...skipping}
          />
        ) : null}
      </div>
    </section>
  );
}

interface AiFinder {
  offer: AiOffer | null;
  trouble: AppError | null;
  isLooking: boolean;
  /** Looks again, at one more address when it is given. */
  look: (address?: string) => void;
}

/** Looks for the AI servers that are running, and again once the files that were not in use are gone. */
function useAiFinder(isNeeded: boolean, hasSpareFiles: boolean): AiFinder {
  const [address, setAddress] = useState('');
  const [round, setRound] = useState(0);
  const [offer, setOffer] = useState<AiOffer | null>(null);
  const [trouble, setTrouble] = useState<AppError | null>(null);

  useEffect(() => {
    if (!isNeeded) return undefined;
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
  }, [isNeeded, hasSpareFiles, address, round]);

  return {
    offer,
    trouble,
    isLooking: offer === null && trouble === null,
    look: (written) => {
      if (written !== undefined) setAddress(written);
      setOffer(null);
      setTrouble(null);
      setRound((count) => count + 1);
    },
  };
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
      {ai.getting ? (
        <>
          <progress
            className={styles.progress}
            aria-label={aiCopy.gettingLabel}
            max={ai.getting.total_bytes}
            value={ai.getting.done_bytes}
          />
          <p className={styles.note}>{aiCopy.gettingHint}</p>
        </>
      ) : null}
      {ai.notice ? <p className={styles.notice}>{ai.notice}</p> : null}
      <div className={styles.buttons}>
        {ai.state === 'stopped' ? (
          <Button isPending={acting} onPress={() => void run(() => askAiAgain())}>
            {aiCopy.retry}
          </Button>
        ) : null}
        <Button isPending={acting} onPress={() => void run(() => dropAi())}>
          {ai.state === 'getting' ? aiCopy.stopGetting : aiCopy.stop}
        </Button>
      </div>
    </>
  );
}

/** Files of an AI that is not in use take up a lot of the disk. */
function SpareFiles({ size, folder }: Readonly<{ size: number; folder: FolderModel }>) {
  return (
    <div className={styles.buttons}>
      <p className={styles.note}>{aiCopy.spare(sizeText(size))}</p>
      <Button variant="quiet" isPending={folder.acting} onPress={() => void folder.run(() => removeAiFiles())}>
        {aiCopy.remove}
      </Button>
    </div>
  );
}

interface AiChooserProps {
  finder: AiFinder;
  /** The model in use, or an empty text. */
  current: string;
  isPending: boolean;
  onUse: (choice: AiChoice) => Promise<void>;
  /** Downloads a model and uses it. */
  onGet: (model: string) => Promise<void>;
  /** Given while the user has not said yet whether to use an AI at all. */
  onSkip?: () => Promise<void>;
}

/** Lets the user take a model of a running server, or download one that this program runs by itself. */
function AiChooser({ finder, current, isPending, onUse, onGet, onSkip }: Readonly<AiChooserProps>) {
  const { offer, trouble, isLooking, look } = finder;
  const [picked, setPicked] = useState('');
  const models = offer ? offeredModels(offer) : [];
  const chosen =
    models.find((one) => one.key === picked) ??
    models.find((one) => one.choice.model === current) ??
    models.find((one) => one.isSuggested) ??
    models[0];
  const downloads = offer?.downloads ?? [];
  const downloader =
    downloads.length > 0 ? (
      <Downloader models={downloads} current={current} isPending={isPending} onGet={onGet} />
    ) : null;
  return (
    <div className={styles.picker}>
      {isLooking ? <output className={styles.note}>{aiCopy.looking}</output> : null}
      {trouble ? <ErrorNotice error={trouble} /> : null}
      {offer ? <AiFound offer={offer} isFirst={onSkip !== undefined} /> : null}
      {chosen ? <ModelSelect models={models} chosen={chosen} onPick={setPicked} /> : downloader}
      <div className={styles.buttons}>
        {chosen ? (
          <Button isPending={isPending} onPress={() => void onUse(chosen.choice)}>
            {aiCopy.use}
          </Button>
        ) : (
          <Button isPending={isLooking} onPress={() => look()}>
            {aiCopy.again}
          </Button>
        )}
        {onSkip ? (
          <Button variant="quiet" isPending={isPending} onPress={() => void onSkip()}>
            {aiCopy.skip}
          </Button>
        ) : null}
      </div>
      {chosen && downloader ? <Details summary={aiCopy.download}>{downloader}</Details> : null}
      <Details summary={aiCopy.otherAddress}>
        <AddressForm onFind={look} />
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
          {offer.downloads.length > 0 ? null : (
            <p className={styles.note}>{aiCopy.advice(offer.advice.title)}</p>
          )}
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
  return (
    <Picker
      label={aiCopy.model}
      options={models.map((one) => ({ value: one.key, text: modelText(one.model) }))}
      value={chosen.key}
      isFull={chosen.model.is_full}
      onPick={onPick}
    />
  );
}

interface DownloaderProps {
  models: readonly OfferedDownload[];
  current: string;
  isPending: boolean;
  onGet: (model: string) => Promise<void>;
}

/** The models this program can download; nothing is downloaded before the button is pressed. */
function Downloader({ models, current, isPending, onGet }: Readonly<DownloaderProps>) {
  const [picked, setPicked] = useState('');
  const chosen =
    models.find((one) => one.name === picked) ??
    models.find((one) => one.name === current) ??
    models.find((one) => one.left_bytes === 0) ??
    models.find((one) => one.is_suggested) ??
    models[0];
  if (!chosen) return null;
  return (
    <div className={styles.fixForm}>
      <p className={styles.note}>{aiCopy.downloadLead}</p>
      <Picker
        label={aiCopy.downloadModel}
        options={models.map((one) => ({ value: one.name, text: downloadText(one) }))}
        value={chosen.name}
        isFull={chosen.is_full}
        onPick={setPicked}
      />
      <div className={styles.buttons}>
        <Button isPending={isPending} onPress={() => void onGet(chosen.name)}>
          {chosen.left_bytes > 0 ? aiCopy.get(sizeText(chosen.left_bytes)) : aiCopy.useDownloaded}
        </Button>
      </div>
    </div>
  );
}

interface PickerProps {
  label: string;
  options: readonly { value: string; text: string }[];
  value: string;
  /** Whether the chosen model does every job or only suggests. */
  isFull: boolean;
  onPick: (value: string) => void;
}

/** A list of models, and what the chosen one is used for. */
function Picker({ label, options, value, isFull, onPick }: Readonly<PickerProps>) {
  const id = useId();
  const noteId = useId();
  return (
    <div className={styles.field}>
      <label htmlFor={id} className={styles.label}>
        {label}
      </label>
      <select
        id={id}
        className={`${styles.select} ${styles.nameInput}`}
        value={value}
        aria-describedby={noteId}
        onChange={(event) => onPick(event.target.value)}
      >
        {options.map((one) => (
          <option key={one.value} value={one.value}>
            {one.text}
          </option>
        ))}
      </select>
      <p id={noteId} className={styles.note}>
        {isFull ? aiCopy.full : aiCopy.small}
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
