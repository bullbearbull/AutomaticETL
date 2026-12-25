import { secondsText } from '../../copy/common.ts';
import { withParticle } from '../../lib/korean.ts';
import type { DbEngine, MaskingPolicy, OrphanPolicy, Purpose } from './api.ts';
import { IDENTIFIER_MAX_BYTES, type TargetColumnProblem } from './overrides.ts';

/**
 * Copy for the "엑셀·CSV로 DB 만들기" tab.
 *
 * Every sentence uses 해요체; buttons use "무엇을 + 하기". Internal terms
 * (컬럼, PK, FK, DDL, SQL, 마스킹, 해시, 적재, 파싱) stay out of the main
 * screen and appear only inside folded "자세히" sections when needed.
 */

export const startCopy = {
  title: '엑셀·CSV로 DB 만들기',
  lead: '표 파일을 넣으면 열 성격과 표 연결을 살펴보고, 바로 DB 파일로 만들어 줘요.',
  formats: 'CSV(.csv) · TSV(.tsv) · 엑셀(.xlsx)',
  limits: '여러 파일 합쳐 최대 50MB까지 넣을 수 있어요',
} as const;

export const purposeCopy = {
  heading: '저장 목적',
  options: [
    {
      value: 'oltp' as Purpose,
      label: '일반 서비스용',
      hint: '중복을 줄이고 표끼리 연결해 깔끔하게 저장해요',
    },
    {
      value: 'analytics' as Purpose,
      label: '통계·분석용',
      hint: '집계와 조회가 빠르도록 표를 정리해 저장해요',
    },
    {
      value: 'archive' as Purpose,
      label: '원본 보관용',
      hint: '원래 표 모양을 최대한 그대로 남겨서 저장해요',
    },
  ],
  archiveNotice:
    '원본 보관용은 저장 직전에 개인정보를 다시 묻지 않아요. 가릴 열은 표 구조의 "저장할 때"에서 미리 골라 주세요.',
  archiveActiveBanner: (unmaskedCount: number) =>
    `원본 보관용으로 설정되어 있어 저장 직전에 다시 묻지 않고, 가려지지 않은 개인정보 열 ${unmaskedCount}개가 원래 값 그대로 저장돼요.`,
} as const;

export const maskingCopy: Record<MaskingPolicy, { label: string; hint: string }> = {
  none: { label: '그대로', hint: '원래 값 그대로 저장해요' },
  mask: { label: '가리기', hint: '일부를 *로 가려 저장해요' },
  hash: { label: '알아볼 수 없게 바꾸기', hint: '같은 값만 구분할 수 있는 코드로 바꿔 저장해요' },
};

export const maskingKeyCopy = {
  hashSelectedTitle: '"알아볼 수 없게 바꾸기"는 이 PC의 비밀 키를 써요',
  hashSelectedBody:
    '비밀 키는 이 컴퓨터에만 저장돼요. 비밀 키를 잃어버리면 나중에 같은 DB 파일에 바꾼 열을 이어 넣을 수 없어요.',
  hashSelectedSaveTip: 'DB를 만든 뒤 결과 화면이나 세부 설정에서 비밀 키 백업 파일을 꼭 저장해 두세요.',
  newKeyCreatedTitle: '새 비밀 키를 만들었어요. 백업 파일을 안전한 곳에 저장해 주세요',
  newKeyCreatedBody:
    '이 비밀 키는 지금 이 컴퓨터에만 있어요. 키를 잃어버리면 나중에 같은 DB 파일에 "알아볼 수 없게 바꾸기" 열을 이어 넣을 수 없어요.',
  backupButton: '비밀 키 백업 파일 저장하기',
  backingUpButton: '비밀 키 백업 파일을 만드는 중이에요…',
  backupSaved: (filename: string) =>
    `비밀 키 백업 파일(${filename})을 다운로드 폴더에 저장했어요. 안전한 곳에 따로 보관해 주세요.`,
  backupMissing: '아직 만들어진 비밀 키가 없어요. "알아볼 수 없게 바꾸기"로 DB를 한 번 저장하면 비밀 키가 생겨요.',
  backupFailed: '비밀 키 백업 파일을 내려받지 못했어요. 잠시 뒤 다시 시도해 주세요.',
  settingsHeading: '비밀 키 백업',
  settingsDescriptionAvailable:
    '이 PC에 저장된 비밀 키가 있어요. 컴퓨터를 옮기거나 초기화할 때를 대비해 백업 파일을 저장해 둘 수 있어요.',
  settingsDescriptionEmpty:
    '아직 이 PC에 비밀 키가 없어요. "알아볼 수 없게 바꾸기"를 골라 DB를 저장하면 자동으로 만들어져요.',
  settingsDescriptionUnavailable:
    '다른 컴퓨터에서 접속한 화면이라 비밀 키가 있는지 확인할 수 없어요. AutoETL을 실행한 컴퓨터에서 직접 확인해 주세요.',
  permissionWarningNotice:
    '주의: 이 PC의 비밀 키 파일을 다른 계정도 읽을 수 있게 열려 있어요. 본인만 읽을 수 있도록 파일 권한을 제한해 주세요.',
} as const;

