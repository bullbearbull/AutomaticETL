# automatics

문서와 엑셀 자료를 내 컴퓨터 안에서 DB로 옮기는 [AutoETL](https://github.com/bullbearbull/AutomaticETL)의 npm판입니다. 파이썬을 따로 설치하지 않아도 됩니다.

```bash
npx automatics
```

브라우저에 화면이 열립니다. 끝낼 때는 터미널에서 Ctrl+C를 누릅니다.

자주 쓴다면 설치해 두고 명령으로도 쓸 수 있습니다.

```bash
npm install -g automatics
automatics                               # 화면 열기
automatics load 매출.xlsx --db 매출.sqlite   # 표를 DB에 저장
automatics --help                        # 다른 명령
```

`autoetl`이라는 이름으로도 같은 명령이 설치됩니다.

## 쓸 수 있는 컴퓨터

- Windows x64
- macOS Apple Silicon, Intel
- Linux x64, arm64 (glibc 2.28 이상. Alpine은 안 됨)

Node.js 18 이상이 필요합니다.

## PyPI판과 다른 점

npm판에는 파이썬 패키지를 더할 수 없습니다. 아래 기능이 필요하면 PyPI판(`pip install automaticetl`)을 쓰세요.

- PostgreSQL에 바로 저장하기 (SQLite와 DuckDB는 됩니다)
- ONNX 모델로 스캔 문서의 레이아웃 찾기와 검색 결과 다시 정렬하기

설정과 파일 기록은 PyPI판과 같은 폴더를 씁니다.

## In English

AutoETL turns documents (PDF, HWP, Word, PowerPoint) and spreadsheets into databases, on your own computer. `npx automatics` opens the web screen (in Korean); no Python is needed. See the [English README](https://github.com/bullbearbull/AutomaticETL/blob/main/README.en.md).

## 라이선스

Apache-2.0. 함께 든 파이썬과 라이브러리의 라이선스는 `@automatics/…` 묶음의 `python-licenses/`와 `python/` 안에 있습니다.
