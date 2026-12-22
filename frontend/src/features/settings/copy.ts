/**
 * Text for the settings tab. Almost every name, version and hint on this
 * screen comes from the server `GET /api/doctor` as is; only the labels and
 * the sentences around them live here. 해요체, plain language.
 */
import { fileTabNames } from '../../copy/fileHistory.ts';
import type { HistoryPolicy } from '../../lib/historyPolicy.ts';

/** What each component does, in words a person can act on. */
export interface SettingAction {
  /** 무엇을: the thing the user wants to do, without punctuation. */
  label: string;
  /** Only shown when the check is 상시 (always installed). */
  done?: string;
}

/**
 * Actions keyed by the check `name` the server sends. Names the server adds
 * later show up under "그 밖의 기능" with their own name and detail.
 */
export const actionCopy: Record<string, SettingAction> = {
  'PDF 파서 (pypdf)': { label: 'PDF 파일 읽기' },
  '한글 파서·렌더러 (rhwp / rhwp-python)': { label: '한글(HWP) 파일 읽기' },
  'OOXML 네이티브 파서 (PPTX·DOCX·XLSX)': {
    label: '워드·파워포인트·엑셀 파일 읽기',
    done: '기본으로 돼요',
  },
  '구형 OLE2 네이티브 파서 (DOC·PPT)': { label: '예전 형식 워드·파워포인트 읽기', done: '기본으로 돼요' },
  'LibreOffice 헤드리스 (DOC/PPT Tier-1 승격·PPTX 도식 렌더)': { label: '예전 문서를 더 비슷하게 바꾸기' },
  'PDF 페이지 렌더러 (pypdfium2 / pdftoppm)': { label: 'PDF 쪽을 그림으로 보기' },
  '스캔 레이아웃 탐지 (Heuristic 내장 / ONNX PP-DocLayout)': { label: '스캔한 문서에서 글이 놓인 자리 찾기' },
  '로컬 OCR (Tesseract)': { label: '스캔한 문서에서 글자 읽기' },
  '원문 문서 인덱스 · 리트리벌 (SQLite FTS5 + DuckDB SQL / 선택 ONNX 리랭커)': {
    label: '문서 내용 검색하기',
    done: '기본으로 돼요',
  },
};

export const settingsCopy = {
  title: '설정',
  lead: '이 컴퓨터에서 무엇을 할 수 있는지 확인했어요. 설치할 프로그램이 있는지도 여기서 볼 수 있어요.',
  actionsHeading: '할 수 있는 일',
  othersHeading: '그 밖의 기능',
  state: {
    available: '가능',
    coreMissing: '아직 안 돼요',
    optionalMissing: '없어도 돼요',
  },
  /** Labels of the rows inside 자세히. */
  fields: {
    name: '이름',
    category: '분류',
    detail: '자세한 내용',
    installHint: '설치 안내',
  },
  extras: {
    version: (version: string) => `AutoETL ${version}`,
    python: (version: string) => `파이썬 ${version}`,
    platform: (platform: string) => platform,
    formats: (list: string) => `읽을 수 있는 파일 형식: ${list}`,
    formatsEmpty: '읽을 수 있는 파일 형식을 아직 받지 못했어요.',
    empty: '보여 드릴 점검 결과가 없어요. 프로그램이 켜져 있다면 새로 고침을 눌러 주세요.',
    unknown: '알 수 없음',
    detailMissing: '자세한 내용을 보내지 않았어요.',
    installHint: (hint: string) => `설치 안내: ${hint}`,
  },
  loading: '할 수 있는 일을 확인하는 중이에요',
  refresh: '새로 고치기',
  loadingShort: '새로 고치는 중이에요',
  retry: '다시 불러오기',
  error: {
    what: '설정을 확인하지 못했어요',
    why: 'AutoETL과 연결이 끊겼거나, 이 화면이 점검 결과를 받지 못했어요.',
    how: 'AutoETL이 켜져 있는지 확인하고 [다시 불러오기]를 눌러 주세요. 다른 탭은 그대로 쓸 수 있어요.',
  },
  baseline: {
    heading: '같은 이름 파일의 기준 버전',
    description:
      `같은 이름의 파일을 여러 번 넣었고 따로 고른 버전이 없으면 여기서 고른 버전을 써요. ${fileTabNames} 탭에 모두 적용돼요.`,
    options: [
      { value: 'latest' as HistoryPolicy, label: '가장 최근에 넣은 것', hint: '따로 고르지 않았을 때의 기본값이에요' },
      { value: 'oldest' as HistoryPolicy, label: '가장 처음 넣은 것', hint: '같은 이름에 가장 먼저 넣은 기록을 써요' },
    ],
    loading: '지금 기준 버전 값을 불러오는 중이에요',
    saving: '고른 값을 저장하는 중이에요',
    kept: (label: string) => `이제 같은 이름 파일은 "${label}" 기준 버전으로 써요.`,
    cannotSave: {
      what: '기준 버전 값을 저장하지 못했어요',
      why: '이 PC에 파일 기록을 남기는 기능이 지금은 꺼져 있거나, 그사이 기록 폴더를 읽지 못했어요.',
      how: '고르기를 잠시 꺼 두었어요. 파일 기록 기능이 다시 켜지면 자세한 이유를 확인한 뒤 다시 골라 주세요. 다른 탭은 원래 쓰던 기준 버전으로 계속 동작해요.',
      kept: (label: string) => `파일에 저장된 값은 아직 "${label}"이에요.`,
    },
    loadFailed: '지금 저장된 값을 읽지 못했어요. 고르면 새 값으로 저장해요.',
    unavailable: {
      what: '기준 버전을 지금은 고를 수 없어요',
      why: '이 PC에 파일 기록을 남기는 기능이 지금은 꺼져 있거나, 기록 폴더를 읽지 못했어요.',
      how: '파일 기록 기능이 다시 켜지면 이 탭을 다시 열어 골라 주세요. 다른 탭은 원래 쓰던 기준 버전으로 계속 동작해요.',
    },
    detailsSummary: '고정한 이름은 어떻게 되나요?',
    fixedNote:
      '파일 목록에서 기준 버전으로 고정한 이름은 이 값과 상관없이 고정한 버전을 써요.',
    fixedDetails:
      '고정은 각 탭의 파일 목록에서 이름을 펼친 뒤 해당 버전의 “기준으로 쓰기(Set)”를 눌러 정해요. 한 탭에서 고정하거나 풀면 다른 탭에도 똑같이 적용돼요. 고정을 풀면 다시 여기서 고른 기준 버전을 써요.',
  },
  memory: {
    heading: '기억한 탭 옵션',
    description:
      '문서 내용 검색의 세부 옵션(검색 방식·결과 수·비슷한 말)과 DB 만들기 옵션(DB 종류·저장 목적·관리 표 만들기)을 이 브라우저에 기억해 다음에도 같은 값으로 시작해요.',
    clearButton: '기억한 것 지우기',
    clearedNotice: '기억한 옵션을 지우고 기본값으로 되돌렸어요.',
    dialogTitle: '기억한 탭 옵션을 지울까요?',
    dialogBody:
      '검색 탭과 DB 탭에서 바꿔 둔 옵션을 처음 기본값으로 되돌려요. 이미 열어 둔 파일이나 저장한 결과 파일은 지워지지 않아요.',
    dialogConfirm: '기억한 것 지우기',
  },
} as const;
