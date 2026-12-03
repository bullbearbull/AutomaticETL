import { errorCopy, tabLabels } from '../../copy/common.ts';
import type { HandoffOffer } from '../../lib/tabFormats.ts';
import { Button } from '../Button/Button.tsx';

export interface HandoffButtonsProps {
  offers: readonly HandoffOffer[];
  onHandoff: (offer: HandoffOffer) => void;
}

/** Buttons inside an ErrorNotice that hand rejected files over to the tab that reads them. */
export function HandoffButtons({ offers, onHandoff }: Readonly<HandoffButtonsProps>) {
  if (offers.length === 0) return null;
  return (
    <>
      {offers.map((offer, index) => (
        <Button
          key={offer.targetTab}
          variant={index === 0 ? 'primary' : 'secondary'}
          onPress={() => onHandoff(offer)}
        >
          {errorCopy.unsupportedFile.goToTab(tabLabels[offer.targetTab])}
        </Button>
      ))}
    </>
  );
}