/**
 * How a table keys its rows: a made-up id (자동 일련번호, named when the
 * server gave it a name) or the columns taken from the file.
 */
function pkRowCopy(tableName: string, cols: string[], surrogate: string | null): string {
  const candidates = cols.join(', ');
  if (surrogate === null) return `${tableName}: ${candidates}`;
  const label = surrogate === '일련번호' ? '자동 일련번호' : `자동 일련번호(${surrogate})`;
  return `${tableName}: ${label}를 새로 만들어요 (후보: ${candidates})`;
}

export const settingsCopy = {
  heading: '세부 설정',
  dbEngine: {
    label: 'DB 파일 종류',
    options: [
      { value: 'sqlite' as DbEngine, label: 'SQLite (.sqlite)', hint: '가볍고 어디서나 열기 좋아요.' },
      { value: 'duckdb' as DbEngine, label: 'DuckDB (.duckdb)', hint: '큰 표의 집계·분석이 빨라요.' },
    ],
  },
  decomposeStrings: {
    label: '코드 속 숨은 정보 분리하기',
    description: '코드나 번호 문자열 안에 의미가 나뉘어 있으면 자동으로 풀어내 분석에 써요.',
  },
  nameStyle: {
    label: '영어 이름으로 바꾸기',
    description: '한글 표·열 이름을 알맞은 영어 이름으로 바꿔 저장해요.',
  },
  orphanPolicy: {
    label: '오류 행 처리',
    options: [
      {
        value: 'quarantine' as OrphanPolicy,
        label: '따로 모아 저장하기 (권장)',
        hint: '문제 있는 행만 따로 빼 두고 나머지를 저장해요.',
      },
      {
        value: 'reject_all' as OrphanPolicy,
        label: '오류가 있으면 저장 멈추기',
        hint: '문제 있는 행이 나오면 저장을 취소해요.',
      },
    ],
  },
  includeAuditColumns: {
    label: '언제·어디서 넣었는지 이력 열 함께 넣기',
    description: '각 표에 저장 묶음·원본 파일·저장 시각 열을 함께 남겨요.',
  },
  includeManagementTables: {
    label: 'DB 안에 관리 표 함께 만들기',
    description: '저장 기록과 따로 모은 오류 행을 찾아볼 수 있는 관리 표를 함께 만들어요.',
  },
  notes: {
    label: '저장 메모',
    placeholder: '예: 2026년 1분기 고객·주문 정리본',
    description: 'DB 파일 안의 저장 기록에 함께 남기는 짧은 메모예요.',
    disabledDescription: '"DB 안에 관리 표 함께 만들기"를 켜야 저장 메모를 남길 수 있어요.',
  },
} as const;

export const listCopy = {
  filesHeading: (count: number) => `넣은 파일 (${count})`,
  totalSize: (sizeText: string) => `전체 크기 ${sizeText}`,
  removeButton: '빼기',
  tablesHeading: (count: number) => `표 (${count})`,
  tableOption: (name: string, meta: string) => `${name}, ${meta}`,
  tableMeta: (rows: number, cols: number) => `행 ${rows.toLocaleString('ko-KR')}개 · 열 ${cols}개`,
  tableUnmaskedPii: (count: number) => `개인정보 ${count}개 미보호`,
  tableAllProtected: (count: number) => `개인정보 ${count}개 보호됨`,
  unsupportedFormatsHeading: '넣을 수 있는 파일 형식',
} as const;

