/** Text for the folder tab ("내 자료"). 해요체, plain language. */
import { sampleCopy, tabLabels } from '../../copy/common.ts';
import { withParticle, type ParticlePair } from '../../lib/korean.ts';

/** A file's name in quotes with the particle that fits it. */
function named(path: string, particles: ParticlePair): string {
  return withParticle(`"${path}"`, particles);
}

export const folderCopy = {
  title: '내 자료',
  lead: '이 폴더에 파일을 넣어 두면 표는 DB에, 문서는 검색용 색인에 저절로 정리해요. 원본 파일은 옮기거나 고치지 않아요.',
  loading: '자료 폴더를 확인하는 중이에요',
  folderHeading: '자료 폴더',
  open: '폴더 열기',
  change: '다른 폴더 쓰기',
  retryLoading: '다시 불러오기',
  empty: {
    title: '아직 넣은 자료가 없어요',
    body: '[폴더 열기]를 누르고 그 안에 엑셀, CSV, PDF, 워드, 한글 파일을 넣어 보세요. 몇 초 뒤에 여기에 나와요.',
    sample: `넣을 파일이 없으면 '${tabLabels.extract}' 탭의 [${sampleCopy.button}]로 먼저 써 볼 수 있어요.`,
  },
  picker: {
    label: '쓸 폴더의 전체 경로',
    hint: '파일 탐색기나 Finder에서 폴더의 경로를 복사해 붙여 넣어 주세요. 지금까지 정리한 것은 지우지 않아요. 이 폴더로 돌아오면 다시 나와요.',
    use: '이 폴더 쓰기',
    useDefault: '기본 폴더로 돌아가기',
  },
  refused: {
    what: '그대로 하지 못했어요',
    how: '내용을 확인하고 다시 해 주세요.',
  },
} as const;

export const folderStatusCopy = {
  starting: '자료 폴더를 처음 살피는 중이에요',
  ready: '새 파일이 들어오는지 살피고 있어요',
  reading: (path: string, number: number, total: number) =>
    total > 1
      ? `${named(path, '을/를')} 정리하는 중이에요 · 파일 ${total}개 중 ${number}번째`
      : `${named(path, '을/를')} 정리하는 중이에요`,
  askedWhileReading: (path: string) => `${named(path, '을/를')} 다 읽으면 바로 할게요`,
  changing: (count: number) => `파일 ${count}개가 다 복사되기를 기다리고 있어요`,
  busy: '다른 창이나 프로그램이 이 폴더를 정리하고 있어요',
  missing: '자료 폴더를 찾을 수 없어요. 외장 디스크라면 연결해 주세요. 앞서 정리한 것은 그대로 있어요.',
  stopped: '자료 폴더를 살피지 못하고 있어요',
} as const;

export const sectionCopy = {
  questions: '확인할 것',
  tables: '표',
  documents: '문서',
  notLoaded: '넣지 못함',
  waiting: '잠시 뒤에 다시 넣을 파일',
  copies: '내용이 같아 한 번만 넣은 파일',
  kept: '폴더에는 없지만 그대로 둔 파일',
  answers: '열이 같은 표에 정해 둔 답',
  places: '정리한 것을 두는 자리',
} as const;

export const questionCopy = {
  join: {
    title: (count: number) => `열이 같은 표 ${count}개를 한 표로 이을까요?`,
    hint: '이으면 어느 파일의 행인지 알려 주는 "원본_파일" 열이 붙어요. 열이 같은 파일을 나중에 넣어도 이 답대로 해요.',
    name: '이은 표의 이름',
  },
  form: {
    title: (path: string) => `${named(path, '은/는')} 표로 보기 어려워요. 어떻게 할까요?`,
    sheet: (name: string) => `시트 "${name}"`,
    hint: '문서로 검색하면 이름이나 전화번호도 가리지 않고 그대로 색인에 들어가요.',
  },
  gone: {
    title: (count: number) => `폴더에서 없어진 파일 ${count}개를 DB와 검색에서도 뺄까요?`,
    hint: '그대로 두면 정리한 내용은 남지만, 새로 고칠 수는 없어요.',
  },
  mask: {
    title: (column: string) => `"${column}" 열에 개인정보가 들어 있을 수 있어요. 가릴까요?`,
    hint: '가리면 값을 알아볼 수 없게 바꿔 다시 넣어요. 원본 파일은 그대로예요.',
  },
  more: (count: number) => `${count}개 더 보기`,
  suggested: (choice: string) => `${choice}(추천)`,
} as const;

export const labelCopy = {
  title: (count: number) => `문서 ${count}개의 종류와 날짜를 확인해 주세요`,
  hint: '이 컴퓨터의 AI가 추천한 것을 골라 두었어요. 다르면 바꿔 주세요. 확인하기 전에는 쓰지 않아요.',
  hintUnsure: '이 컴퓨터의 AI가 정하지 못했어요. 골라 주세요. 고르지 않은 것은 그대로 남아요.',
  more: (count: number) => `더 보기(남은 문서 ${count}개)`,
  use: (count: number) => (count > 0 ? `문서 ${count}개 확인하기` : '고른 것 확인하기'),
  type: '종류',
  date: '날짜',
  typeOf: (name: string) => `${name} 종류`,
  dateOf: (name: string) => `${name} 날짜`,
  choose: '골라 주세요',
  byAi: 'AI가 붙임',
  suggestedByAi: 'AI 추천',
  columns: (names: string) => `열 이름: ${names}`,
  hiddenByAi: (columns: string) => `AI가 이름을 읽고 더 가린 열: ${columns}`,
  hiddenByUser: (columns: string) => `직접 정해 더 가린 열: ${columns}`,
  moreColumns: (shown: string, more: number) => `${shown} 외 ${more}개`,
  fix: '고치기',
  fixOf: (name: string) => `${name} 고치기`,
  save: '저장하기',
  cancel: '취소',
  noType: '정하지 않음',
  tableName: '표를 부를 이름',
  columnName: (column: string) => `${column} 열을 부를 이름`,
  hide: (column: string) => `${column} 열 가리기`,
  documentHint: '고친 종류는 이름과 첫 줄이 비슷한 문서에도 먼저 써요.',
  tableHint: 'DB의 표 이름과 열 이름은 바뀌지 않아요. 고친 열 이름은 제목이 같은 다른 표의 열에도 써요.',
} as const;

