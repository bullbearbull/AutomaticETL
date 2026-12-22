import { withParticle } from '../../lib/korean.ts';
import type {
  DocumentTypeDetectionInfo,
  DocumentTypeSelection,
  IndexedDocumentInfo,
  RerankerKind,
} from './api.ts';
import type { HitMatchInfo } from './highlight.ts';

/**
 * Copy for the "문서 내용 검색" tab.
 *
 * Every sentence uses 해요체; buttons use "무엇을 + 하기". Banned jargon
 * (인덱스, 인덱싱, 쿼리, 질의, 섹션, 업로드, 다운로드) never appears in main UI
 * copy — use 검색 준비, 검색어, 목차 항목, 넣기, 저장하기 instead.
 */

/** "1.2초", or "0.1초 미만" for a time that would read as nothing. */
function secondsText(elapsedMs: number): string {
  return elapsedMs < 100 ? '0.1초 미만' : `${(elapsedMs / 1000).toFixed(1)}초`;
}

export const startCopy = {
  title: '문서 내용 검색',
  lead: '여러 문서를 넣으면 바로 찾을 수 있게 준비해 주고, 원하는 내용의 원문과 쪽을 보여 줘요.',
  formats: 'PDF · 한글(HWP·HWPX) · 워드(DOC·DOCX) · 파워포인트(PPT·PPTX) · 엑셀(XLSX)',
  limits: '여러 파일 합쳐 최대 50MB까지 넣을 수 있어요',
} as const;

export const settingsCopy = {
  heading: '세부 설정',
  docType: {
    label: '문서 유형',
    description:
      '자동으로 두면 조문 머리와 부칙·시행일 문구를 살펴 유형을 판별해요. 문서를 넣은 뒤 바꾸면 바뀐 유형으로 다시 준비해요.',
    options: [
      { value: 'auto' as DocumentTypeSelection, label: '자동 (기본)' },
      { value: 'general' as DocumentTypeSelection, label: '일반 문서' },
      { value: 'provision' as DocumentTypeSelection, label: '조항별 시행 문서' },
    ],
  },
  topK: {
    label: '최대 몇 건까지 볼까요?',
    description: '1건부터 20건까지 고를 수 있어요.',
    clampedNote: (value: number) => `입력 범위를 벗어나 ${value}건으로 맞췄어요. 다음 검색부터 반영돼요.`,
    roundedNote: (value: number) => `소수는 쓸 수 없어 ${value}건으로 맞췄어요. 다음 검색부터 반영돼요.`,
  },
  synonyms: {
    label: '같은 뜻 단어 함께 찾기',
    placeholder: '예: 휴가=연차, 보관=보존',
    description: '쉼표로 묶음을 구분하고, 기준 단어=비슷한 말 형식으로 적어 주세요. 비슷한 말이 여러 개면 |로 이어요 (예: 휴가=연차|월차).',
  },
  reranker: {
    label: '검색 방식',
    options: [
      { value: 'none' as RerankerKind, label: '빠른 기본 검색 (별도 AI 모델 불필요)' },
      { value: 'onnx' as RerankerKind, label: '정밀 검색 (내 PC의 모델 파일 연결)' },
    ],
  },
  rerankerModel: {
    label: '내 PC의 정밀 검색 모델 파일 위치',
    placeholder: '예: /models/reranker/model',
    description: '정밀 검색을 골랐을 때만 사용하며, 외부로 문서를 보내지 않아요.',
    missingError: '모델 파일 위치를 적거나 기본 검색으로 바꿔 주세요.',
    switchToFast: '기본 검색으로 바꾸기',
  },
  changedNotice: '설정이 바뀌었어요. 바뀐 설정으로 다시 찾으면 결과에 반영돼요.',
  applyAndSearch: '바뀐 설정으로 다시 찾기',
} as const;

