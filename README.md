<div align="center">

# AutoETL

**문서·엑셀 자료를 DB로 옮기는 로컬 ETL 도구**

PDF·한글·오피스 문서에서 글과 표를 뽑고, 여러 엑셀·CSV로 DB를 설계·적재하고, VectorDB 없이 원문을 찾습니다.<br>
기본은 내 PC 안에서만 돌고, 문서를 읽을 때는 스캔·차트처럼 코드로 읽을 수 없는 영역만 고른 AI 모델에 맡깁니다.

[![CI](https://github.com/bullbearbull/AutomaticETL/actions/workflows/ci.yml/badge.svg)](https://github.com/bullbearbull/AutomaticETL/actions/workflows/ci.yml)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
![License](https://img.shields.io/badge/license-Apache--2.0-green)
![Version](https://img.shields.io/badge/version-0.4.0-orange)

[![Quality Gate Status](https://sonarcloud.io/api/project_badges/measure?project=bullbearbull_AutomaticETL&metric=alert_status)](https://sonarcloud.io/summary/new_code?id=bullbearbull_AutomaticETL)
[![Reliability Rating](https://sonarcloud.io/api/project_badges/measure?project=bullbearbull_AutomaticETL&metric=reliability_rating)](https://sonarcloud.io/summary/new_code?id=bullbearbull_AutomaticETL)
[![Security Rating](https://sonarcloud.io/api/project_badges/measure?project=bullbearbull_AutomaticETL&metric=security_rating)](https://sonarcloud.io/summary/new_code?id=bullbearbull_AutomaticETL)
[![Maintainability Rating](https://sonarcloud.io/api/project_badges/measure?project=bullbearbull_AutomaticETL&metric=sqale_rating)](https://sonarcloud.io/summary/new_code?id=bullbearbull_AutomaticETL)
[![Bugs](https://sonarcloud.io/api/project_badges/measure?project=bullbearbull_AutomaticETL&metric=bugs)](https://sonarcloud.io/summary/new_code?id=bullbearbull_AutomaticETL)
[![Vulnerabilities](https://sonarcloud.io/api/project_badges/measure?project=bullbearbull_AutomaticETL&metric=vulnerabilities)](https://sonarcloud.io/summary/new_code?id=bullbearbull_AutomaticETL)
[![Code Smells](https://sonarcloud.io/api/project_badges/measure?project=bullbearbull_AutomaticETL&metric=code_smells)](https://sonarcloud.io/summary/new_code?id=bullbearbull_AutomaticETL)
[![Duplicated Lines (%)](https://sonarcloud.io/api/project_badges/measure?project=bullbearbull_AutomaticETL&metric=duplicated_lines_density)](https://sonarcloud.io/summary/new_code?id=bullbearbull_AutomaticETL)
[![Coverage](https://sonarcloud.io/api/project_badges/measure?project=bullbearbull_AutomaticETL&metric=coverage)](https://sonarcloud.io/summary/new_code?id=bullbearbull_AutomaticETL)

[English](https://github.com/bullbearbull/AutomaticETL/blob/main/README.en.md) · [빠른 시작](#빠른-시작) · [사용법](#사용법) · [파서 상세 문서](https://github.com/bullbearbull/AutomaticETL/blob/main/src/autoetl/parser/README.md) · [변경 이력](https://github.com/bullbearbull/AutomaticETL/blob/main/CHANGELOG.md)

<img src="https://raw.githubusercontent.com/bullbearbull/AutomaticETL/main/assets/usage.gif" alt="웹 화면에서 예제 표 세 개를 넣고, 개인정보로 보이는 열과 표 연결을 확인한 뒤, 개인정보를 가려 DB 파일로 저장하는 다섯 장면." width="880">

<sub>표 파일을 넣고, 찾아 준 내용을 확인하고, 저장하면 끝입니다. 파일이 없어도 <b>예제로 해보기</b>를 누르면 지어낸 자료로 바로 해 볼 수 있습니다.</sub>

</div>

## 한눈에 보기

로컬에서 바로 돌리는 문서 파서 겸 ETL 도구입니다.  
PDF, Office 문서, 한글(HWP/HWPX) 파일에서 코드로 읽을 수 있는 본문·표는 결정론 파서로 즉시 뽑아내고, 스캔 페이지·차트·도식·수식처럼 시각 이해가 필요한 영역만 잘라서 AI 모델(ONNX 레이아웃 탐지 + OCR/VLM)에 넘깁니다.

| 기능 | 넣는 것 | 얻는 것 |
| --- | --- | --- |
| **문서 글·표 추출**<br>`parse` | PDF · 한글(HWP·HWPX) · 워드 · 파워포인트 · 엑셀 | 본문 Markdown, 표별 CSV, 표마다 시트 하나인 엑셀 파일, RAG 청크, 처리 리포트 |
| **엑셀·CSV로 DB 만들기**<br>`analyze` · `load` | CSV · TSV · 엑셀 여러 개 | 열 성격·표 연결(PK·FK), PostgreSQL DDL·ERD·적재 계획, SQLite·DuckDB·PostgreSQL 적재 |
| **문서 내용 검색**<br>`index` · `query` | 문서 여러 개나 폴더 | 근거가 붙은 원문 섹션 전체, 문서 속 표 SQL 조회 |
| **자료 폴더 정리**<br>`ui` · `folder` | 표와 문서를 섞어 넣은 폴더 하나 | 표는 SQLite DB에, 문서는 검색용 색인에. 화면을 켜 두면 새 파일과 바뀐 파일을 저절로 넣음 |
| **에이전트 연결**<br>`agent` · `mcp` | 위에서 정리한 자료 폴더 | Claude Code, Codex, Hermes 같은 에이전트가 표에 SQL로 묻고, 허락하면 문서도 찾아 읽음. 읽기만 하고 개인정보는 가려서 보여 줌 |

네 기능 모두 AI 모델 없이 돌아갑니다. 스캔·차트 해석(OCR·VLM)과 검색 결과 재정렬(CPU 리랭커)은 필요할 때만 켭니다.

<details>
<summary><b>지금 상태와 기능 자세히</b> (<code>v0.4.0</code>)</summary>

> 현재 버전: **`v0.4.0`**. [npm](https://www.npmjs.com/package/automatics)이나 [PyPI](https://pypi.org/project/automaticetl/)에서 설치합니다.
> - **문서 파서 (`parse`, `ui`, `doctor`)**: 8개 포맷 파싱, RAG 청킹, 폴더 일괄 처리, 로컬 웹 UI, 선택 레이아웃·OCR/VLM 연동까지 바로 사용 가능
> - **결정론 정형 ETL (`analyze`, `ui`)**: 여러 CSV·TSV·XLSX 파일의 결측치·10종 칼럼 유형 분류·규칙 문자열 내부 분해·테이블 간 FK(숨은 문자열 슬롯 FK 포함)·최적 PK 선정·PostgreSQL DDL·Mermaid ERD·위상 적재 계획(Load Plan)을 **AI/LLM 없이(0MB)** 바로 생성
> - **원문 문서 인덱스·리트리벌 (`index`, `query`)**: VectorDB·생성 LLM 없이 **SQLite FTS5(한글 2-gram) + 목차 트리 + DuckDB 표 SQL**(0MB 기본)과 선택 **초경량 CPU ONNX 리랭커**(100M–280M)로 청크 절단 없는 원문 `EvidencePack` 반환
> - **웹 화면 (`autoetl ui`)**: 첫 탭 `내 자료`는 폴더에 넣은 파일을 저절로 정리합니다. `문서 글·표 추출` · `엑셀·CSV로 DB 만들기` · `문서 내용 검색` 탭은 **넣기 → 확인·다듬기 → 내보내기** 순서로 쓰고, `설정` 탭이 따로 있습니다.

</details>

## 화면

<table>
<tr>
<td width="50%" valign="top"><img src="https://raw.githubusercontent.com/bullbearbull/AutomaticETL/main/assets/screenshot-folder.png" alt="내 자료 탭. 자료 폴더의 자리와, 열이 같은 표 두 개를 한 표로 이을지 묻는 카드가 보인다."><br><sub><b>내 자료</b>. 폴더에 넣은 파일을 저절로 정리하고, 정하기 어려운 것만 물어봅니다.</sub></td>
<td width="50%" valign="top"><img src="https://raw.githubusercontent.com/bullbearbull/AutomaticETL/main/assets/screenshot-extract.png" alt="문서 글·표 추출 탭. PDF 보고서에서 뽑은 표 두 개가 쪽별로 보인다."><br><sub><b>문서 글·표 추출</b>. PDF 보고서의 표를 쪽마다 읽어 엑셀용으로 복사하거나 ZIP으로 저장합니다.</sub></td>
</tr>
<tr>
<td width="50%" valign="top"><img src="https://raw.githubusercontent.com/bullbearbull/AutomaticETL/main/assets/screenshot-database.png" alt="엑셀·CSV로 DB 만들기 탭. 고객 표의 열 구조와 개인정보로 보이는 열이 표시된다."><br><sub><b>엑셀·CSV로 DB 만들기</b>. 여러 파일의 열 성격과 표 연결을 찾고, 개인정보로 보이는 열을 표시합니다.</sub></td>
<td width="50%" valign="top"><img src="https://raw.githubusercontent.com/bullbearbull/AutomaticETL/main/assets/screenshot-search.png" alt="문서 내용 검색 탭. 보관 기간을 찾은 결과 두 곳과 원문 근거가 보인다."><br><sub><b>문서 내용 검색</b>. 찾은 원문을 문서 이름·쪽·목차 위치와 함께 보여 줍니다.</sub></td>
</tr>
</table>

<sub>화면의 파일과 값은 모두 연습용으로 지어낸 예시입니다.</sub>

## 빠른 시작

[Node.js](https://nodejs.org/)가 있으면 한 줄로 화면이 열립니다. 파이썬은 없어도 됩니다.

```bash
npx automatics
```

처음 켜면 홈 폴더에 `Automatics/자료` 폴더가 생깁니다. 화면에서 **폴더 열기**를 누르고 그 안에 엑셀이나 문서를 넣으면, 화면이 켜져 있는 동안 표는 DB에, 문서는 검색용 색인에 저절로 들어갑니다. 파일 하나만 바로 읽어 보고 싶으면 다른 탭에 끌어 놓으면 됩니다.

파이썬을 쓴다면 이렇게 설치합니다.

```bash
# 설치 (Python 3.10 이상, Windows·macOS·Linux)
pip install automaticetl

# 웹 화면 열기 (http://127.0.0.1:8765/)
autoetl ui

# 명령줄로 쓰기
autoetl parse report.pdf --out ./out                # 문서 글·표 추출
autoetl analyze ./sales_data --out ./etl_plan       # 엑셀·CSV로 DB 설계
autoetl load ./sales_data --db ./warehouse.sqlite   # DB에 적재
autoetl index ./docs --out ./doc_index.sqlite       # 문서 색인
autoetl query ./doc_index.sqlite "개인정보 보관 기간"  # 원문 검색
autoetl folder sync                                  # 자료 폴더의 표는 DB에, 문서는 색인에
```

## 보안과 개인정보

**쓰는 동안**

- **내 컴퓨터에서만 돌아갑니다.** 화면은 이 컴퓨터(`127.0.0.1`)에서만 열리고, 켤 때마다 새로 만드는 접속 토큰이 있어야 쓸 수 있습니다. 다른 웹사이트가 몰래 보내는 요청은 받지 않습니다.
- **기본 설정에서는 파일 내용을 밖으로 보내지 않습니다.** 외부 AI에 그림을 보내는 기능은 꺼져 있고, 주소와 허용 옵션을 직접 넣어야 켜집니다.
- **에이전트에게는 시킨 만큼만 보여 줍니다.** Claude Code 같은 에이전트에 연결하면 그 에이전트가 읽은 내용은 그 AI 회사로 전송될 수 있습니다. 직접 연결해야만 켜지고, 문서는 따로 허락해야 읽습니다.
- **개인정보를 가려서 저장할 수 있습니다.** 개인정보로 보이는 열을 찾아 알려 주고, 저장하기 전에 가릴지 물어봅니다. 표를 잇는 열은 이 컴퓨터에만 있는 비밀 키로 만든 코드(HMAC-SHA-256)로 바꿔, 원래 값 없이도 표 사이의 연결이 남습니다.

저장한 DB 파일과 이 컴퓨터에 남는 파일 기록은 암호화하지 않습니다. 가리지 않은 자료를 다룬다면 디스크 암호화(FileVault, BitLocker)를 함께 켜 두세요. 찾아낸 열만 가리니 [개인정보를 가리고 저장하기](#개인정보를-가리고-저장하기)도 읽어 주세요.

**고치고 내보낼 때마다**

- **코드를 고칠 때마다 보안 검사를 거칩니다.** CodeQL과 SonarCloud 검사, 세 운영체제의 테스트, 라이브러리 라이선스 검사를 통과해야 `main`에 들어갑니다.
- **비밀 키가 올라가는 것을 막고, 취약한 라이브러리를 알려 줍니다.** GitHub의 비밀 키 검사와 푸시 차단, Dependabot 보안 업데이트를 켜 두었습니다.
- **배포에 비밀번호나 토큰을 쓰지 않습니다.** GitHub Actions가 만든 패키지를 사람이 승인해야 PyPI와 npm에 올라가고, 어느 코드에서 만들었는지 증명하는 서명이 함께 붙습니다.

취약점을 찾으셨다면 [보안 정책](https://github.com/bullbearbull/AutomaticETL/blob/main/SECURITY.md)을 보고 비공개로 알려 주세요.

---

## 동작 구조와 AI 모델 활용

![AutoETL 서비스 구조](https://raw.githubusercontent.com/bullbearbull/AutomaticETL/main/assets/architecture.svg)

문서 전체를 통째로 VLM에 던지지 않습니다. 먼저 코드 파서가 페이지·시트 구조를 분류해 디지털 텍스트와 네이티브 표를 바로 추출하고, **시각 해석이 필요한 크롭 영역에만 AI 모델을 선택적으로 붙이는 2단계 구조**입니다.

### 어디에 어떤 AI 모델이 쓰이나요?

| 적용 구간 | 역할 | 지원하는 모델 / 백엔드 | CLI 플래그 |
| --- | --- | --- | --- |
| **정형 ETL 결정론 엔진** *(0MB AI)* | 여러 CSV·TSV·XLSX의 결측치·10종 칼럼 유형·규칙 문자열 분해·내부/교차 FK·최적 PK·PII 민감 컬럼 탐지·DuckDB 실제 시험 적재 검증·PostgreSQL DDL(`IDENTITY`·`PARTITION BY`·`COMMENT ON COLUMN`)·위상 적재 계획 생성 | **AI 모델 불필요** (격리 DuckDB 시험 적재 + `sqlglot` 검증 + 결정론 통계·정규식·PII 엔진) | `autoetl analyze <dir\|files...> --out ./etl_plan` |
| **원문 문서 인덱스 + 선택 리랭커** *(0MB 기본)* | VectorDB 없이 SQLite FTS5(한글 2-gram·동의어 확장) + 목차 + DuckDB 표 SQL로 원문 섹션 전체 검색. 필요 시 CPU Cross-Encoder로 Top-20만 정밀 재정렬(생성 모델 없이 원문 그대로 반환) | **기본 0MB**: SQLite FTS5 BM25 + 목차 + DuckDB SQL<br>**선택 CPU ONNX 리랭커**: `jina-reranker-v2-base-multilingual` (INT8 ~280MB), `bge-reranker-v2-m3(-ko)` (INT8 ~280MB), `bge-reranker-base` (~110MB) | `autoetl index <dir> --out ./doc.sqlite [--replace]`<br>`autoetl query ./doc.sqlite "질문" [--synonyms ...] [--reranker onnx ...]` |
| **AI ① 레이아웃 객체 탐지** | 스캔 PDF·이미지 슬라이드를 표·차트·수식·본문 영역으로 자동 분할 크롭 | **ONNX**(`onnxruntime`): `PP-DocLayoutV2`, `PP-DocLayoutV3`, `PP-DocLayout_plus-L`, `DocLayNet`, `PubLayNet`<br>**HTTP**: 로컬/사내 레이아웃 탐지 서버<br>*(모델 없이도 내장 `heuristic` 픽셀 탐지기로 동작)* | `--layout-detector onnx\|http\|heuristic`<br>`--layout-label-preset` |
| **AI ② OCR · VLM 시각 해석** | 크롭된 스캔 영역·차트·도식·수식을 Markdown과 표로 변환 | **경량 문서 특화 OCR-VLM** *(모델명 자동 감지·전용 프롬프트 내장)*: `PaddleOCR-VL` (0.9B), `GLM-OCR` (0.9B), `DeepSeek-OCR` (3B)<br>**범용 VLM**: Ollama / vLLM / llama-server / LM Studio의 `Qwen2.5-VL` 등 모든 Vision 모델, 외부 OpenAI 호환 API (`gpt-4o` 등)<br>**하이브리드**: 단순 텍스트는 로컬 `Tesseract` OCR, 차트·도식만 VLM으로 자동 분배 | `--vision ollama\|openai-compat\|hybrid\|tesseract`<br>`--vision-model`<br>`--vision-prompt-preset auto` |

- `PaddleOCR-VL`, `GLM-OCR`, `DeepSeek-OCR` 같은 경량 문서 특화 모델은 `--vision-model` 이름만 주면 공식 짧은 태스크 프롬프트(`OCR:`, `Table Recognition:` 등)와 출력 정제 규칙이 자동으로 맞춰집니다.
- 로컬(`127.0.0.1`)·사내 등록 서버만 기본 허용되며, 외부 API 엔드포인트로 이미지를 보내려면 `--allow-external-vision`과 API 키 환경변수 이름(`--vision-api-key-env`)을 직접 지정해야 합니다. 로컬 Ollama로 부르더라도 인터넷의 서버에서 도는 클라우드 모델(`이름:cloud`)이면 똑같이 막습니다.

---

## 설치

두 가지 가운데 하나를 고릅니다. 화면과 명령은 같고, 파일 기록과 설정도 함께 씁니다.

| | npm판 | PyPI판 |
| --- | --- | --- |
| 있어야 하는 것 | Node.js 18 이상 | Python 3.10 이상 |
| 되는 곳 | Windows x64, macOS(Apple Silicon·Intel), Linux x64·arm64(glibc) | Windows, macOS, Linux |
| PostgreSQL에 바로 저장, ONNX 모델 | 안 됨 | 됨(패키지를 더 설치) |

### npm판

```bash
npx automatics                 # 설치하지 않고 화면 열기
npm install -g automatics      # 설치해 두고 쓰기
automatics                     # 화면 열기
automatics parse report.pdf    # 아래의 autoetl 명령을 그대로 쓸 수 있습니다
```

처음 켤 때 50~60MB를 내려받습니다. 파이썬과 라이브러리가 모두 들어 있어 더 설치할 것이 없습니다.

### PyPI판

```bash
pip install automaticetl
```

`0.3.0-beta.1`이나 그 전 버전을 설치했다면 먼저 지워 주세요. 패키지 이름이 `autoetl`에서 `automaticetl`로 바뀌어, 지우지 않으면 둘이 같은 파일을 나눠 쓰게 됩니다. 명령 `autoetl`과 코드의 `import autoetl`은 그대로입니다.

```bash
pip uninstall autoetl        # uv로 설치했다면: uv tool uninstall autoetl
```

[uv](https://docs.astral.sh/uv/)가 있으면 설치하지 않고 바로 켜 볼 수 있습니다.

```bash
uvx automaticetl ui
```

개발 환경으로 받으려면 [uv](https://docs.astral.sh/uv/)를 씁니다.

```bash
git clone https://github.com/bullbearbull/AutomaticETL.git
cd AutomaticETL
uv sync
```

---

## 사용법

항목을 누르면 자세한 명령과 결과물이 펼쳐집니다.

<details>
<summary><b>1. 다중 테이블 결정론 분석 및 DB 적재 계획 생성 (0MB AI)</b></summary>

연관된 CSV·TSV·다중 시트 XLSX 파일 여러 개나 폴더를 넘기면 칼럼 유형·결측치·규칙 문자열 내부 분해(공통 고정부 vs 가변 슬롯)·테이블 간 FK(문자열 슬롯 속 숨은 FK 포함)·최적 PK·검증된 PostgreSQL DDL과 위상 적재 계획을 한 번에 생성합니다.

```bash
autoetl analyze ./sales_data --purpose oltp --out ./etl_plan
autoetl analyze branches.csv customers.csv orders.xlsx --purpose analytics --out ./etl_plan
autoetl analyze ./sales_data --format ddl   # 검증된 PostgreSQL DDL만 stdout 출력
autoetl analyze ./sales_data --format erd   # Mermaid ERD만 stdout 출력

# 실제 DB(SQLite · DuckDB · 선택 PostgreSQL)에 바로 적재 + 디폴트 데이터 관리 테이블 4종 자동 생성
autoetl load ./sales_data --db ./warehouse.sqlite --mask-pii
autoetl load ./sales_data --db ./analytics.duckdb --engine duckdb --purpose analytics
autoetl load ./filings --db ./filings.duckdb --engine duckdb  # 한국 DART·미국 SEC 공시 원본(XBRL) ZIP이 든 폴더
autoetl catalog ./warehouse.sqlite                     # 배치 시점·데이터 고유 ID·데이터 종류·격리함 조회
autoetl catalog ./warehouse.sqlite --rollback <batch_id> # 잘못 올린 배치 역순 안전 롤백
```

`--out ./etl_plan` 폴더에는 아래 6개 파일이 생성됩니다.

```text
etl_plan/
├── ddl.sql              # sqlglot 재파싱 검증을 통과한 PostgreSQL CREATE TABLE + INDEX
├── load_plan.json       # 위상 적재 순서·증분(UPSERT/WATERMARK/APPEND)·컬럼 변환·추출식
├── relations.json       # 테이블 내부 관계(FD/상관/파생/계층) + 테이블 간 FK + 최적 PK 근거
├── analysis_bundle.json # E1~E4 전체 분석 계약 JSON
├── erd.mmd              # Mermaid erDiagram
└── analysis_report.md   # 칼럼 분류·결측치·문자열 패턴 분해·적재 계획 한국어 리포트
```

내보내는 이 6개 파일과 `--format json`·`report` 출력에는 개인정보 컬럼(S7에서 탐지했거나 마스킹·해시로 확정한 컬럼)의 개별 값(상위 범주 값·최솟값/최댓값·시점 범위·문자열 패턴 고정부)을 쓰지 않습니다. 컬럼 이름·분류·결측·고유값 수·비율 같은 요약만 남습니다. 단, 키(PK·FK) 컬럼에 `mask`를 지정하면 마스킹이 적용되지 않으므로(키를 가리려면 `hash`를 쓰라는 경고가 함께 나옵니다) S7이 따로 탐지하지 않은 그 컬럼의 값은 남습니다. 키를 가리려면 `hash`를 지정해 주세요.

`autoetl load` 또는 웹 UI의 **DB로 저장하기**로 적재하면 업무 테이블(행마다 `_etl_batch_id`, `_etl_dataset_id`, `_etl_loaded_at` 이력 포함)과 함께 디폴트 관리 테이블 4종(`_etl_load_batches`, `_etl_datasets`, `_etl_column_registry`, `_etl_quarantine_rows`)이 자동으로 생성되어 저장 시점·고유 ID·데이터 종류·컬럼 사전·오류 격리함을 추적할 수 있습니다. 표와 열의 뜻, 다른 프로그램에서 읽는 예시는 [적재한 DB와 적재 계획의 형식](https://github.com/bullbearbull/AutomaticETL/blob/main/docs/loaded-database-format.md)에 있습니다.

CSV에서 쉼표나 줄바꿈이 든 칸은 큰따옴표로 묶어야 합니다. 묶지 않아 제목 줄과 칸 수가 달라진 행은 값이 옆 열로 밀릴 수 있으므로 저장하지 않고, 파일의 몇 번째 줄인지 알려 줍니다. 그 줄은 메모장 같은 글 편집기에서 고쳐 주세요. 엑셀 같은 표 계산 프로그램에서 열어 그대로 다시 저장하면 줄마다 칸 수가 같아져, 값은 밀린 채로 남고 어긋난 자리를 찾을 수 없게 됩니다. 원래 엑셀 파일(`.xlsx`)이 있으면 CSV 대신 그 파일을 넣어도 됩니다.

CSV와 엑셀 표의 첫 줄은 열 제목으로 읽습니다. 첫 줄이 문서 이름이나 작성일, 여러 열을 묶는 제목이면 그 아래에서 제목 줄을 찾습니다. 제목을 두 줄 이상으로 읽었거나, 제목 줄이 없는 표로 보았거나, 제목이 빈 열이 절반 이상이면 저장 결과에 알려 주니, 맞게 읽었는지 확인해 주세요. 제목이 없는 열의 이름은 `col_1`, `col_2`처럼 자리 번호로 지어집니다. 가려야 할 열은 제목을 보고도 찾으니, 되도록 맨 위에 제목 줄을 두고 열마다 제목을 적어 주세요.

#### 공시 원본(XBRL)을 표로 저장하기

한국 DART와 미국 SEC의 공시 원본 ZIP을 인터넷 연결 없이 열어 표로 저장합니다. ZIP이나 ZIP이 든 폴더를 `autoetl load`에 주면 됩니다. 폴더에 CSV나 엑셀이 함께 있으면 그것도 저장합니다. 지금은 명령줄에서만 됩니다.

- ZIP의 이름은 접수번호여야 합니다(`20260320000045.zip`, `0000320193-23-000106.zip`). 받는 일은 하지 않으니 ZIP은 미리 받아 두세요. DART에서 직접 받은 ZIP은 이름이 회사와 보고서로 되어 있으니 접수번호로 바꿔 주세요. 접수번호는 그 공시를 연 화면의 주소에서 `rcpNo=` 뒤에 있는 숫자 열네 자리입니다.
- SEC에서는 공시 폴더에서 이름이 `-xbrl.zip`으로 끝나는 파일을 받아 그대로 쓰면 됩니다. 요즘 공시는 이 ZIP에 값을 뽑아 둔 파일이 없어서, 공시 본문(HTML)에 표시된 값을 읽습니다.
- 공시는 `xbrl_filings`에, 공시에 적힌 값은 `xbrl_facts`에 들어갑니다. 정정공시까지 여러 번 낸 보고서는 `xbrl_latest_filings` 뷰가 볼 것 하나를 골라 줍니다.
- 이미 저장한 공시는 다시 열지 않고, 열지 못한 공시가 있어도 나머지는 저장합니다.
- 숫자는 부호와 단위를 바꾸지 않고 적힌 그대로 저장합니다.
- 담당자나 임원의 이름과 연락처가 드는 문서 정보 계정은 저장하지 않습니다.

지금까지 실제 공시는 한국 다섯 건과 미국 한 건으로 확인했습니다. 열지 못하거나 값이 다르면 알려 주세요. 열의 뜻은 [적재한 DB와 적재 계획의 형식](https://github.com/bullbearbull/AutomaticETL/blob/main/docs/loaded-database-format.md) 11절에 있습니다.

#### 개인정보를 가리고 저장하기

`autoetl load`에 `--mask-pii`를 붙이거나 새 화면에서 **가리고 저장하기**를 누르면, 개인정보로 보이는 열을 찾아 아래처럼 바꿔 저장합니다.

| 열 | 저장되는 값 |
| --- | --- |
| 개인정보로 보이는 열 | 일부 글자만 남깁니다(예: `홍길동` → `홍*동`, `192.0.2.8` → `192.0.2.***`). |
| 그중 표의 대표 키나 다른 표와 잇는 열 | `h_`로 시작하는 코드로 바꿉니다. 같은 값은 같은 코드가 되므로 표 사이의 연결은 그대로입니다. |
| 파일 이름처럼 위 열의 값이 들어 있는 글 열 | 글 전체를 코드로 바꿉니다. |

코드는 이 PC의 비밀 키로 만듭니다. 다른 PC에서도 같은 코드가 나오게 하려면 아래 **ETL 마스킹 키 백업과 이전**대로 키를 백업해 두세요.

개인정보로 보이는 열은 제목과 값의 모양으로 찾습니다. 제목이 `고객`이나 `배송지`여도 값이 한국 사람 이름이나 번지까지 적은 주소로 보이면 가립니다. 찾아낸 열 가운데 그대로 두어야 할 열이 있으면 가릴 열을 직접 골라 주세요. 웹 화면에서는 표 구조에서 가릴 열만 고른 뒤 **그대로 저장하기**를 누르고, 명령어에서는 `--mask-pii` 대신 `--overrides` 파일을 씁니다.

찾아낸 열만 가립니다. 메모나 로그처럼 자유롭게 쓴 글에 들어 있는 이름과 IP 주소는 그대로 남을 수 있으니, 그런 열은 웹 화면의 표 구조나 `--overrides` 파일에서 직접 보호 방식을 골라 주세요.

#### DB 테이블·칼럼 이름 규칙

DB에 적재할 때 테이블·칼럼 이름의 기본값은 원본 이름(`original`)입니다. 한글 이름도 그대로 남으며, 단일 표 적재와 여러 표 적재가 같은 규칙을 씁니다.

- 테이블 이름은 파일 이름으로 만듭니다. 엑셀은 그 파일 하나만 적재하면 시트 이름을 쓰고, 다른 파일과 함께 적재하면 앞에 파일 이름을 붙입니다(예: `가게.xlsx`의 `상품` 시트는 혼자면 `상품`, 함께면 `가게_상품`). 그래서 같은 엑셀이라도 혼자 적재할 때와 함께 적재할 때 서로 다른 테이블에 들어갑니다.
- 유니코드 문자(한글·라틴 문자 등)와 ASCII 숫자(`0`–`9`)는 남기고, 공백·기호·이모지 등 나머지는 `_`로 바꿉니다. 유니코드 숫자 문자(예: `Ⅷ`)는 남기지 않습니다.
- 맥의 파일 이름처럼 자음과 모음이 나뉘어 저장된 한글은 한 글자로 합칩니다. 표에 든 값도 같습니다.
- 연속된 `_`는 하나로 합치고 앞뒤 `_`는 지웁니다. 라틴 문자는 대소문자 경계에서 나눠 소문자 snake_case로 만듭니다(예: `CustomerName` → `customer_name`). 한글은 그대로 둡니다.
- 결과가 숫자로 시작하면 테이블에는 `t_`, 칼럼에는 `c_`를 붙입니다(예: `2023년 매출` → `t_2023년_매출`).
- 이름이 UTF-8 기준 63바이트를 넘으면 글자 경계에서 자릅니다.
- 이미 쓰인 이름과 ASCII 대문자만 소문자로 바꾼 뒤 같으면 `_2`, `_3`, ... 접미사를 붙입니다. 비교는 ASCII 문자에만 대소문자를 무시하므로 `Email`과 `email`은 충돌하지만 `Å`와 `å`는 서로 다른 이름입니다.
- 남는 글자가 없으면 `table_<6 hex>`(테이블) 또는 `c<6 hex>`(칼럼) 형식의 대체 이름을 씁니다.

영어 식별자를 쓰려면 `--name-style english`를 지정합니다.

| 경로 | 옵션 |
| --- | --- |
| CLI | `autoetl analyze ... --name-style english`, `autoetl load ... --name-style english` |
| Python | `analyze_tables([...], name_style="english")`, `load_tables([...], db_path=..., name_style="english")` |
| 서버 API | 요청 본문의 `options.name_style`(`"original"` 또는 `"english"`) |

```bash
autoetl load ./sales_data --db ./warehouse.sqlite --name-style english
```

예를 들어 `고객`은 `customer`, `고객목록`은 `customer_list`, `주문일자`는 `order_date`가 됩니다.

> **주의:** 이전 버전(`0.2.0b4`까지)으로 만든 DB에는 이어서 적재하지 말고 새 DB에 적재하세요. 표와 열의 이름을 짓는 규칙이 달라서, 이미 적재한 파일이면 멈추고 알리며 내용이 달라진 파일이면 별도의 테이블이 생깁니다. 이름 방식을 바꾼 뒤에도 마찬가지입니다. 기존 DB의 표·열 이름을 맞춰 이어 쓰는 것은 아직 지원하지 않습니다(열 이름도 달라지고 보호 이력이 이어지지 않을 수 있습니다).

#### ETL 마스킹 키 백업과 이전

키 기반 마스킹 값을 여러 환경에서 일관되게 생성하려면 같은 키를 사용하세요. 기본 키 파일은 Linux의 `$XDG_CONFIG_HOME/autoetl/masking_key.json`(변수를 지정하지 않으면 `~/.config/autoetl/masking_key.json`), macOS의 `~/Library/Application Support/autoetl/masking_key.json`, Windows의 `%APPDATA%\autoetl\masking_key.json`에 저장됩니다. `AUTOETL_MASKING_KEY_FILE`로 위치를 지정할 수 있습니다.

```bash
autoetl key status --db ./warehouse.sqlite
autoetl key export ./masking_key.backup.json
autoetl key import ./masking_key.backup.json
```

백업은 별도의 안전한 장소에 보관하세요. 내보내기는 새 파일에만 쓰고 POSIX에서 파일 권한을 `0600`으로 설정합니다. 같은 키를 가져오면 기존 파일을 유지합니다. 다른 키로 교체할 때는 `autoetl key import ./masking_key.backup.json --replace`를 사용하면 이전 키를 옆의 백업 파일에 보관합니다. 이전 방식의 해시가 남아 있거나 기존 키 해시에 정규화 기록이 없다면 새 DB에 다시 적재하세요.

웹 화면에서는 새 화면의 **엑셀·CSV로 DB 만들기** 탭(결과 화면이나 세부 설정)에서 **비밀 키 백업 파일 저장하기**를 눌러 같은 백업 파일을 받을 수 있습니다.

</details>

<details>
<summary><b>2. 문서 파일 하나 파싱하기 (기본 오프라인 모드)</b></summary>

```bash
autoetl parse report.pdf --out ./out
```

실행하면 아래 결과물이 `./out` 폴더에 쌓입니다.

```text
out/
├── document.md         # 본문·표·각주·수식·VLM 해석을 합친 Markdown
├── chunks.jsonl        # 제목 경로·페이지·표 헤더를 유지한 RAG 청크
├── parsed.json         # 전체 구조 IR (Pydantic 스키마)
├── routing_report.md   # 페이지·시트별 구조 판정과 파싱 전략 리포트
├── routing_report.json
├── tables/             # 추출된 표별 .csv / .json
├── tables_20261201_170941.xlsx  # 추출된 표를 표마다 시트 하나로 모은 엑셀 파일(이름에 만든 시각)
└── crops/              # 스캔·그림·도식 영역 이미지 크롭
```

`tables/` 안의 CSV는 엑셀에서 한글이 깨지지 않도록 UTF-8 BOM을 붙여 저장합니다. 표 칸이 `=`·`+`·`-`·`@`로 시작하는 글자라면 CSV에서는 앞에 `'`를 붙이고 엑셀 파일에서는 글자 칸으로 넣어, 엑셀이 그 칸을 수식으로 실행하지 않게 합니다. `-1,234`·`+5%` 같은 숫자는 그대로 두고, 원래 값은 `parsed.json`과 표별 `.json`에 그대로 남습니다.

출력 파일 없이 터미널에서 바로 파이프로 넘길 수도 있습니다.

```bash
autoetl parse report.pdf --plan-only       # 구조 진단 리포트만 확인
autoetl parse report.pdf --format markdown # Markdown을 stdout으로 출력
autoetl parse report.pdf --format chunks   # RAG 청크(JSONL)를 stdout으로 출력
```

</details>

<details>
<summary><b>3. 스캔 문서·차트에 AI 모델 연결하기</b></summary>

```bash
# 권장 2단계 로컬 구성: PP-DocLayoutV2(ONNX)로 영역 분할 → PaddleOCR-VL-1.6으로 영역별 해석
autoetl parse scanned.pdf \
  --layout-detector onnx --layout-model-path ./models/PP-DocLayoutV2.onnx \
  --vision openai-compat --vision-model PaddleOCR-VL-1.6 \
  --vision-base-url http://127.0.0.1:8080/v1 --out ./out

# Ollama 로컬 GLM-OCR 또는 Qwen2.5-VL 하이브리드(텍스트=Tesseract, 차트/도식=VLM)
autoetl parse scanned.pdf --layout-detector heuristic --vision ollama --vision-model glm-ocr --out ./out
autoetl parse deck.pptx --vision hybrid --vision-model qwen2.5vl:7b \
  --vision-base-url http://127.0.0.1:11434/v1 --out ./out

# 외부 OpenAI 호환 API 사용 시 명시적 허용 필요
autoetl parse report.pdf --vision openai-compat --vision-model gpt-4o \
  --vision-base-url https://api.openai.com/v1 --vision-api-key-env OPENAI_API_KEY \
  --allow-external-vision --out ./out
```

</details>

<details>
<summary><b>4. 문서 폴더 통째로 처리하기</b></summary>

입력 경로에 폴더를 넘기면 지원되는 문서를 재귀적으로 찾아 일괄 처리합니다.

```bash
autoetl parse ./docs --out ./batch_out --workers 4 --resume
```

- 문서 하나가 깨지거나 암호화되어 있어도 나머지 파일은 계속 진행합니다.
- `--resume`을 켜면 SHA-256 기준으로 이미 끝난 파일은 건너뜁니다.
- 끝나면 요약 리포트(`batch_summary.md`), 실행 기록(`batch_manifest.json`), 전체 문서 청크를 합친 `all_chunks.jsonl`이 함께 만들어집니다.

</details>

<details>
<summary><b>5. 브라우저에서 바로 써보기</b></summary>

```bash
autoetl ui
```

별도 프런트엔드 빌드나 외부 서버 없이 `http://127.0.0.1:8765`에 로컬 웹 UI가 뜹니다. 내 PC(`127.0.0.1`)에서만 열리고, 다른 사이트에서 보낸 처리 요청(POST)은 거절합니다.

실행하면 브라우저가 이번 실행용 접근 토큰이 붙은 주소(`/?token=…`)로 열립니다. 로그인하면 토큰은 브라우저 세션 쿠키에 저장되므로, 브라우저를 닫지 않고 쓰는 동안에는 토큰이 없는 주소(`http://127.0.0.1:8765/`)로 열어도 화면이 그대로 열립니다. 반대로 브라우저를 다시 시작했거나 서버를 새 토큰으로 다시 띄운 뒤에는 화면 대신 접근 안내 페이지가 나오니, 터미널에 찍힌 `?token=…` 주소로 다시 접속합니다.

프런트엔드 개발 서버(`npm run dev`)로 API를 함께 부를 때는 두 곳에 같은 토큰을 줍니다. 접근 토큰은 16자 이상이며 영문 대소문자·숫자·`-`·`_`만 쓸 수 있습니다.

```bash
# 터미널 1: 서버를 띄운다(이 창은 닫지 않는다)
autoetl ui
```

```bash
# 터미널 2: 터미널 1에 찍힌 주소에서 `?token=` 뒤 값을 복사해 넣고 개발 서버를 띄운다
export AUTOETL_UI_TOKEN="<터미널에-찍힌-토큰-값>"
cd frontend && npm run dev
```

토큰을 미리 정해 두고 싶으면 두 터미널 모두에서 같은 값으로 `export AUTOETL_UI_TOKEN=…`을 한 뒤 각각 실행합니다.

첫 탭 **내 자료**는 폴더 하나를 살피고(아래 7번), 파일을 넣는 세 탭은 모두 **넣기 → 확인·다듬기 → 내보내기** 순서로 움직입니다. 탭 주소(`http://127.0.0.1:8765/#folder`, `#extract`, `#database`, `#search`, `#settings`)로 바로 열 수 있고, 넣은 파일이나 결과가 화면에 있을 때 새로 고치거나 창을 닫으려 하면 한 번 더 묻습니다. 미리 보기 때 쓰던 `/next/` 주소로도 같은 화면이 열립니다.

파일을 넣는 세 탭에 넣은 파일은 이 PC의 사용자 설정 폴더 아래 `autoetl/history/`에 보관됩니다. Linux는 `~/.config/autoetl/history/`, macOS는 `~/Library/Application Support/autoetl/history/`, Windows는 `%APPDATA%\autoetl\history\`이고 `AUTOETL_HISTORY_DIR`로 바꿀 수 있습니다. 같은 이름의 파일을 다시 넣어도 덮어쓰지 않고 넣은 시각별로 남으며, 그중 쓸 버전을 **기준으로 쓰기**로 고정할 수 있습니다. 남은 기록은 설정 탭에서 하나씩 또는 모두 지울 수 있습니다.

| 탭 | 넣는 파일 | 할 수 있는 일 |
| --- | --- | --- |
| **내 자료** | 자료 폴더에 넣은 표와 문서 | 새 파일과 바뀐 파일을 저절로 DB와 색인에 넣고, 확인할 것에 답하고, 넣지 못한 파일의 까닭을 봄. 자세한 것은 아래 7번 |
| **문서 글·표 추출** | PDF · 한글(HWP·HWPX) · 워드(DOC·DOCX) · 파워포인트(PPT·PPTX) · 엑셀(XLSX) | 본문·표·그림을 정리해 보여 주고 어떻게 읽었는지 확인, 표를 엑셀에 바로 붙여 넣을 수 있게 복사, 결과를 ZIP(표 CSV·엑셀 파일 포함)으로 저장 |
| **엑셀·CSV로 DB 만들기** | CSV · TSV · 엑셀(XLSX) 여러 개 | 저장 목적(일반 서비스용, 통계·분석용, 원본 보관용)을 고르면 열 성격·표 연결·개인정보로 보이는 열을 살펴보고, 설계안 ZIP이나 SQLite(`.sqlite`)·DuckDB(`.duckdb`) 파일로 저장. 개인정보 열을 가리거나 알아볼 수 없게 바꾸고, 이 PC의 비밀 키 백업 파일도 여기서 저장 |
| **문서 내용 검색** | 위 추출 탭과 같은 문서 여러 개 | 찾을 내용에 맞는 원문과 쪽(슬라이드·시트)을 근거와 함께 보여 줌. 법령·규정처럼 조항이 있는 문서는 조항 목록과 시행 기간도 보여 줌. 같은 뜻 단어 함께 찾기, 내 PC의 정밀 검색 모델(선택) 사용 |
| **설정** | – | 이 PC에서 어떤 기능을 쓸 수 있는지, 더 설치하면 좋은 프로그램이 무엇인지 확인. 이 PC에 남긴 파일 기록을 보고 지우기 |

</details>

<details>
<summary><b>6. VectorDB 없이 원문 문서 색인·검색하기 (0MB 기본 + 선택 CPU ONNX 리랭커)</b></summary>

파싱 번들(`parsed.json`)이나 원본 문서 폴더를 단일 SQLite 파일(`FTS5` 한글 2-gram + 목차 트리 + 추출 표)로 색인해 청크 절단 없는 원문 섹션 전체(`EvidencePack`)를 바로 꺼내 쓸 수 있습니다.

```bash
# 0MB 기본 모드: SQLite FTS5(한글 2-gram) + 목차 트리 + DuckDB 표 SQL
autoetl index ./docs --out ./doc_index.sqlite
autoetl query ./doc_index.sqlite "개인정보 암호화 보관 기간"

# 선택 초경량 CPU ONNX Cross-Encoder 리랭커(280MB INT8, 생성 모델 없이 원문 그대로 반환)
autoetl query ./doc_index.sqlite "개인정보 암호화 보관 기간" \
  --reranker onnx --reranker-model ./models/jina_v2_int8/onnx/model_int8.onnx --format json
```

</details>

<details>
<summary><b>7. 자료 폴더 하나로 정리하기</b></summary>

표와 문서를 폴더 하나에 넣어 두면 CSV·TSV·엑셀은 SQLite DB에, 다른 문서는 검색용 색인에 들어갑니다. 폴더의 파일은 읽기만 하고, 옮기거나 고치지 않습니다.

`autoetl ui`나 `npx automatics`로 화면을 켜 두면 몇 초마다 폴더를 살펴 새 파일과 바뀐 파일을 저절로 넣습니다. 화면의 **내 자료** 탭에서 폴더를 열거나 다른 폴더로 바꾸고, 확인할 것에 답하고, 넣지 못한 파일을 다시 읽게 할 수 있습니다. 화면을 끄면 살피기도 멈추고, 다음에 켤 때 그사이 바뀐 것을 넣습니다. 화면을 여러 개 켜도 한 번에 하나만 정리합니다.

화면 없이 명령으로도 됩니다.

```bash
autoetl folder sync                       # 새 파일과 바뀐 파일을 넣고, 넣은 것과 확인할 것을 보여 줌
autoetl folder set ~/업무자료              # 다른 폴더 고르기(기본: 홈 폴더의 Automatics/자료)
autoetl folder status                     # 폴더를 다시 살피지 않고 보기만 하기
autoetl folder answer <번호> <답>          # 확인할 것에 답하기(번호와 답은 sync와 status가 보여 줌)
autoetl folder retry                      # 넣지 못한 파일 다시 읽기
autoetl folder rebuild                    # DB와 색인을 지우고 폴더의 파일로 새로 만들기
autoetl folder fix <문서나 표> ...         # 문서의 종류·날짜, 표·열의 이름표 고치기(아래에 설명)
```

- **표에는 언제나 파일의 지금 내용이 들어 있습니다.** 파일이 바뀌면 그 파일의 표를 통째로 바꾸므로, 파일에서 지운 행은 DB에서도 없어집니다. 바뀐 파일을 읽지 못하면 앞의 내용이 그대로 남습니다.
- **표 이름은 폴더와 파일, 시트 이름으로 짓습니다.** `영업/고객.csv`는 `영업_고객`, `창고.xlsx`의 `재고` 시트는 `창고_재고`입니다. 다른 파일이 이미 쓰는 이름이면 뒤에 번호를 붙입니다. 한 번 지은 이름은 파일 이름을 바꾸거나 파일을 옮겨도 그대로입니다.
- **개인정보로 보이는 열은 가려서 넣습니다.** 그대로 넣으려면 `autoetl folder set --no-mask-pii`를 씁니다. 표마다 따로 넣기 때문에, 한 표에서는 코드로 바뀌고 다른 표에서는 일부 글자만 남아 두 표를 그 열로 이을 수 없는 때가 있습니다.
- **내용이 같은 파일은 한 번만 넣습니다.**
- 숨긴 파일, 바로가기(링크), 내려받는 중인 파일은 넣지 않습니다. 넣지 못한 파일은 까닭과 함께 보여 줍니다.

저절로 정하기 어려운 것은 묻고, 답을 기억합니다.

| 확인할 것 | 답 |
| --- | --- |
| 열이 같은 표가 둘 이상 있음(`매출_1월.csv`, `매출_2월.csv`) | `together`: 한 표로 잇고 어느 파일의 행인지 `원본_파일` 열에 적음. 나중에 넣은 `매출_3월.csv`도 묻지 않고 이음<br>`apart`: 파일마다 표를 따로 둠 |
| 양식이나 보고서처럼 표로 보기 어려운 엑셀 | `table`: 표로 넣기, `document`: 문서로 검색하기, `leave`: 넣지 않기 |
| 폴더에서 없어진 파일 | `remove`: DB와 색인에서 빼기, `keep`: 그대로 두기 |
| AI가 정하지 못했거나 권하기만 한 문서의 종류와 날짜 | 종류의 이름이나 날짜 |
| 개인정보가 들어 있는지 AI의 답이 갈린 열 | `hide`: 가리기, `show`: 그대로 두기 |

**이름표와 이 컴퓨터의 AI.** 문서에는 종류(계약서, 견적서, 세금계산서·영수증, 회의록, 보고서, 이력서, 공문, 사내 규정, 설명서, 편지·메일)와 날짜를 붙입니다. 제목이나 `작성일`처럼 분명히 적힌 것은 AI 없이 규칙으로 정합니다. 규칙으로 정하지 못한 것과 `CUST_NM`처럼 읽기 어려운 표·열 이름은 이 컴퓨터의 AI에게 물을 수 있습니다. 켜져 있는 [Ollama](https://ollama.com)나 llama-server의 모델을 쓰거나, 여기서 바로 내려받아 씁니다. AI는 고르기 전까지 쓰지 않고, 없어도 나머지는 모두 됩니다.

화면의 **내 자료** 탭은 켜져 있는 AI를 찾으면 쓸지 묻습니다. 없으면 **AI 고르기**를 눌러 내려받을 수 있습니다. 고르면 화면이 켜져 있는 동안 뒤에서 이름표를 붙이고, 그사이에도 파일을 넣거나 답할 수 있습니다. AI가 권한 것은 목록으로 모아 보여 주므로 틀린 것만 바꾸고 한 번에 확인하면 됩니다. 붙은 이름표는 **고치기**로 바꿉니다. 명령으로는 이렇게 합니다.

```bash
autoetl folder ai                         # 켜져 있는 AI와 이 컴퓨터의 메모리에 맞는 모델 보기
autoetl folder ai --get e2b               # 내려받아 쓰기(e4b, e2b, 0.8b. 안 적으면 메모리에 맞는 것)
autoetl folder ai --use gemma4:e2b-it-qat # 켜져 있는 서버의 모델 고르기(다른 포트: --url)
autoetl folder ai --off                   # 쓰지 않기(내려받은 파일까지 지우기: --remove)
autoetl folder label                      # 정하지 못한 것을 AI에게 묻기
autoetl folder accept                     # AI가 권한 종류와 날짜를 모두 그대로 쓰기
autoetl folder fix 계약/가나상사.docx --type 계약서 --date 2031-03-05
autoetl folder fix cust_mst --column CUST_NM --name "고객 이름" --mask
```

- **Gemma 4(E2B는 메모리 8GB, E4B는 16GB부터)**: 문서의 종류와 날짜, 표와 열의 이름을 붙입니다. 같은 것을 두 번 물어 답이 같을 때만 쓰고 `AI가 붙임`이라고 표시합니다. 문서의 종류는 답이 갈리면 확인할 것으로 묻습니다.
- **Qwen3.5 0.8B를 비롯한 다른 모델**: 문서의 종류와 날짜만 권합니다. 화면이나 `accept`, `answer`로 확인해야 쓰입니다.
- **내려받는 AI**: 모델은 Hugging Face에서(E4B 5.2GB, E2B 3.3GB, Qwen3.5 0.8B 0.6GB), 실행 파일은 [llama.cpp](https://github.com/ggml-org/llama.cpp)의 GitHub에서(16~28MB) 받습니다. 버튼이나 `--get`으로 시킬 때만 받고, 정해 둔 해시와 맞을 때만 씁니다. 받다가 꺼지면 다음에 이어서 받습니다. 물을 것이 있을 때만 이 프로그램이 켜고, 다 물으면 끕니다. Windows, macOS(Apple Silicon), Linux(glibc 2.34 이상)에서 됩니다. 인텔 맥에서는 Ollama를 설치해 쓰면 됩니다. 파일은 사용자 데이터 폴더의 `autoetl/ai`에 두고, `AUTOETL_AI_DIR`로 다른 곳을 정할 수 있습니다.
- **이름표는 보여 줄 때만 씁니다.** DB의 표 이름과 열 이름은 그대로입니다. 직접 고친 것은 언제나 먼저 쓰고, 이어지는 문서(`견적_0312.pdf`, `견적_0401.pdf`)와 제목이 같은 열에도 씁니다.
- **가릴 열은 AI가 더하기만 합니다.** AI가 읽기 쉽게 바꾼 이름이 개인정보 규칙에 걸리면 그 열도 가립니다. 규칙이 가린 열을 AI가 풀 수는 없습니다. 가리기 전의 문서와 값을 보여 주므로 이 컴퓨터의 주소(`127.0.0.1`)에서 도는 모델에만 묻고, Ollama의 클라우드 모델은 쓰지 않습니다.
- AI의 답은 틀릴 수 있습니다. 날짜는 문서에 적힌 것 가운데서만 고르지만, 그 문서의 날짜가 아닐 수 있습니다.

DB와 색인은 자료 폴더가 아니라 마스킹 키와 같은 사용자 설정 폴더의 `autoetl/folders`에 만들고, 자리는 `status`가 알려 줍니다. `AUTOETL_FOLDERS_DIR`로 다른 곳을 정할 수 있습니다. 표 사이의 연결(FK)은 아직 찾지 않습니다. 연결이 필요하면 `autoetl load`로 파일들을 함께 저장해 주세요.

</details>

<details>
<summary><b>8. 에이전트에 연결하기</b></summary>

Claude Code, Codex, Hermes에 연결하면 "지난달 매출이 가장 큰 상품은?" 같은 물음에 에이전트가 자료 폴더의 표를 찾아 답합니다. 에이전트는 읽기만 하고, 파일이나 DB를 고치지 못합니다.

```bash
autoetl agent                             # 이 컴퓨터의 에이전트와 연결된 것 보기
autoetl agent connect codex               # 연결하기(claude-code, codex, hermes). 새로 여는 대화부터 쓸 수 있음
autoetl agent connect codex --documents   # 문서의 글도 읽게 하며 연결하기
autoetl agent documents codex off         # 문서를 못 읽게 바꾸기(다시 읽게: on)
autoetl agent disconnect codex            # 끊기
```

npm판은 `autoetl` 대신 `npx automatics`를 씁니다. 연결은 그 에이전트의 명령(`claude mcp add` 등)으로 하고, 설정 파일을 직접 고치지 않습니다. MCP를 쓰는 다른 에이전트에는 `npx -y automatics mcp --agent 이름`(PyPI판은 `autoetl mcp --agent 이름`)을 서버로 적으면 됩니다.

- **에이전트가 읽은 내용은 그 AI 회사로 전송될 수 있습니다.** 보내도 되는 자료만 폴더에 두거나, 이 컴퓨터의 모델을 쓰는 에이전트에 연결해 주세요.
- **에이전트에게 원본 폴더를 열라고 하면 가리지 않은 원본을 읽습니다.** 가리기는 이 연결로 읽을 때만 됩니다.
- **표의 개인정보 열은 가려서 보여 줍니다.** DB에 가리지 않고 넣은 열(`--no-mask-pii`)도 에이전트에게는 가립니다. 찾아낸 열만 가리므로, 빠진 열은 `autoetl folder fix 표 --column 열 --mask`로 더해 주세요.
- **문서는 허락한 에이전트만 읽습니다.** 기본은 꺼져 있고 에이전트마다 따로 켭니다. 켜도 전화번호, 주민등록번호, 이메일은 가려서 넘기지만, 글 속의 이름 같은 개인정보는 남을 수 있습니다. 엑셀은 문서로 읽지 않고 표로 넣은 것만 보여 줍니다.
- **화면을 꺼 두어도 됩니다.** 에이전트가 켜져 있는 동안 자료 폴더를 살펴 새 파일을 넣습니다. 화면이나 다른 에이전트가 이미 정리하고 있으면 읽기만 합니다.
- **첫 물음에 표를 못 찾으면 잠시 뒤 다시 물어 주세요.** 에이전트는 이 연결이 다 켜지기 전에 답하기도 합니다. 느린 컴퓨터에서는 몇 초 걸립니다.

</details>

<details>
<summary><b>9. Python에서 불러 쓰기</b></summary>

```python
import autoetl

# 다중 테이블 결정론 분석 & DB 적재 계획 (0MB AI)
etl = autoetl.analyze_tables(["./sales_data"], purpose="oltp", out_dir="./etl_plan")
print(etl.load_plan.selected_candidate_id, etl.load_plan.ddl_sql)

# VectorDB 없는 원문 문서 인덱스 & 에이전트/MCP 도구 5종
autoetl.build_document_index("./docs", "./doc_index.sqlite")
with autoetl.DocumentToolkit("./doc_index.sqlite") as kit:
    evidence = kit.search_documents("개인정보 암호화 보관", top_k=5)
    tools_schema = kit.tool_schemas()  # OpenAI / MCP / 사내 봇에 그대로 연결

# 문서 파싱 & 청킹
doc = autoetl.parse("notice.hwp")
chunks = autoetl.chunk_document(doc, options=autoetl.ChunkOptions(max_chars=1500))
manifest = autoetl.export_bundle(doc, "./out_hwp")

# 폴더 일괄 처리
batch = autoetl.parse_batch("./docs", "./batch_out", workers=4, resume=True)
```

</details>

<details>
<summary><b>10. 환경 점검</b></summary>

```bash
autoetl doctor
```

현재 설치된 Python 환경에서 8개 기본 포맷과 선택 백엔드(LibreOffice, PDF 렌더러, ONNX, Tesseract) 중 무엇을 쓸 수 있는지 표로 보여줍니다.

</details>

---

## 지원 포맷

핵심 파서 포맷 중 PDF는 `pypdf`, 한글(`.hwp` · `.hwpx`)은 [rhwp](https://github.com/edwardkim/rhwp) Rust 코어의 Python 바인딩인 [`rhwp-python`](https://github.com/DanMeon/rhwp-python)(MIT 라이선스, 파싱·네이티브 PNG 렌더링)을 사용하며, 나머지 OOXML/OLE2 포맷은 Python 표준 라이브러리로 구현했습니다. 자세한 제3자 오픈소스 고지는 [THIRD_PARTY_NOTICES.md](https://github.com/bullbearbull/AutomaticETL/blob/main/THIRD_PARTY_NOTICES.md)를 참고해 주세요.

| 포맷 | 기본 처리 방식 | 참고 |
| --- | --- | --- |
| `.pdf` | `pypdf` + 자체 기하/표/이미지 추출기 | 다단 읽기 순서, 격자·무선 표, 스캔 페이지 크롭 |
| `.docx` | 내장 OOXML 파서 | 스타일·다단계 번호·변경추적·수식(OMML)·표·각주·주석 |
| `.pptx` | 내장 OOXML 파서 | 슬라이드 레이아웃·그룹 도형·표·차트·내장 엑셀·발표자 노트 |
| `.xlsx` | 내장 OOXML 스트리밍 파서 | 시트별 표·병합 셀·다단 헤더·날짜/숫자 서식·주석·차트 |
| `.hwpx` | **`rhwp` (`rhwp-python`, MIT)** + 레이아웃/VLM 어댑터 | Rust 코어 IR·병합 표·수식·각주·미주·머리글/바닥글·네이티브 PNG 렌더링 |
| `.hwp` | **`rhwp` (`rhwp-python`, MIT)** + CFB 보안 가드 | HWP 5.0 본문·병합 표·수식·각주·`BinData`·네이티브 PNG 렌더링 (암호화·DRM·배포용 차단) |
| `.doc`, `.ppt` | 내장 OLE2 파서 (+ LibreOffice 자동 승격) | `soffice`가 PATH에 있으면 고충실도 변환, 없으면 내장 파서로 폴백 |
| 공시 ZIP(XBRL) | 내장 XBRL 판독기 | `autoetl load`에서만. 한국 DART와 미국 SEC의 공시 원본 |

주석·숨은설명이 필요하면 `--include-comments`를 붙이면 됩니다.  
암호화되거나 DRM·배포용 제한이 걸린 문서는 우회하지 않고 오류 메시지로 알려주며, 로그와 오류 메시지에는 문서 본문이나 셀 값을 남기지 않습니다.

---

## 개발

```bash
uv sync
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run python tools/license_check.py
```

CI는 Windows, macOS, Linux × Python 3.10~3.13에서 테스트, 린트, strict mypy, 런타임 의존성 라이선스 검사를 돌립니다.  
기여 방법은 [CONTRIBUTING.md](https://github.com/bullbearbull/AutomaticETL/blob/main/CONTRIBUTING.md)를 참고해 주세요.

## 라이선스

[Apache-2.0](https://github.com/bullbearbull/AutomaticETL/blob/main/LICENSE) · [서드파티 오픈소스 고지 (`THIRD_PARTY_NOTICES.md`)](https://github.com/bullbearbull/AutomaticETL/blob/main/THIRD_PARTY_NOTICES.md)

<sub>Hancom과 한/글은 (주)한글과컴퓨터의, Microsoft·Office·Word·PowerPoint·Excel은 Microsoft Corporation의 상표 또는 등록상표입니다. 이 프로젝트는 두 회사와 관계가 없으며, 지원하는 파일 형식을 설명하려고 이 이름을 씁니다.</sub>
