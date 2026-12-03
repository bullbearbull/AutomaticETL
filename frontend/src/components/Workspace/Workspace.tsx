import { useLayoutEffect, useRef, type ReactNode } from 'react';
import { workspaceCopy } from '../../copy/common.ts';
import { Details } from '../Details/Details.tsx';
import { useMediaQuery } from './useMediaQuery.ts';
import styles from './Workspace.module.css';

type WorkspaceLayout = 'wide' | 'medium' | 'narrow';

/** Wide first, then medium; anything narrower is the narrow layout. */
function workspaceLayout(wide: boolean, medium: boolean): WorkspaceLayout {
  if (wide) return 'wide';
  if (medium) return 'medium';
  return 'narrow';
}

export interface WorkspaceProps {
  /** Left column: the file list (and a compact FileDropZone). */
  list: ReactNode;
  /** Centre column: the result view. */
  result: ReactNode;
  /** Right column: how the result was made (근거). Optional. */
  evidence?: ReactNode;
  /** Under the result: what will be exported and the save buttons. Optional. */
  exportBar?: ReactNode;
  /**
   * The bottom line, normally a StatusBar. Optional: when neither this nor
   * `exportBar` is given, the workspace renders no sticky bottom row and a
   * tab can keep its own status line below it.
   */
  status?: ReactNode;
  /** Accessible names of the three regions. Default 목록 · 결과 · 근거. */
  labels?: { list?: string; result?: string; evidence?: string };
  /** Toggle text for the evidence panel on medium screens. Default "근거 보기". */
  evidenceToggleLabel?: string;
  /** Controlled open state for the medium-screen evidence disclosure. */
  evidenceOpen?: boolean;
  /** Called when the user toggles the medium-screen evidence disclosure. */
  onEvidenceOpenChange?: (open: boolean) => void;
}

/**
 * The working layout every tab shares: 목록 | 결과 | 근거 with an export bar
 * and a status bar at the bottom.
 *
 * - 1200px and wider: three columns (260px · rest · 320px).
 * - 768–1199px: two columns; 근거 becomes a folded panel above the result.
 * - 767px and narrower (also 400% zoom): one column in reading order
 *   목록 → 결과 → 근거 → 내보내기, then the status bar.
 *
 * Breakpoints are in em, so they follow the browser's font size and zoom.
 * On medium screens 근거 comes before 결과 in the DOM as well, so the reading
 * and focus order match the screen. The cost: when a resize or zoom crosses
 * into or out of medium, React mounts 근거 again, and state inside it (an
 * open 자세히, for example) and focus in it start over.
 */
export function Workspace({
  list,
  result,
  evidence,
  exportBar,
  status,
  labels = {},
  evidenceToggleLabel = workspaceCopy.showEvidence,
  evidenceOpen,
  onEvidenceOpenChange,
}: Readonly<WorkspaceProps>) {
  const wide = useMediaQuery('(min-width: 75em)');
  const medium = useMediaQuery('(min-width: 48em)') && !wide;
  const layout = workspaceLayout(wide, medium);
  const hasEvidence = evidence !== undefined && evidence !== null && evidence !== false;
  const hasExportBar = Boolean(exportBar);
  const hasStatus = status !== undefined && status !== null && status !== false;
  const hasBottom = hasExportBar || hasStatus;

  // The tabs keep focus help in step: --workspace-bottom-height is the sticky
  // bottom rows' measured height, so each root's scroll-margin-bottom clears
  // them (WCAG 2.4.11). Measured on the container, which grows when the
  // export bar wraps to more lines. Without a bottom row the property is
  // removed, so the tab's own status line height stays in charge.
  const bottomRef = useRef<HTMLDivElement>(null);
  const rootRef = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const bottom = bottomRef.current;
    const root = rootRef.current;
    if (!root) return undefined;
    if (!bottom) {
      root.style.removeProperty('--workspace-bottom-height');
      return undefined;
    }
    const measure = () => root.style.setProperty('--workspace-bottom-height', `${bottom.offsetHeight}px`);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(bottom);
    return () => observer.disconnect();
  }, [layout, hasBottom]);

  // On medium screens the evidence panel folds behind a disclosure; on wide
  // and narrow it sits directly in its section.
  const evidenceBody =
    layout === 'medium' ? (
      <Details
        summary={evidenceToggleLabel}
        {...(evidenceOpen !== undefined ? { isExpanded: evidenceOpen } : {})}
        {...(onEvidenceOpenChange ? { onExpandedChange: onEvidenceOpenChange } : {})}
      >
        {evidence}
      </Details>
    ) : (
      evidence
    );

  const evidenceSection = hasEvidence ? (
    <section className={styles.evidence} aria-label={labels.evidence ?? workspaceCopy.evidence}>
      {evidenceBody}
    </section>
  ) : null;

  return (
    <div
      ref={rootRef}
      className={`${styles.workspace} ${styles[layout]}`}
      data-layout={layout}
    >
      <section className={styles.list} aria-label={labels.list ?? workspaceCopy.list}>
        {list}
      </section>
      {/* On medium screens the folded 근거 comes first in the DOM too, so the
          reading and focus order match what is shown. */}
      {layout === 'medium' ? evidenceSection : null}
      <section className={styles.result} aria-label={labels.result ?? workspaceCopy.result}>
        {result}
      </section>
      {layout !== 'medium' ? evidenceSection : null}
      {hasBottom ? (
        <div ref={bottomRef} className={styles.bottom} data-sticky-bottom>
          {hasExportBar ? <div className={styles.exportBar}>{exportBar}</div> : null}
          {hasStatus ? <div className={styles.status}>{status}</div> : null}
        </div>
      ) : null}
    </div>
  );
}