export const listCopy = {
  filesHeading: (count: number) => `넣은 문서 (${count})`,
  totalSize: (sizeText: string) => `전체 크기 ${sizeText}`,
  removeButton: '빼기',
  documentsHeading: (count: number) => `찾아볼 범위 (${count})`,
  allDocumentsLabel: (count: number) => `전체 문서 (${count}개)`,
  allDocumentsOption: (sectionsCount: number) => `목차 ${sectionsCount}개`,
  documentMeta: (pagesText: string, sectionsCount: number, tablesCount: number) =>
    tablesCount > 0
      ? `${pagesText} · 목차 ${sectionsCount}개 · 표 ${tablesCount}개`
      : `${pagesText} · 목차 ${sectionsCount}개`,
  documentOption: (name: string, meta: string) => `${name}, ${meta}`,
  unsupportedFormatsHeading: '넣을 수 있는 문서 형식',
  provisions: {
    heading: '조항별 시행 문서',
    openButton: '조항 보기',
    openLabel: (name: string) => `${name} 조항 보기`,
  },
  docAnalysis: {
    typeNames: {
      general: '일반 문서',
      provision: '조항별 시행 문서',
    },
    modeAuto: '자동 판별',
    modeManual: '직접 선택',
    startDateLabel: '시행 시작일',
    endDateLabel: '시행 종료일',
    dateMissing: '찾지 못했어요',
    badgeAuto: '자동',
    badgeReview: '확인 필요',
  },
} as const;

export type DateBadgeKind = 'auto' | 'review' | null;

export interface DocumentDateDisplay {
  label: string;
  value: string;
  badge: DateBadgeKind;
  badgeText: string | null;
}

export interface DocumentAnalysisDisplay {
  typeLabel: string;
  evidenceLine: string | null;
  startDate: DocumentDateDisplay;
  endDate: DocumentDateDisplay;
}

/** Summarizes server document-type detection metrics into one short Korean phrase. */
export function formatDetectionEvidence(detection: DocumentTypeDetectionInfo): string {
  const parts: string[] = [
    detection.articleCount > 0 ? `조문 머리 ${detection.articleCount}개` : '조문 머리 없음',
  ];
  if (detection.hasSupplement) parts.push('부칙 있음');
  if (detection.hasEnforcementCue) parts.push('시행일 문구 있음');
  if (detection.articleCount > 0 && !detection.hasSupplement && !detection.hasEnforcementCue) {
    parts.push('부칙·시행일 문구 없음');
  }
  return parts.join(', ');
}

function formatDateLine(
  label: string,
  dateValue: string | null,
  needsReview: boolean,
): DocumentDateDisplay {
  let badge: DateBadgeKind = null;
  let badgeText: string | null = null;
  if (needsReview) {
    badge = 'review';
    badgeText = listCopy.docAnalysis.badgeReview;
  } else if (dateValue !== null) {
    badge = 'auto';
    badgeText = listCopy.docAnalysis.badgeAuto;
  }
  return {
    label,
    value: dateValue ?? listCopy.docAnalysis.dateMissing,
    badge,
    badgeText,
  };
}

/** Formats document type, detection evidence, and read-only effective dates for the document list. */
export function formatDocumentAnalysis(
  doc: IndexedDocumentInfo,
  selectedDocType: DocumentTypeSelection | null = 'auto',
): DocumentAnalysisDisplay | null {
  if (
    doc.docType === null &&
    doc.detection === null &&
    doc.detectedStartDate === null &&
    doc.detectedEndDate === null &&
    !doc.needsReview
  ) {
    return null;
  }
  const effectiveType = doc.docType ?? doc.detection?.docType ?? 'general';
  const typeName = listCopy.docAnalysis.typeNames[effectiveType];
  const isAuto = selectedDocType === null || selectedDocType === 'auto';
  const modeLabel = isAuto ? listCopy.docAnalysis.modeAuto : listCopy.docAnalysis.modeManual;

  let evidenceLine: string | null = null;
  if (doc.detection !== null) {
    const rawEvidence = formatDetectionEvidence(doc.detection);
    if (!isAuto && doc.detection.docType !== effectiveType) {
      const detectedName = listCopy.docAnalysis.typeNames[doc.detection.docType];
      evidenceLine = `${listCopy.docAnalysis.modeAuto}: ${detectedName} (${rawEvidence})`;
    } else {
      evidenceLine = rawEvidence;
    }
  }

  return {
    typeLabel: `${typeName} (${modeLabel})`,
    evidenceLine,
    startDate: formatDateLine(
      listCopy.docAnalysis.startDateLabel,
      doc.detectedStartDate,
      doc.needsReview,
    ),
    endDate: formatDateLine(
      listCopy.docAnalysis.endDateLabel,
      doc.detectedEndDate,
      doc.needsReview,
    ),
  };
}

