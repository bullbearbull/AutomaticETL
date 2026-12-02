import { FileTrigger } from 'react-aria-components';
import type { AppError } from '../../lib/errors.ts';
import type { HandoffOffer, HandoffSource } from '../../lib/tabFormats.ts';
import { Button } from '../Button/Button.tsx';
import { ErrorNotice } from './ErrorNotice.tsx';
import { HandoffButtons } from './HandoffButtons.tsx';

export interface UploadNoticesProps {
  skippedFilesNotice: AppError | null;
  onDismissSkippedNotice: () => void;
  noticeError?: AppError | null;
  onDismissNotice?: () => void;
  handoffOffers?: readonly HandoffOffer[];
  handoffSource?: HandoffSource | null;
  onHandoff?: (offer: HandoffOffer) => void;
  onPickOther: (files: File[]) => void;
  pickOtherLabel: string;
  dismissLabel: string;
}

/** Shared skipped-file warning and dismissible notice banner with optional tab handoff actions. */
export function UploadNotices({
  skippedFilesNotice,
  onDismissSkippedNotice,
  noticeError = null,
  onDismissNotice,
  handoffOffers = [],
  handoffSource = null,
  onHandoff,
  onPickOther,
  pickOtherLabel,
  dismissLabel,
}: Readonly<UploadNoticesProps>) {
  return (
    <>
      {skippedFilesNotice ? (
        <ErrorNotice
          error={skippedFilesNotice}
          actions={
            <>
              {handoffSource === 'skipped' && onHandoff ? (
                <HandoffButtons offers={handoffOffers} onHandoff={onHandoff} />
              ) : null}
              {skippedFilesNotice.kind === 'unsupportedFile' ? (
                <FileTrigger
                  allowsMultiple
                  onSelect={(list) => {
                    const files = list ? Array.from(list) : [];
                    if (files.length > 0) onPickOther(files);
                  }}
                >
                  <Button
                    variant={
                      handoffSource === 'skipped' && handoffOffers.length > 0 ? 'secondary' : 'primary'
                    }
                  >
                    {pickOtherLabel}
                  </Button>
                </FileTrigger>
              ) : null}
              <Button onPress={onDismissSkippedNotice}>{dismissLabel}</Button>
            </>
          }
        />
      ) : null}

      {noticeError && onDismissNotice ? (
        <ErrorNotice
          error={noticeError}
          actions={
            <>
              {handoffSource === 'notice' && onHandoff ? (
                <HandoffButtons offers={handoffOffers} onHandoff={onHandoff} />
              ) : null}
              <Button onPress={onDismissNotice}>{dismissLabel}</Button>
            </>
          }
        />
      ) : null}
    </>
  );
}