export const resultCopy = {
  loadingTitle: '표를 살펴보는 중이에요',
  loadingBody: '열의 성격과 표끼리의 연결을 자동으로 찾고 있어요.',
  errorTitle: '표를 살펴보지 못했어요',
  /** The title when the file's format, not its table, is what stopped the tab. */
  unsupportedTitle: '이 탭에서 읽지 않는 파일 형식이에요',
  pickOtherFiles: '다른 파일 넣기',
  retryAnalyze: '다시 살펴보기',
  dismissNotice: '닫기',
  tabs: {
    listLabel: '결과 보기',
    schema: '표 구조',
    relations: (fkCount: number) => (fkCount > 0 ? `표 연결 (${fkCount})` : '표 연결'),
    plan: '저장 순서·정리',
    saved: '저장 결과',
  },
  surrogateSourceLabel: '자동으로 붙인 번호',
  decomposedSourceLabel: (sourceCol: string) => `${sourceCol}에서 나눈 열`,
  readOnlySurrogateNote: '자동 생성',
  readOnlyDecomposedNote: '나눈 열',
  tableSummary: (sourceKindLabel: string, rows: number, cols: number, sheet: string | null) => {
    const parts = [sourceKindLabel];
    if (sheet) parts.push(`시트 "${sheet}"`);
    parts.push(`행 ${rows.toLocaleString('ko-KR')}개`, `열 ${cols}개`);
    return parts.join(' · ');
  },
  resetOverrides: '원래대로 되돌리기',
  resetOverridesSingle: '이 표 설정 되돌리기',
  resetOverridesAll: '모든 표 설정 되돌리기',
  duplicateNamesWarning: (cols: readonly string[]) =>
    `DB 열 이름이 ${cols.join(', ')}에서 서로 겹쳐요. 그대로 두면 뒤에 오는 열 이름에 _2가 자동으로 붙어 저장돼요.`,
  schemaScrollRegion: (tableName: string) => `${tableName} 표 구조, 옆으로 밀어 볼 수 있어요`,
  schemaColumns: {
    sourceColumn: '원래 열',
    targetColumn: 'DB 열 이름',
    valueKind: '값 종류',
    unique: '중복 금지',
    masking: '저장할 때',
  },
  badges: {
    primaryKey: '대표 키',
    piiUnmasked: '개인정보',
    piiProtected: '개인정보 보호됨',
    recommendedUnique: '중복 없음',
  },
  targetColumnInputLabel: (colName: string) => `${colName}의 DB 열 이름`,
  uniqueInputLabel: (colName: string) => `${colName} 열 중복 금지`,
  maskingInputLabel: (colName: string) => `${colName} 열 저장할 때 가리기 방식`,
  /** The "가리기" option of a key column, which cannot be chosen. */
  keyMaskOptionLabel: '가리기 (키 열은 안 돼요)',
  keyMaskingHint: (keyKind: 'primary' | 'link') =>
    keyKind === 'primary'
      ? '표의 대표 키라서 일부만 가릴 수 없어요. 가리려면 "알아볼 수 없게 바꾸기"를 골라 주세요.'
      : '다른 표와 잇는 열이라 일부만 가릴 수 없어요. 가리려면 "알아볼 수 없게 바꾸기"를 골라 주세요.',
  /** Takes the place of "그대로" on a text that carries the values of protected columns. */
  textFollowOptionLabel: '함께 바꾸기 (자동)',
  textFollowHint: (sources: readonly string[]) =>
    `글 속에 ${sources.join(', ')} 열의 값이 들어 있어요. 그 열을 가리면 이 글도 함께 알아볼 수 없게 바꿔 저장해요.`,
  missingRate: (count: number, rate: number) =>
    count === 0 ? '빈 칸 없음' : `빈 칸 ${count.toLocaleString('ko-KR')}개 (${Math.round(rate * 100)}%)`,
  revalidatingNotice: '고친 내용에 맞춰 다시 확인하는 중이에요…',
  relations: {
    pkHeading: '각 표의 대표 키(행을 구분하는 열)',
    pkRow: (tableName: string, cols: string[], surrogate: string | null) =>
      pkRowCopy(tableName, cols, surrogate),
    fkHeading: '표끼리 연결된 관계',
    fkNone: '표 사이에 연결된 관계가 없어요. 각 표를 따로 저장해요.',
    /** Shown when links were found but none of them is made in the DB. */
    fkNoneSaved: 'DB에 만드는 연결이 없어요. 각 표를 따로 저장해요.',
    fkCard: (child: string, childCols: string[], parent: string, parentCols: string[], cardinality: string) =>
      `${child} (${childCols.join(', ')}) → ${parent} (${parentCols.join(', ')}) · ${cardinalityLabel(cardinality)}`,
    fkMatch: (rate: number, orphans: number) => {
      const pct = Math.round(rate * 1000) / 10;
      return orphans > 0
        ? `일치율 ${pct}% · 연결되지 않는 행 ${orphans.toLocaleString('ko-KR')}개`
        : `일치율 ${pct}% · 연결되지 않는 행 없음`;
    },
    droppedHeading: '저장한 DB에는 만들지 않는 연결',
    droppedReason: (column: string) =>
      `${column} 열을 따로 가리기로 해서, 그 글 속에서 찾은 이 연결은 DB에 만들지 않아요.`,
  },
  plan: {
    orderHeading: '저장하는 순서',
    orderItem: (index: number, table: string, rows: number, dependsOn: string[]) => {
      const base = `${index + 1}. ${table} (예상 ${rows.toLocaleString('ko-KR')}행)`;
      return dependsOn.length > 0 ? `${base} — 먼저 저장할 표: ${dependsOn.join(', ')}` : base;
    },
    cycleWarning: '서로 순환 참조가 있어 저장 순서를 조정해야 할 수 있어요:',
    detailsSummary: '자세히 (DB 생성 코드·설계 보고서)',
    copyDdl: 'DB 생성 코드 복사하기',
    copiedDdl: 'DB 생성 코드를 복사했어요.',
    copyDdlFailed: 'DB 생성 코드를 복사하지 못했어요. 직접 골라 복사해 주세요.',
    ddlHeading: 'DB 생성 코드 (PostgreSQL 기준)',
    postgresNote:
      '아래 DB 생성 코드는 PostgreSQL 문법 기준 예시예요. 실제 DB 파일을 저장할 때는 선택한 DB 종류(SQLite 또는 DuckDB)에 맞게 변환해 저장해요.',
    managementDdlHeading: '관리 표 생성 코드',
    erdHeading: '표 관계 그림 코드',
    scorecardHeading: '구성 방식 비교',
    scorecardColumns: ['방식', '종합 점수', '무결성', '중복 감소', '모의 저장'] as const,
    trialPass: '통과',
    trialWarn: '주의 필요',
    reportHeading: '전체 분석 보고서',
  },
  saved: {
    heading: 'DB 저장을 마쳤어요',
    unmaskedHeading: (count: number) => `개인정보로 보이는 열 ${count}개를 가리지 않고 저장했어요`,
    unmaskedBody:
      '지금 만든 DB 파일에는 원래 이름·전화·이메일 같은 개인정보 값이 그대로 들어 있어요. 외부와 공유하려면 가려서 다시 저장해 주세요.',
    maskAndResave: '가려서 다시 저장하기',
    unmaskedColumnsLine: (tableName: string, columns: readonly string[]) =>
      `${withParticle(tableName, '은/는')} ${columns.join(', ')} 열이 원래 값으로 저장됐어요.`,
    summary: (loaded: number, read: number, quarantined: number) =>
      quarantined > 0
        ? `전체 ${read.toLocaleString('ko-KR')}행 중 ${loaded.toLocaleString('ko-KR')}행을 저장하고, ${quarantined.toLocaleString('ko-KR')}행을 따로 모아 뒀어요.`
        : `전체 ${read.toLocaleString('ko-KR')}행을 모두 저장했어요.`,
    skippedDuplicate: '방금 전과 같은 파일과 설정이라 이미 저장된 결과를 그대로 사용해요.',
    partialNote: '일부 오류 행은 따로 모아 두고 나머지를 모두 저장했어요.',
    failedTitle: 'DB 파일을 만들지 못했어요',
    failedBody: '저장 설정이나 오류 행을 확인한 뒤 다시 시도해 주세요.',
    downloadingNotice: 'DB 파일을 내 PC로 내려받는 중이에요…',
    downloadedNotice: (filename: string) => `${withParticle(filename, '을/를')} 다운로드 폴더에 저장했어요.`,
    downloadMissingNotice:
      '서버에 남아 있던 임시 DB 파일이 사라졌어요. [DB 파일로 저장하기]를 다시 눌러 만들어 주세요.',
    downloadRetryNotice: 'DB 파일 내려받기가 끝나지 않았어요. 아래 [DB 파일 다시 저장하기]를 눌러 다시 내려받아 주세요.',
    warningsHeading: '저장 중 확인된 내용',
    redownload: 'DB 파일 다시 저장하기',
    meta: (engineLabel: string, localTime: string, filename: string) =>
      `${engineLabel} · ${localTime} · 파일 이름: ${filename}`,
    tableHeading: '표별 저장 내역',
    tableColumns: ['표 이름', '원본 파일', '읽은 행', '저장한 행', '따로 모은 행', '보호한 열'] as const,
    noMaskedColumns: '없음',
    quarantineHeading: (count: number) => `따로 모은 오류 행 (${count}건)`,
    quarantineColumns: ['표 이름', '원본 줄', '열 이름', '원인', '내용'] as const,
  },
} as const;

