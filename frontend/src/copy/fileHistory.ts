import { withParticle } from '../lib/korean.ts';

/** The Set box text, shared by its label so the visible words come first. */
const fileSetCopy = { setButton: '기준으로 쓰기(Set)', unsetButton: '기준으로 쓰기 취소' } as const;

/**
 * Copy for one row of a tab's file list (one row per name) and its folded
 * version history, shared by the tabs that keep same-name file history.
 * Main-screen text stays plain; the words 기준 버전과 Set appear where the row
 * explains what pressing Set does.
 */
export const fileHistoryCopy = {
  versionsTitle: (count: number) => `이 이름으로 넣은 기록 ${count}개`,
  latestTag: '최신',
  baselineTag: '기준 버전',
  insertDate: (dateText: string) => `넣은 시각: ${dateText}`,
  /**
   * The Set box's own label. It starts with the text the box shows, so the
   * visible words are part of the accessible name (WCAG 2.5.3), then names
   * the version the press applies to.
   */
  setLabel: (name: string, dateText: string, isSet: boolean) =>
    `${isSet ? fileSetCopy.unsetButton : fileSetCopy.setButton} ${name} · 넣은 시각 ${dateText}`,
  setButton: fileSetCopy.setButton,
  unsetButton: fileSetCopy.unsetButton,
  appliedPeriod: (startText: string, endText: string) => `쓰는 기간: ${startText} ~ ${endText}`,
  appliedFrom: (startText: string) => `쓰는 기간: ${startText}부터`,
  appliedUnknown: '쓰는 기간: 아직 없어요',
  expandLabel: (name: string, count: number) =>
    `${name} 파일에 넣은 기록 ${count}개 펼치기`,
  collapseLabel: (name: string) => `${name} 파일에 넣은 기록 접기`,
  announceLatest: (name: string) => `${withParticle(name, '은/는')} 가장 최근에 넣은 버전이에요`,
  announcePinned: (name: string) => `${withParticle(name, '을/를')} 기준 버전으로 골랐어요`,
  announceUnpinned: (name: string) => `${withParticle(name, '은/는')} 기준 버전을 풀고 기본 버전을 다시 써요`,
  setFailed: {
    what: '기준 버전을 바꾸지 못했어요',
    why: '이 PC에 기록을 남기는 기능이 꺼져 있거나, 그 사이에 목록이 바뀌었을 수 있어요.',
    how: '표시를 지금 저장된 기준에 맞춰 두었어요. 잠시 뒤 다시 눌러 주세요.',
  },
  setChanged: {
    what: '다른 창에서 이 파일의 기준 버전을 먼저 바꿨어요',
    why: '풀려던 기준 버전이 지금 저장된 기준 버전과 달라서, 그쪽 선택을 지우지 않았어요.',
    how: '목록을 다시 읽어 지금 저장된 기준 버전을 보여 드려요. 확인한 뒤 다시 눌러 주세요.',
  },
  setUnavailable: '아직 이 PC에 저장하기 전이라 기준 버전으로 고를 수 없어요',
} as const;

/** The text of the shared same-name list (`FileHistoryListCopy`), the same in every tab. */
export const fileHistoryListCopy = {
  setUnavailableText: fileHistoryCopy.setUnavailable,
  expandLabel: fileHistoryCopy.expandLabel,
  collapseLabel: fileHistoryCopy.collapseLabel,
  versionsLabel: fileHistoryCopy.versionsTitle,
  latestTag: fileHistoryCopy.latestTag,
  baselineTag: fileHistoryCopy.baselineTag,
  insertDate: fileHistoryCopy.insertDate,
  setLabel: fileHistoryCopy.setLabel,
  setButton: fileHistoryCopy.setButton,
  unsetButton: fileHistoryCopy.unsetButton,
};