export const aiCopy = {
  heading: '이 컴퓨터의 AI',
  lead: '문서의 종류와 날짜를 정하고, CUST_NM 같은 이름을 읽기 쉽게 풀어 줘요. 자료를 인터넷으로 보내지 않아요.',
  found: (server: string) => `켜져 있는 ${withParticle(server, '을/를')} 찾았어요. 쓸까요?`,
  looking: '켜져 있는 AI를 찾는 중이에요',
  none: '켜져 있는 AI를 찾지 못했어요. 없어도 폴더 정리는 그대로 돼요.',
  advice: (model: string) => `이 컴퓨터의 메모리에는 ${withParticle(model, '이/가')} 맞아요. Ollama에 받아 두면 여기에 나와요.`,
  cloud: (count: number) => `인터넷의 서버에서 도는 모델 ${count}개는 빼고 보여 줘요.`,
  model: '쓸 모델',
  sized: (model: string, size: string) => `${model} (${size})`,
  full: '문서의 종류와 날짜, 표와 열의 이름까지 붙여요. 둘로 갈리는 것만 물어봐요.',
  small: '문서의 종류와 날짜를 추천하기만 해요. 확인한 것만 써요.',
  use: '이 AI 쓰기',
  skip: '쓰지 않기',
  again: '다시 찾기',
  otherAddress: '다른 주소에 켜 두었다면',
  address: 'AI 서버의 주소',
  addressHint: 'http://127.0.0.1:11434처럼 이 컴퓨터의 주소만 쓸 수 있어요.',
  find: '이 주소에서 찾기',
  off: '쓰지 않고 있어요. 폴더 정리는 그대로 돼요.',
  turnOn: 'AI 고르기',
  ready: '새 자료가 들어오면 이름표를 붙여요',
  asking: (about: string, number: number, total: number) =>
    `"${about}"에 이름표를 붙이는 중이에요 · ${total}개 중 ${number}번째`,
  stopped: '이름표를 붙이지 못하고 있어요',
  change: '다른 모델 쓰기',
  stop: '그만 쓰기',
  retry: '다시 하기',
  // 내려받아 쓰는 AI
  download: '이 컴퓨터의 AI 받기',
  downloadLead: '내려받아서 이 프로그램이 직접 켜요. 물어볼 것이 있을 때만 켜고, 다 물으면 꺼요.',
  downloadModel: '받을 모델',
  get: (size: string) => `이 컴퓨터의 AI 받기 (${size})`,
  useDownloaded: '받아 둔 AI 쓰기',
  sizeToGet: (size: string) => `${size} 받기`,
  isHere: '받아 둠',
  fits: '추천',
  getting: (done: string, total: string, percent: number) => `AI를 받는 중이에요 · ${total} 중 ${done} (${percent}%)`,
  gettingLabel: 'AI를 받은 정도',
  gettingHint: '창을 닫아도 프로그램이 켜져 있으면 계속 받아요. 프로그램을 끄면 다음에 이어서 받아요.',
  stopGetting: '그만 받기',
  spare: (size: string) => `내려받아 두고 쓰지 않는 AI 파일이 ${size} 있어요.`,
  remove: '쓰지 않는 파일 지우기',
} as const;

/** Button text by the answer's value; an answer added later keeps the server's label. */
export const choiceLabels: Readonly<Record<string, string>> = {
  together: '한 표로 잇기',
  apart: '따로 두기',
  table: '표로 넣기',
  document: '문서로 검색하기',
  leave: '넣지 않기',
  remove: 'DB와 검색에서 빼기',
  keep: '그대로 두기',
  hide: '가리기',
  show: '그대로 두기',
};

export const listCopy = {
  rows: (count: number) => `${count.toLocaleString('ko-KR')}행`,
  held: (count: number) => `형식이 달라 따로 적어 둔 행 ${count.toLocaleString('ko-KR')}개`,
  masked: (columns: string) => `가린 열: ${columns}`,
  moreFiles: (first: string, more: number) => `${first} 외 ${more}개`,
  retry: '다시 하기',
  retryLabel: (path: string) => `${path} 다시 하기`,
  retryAll: '모두 다시 하기',
  copyOf: (path: string) => `${named(path, '과/와')} 내용이 같아요`,
  remove: '빼기',
  removeLabel: (path: string) => `${path} 빼기`,
  joined: '한 표로 이었어요',
  apart: '따로 뒀어요',
  changeLabel: (tables: string, choice: string) => `${tables} ${choice}`,
} as const;

export const placesCopy = {
  data: '표 DB',
  documents: '문서 색인',
  rebuild: 'DB와 색인 새로 만들기',
  rebuildTitle: 'DB와 색인을 지우고 새로 만들까요?',
  rebuildBody:
    '폴더에 있는 파일을 처음부터 다시 정리해요. 폴더에서 이미 지운 파일의 내용은 되살릴 수 없어요. 원본 파일과 정해 둔 답은 그대로 있어요.',
} as const;