export const validationCopy = {
  identifierPatternReason:
    '문자로 시작해 문자·숫자·밑줄(_)만 쓸 수 있어요. 예: customer_id, 고객번호',
  identifierTooLongReason: (byteLength: number, maxBytes: number) =>
    `${byteLength}바이트라 너무 길어요. 최대 ${maxBytes}바이트까지 쓸 수 있어요.`,
  fixIdentifiersFirst:
    'DB 열 이름에 고칠 곳이 있어요. 열 이름 옆에 적힌 이유를 보고 빨간색으로 표시된 열 이름을 먼저 고쳐 주세요.',
} as const;

/**
 * The reason an edited DB name cannot be saved, said next to its input:
 * the broken character rule, or the name length in bytes.
 */
export function targetColumnProblemText(problem: TargetColumnProblem): string {
  if (problem.reason === 'tooLong') {
    return validationCopy.identifierTooLongReason(problem.byteLength, IDENTIFIER_MAX_BYTES);
  }
  return validationCopy.identifierPatternReason;
}

export const piiDialogCopy = {
  title: (count: number) => `개인정보로 보이는 열 ${count}개가 아직 가려지지 않았어요`,
  lead: (count: number) =>
    count === 1
      ? '아래 열은 "그대로"로 되어 있어 원래 값이 DB 파일에 저장돼요.'
      : '아래 열들은 "그대로"로 되어 있어 원래 값이 DB 파일에 저장돼요.',
  tableLine: (tableName: string, columns: readonly string[]) =>
    `${withParticle(tableName, '은/는')} ${columns.join(', ')} 열이에요.`,
  previewLine: (examples: string) => `가리면 ${examples}처럼 바뀌어 저장돼요.`,
  /**
   * Key columns cannot be partly masked, so `[가리고 저장하기]` changes them
   * into codes instead. `columns` are already written as `<file>의 <column>`.
   */
  keyLine: (columns: readonly string[], kinds: ReadonlySet<'primary' | 'link'>) => {
    let reason = '표의 대표 키나 다른 표와 잇는 열이라';
    if (!kinds.has('link')) reason = '표의 대표 키라서';
    else if (!kinds.has('primary')) reason = '다른 표와 잇는 열이라';
    return `${columns.join(', ')} 열은 ${reason} 일부만 가리지 않고 h_a1b2c3d4…처럼 알아볼 수 없게 바꿔 저장해요.`;
  },
  keyColumnName: (tableName: string, column: string) => `${tableName}의 ${column}`,
  /** Texts that carry the values of the columns above change as a whole. */
  textLine: (columns: readonly string[], sources: readonly string[]) =>
    `${columns.join(', ')} 열은 글 속에 ${sources.join(', ')} 열의 값이 들어 있어, 글 전체를 h_a1b2c3d4…처럼 알아볼 수 없게 바꿔 저장해요.`,
  foundOnlyNote:
    '찾아낸 열만 가려요. 메모처럼 자유롭게 쓴 글에 들어 있는 이름은 그대로 남을 수 있어요.',
  noteArchiveTip: '열별 가리기 방식은 표 구조의 "저장할 때"에서 언제든 따로 정할 수 있어요.',
  primaryAction: '가리고 저장하기',
  secondaryAction: '그대로 저장하기',
} as const;