export const resultCopy = {
  preparingTitle: '문서 검색을 준비하는 중이에요',
  preparingBody: '넣은 문서를 읽고 목차와 표를 정리하고 있어요.',
  errorTitle: '문서 검색 준비를 끝내지 못했어요',
  pickOtherFiles: '다른 파일 넣기',
  retryPrepare: '다시 준비하기',
  dismissNotice: '닫기',
  headerTitle: (docCount: number, sectionCount: number, tableCount: number) =>
    tableCount > 0
      ? `문서 ${docCount}개 · 목차 ${sectionCount}개 · 표 ${tableCount}개`
      : `문서 ${docCount}개 · 목차 ${sectionCount}개`,
  staleNotice: '넣은 문서나 유형이 바뀌어서 검색 준비를 다시 해야 해요.',
  partialWarningsTitle: (count: number) => `문서 ${count}개는 읽지 못해 검색 대상에서 빠졌어요.`,
  formatBuildWarning: (raw: string) =>
    raw.replace(/인덱싱\s*건너뜀/g, '읽지 못해 건너뜀').replaceAll('인덱싱', '검색 준비'),
  searchForm: {
    label: '찾을 내용이나 단어',
    placeholder: '예: 보관 기간, 연차 사용 기준',
    submitButton: '내용 찾기',
    emptyQueryError: '찾고 싶은 단어나 문장을 입력해 주세요.',
    searching: '문서에서 내용을 찾는 중이에요…',
  },
  tabs: {
    listLabel: '검색 보기',
    results: (hitCount: number | null) =>
      hitCount !== null ? `찾은 내용 (${hitCount})` : '찾은 내용',
    outline: (sectionCount: number) => `목차 (${sectionCount})`,
    tables: (tableCount: number) => `문서 속 표 (${tableCount})`,
    provisions: (docCount: number) => (docCount > 1 ? `조항 트리 (${docCount})` : '조항 트리'),
  },
  results: {
    promptTitle: '검색어를 입력해 필요한 내용을 찾아보세요',
    promptBody: '문서마다 목차 항목, 문서 이름, 쪽과 함께 검색어가 굵은 글자와 밑줄로 표시돼요.',
    summary: (count: number, elapsedMs: number, mode: string) => {
      const modeLabel = mode === 'fts5+onnx_rerank' ? '정밀 검색' : '빠른 검색';
      return `${modeLabel}으로 ${count}곳을 찾았어요 · ${secondsText(elapsedMs)}`;
    },
    fragmentOnlySummary: (fragmentCount: number, elapsedMs: number, mode: string) => {
      const modeLabel = mode === 'fts5+onnx_rerank' ? '정밀 검색' : '빠른 검색';
      return `${modeLabel}으로 찾았지만 일치하는 내용이 없어요 (비슷한 글자만 겹친 곳 ${fragmentCount}개) · ${secondsText(elapsedMs)}`;
    },
    emptyTitle: '일치하는 내용을 찾지 못했어요',
    emptyBody:
      '다른 단어로 다시 찾거나, 세부 설정의 "같은 뜻 단어 함께 찾기"를 추가해 보세요. 목차에서 직접 살펴볼 수도 있어요.',
    fragmentOnlyBody: (fragmentCount: number) =>
      `검색어와 뜻이 맞는 문단은 없었어요. 비슷한 글자만 일부 겹친 곳 ${fragmentCount}개는 아래에 접어 뒀으니 참고만 해 주세요.`,
    fragmentOnlyToggle: (count: number) => `비슷한 글자만 겹친 곳 ${count}개 보기`,
    browseOutline: '목차에서 직접 보기',
    matchLabel: (info: HitMatchInfo, _outlineBoost: number) => {
      switch (info.kind) {
        case 'all_words':
          if (info.titleMatchedWordCount === info.queryWordCount && info.bodyMatchedWordCount > 0) {
            return '제목·본문 모두 일치';
          }
          if (info.titleMatchedWordCount === info.queryWordCount && info.bodyMatchedWordCount === 0) {
            return '제목 일치';
          }
          return info.queryWordCount >= 2 ? '검색어 모두 일치' : '본문 일치';
        case 'partial_words':
          return `일부 단어 일치 (${info.matchedWordCount}/${info.queryWordCount})`;
        case 'synonym':
          return '비슷한 말 일치';
        case 'fragment':
          return '글자 일부 일치';
        case 'semantic':
          return '문맥 유사';
      }
    },
    embeddedTables: (count: number) => `포함된 표 ${count}개`,
    lowRelevanceToggle: (count: number) => `관련도가 낮은 결과 ${count}개 더 보기`,
    relatedTablesHeading: '관련 있어 보이는 문서 속 표',
    openTable: '표 보기',
  },
  outline: {
    listHeading: '문서 목차',
    pickHint: '왼쪽 목차 항목을 누르면 잘리지 않은 원문 전체가 여기에 나와요.',
    loading: '목차 항목 원문을 불러오는 중이에요…',
    charCount: (chars: number) => `${chars.toLocaleString('ko-KR')}자`,
    embeddedTablesHeading: '이 목차 항목에 포함된 표',
    tableSizeOnly: (rows: number, cols: number) => `${rows.toLocaleString('ko-KR')}행 × ${cols}열`,
    fallbackTableLabel: (index: number) => `표 ${index + 1}`,
  },
  tables: {
    emptyTitle: '문서에서 추출한 표가 없어요',
    emptyBody: '글 위주의 문서이거나 표가 그림으로만 들어 있으면 표 목록이 비어 있어요.',
    selectLabel: '볼 표 고르기',
    meta: (pageLabel: string, rows: number, cols: number) =>
      `${pageLabel} · ${rows.toLocaleString('ko-KR')}행 × ${cols}열`,
    columnsLabel: (cols: readonly string[]) => `열: ${cols.join(', ')}`,
    defaultDocName: '문서',
    defaultTableName: (fileName: string) => `${fileName} 표`,
    numberedOptionLabel: (fileName: string, index: number, pageLabel: string, rows: number, cols: number) =>
      `${fileName} · 표 ${index + 1} (${pageLabel}, ${rows.toLocaleString('ko-KR')}×${cols})`,
    namedOptionLabel: (fileName: string, caption: string, pageLabel: string, rows: number, cols: number) =>
      `${fileName} · ${caption} (${pageLabel}, ${rows.toLocaleString('ko-KR')}×${cols})`,
    sqlSummary: '조건으로 표 걸러 보기 (고급)',
    sqlHint:
      '원하는 행만 골라 보거나 합계·평균을 구할 수 있어요. SQL을 아는 분을 위한 칸이라, 표 이름은 tbl로 적고 읽기 전용 조회만 실행돼요. 비워 두면 표 전체를 보여 줘요.',
    sqlLabel: '표 걸러 보기 조건',
    runSql: '조건으로 걸러 보기',
    resetTable: '표 전체 다시 보기',
    runningSql: '표를 조회하는 중이에요…',
    rowCount: (shown: number, total: number, truncated: boolean) =>
      truncated
        ? `총 ${total.toLocaleString('ko-KR')}행 중 앞 ${shown.toLocaleString('ko-KR')}행만 보여 줘요`
        : `총 ${total.toLocaleString('ko-KR')}행`,
  },
} as const;

