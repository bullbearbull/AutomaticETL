import { useLayoutEffect, type RefObject } from 'react';

export type TabFocusTarget = 'result' | 'start';

/** Moves focus cleanly after result/start transitions and never leaves focus on `<body>`. */
export function useTabFocusRestore(
  pendingFocus: RefObject<TabFocusTarget | null>,
  lastFocused: RefObject<Element | null>,
  resultHeading: RefObject<HTMLHeadingElement | null>,
  startHeading: RefObject<HTMLHeadingElement | null>,
): void {
  useLayoutEffect(() => {
    const target = pendingFocus.current;
    if (target !== null) {
      pendingFocus.current = null;
      (target === 'result' ? resultHeading.current : startHeading.current)?.focus();
      return;
    }
    const last = lastFocused.current;
    const active = document.activeElement;
    if (last && !last.isConnected && (active === null || active === document.body)) {
      (resultHeading.current ?? startHeading.current)?.focus();
    }
  });
}