export const evidenceCopy = {
  piiHeading: '개인정보 확인',
  piiNoneInTable: '이 표에서는 개인정보로 보이는 열을 찾지 못했어요.',
  piiInOtherTables: (tables: readonly string[]) =>
    `다른 표(${tables.join(', ')})에 가려지지 않은 개인정보 열이 있어요.`,
  piiReasonLabel: '찾은 이유',
  piiPreviewLabel: '가렸을 때의 모습 (예시)',
  detailsSummary: '자세히 (판단 상세)',
  piiPatternLabel: '값 모양',
  piiRecommendationLabel: '권장 방식',
  piiReasonText: (
    columnName: string,
    typeLabels: string[],
    level: string | null,
  ) => {
    const levelText = level ? ` · 등급: ${levelLabel(level)}` : '';
    return `${columnName} 열 — 유형: ${typeLabels.join(', ')}${levelText}`;
  },
  textReasonText: (columnName: string, sources: readonly string[]) =>
    `${columnName} 열 — 글 속에 ${sources.join(', ')} 열의 값이 들어 있어요.`,
  piiPreviewValue: (policy: MaskingPolicy, maskExample: string, hashExample: string) => {
    if (policy === 'mask') return `가리기 적용 중 — ${maskExample}`;
    if (policy === 'hash') return `알아볼 수 없게 바꾸기 적용 중 — ${hashExample}`;
    return `가리면 ${maskExample} / 바꾸면 ${hashExample}`;
  },
  pkHeading: '대표 키와 검증 근거',
  pkNone: '대표 키로 자동 지정된 열이 없어요.',
  validationPassed: '모의 저장 검사에서 문제가 없었어요.',
  validationIssues: (constraints: number, casts: number) =>
    `모의 저장 검사에서 제약 오류 ${constraints}건, 형식 변환 오류 ${casts}건이 보였어요.`,
  warningsHeading: '함께 참고할 점',
  formatsHeading: '넣을 수 있는 파일',
  formatsNote: 'CSV(.csv), TSV(.tsv), 엑셀(.xlsx) 파일을 넣을 수 있어요. 구형 엑셀(.xls)은 엑셀에서 .xlsx로 다시 저장한 뒤 넣어 주세요.',
} as const;

export const exportCopy = {
  summary: (engine: DbEngine, tableCount: number, unmaskedCount: number) => {
    const engineLabel = engine === 'duckdb' ? 'DuckDB (.duckdb)' : 'SQLite (.sqlite)';
    if (unmaskedCount > 0) {
      return `${engineLabel} · 표 ${tableCount}개 · 가려지지 않은 개인정보 ${unmaskedCount}개`;
    }
    return `${engineLabel} · 표 ${tableCount}개 · 모든 열 확인됨`;
  },
  saveZip: '설계안 ZIP으로 저장하기',
  saveDb: 'DB 파일로 저장하기',
  reanalyze: '표 다시 살펴보기',
  jumpToInvalidColumn: '그 열로 가기',
  staleNotice: '파일 목록이 바뀌어 다시 분석이 필요해요. 분석이 끝난 뒤 저장할 수 있어요.',
  reanalyzingNotice: '바뀐 파일 목록으로 표를 다시 살펴보는 중이에요…',
  pendingMemoryResetNotice:
    '기억한 설정을 지웠어요. 진행 중인 저장·받기가 끝나면 기본 설정을 적용한 뒤 저장할 수 있어요.',
  zipContentsSummary: '설계안 ZIP에 들어가는 파일',
  zipContentsItems: [
    'analysis_report.md — 전체 분석 보고서',
    'ddl.sql — DB 표·인덱스 생성 코드',
    'management_tables.sql — 관리 표 생성 코드',
    'erd.mmd — 표 관계 그림(Mermaid) 코드',
    'load_plan.json — 저장 순서·계획',
    'relations.json — 표 연결 관계 정보',
    'analysis_bundle.json — 재현용 전체 분석 묶음',
  ] as const,
  revalidationFailedNotice: '고친 설정을 다시 확인하다 멈췄어요. [표 다시 살펴보기]를 눌러 다시 확인해 주세요.',
  invalidColumnsNotice: (firstDisplayName: string, count: number, tableCount: number) =>
    tableCount > 1
      ? `${firstDisplayName} 등 ${tableCount}개 표의 DB 열 이름 ${count}곳을 고쳐 주세요.`
      : `${firstDisplayName}의 DB 열 이름 ${count}곳을 고쳐 주세요.`,
  savingDb: 'DB 파일을 만들고 있어요…',
  savedDb: (filename: string) => `${withParticle(filename, '을/를')} 다운로드 폴더에 저장하기 시작했어요.`,
  savedZip: (filename: string) => `설계안 ZIP(${filename})을 다운로드 폴더에 저장하기 시작했어요.`,
  zipMissing: '설계안 ZIP이 서버에 남아 있지 않아요. 표를 고치거나 다시 열어 주세요.',
  zipFailed: '설계안 ZIP을 저장하지 못했어요. 잠시 뒤 다시 시도해 주세요.',
  dbDownloadMissing: 'DB 파일이 서버에 남아 있지 않아요. [DB 파일로 저장하기]를 다시 눌러 주세요.',
  dbDownloadFailed: 'DB 파일을 내려받지 못했어요. 잠시 뒤 다시 시도해 주세요.',
} as const;