export const evidenceCopy = {
  heading: '근거',
  idleTitle: '검색 준비가 끝났어요',
  idleBody: '찾은 곳을 고르면 어느 문서 몇 쪽의 어떤 목차 항목인지, 앞뒤 문장과 함께 여기에 보여 줘요.',
  idleFacts: (docs: number, sections: number, tables: number) => [
    `넣은 문서 ${docs}개에서 목차 항목 ${sections}개를 정리했어요.`,
    tables > 0
      ? `문서 속 표 ${tables}개는 [문서 속 표] 탭에서 엑셀용으로 복사할 수 있어요.`
      : '검색 결과는 원문 그대로 앞뒤 문장과 함께 보여 줘요.',
    '모든 찾기와 복사는 내 PC 안에서만 동작해요.',
  ],
  selectedHeading: '찾은 위치와 근거',
  labels: {
    file: '문서 이름',
    location: '위치',
    section: '목차 항목',
    reason: '찾은 이유',
    tableSize: '크기',
    provision: '조항',
    categoryPath: '분류 경로',
    effectivePeriod: '시행 기간',
    version: '문서 버전',
    reviewStatus: '검토 상태',
  },
  reviewNeeded: '확인 필요',
  reviewOk: '확인 완료',
  tableSizeValue: (rows: number, cols: number) => `${rows.toLocaleString('ko-KR')}행 × ${cols}열`,
  reasonText: (matchInfo: HitMatchInfo, outlineBoost: number, rerankScore: number | null) => {
    const parts: string[] = [];
    if (matchInfo.kind === 'fragment' && matchInfo.displayTerms.length > 0) {
      parts.push(`일부 글자 일치: ${matchInfo.displayTerms.join(', ')}`);
    } else if (matchInfo.displayTerms.length > 0) {
      parts.push(`일치한 단어: ${matchInfo.displayTerms.join(', ')}`);
    } else {
      parts.push('제목이나 문맥이 검색어와 비슷해요');
    }
    if (outlineBoost > 0) parts.push('목차 제목에도 겹치는 말이 있어요');
    if (rerankScore !== null) parts.push('정밀 검색 순위를 반영했어요');
    parts.push(resultCopy.results.matchLabel(matchInfo, outlineBoost));
    return parts.join(' · ');
  },
  techLabels: {
    sectionId: '항목 번호',
    matchedWords: '확인된 일치 표현',
    noneMatched: '없음',
    titleMatch: '목차 제목 겹침',
    applied: '있음',
    notApplied: '없음',
    mode: '검색 방식',
    modeValue: (mode: string) => (mode === 'fts5+onnx_rerank' ? '정밀 검색' : '빠른 검색'),
  },
  passageHeading: '원문 (앞뒤 문장 포함)',
  showFullSection: '목차 항목 전체 보기',
  showPassageOnly: '찾은 부분만 보기',
  copyPassage: '찾은 부분 복사하기',
  /** The fold's button while the panel holds a copy button (medium screens). */
  showWithCopy: '근거 보기와 복사하기',
  copySection: '이 목차 항목 복사하기',
  copiedAnnouncement: (fileName: string, pageLabel: string) =>
    `${fileName} (${pageLabel}) 내용을 복사했어요. 문서나 메신저에 바로 붙여 넣으면 돼요.`,
  copyFailed: '복사하지 못했어요. 아래 원문을 직접 골라 복사해 주세요.',
  detailsSummary: '자세히',
  outlineHeading: '보고 있는 목차 항목',
  provisionHeading: '보고 있는 조항',
  copyProvision: '이 조항 복사하기',
  tableHeading: '보고 있는 표 정보',
  tableTip: '표 왼쪽 위의 [엑셀용으로 복사하기]를 누르면 엑셀이나 Numbers에 칸이 나뉘어 붙어요.',
} as const;

