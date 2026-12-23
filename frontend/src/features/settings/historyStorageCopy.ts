import { errorCopy } from '../../copy/common.ts';
import { fileStorageHeading, fileTabNames } from '../../copy/fileHistory.ts';
import { withParticle } from '../../lib/korean.ts';

/** What a delete also takes away, said before every delete. */
const OPEN_TABS_NOTE = '열어 둔 탭에서도 사라지고, 그 파일로 하던 저장하지 않은 작업도 함께 없어져요.';

/**
 * Text for the settings tab's "이 PC에 남긴 파일 기록" section. 해요체, plain
 * language; the raw server text goes under 자세히 (ErrorNotice detail).
 */
export const historyStorageCopy = {
  heading: fileStorageHeading,
  description:
    `${fileTabNames} 탭에 넣은 PDF·한글·워드·파워포인트·엑셀·CSV 파일의 원본이에요. 다음에 열 때 이 기록으로 목록을 다시 보여 줘요. 여기서 쓰는 공간을 확인하고 지울 수 있어요.`,
  loading: '이 PC에 남긴 파일 기록을 불러오는 중이에요',
  retry: '다시 불러오기',
  usageLabel: '쓰는 공간',
  usage: (count: number, sizeText: string) => `파일 ${count}개 · ${sizeText}`,
  detailsSummary: '자세히',
  pathLabel: '저장 위치',
  pathUnknown: '저장 위치를 받지 못했어요.',
  copyPathButton: '경로 복사하기',
  copiedPath: '저장 위치를 복사했어요.',
  copyPathFailed: '저장 위치를 복사하지 못했어요. 경로를 직접 골라 복사해 주세요.',
  empty: '남긴 파일 기록이 없어요.',
  /** The list file could not be read: what it listed is on this PC but not shown. */
  listBroken:
    '기록 목록 파일이 깨진 적이 있어서, 그 전에 남긴 파일은 여기에 보이지 않아요. [모두 지우기]를 누르면 보이지 않는 파일과 깨진 목록까지 함께 지워요.',
  versionMeta: (dateText: string, sizeText: string) => `${dateText} · ${sizeText}`,
  pinnedTag: '기준으로 고정함(Set)',
  deleteVersionButton: '지우기',
  deleteVersionLabel: (name: string, dateText: string) => `${name} · ${dateText} 기록 지우기`,
  deleteAllButton: '모두 지우기',
  deleteVersion: {
    title: '이 기록을 지우면 되돌릴 수 없어요',
    body: (name: string, dateText: string, sizeText: string) =>
      `${name}의 ${dateText} 기록(${sizeText})을 지워요. 이 이름의 기록 목록에서 빠져요. ${OPEN_TABS_NOTE}`,
    pinnedNote: '이 기록은 기준으로 쓰기(Set)로 고정한 버전이에요. 지우면 고정이 풀려요.',
    confirm: '지우기',
  },
  deleteAll: {
    title: '이 PC의 파일 기록을 모두 지울까요?',
    body: (versionCount: number, nameCount: number, sizeText: string) =>
      `남긴 기록 ${versionCount}개(이름 ${nameCount}개), 모두 ${withParticle(sizeText, '을/를')} 지워요. 지우면 되돌릴 수 없어요. ${OPEN_TABS_NOTE}`,
    brokenListBody: (versionCount: number, sizeText: string) =>
      `목록에 보이는 기록 ${versionCount}개와 목록이 깨져 보이지 않는 파일을 모두 지워요(지금 쓰는 공간 ${sizeText}). 지우면 되돌릴 수 없어요. ${OPEN_TABS_NOTE}`,
    pinnedNote: (count: number) => `기준으로 고정한 버전 ${count}개도 함께 풀려요.`,
    confirm: '모두 지우기',
  },
  deletedVersionNotice: (pinned: boolean) =>
    pinned ? '기록 1개를 지웠어요. 고정도 함께 풀렸어요.' : '기록 1개를 지웠어요.',
  deletedAllNotice: (pinned: boolean) =>
    pinned ? '파일 기록을 모두 지웠어요. 고정도 함께 풀렸어요.' : '파일 기록을 모두 지웠어요.',
  unavailable: {
    forbidden: {
      what: '지금은 파일 기록을 바꿀 수 없어요',
      why: '이 화면을 AutoETL이 연 주소와 다른 주소에서 열었거나, 지금은 이 요청을 받지 않아요.',
      how: 'AutoETL을 실행한 창에 나온 주소로 화면을 다시 열어 주세요.',
    },
    conflict: {
      what: '파일 기록 폴더를 읽거나 쓸 수 없어요',
      why: '기록 폴더의 권한이나 남은 공간에 문제가 있거나, 폴더를 그 사이에 옮겼을 수 있어요.',
      how: '기록 폴더의 위치와 권한, 남은 공간을 확인한 뒤 화면을 다시 열어 주세요.',
    },
  },
  failure: {
    restarted: errorCopy.restarted,
    network: {
      what: 'AutoETL과 연결이 끊겼어요',
      why: '이 화면과 AutoETL 사이의 연결이 닫혔어요.',
      how: 'AutoETL이 켜져 있는지 확인한 뒤 다시 해 주세요.',
    },
    request: {
      what: '파일 기록 요청을 처리하지 못했어요',
      why: 'AutoETL이 이 화면에서 보낸 요청을 받아들이지 않았어요.',
      how: '잠시 뒤 다시 해 주세요. 계속되면 자세한 내용을 함께 알려 주세요.',
    },
    server: {
      what: '파일 기록을 처리하는 중에 문제가 생겼어요',
      why: 'AutoETL 안에서 예상하지 못한 오류가 났어요.',
      how: '잠시 뒤 다시 해 주세요. 계속되면 AutoETL을 다시 실행해 주세요.',
    },
    unknown: {
      what: '파일 기록을 처리하지 못했어요',
      why: '파일 기록을 다루다 예상하지 못한 문제가 생겼어요.',
      how: '잠시 뒤 다시 해 주세요.',
    },
  },
} as const;