export const statusText = {
  idle: 'CSV, TSV, 엑셀(.xlsx) 파일을 넣으면 자동으로 살펴봐요',
  analyzing: (count: number) =>
    count === 1 ? '파일 1개를 분석하고 표 구조를 찾는 중이에요' : `파일 ${count}개를 분석하고 표 관계를 찾는 중이에요`,
  revalidating: '고친 설정에 맞춰 표 구조를 다시 확인하고 있어요',
  savingDb: (engine: DbEngine) =>
    engine === 'duckdb' ? 'DuckDB(.duckdb) 파일을 만들고 있어요' : 'SQLite(.sqlite) 파일을 만들고 있어요',
  ready: (tableCount: number, fkCount: number, elapsedSeconds: number) => {
    const timeText = elapsedSeconds > 0 ? ` (${secondsText(elapsedSeconds * 1000)})` : '';
    return fkCount > 0
      ? `표 ${tableCount}개와 연결 관계 ${fkCount}개를 찾았어요${timeText}`
      : `표 ${tableCount}개를 확인했어요${timeText}`;
  },
  readyUnmaskedWarning: (tableCount: number, unmaskedCount: number) =>
    `표 ${tableCount}개를 확인했어요 · 가려지지 않은 개인정보 열이 ${unmaskedCount}개 있어요`,
  readyArchiveUnmaskedWarning: (tableCount: number, unmaskedCount: number) =>
    `표 ${tableCount}개를 확인했어요 (원본 보관용) · 가려지지 않은 개인정보 열 ${unmaskedCount}개가 그대로 저장돼요`,
  invalidColumnNames: (firstDisplayName: string, count: number) =>
    `${firstDisplayName}의 DB 열 이름 ${count}곳을 규칙에 맞게 고쳐 주세요`,
  revalidationFailed: '고친 설정을 다시 확인하지 못했어요. [표 다시 살펴보기]를 눌러 주세요',
  stale: '파일 목록이 바뀌었어요. 다시 살펴본 뒤 저장해 주세요',
  saved: (filename: string, loadedRows: number) =>
    `${withParticle(filename, '을/를')} 만들었어요 (총 ${loadedRows.toLocaleString('ko-KR')}행 저장됨)`,
  savedWithUnmasked: (filename: string, loadedRows: number, unmaskedCount: number) =>
    `${withParticle(filename, '을/를')} 만들었어요 (총 ${loadedRows.toLocaleString('ko-KR')}행 저장, 개인정보 ${unmaskedCount}열 미보호)`,
  error: '작업을 마치지 못했어요. 화면의 안내를 확인해 주세요',
} as const;

/** A spreadsheet writes every line with the same number of cells, so saving again hides the bad line. */
const RESAVE_CAUTION = '엑셀에서 열어 그대로 다시 저장하면 어긋난 자리를 찾을 수 없게 돼요.';