export const provisionCopy = {
  docSelectLabel: '볼 조항 문서 고르기',
  treeLabel: '조항 트리',
  treeHeading: '조항 목차',
  loading: '조항 구조를 불러오는 중이에요…',
  emptyTitle: '표시할 조항이 없어요',
  emptyBody: '조항 구조를 찾지 못했거나 조항이 비어 있는 문서예요.',
  pickHint: '왼쪽 조항 트리에서 조항을 고르면 본문과 시행 기간을 볼 수 있어요.',
  openEnded: '끝나는 날 없음',
  undated: '미정',
  badgeReview: '확인 필요',
  badgeUser: '직접 정함',
  expandItem: (heading: string) => `${heading} 펼치기`,
  collapseItem: (heading: string) => `${heading} 접기`,
  sources: {
    start: {
      auto: '자동 감지',
      user: '직접 정함',
      insert: '넣은 날 기준',
    },
    end: {
      auto: '자동 감지',
      user: '직접 정함',
      default: '끝나는 날 없음',
    },
  },
  versions: {
    summary: (count: number) => `문서 버전 ${count}개`,
    label: '문서 버전 (넣은 시각)',
    badge: (index: number, total: number, timeText: string) => `버전 ${index}/${total} · ${timeText}`,
    single: (timeText: string) => timeText,
    missing: '넣은 시각 정보 없음',
  },
  references: {
    heading: '참조하는 조항',
    externalBadge: '다른 법 참조',
    jumpLabel: (label: string) => `${label} 조항으로 이동`,
    jumpedAnnouncement: (heading: string) => `${heading} 조항으로 이동했어요.`,
  },
  dates: {
    heading: '시행 기간',
    startLabel: '시행 시작일',
    endLabel: '시행 종료일',
    startPlaceholder: 'YYYY-MM-DD (예: 2041-03-01)',
    endPlaceholder: '끝나는 날 없음 (YYYY-MM-DD)',
    saveButton: '날짜 저장하기',
    resetButton: '자동으로 되돌리기',
    resetStartLabel: '시행 시작일 자동으로 되돌리기',
    resetEndLabel: '시행 종료일 자동으로 되돌리기',
    saving: '날짜를 저장하는 중이에요…',
    saved: '시행 날짜를 저장했어요.',
    resetDone: '자동으로 감지한 날짜로 되돌렸어요.',
    savedWithoutDownload: '시행 날짜는 저장했어요. 다만 내려받기용 파일 사본은 지금 만들지 못했어요.',
    refreshFailedWarning:
      '시행 날짜는 저장했지만 전체 조항 목록을 새로 불러오지 못했어요. 다시 열어 확인해 주세요.',
    errors: {
      startRequired: '시행 시작일을 YYYY-MM-DD 형식으로 적어 주세요.',
      invalidFormat: '날짜는 YYYY-MM-DD 형식으로 올바르게 적어 주세요. (예: 2041-03-01)',
      endRequired: '시행 종료일을 YYYY-MM-DD 형식으로 적어 주세요.',
      endRequiredUserHint:
        '시행 종료일을 YYYY-MM-DD 형식으로 적거나 [자동으로 되돌리기]를 눌러 주세요.',
      endBeforeStart: '시행 종료일은 시행 시작일보다 빠를 수 없어요.',
      serverRejected:
        '입력한 날짜를 저장하지 못했어요. 날짜 형식과 시작·종료 순서를 확인해 주세요.',
    },
  },
} as const;

