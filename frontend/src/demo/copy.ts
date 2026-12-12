/** Text only the demo page shows. 해요체, as in copy/common.ts. */
export const demoCopy = {
  regionLabel: '체험판 안내',
  badge: '체험판',
  lead: '설치 없이 브라우저에서 써 보는 체험판이에요. 넣은 파일은 이 브라우저 안에서만 처리하고 어디에도 보내지 않아요.',
  limits: '한글(HWP·HWPX) 파일은 설치판에서만 읽을 수 있어요. 새로고침하거나 창을 닫으면 결과가 사라져요.',
  install: '내 PC에 설치하기',

  loading: {
    start: '엔진을 불러오는 중이에요 · 처음 한 번 30MB쯤 내려받아요',
    runtime: '엔진을 불러오는 중이에요 · 처음 한 번 30MB쯤 내려받아요',
    packages: '엔진에 필요한 부품을 불러오는 중이에요',
    engine: '엔진을 켜는 중이에요',
  },
  ready: '엔진이 준비됐어요',
  failed: '엔진을 불러오지 못했어요. 인터넷 연결을 확인하고 새로고침해 주세요.',
  reload: '새로고침',

  sampleButton: {
    extract: '예시 PDF 넣기',
    scan: '예시 스캔 PDF 넣기',
    database: '예시 CSV 3개 넣기',
    search: '예시 문서 3개 넣기',
  },
  sampleNoInput: '지금 화면에는 파일을 넣을 곳이 없어요. 처음 화면으로 돌아간 뒤 다시 눌러 주세요.',
  sampleFailed: '예시 파일을 불러오지 못했어요. 새로고침한 뒤 다시 해 주세요.',

  /** The detail behind the screen's "이 파일을 읽지 못했어요" for HWP and HWPX. */
  hwpUnsupported:
    '체험판은 브라우저 안에서 돌아서 한글(HWP·HWPX) 파일을 읽지 못해요. 내 PC에 설치한 AutoETL에서는 읽을 수 있어요. 설치 방법은 맨 위 "내 PC에 설치하기"에 있어요.',
  /** Reading text on scanned pages in this browser (src/demo/ocr/). */
  ocr: {
    preparing: (megabytes: number | null) =>
      megabytes === null
        ? '스캔 쪽 글자를 읽을 준비를 하는 중이에요'
        : `스캔 쪽 글자를 읽을 준비를 하는 중이에요 · 처음 한 번 ${megabytes}MB쯤 내려받아요`,
    reading: (done: number, total: number, backend: string) =>
      `스캔 쪽 글자를 읽는 중이에요 · ${done}/${total} · ${backend}`,
    backend: { webgpu: '그래픽 칩(WebGPU)', cpu: 'CPU' },
    failed: '스캔 쪽 글자를 읽지 못해 글자 없이 보여 드려요. 새로고침한 뒤 다시 해 보세요.',
    tooMany: (read: number, left: number) =>
      `체험판은 스캔한 곳을 앞에서부터 ${read}곳까지만 읽어요. 나머지 ${left}곳은 글자 없이 보여 드려요.`,
    unread: (count: number) => `스캔한 곳 중 ${count}곳은 체험판에서 그림을 열지 못해 글자 없이 보여 드려요.`,
  },

  engineUnavailable: (detail: string) => `체험판 엔진이 답하지 못했어요: ${detail}`,
  manifestFailed: (status: number) => `엔진 파일 목록을 받지 못했어요 (HTTP ${status})`,
} as const;