export const databaseErrorCopy = {
  emptyFile: (name: string) => ({
    what: `${withParticle(name, '이/가')} 비어 있어요`,
    why: '크기가 0바이트인 빈 파일에서는 표를 읽을 수 없어요.',
    how: '내용이 들어 있는 파일로 다시 넣어 주세요.',
  }),
  noDataRows: (name: string) => ({
    what: `${name} 파일에 데이터 행이 없어요`,
    why: '첫 줄의 열 이름만 들어 있고 실제 데이터 줄이 비어 있어 DB로 만들 수 없어요.',
    how: '데이터 행을 채운 뒤 다시 넣거나, 다른 파일만 남겨 진행해 주세요.',
  }),
  csvQuoteOpen: (name: string, line: string) => ({
    what: `${name} 파일의 ${line}번째 줄에서 연 따옴표가 제자리에서 닫히지 않았어요`,
    why: '그 뒤의 줄까지 한 칸으로 읽혀서, 어디까지가 한 행인지 알 수 없어요.',
    how: `메모장 같은 글 편집기로 열어 그 줄의 따옴표를 고친 뒤 다시 넣어 주세요. ${RESAVE_CAUTION}`,
  }),
  csvCellsDiffer: (name: string, counts: string, checks: string) => ({
    what: `${name} 파일은 줄의 칸 수가 서로 맞지 않아요`,
    why: `${counts} 값이 어느 열의 것인지 알 수 없어요.`,
    how: `메모장 같은 글 편집기로 열어 ${checks} 확인해 주세요. ${RESAVE_CAUTION}`,
  }),
  noTablesFound: {
    what: '읽을 수 있는 표를 찾지 못했어요',
    why: '파일에 표 머리글과 행이 들어 있지 않을 수 있어요.',
    how: '첫 줄에 열 이름이 있는 CSV·TSV·엑셀(.xlsx) 파일인지 확인해 주세요.',
  },
  historyNotSaved: {
    what: '이 PC에 기록을 남기지 못했어요',
    why: '파일 이력 폴더를 읽거나 쓸 수 없어요. 이 화면에서 이 PC에 파일을 남기는 기능이 꺼진 모드일 수도 있어요.',
    how: '이번 화면에서는 그대로 살펴보고 저장할 수 있어요. 새로고침하면 넣은 파일 목록이 사라지니 필요하면 지금 저장해 주세요.',
  },
  historySaveFailed: (names: readonly string[]) => ({
    what:
      names.length === 1
        ? `${names[0]} 파일은 이 PC 이력에 남기지 못했어요`
        : `파일 ${names.length}개는 이 PC 이력에 남기지 못했어요`,
    why: '이 PC에 기록을 남기는 중에 문제가 생겼어요.',
    how: '화면의 파일로는 계속 쓸 수 있어요.',
  }),
  historyFilesUnreadable: (names: readonly string[]) => ({
    what:
      names.length === 1
        ? `${names[0]} 파일을 이 PC에서 불러오지 못했어요`
        : `이 PC에 남긴 파일 ${names.length}개를 불러오지 못했어요`,
    why: '이 PC 파일 이력에 있던 원본을 찾을 수 없어요. 목록이 바뀌었거나 저장된 파일이 지워졌을 수 있어요.',
    how: '아래 파일을 목록에서 빼고 다시 넣어 주세요. 다시 넣으면 이번 내용으로 새 기록을 남겨요.',
  }),
  historyVersionTooLarge: (names: readonly string[], sizeText: string, limitText: string) => {
    const what =
      names.length === 1
        ? `${names[0]} 파일의 저장된 버전이 너무 커서 불러오지 못했어요`
        : `이 PC에 남긴 파일 ${names.length}개의 저장된 버전이 너무 커서 불러오지 못했어요`;
    const why =
      names.length === 1
        ? `그 버전의 크기가 ${sizeText}로, 한 번에 살펴볼 수 있는 ${limitText} 한도를 넘어요.`
        : `그중 가장 큰 버전이 ${sizeText}로, 한 번에 살펴볼 수 있는 ${limitText} 한도를 넘어요.`;
    return { what, why, how: '더 작은 버전을 고르거나, 파일을 나눠 다시 넣어 주세요.' };
  },
  historyNothingToSend: {
    what: '보낼 수 있는 파일이 없어요',
    why: '화면에 남은 파일이 이 PC 파일 이력에만 있고, 그 원본을 이 화면에서 읽을 수 없어요.',
    how: '파일을 다시 넣어 주세요. 다시 넣으면 이번 내용으로 새 기록을 남기고 바로 살펴봐요.',
  },
  loadFailed: {
    what: 'DB 파일을 만들다 멈췄어요',
    why: '오류 행이 있거나, 표 사이의 연결 조건에 맞지 않는 값이 들어 있을 수 있어요.',
    how: '오류 행 처리 방식을 확인하거나, 표 구조를 다시 살펴본 뒤 저장해 주세요.',
  },
} as const;

/**
 * Formats backend warnings for end users: replaces internal `table_N` tokens
 * with file `displayName` and unifies masking-key wording to `비밀 키`.
 */
export function formatDatabaseWarning(
  raw: string,
  displayNameMap?: ReadonlyMap<string, string>,
): string {
  let text = raw
    .replace(/가리기\s*비밀\s*키/g, '비밀 키')
    .replace(/(?:마스킹|가리기)\s*키/g, '비밀 키')
    .replace(/`autoetl key export <파일>`로 백업해 두세요\.?/g, `[${maskingKeyCopy.backupButton}]를 눌러 백업해 두세요.`);

  if (displayNameMap && displayNameMap.size > 0) {
    text = text.replace(/'([^']+)'(?=\.)|\b(table_\d+)\b/g, (match, quoted?: string, bare?: string) => {
      const key = quoted ?? bare ?? '';
      const mapped = displayNameMap.get(key);
      if (!mapped) return match;
      return quoted !== undefined ? `'${mapped}'` : mapped;
    });
  }
  return text
    .replace(
      /^가린 값이 글 속에 든 열도 해시로 저장합니다\. '([^']+)'\.'([^']+)'$/,
      (_match, table: string, column: string) =>
        `${table}의 ${column} 열은 글 속에 가린 열의 값이 들어 있어, 글 전체를 알아볼 수 없게 바꿔 저장해요.`,
    )
    .replace(
      /^연결된 키에 해시 정책을 적용합니다\. '([^']+)'\.'([^']+)'$/,
      (_match, table: string, column: string) =>
        `${table}의 ${column} 열은 이어진 표의 열과 값이 계속 맞도록, 그 열처럼 알아볼 수 없게 바꿔 저장해요.`,
    )
    .replace(
      /^키 열 가리기 미적용 '([^']+)'\.'([^']+)'\. 키를 가리려면 hash 정책을 지정해 주세요\.$/,
      (_match, table: string, column: string) =>
        `${table}의 ${column} 열은 표의 대표 키이거나 다른 표와 잇는 열이라 일부만 가릴 수 없어서, 원래 값 그대로 저장해요. 가리려면 "${maskingCopy.hash.label}"를 골라 주세요.`,
    );
}