export const searchErrorCopy = {
  emptyFile: (name: string) => ({
    what: '빈 파일이라 읽을 수 없어요',
    why: `"${name}" 파일의 크기가 0바이트예요.`,
    how: '내용이 들어 있는 다른 문서를 골라 넣어 주세요.',
  }),
  badResponse: {
    what: '검색 결과를 읽지 못했어요',
    why: 'AutoETL이 보낸 응답 형식이 예상과 달랐어요.',
    how: '잠시 뒤 다시 찾아 주세요.',
  },
  sqlFailed: {
    what: '표 조회 조건을 실행하지 못했어요',
    why: '입력한 조건 문법에 맞지 않거나 없는 열 이름을 썼을 수 있어요.',
    how: '입력한 조건과 열 이름을 확인하거나, [표 전체 다시 보기]를 눌러 원래 표로 돌아가 주세요.',
  },
  tableNotFound: {
    what: '선택한 표를 찾지 못했어요',
    why: '문서 준비 정보에서 해당 표가 빠졌거나 바뀌었을 수 있어요.',
    how: '다른 표를 고르거나 [다시 준비하기]를 눌러 주세요.',
  },
  tableLoadFailed: {
    what: '표 내용을 불러오지 못했어요',
    why: 'AutoETL이 보낸 표 조회 요청을 처리하지 못했어요.',
    how: '잠시 뒤 다시 누르거나 다른 표를 골라 주세요.',
  },
  missingRerankerModel: {
    what: '정밀 검색 모델 파일 경로가 비어 있어요',
    why: '정밀 검색을 쓰려면 내 PC에 있는 정밀 검색 모델 파일 위치를 입력해야 해요.',
    how: '세부 설정에서 모델 파일 위치를 적거나, "빠른 기본 검색"으로 바꿔 다시 찾아 주세요.',
  },
  rerankerError: {
    what: '정밀 검색 모델 파일을 사용할 수 없어요',
    why: '지정한 위치에 정밀 검색 모델 파일이 없거나 불러오는 중 문제가 생겼어요.',
    how: '모델 파일 위치를 다시 확인하거나, "빠른 기본 검색"으로 바꿔 다시 찾아 주세요.',
  },
  noDocumentsIndexed: {
    what: '넣은 문서를 읽지 못했어요',
    why: '문서 내용이 비어 있거나 읽는 중 오류가 났어요.',
    how: '다른 문서를 넣어 보거나 아래 자세히에서 원인을 확인해 주세요.',
  },
  indexCacheBusy: {
    what: '잠시 문서 보기가 붐벼서 요청을 처리하지 못했어요',
    why: '열어 둔 문서 작업이 모두 사용 중이라 새 작업을 시작할 수 없었어요.',
    how: '잠시 뒤 다시 시도해 주세요.',
  },
  provisionsDocNotFound: {
    what: '선택한 문서의 조항을 찾지 못했어요',
    why: '문서 준비 정보에서 해당 문서를 찾지 못했어요.',
    how: '문서를 다시 준비한 뒤 [조항 보기]를 눌러 주세요.',
  },
  provisionNotFound: {
    what: '수정한 조항을 찾지 못했어요',
    why: '문서가 바뀌었거나 해당 조항 번호가 현재 문서 목록에 없어요.',
    how: '조항 목록을 다시 불러온 뒤 시도해 주세요.',
  },
  invalidProvisionDates: {
    what: '입력한 시행 날짜를 저장하지 못했어요',
    why: '날짜 형식이 YYYY-MM-DD가 아니거나 시행 종료일이 시행 시작일보다 빨라요.',
    how: '날짜 형식과 시작일·종료일 순서를 확인한 뒤 다시 저장해 주세요.',
  },
  historyNotSaved: {
    what: '이 PC에 기록을 남기지 못했어요',
    why: '파일 이력 폴더를 읽거나 쓸 수 없어요. 이 화면에서 이 PC에 파일을 남기는 기능이 꺼진 모드일 수도 있어요.',
    how: '이번 화면에서는 그대로 찾아볼 수 있어요. 새로고침하면 넣은 문서 목록이 사라져요.',
  },
  historySaveFailed: (names: readonly string[]) => ({
    what:
      names.length === 1
        ? `${names[0]} 문서는 이 PC 이력에 남기지 못했어요`
        : `문서 ${names.length}개는 이 PC 이력에 남기지 못했어요`,
    why: '이 PC에 기록을 남기는 중에 문제가 생겼어요.',
    how: '화면의 문서로는 계속 찾아볼 수 있어요.',
  }),
  historyRestoreTooLarge: (names: readonly string[]) => ({
    what:
      names.length === 1
        ? `${names[0]} 문서는 다시 불러오지 않았어요`
        : `이 PC에 남긴 문서 ${names.length}개는 다시 불러오지 않았어요`,
    why: '불러오면 색인에 넣을 문서가 한 번에 보낼 수 있는 크기(50MB)를 넘어요.',
    how: '이 PC 이력에는 그대로 남아 있어요. 화면의 문서를 몇 개 빼고 다시 넣으면 그 문서로 찾아볼 수 있어요.',
  }),
  historyFilesUnreadable: (names: readonly string[]) => ({
    what:
      names.length === 1
        ? `${names[0]} 문서를 이 PC에서 불러오지 못했어요`
        : `이 PC에 남긴 문서 ${names.length}개를 불러오지 못했어요`,
    why: '이 PC 파일 이력에 있던 원본을 찾을 수 없어요. 목록이 바뀌었거나 저장된 파일이 지워졌을 수 있어요.',
    how: '이 문서를 목록에서 빼고 다시 넣어 주세요. 다시 넣으면 이번 내용으로 새 기록을 남겨요.',
  }),
} as const;

