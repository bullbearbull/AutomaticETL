/** Text of the demo site's install page (install.html). 해요체, as in copy/common.ts. */
export const installCopy = {
  documentTitle: 'AutoETL 설치하기',
  backToDemo: '체험판에서 써 보기',
  title: '내 PC에 AutoETL 설치하기',
  lead: '설치판은 체험판과 같은 화면에서 한글(HWP·HWPX) 파일까지 읽어요. 파일은 내 PC 밖으로 나가지 않아요.',

  installers: {
    heading: '설치 파일',
    coming:
      '맥(dmg)·윈도우(exe) 설치 파일은 준비 중이에요. 나오면 여기서 바로 받을 수 있어요. 그전에는 아래 방법으로 설치해 주세요.',
    download: { mac: '맥용 설치 파일 받기', windows: '윈도우용 설치 파일 받기' },
    checksum: '받은 파일이 맞는지 확인하는 SHA-256 값은 GitHub Releases에 함께 올려 둬요.',
  },

  now: {
    heading: '지금 설치하는 방법',
    needs: 'Python 3.10 이상이 있는 컴퓨터(윈도우·맥·리눅스)에서 터미널에 아래 명령을 차례로 입력해요.',
    install: '설치',
    open: '화면 열기',
    openNote: '브라우저가 저절로 열려요. 체험판과 같은 새 화면은 열린 주소 뒤에 next/를 붙이면 나와요 (예: http://127.0.0.1:8765/next/).',
    copy: '명령 복사하기',
    copied: '복사했어요',
    copyFailed: '복사가 막혔어요. 명령을 직접 골라 복사해 주세요.',
  },

  compare: {
    heading: '체험판과 설치판',
    caption: '체험판과 설치판에서 되는 일',
    columns: ['', '체험판', '설치판'],
    rows: [
      ['설치', '필요 없어요', '필요해요'],
      ['한글(HWP·HWPX) 파일', '못 읽어요', '읽어요'],
      ['스캔 쪽 글자 읽기(OCR)', '읽어요 (처음 한 번 모델을 내려받아요)', '켜서 쓸 수 있어요'],
      ['차트·그림 해석(VLM)', '없어요', '켜서 쓸 수 있어요'],
      ['명령줄·폴더 통째 처리', '없어요', '있어요'],
      ['파일이 밖으로 나가는지', '안 나가요 (브라우저 안)', '안 나가요 (내 PC 안)'],
    ],
  },

  tryFirst: {
    heading: '설치 전에 먼저 써 보기',
    text: '체험판은 설치 없이 이 사이트에서 바로 써 볼 수 있어요.',
    link: '체험판 열기',
  },

  more: {
    releases: '새 버전과 바뀐 점 (GitHub Releases)',
    source: '소스 코드 (GitHub)',
    newWindow: '(새 창)',
  },
} as const;