/** The analysis's fixed sentences about a table's key column, in plain words. */
const plainKeyReasons: Readonly<Record<string, string>> = {
  '전수 유일성 100% · 결측 0건': '모든 행의 값이 서로 다르고 빈 칸이 없음',
  '연속 수치·장문 텍스트 포함으로 감점': '소수나 긴 글이 들어 있어 행을 구분하기에 덜 알맞음',
  '식별자 명명 신호 일치': '열 이름이 번호나 코드를 뜻함',
  '상세(약한 개체) 테이블의 FK + 순번 복합 키': '이어진 표의 번호와 순번을 함께 써서 행을 구분함',
  '연결(매핑/상세) 테이블의 복합 FK 키': '이어진 표들의 번호를 함께 써서 행을 구분함',
  '유일성 100%·결측 0건을 만족하는 후보 키가 없어 서로게이트 키(IDENTITY) 추가를 권장':
    '값이 모두 다르고 빈 칸도 없는 열이 없어서 일련번호 열을 새로 만들어요',
  '유일 칼럼이 있으나 장문 텍스트·실수 등 불안정 유형이라 서로게이트 키 추가를 권장':
    '값이 모두 다른 열이 있지만 긴 글이나 소수라서 일련번호 열을 새로 만들어요',
};

/**
 * Translates internal analysis jargon (`FK 탐색은 생략되었다`, `외래 키`, `결측`, etc.)
 * into plain Korean for main UI surfaces while preserving table filenames.
 */
export function formatPlainDatabaseNote(
  raw: string,
  displayNameMap?: ReadonlyMap<string, string>,
): string {
  const keyReason = Object.hasOwn(plainKeyReasons, raw) ? plainKeyReasons[raw] : undefined;
  if (keyReason !== undefined) return keyReason;
  return formatDatabaseWarning(raw, displayNameMap)
    .replace(/^타 테이블 (\d+)곳에서 외래 키로 참조됨$/, '다른 표 $1곳이 이 열로 이어짐')
    .replace(/^(\d+)칼럼 복합 키$/, '열 $1개를 함께 써서 행을 구분함')
    .replace(/^안정적인 키 유형\([^)]*\)$/, '값의 모양이 행을 구분하기에 알맞음')
    .replace(/(?:단일 테이블 입력이라 테이블 간 )?FK\s*탐색[은이]\s*생략되었다\.?/g, '표가 1개뿐이라 다른 표와의 연결은 찾지 않았어요.')
    .replace(/외래\s*키/g, '연결 열')
    .replace(/단일\s*칼럼\s*키/g, '한 열이 행을 구분함')
    .replace(/결측\s*없음/g, '빈 칸 없음')
    .replaceAll('결측', '빈 칸')
    .replaceAll('structured_string', '구조화된 코드 문자열')
    .replaceAll('해시화', '알아볼 수 없게 바꾸기')
    .replace(/PII\s*권한\s*분리/g, '개인정보 보호 분리')
    .replace(/\bPII\b/g, '개인정보');
}

export function cardinalityLabel(raw: string): string {
  switch (raw) {
    case '1:1':
      return '한 행씩 연결(1:1)';
    case '1:N':
      return '한 행이 여러 행에 연결(1:N)';
    case 'N:1':
      return '여러 행이 한 행에 연결(N:1)';
    case 'N:M':
      return '여러 행끼리 연결(N:M)';
    default:
      return raw || '연결';
  }
}

export function levelLabel(level: string): string {
  switch (level) {
    case 'L3':
      return '고위험 식별정보';
    case 'L2':
      return '개인정보';
    case 'L1':
      return '민감 참고정보';
    default:
      return level;
  }
}

export function physicalTypeLabel(physical: string, semantic: string): string {
  if (semantic === 'identifier' || semantic === 'code_identifier') return '식별 코드';
  if (semantic === 'email') return '이메일';
  if (semantic === 'phone') return '전화번호';
  if (semantic === 'temporal') return '날짜·시간';
  if (semantic === 'continuous_numeric') return '숫자·금액';
  if (semantic === 'discrete_numeric' || physical === 'integer') return '정수';
  if (physical === 'decimal' || physical === 'float') return '소수';
  if (physical === 'boolean') return '참/거짓';
  if (physical === 'date') return '날짜';
  if (physical === 'timestamp' || physical === 'timestamptz') return '날짜·시간';
  return '문자';
}