export const statusText = {
  idle: '문서를 넣으면 바로 검색을 준비해요',
  preparing: (count: number) => `${count}개 문서의 검색을 준비하는 중이에요`,
  searching: (query: string) => `"${query}" 관련 내용을 찾는 중이에요`,
  loadingSection: '목차 항목 원문을 불러오는 중이에요',
  runningSql: '표 조건 조회를 실행하는 중이에요',
  ready: (docCount: number, sectionCount: number, elapsedSeconds: number) =>
    `문서 ${docCount}개(목차 ${sectionCount}개) 검색을 준비했어요 · ${secondsText(elapsedSeconds * 1000)}`,
  searched: (count: number, query: string) =>
    count > 0
      ? `"${query}" 검색을 마쳤어요 · ${count}곳을 찾았어요`
      : `${withParticle(query, '과/와')} 일치하는 내용을 찾지 못했어요`,
  searchedFragmentOnly: (query: string, fragmentCount: number) =>
    `${withParticle(query, '과/와')} 일치하는 내용을 찾지 못했어요 (비슷한 글자만 겹친 곳 ${fragmentCount}개)`,
  copied: (fileName: string, pageLabel: string) => `${fileName} (${pageLabel}) 찾은 부분을 복사했어요`,
  stale: '문서 목록이 바뀌었어요 · [다시 준비하기]를 눌러 주세요',
  error: '문제를 확인해 주세요',
} as const;
