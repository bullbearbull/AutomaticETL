# Changelog

이 문서는 [Keep a Changelog](https://keepachangelog.com/ko/1.1.0/) 형식을 따릅니다.

## [Unreleased]

### Added

- **적재한 DB와 적재 계획의 형식 문서 (`docs/loaded-database-format.md`)**: 만든 DB와 JSON을 다른 프로그램이 읽을 때 보는 문서. 업무 표와 관리 표의 열, 적재 계획과 결과의 항목, 정해진 값의 뜻, SQL로 읽는 예시, 형식이 바뀔 때 알리는 방법을 적음. 실제로 만든 DB나 코드와 다르면 테스트가 실패함

### Changed

- **새 웹 화면을 첫 화면으로 (`ui/server.py`)**: `autoetl ui`로 열리는 첫 주소(`/`)를 새 화면으로 바꾸고, 예전 화면은 `/classic`에 한 버전 동안 유지. 미리 보기 때 쓰던 `/next/` 주소도 그대로 동작
- **`pypdf` 7.2.0 이상 사용 (`pyproject.toml`, `parser/pdf/extractor.py`)**: 최소 버전을 5.0에서 7.2.0으로 올리고, 새 버전이 글자를 넘기는 방식에 맞춰 PDF 표의 칸과 줄을 전과 같이 나눔. 숫자·영문 뒤나 문장부호 앞에 빈칸이 끼던 한글 PDF의 띄어쓰기도 원문에 더 가까워짐(`1 번이에요 .` → `1번이에요.`)

### Fixed

- **이미 있는 DB에 파일을 이어서 저장할 때의 문제 수정 (`core/load_planner.py`, `core/db_loader.py`)**:
  - `회원번호`의 일부를 떼어 `회원번호_code_0`처럼 따로 둔 열을 이번 파일로 채우지 못해도(번호·코드의 모양이 앞 파일과 다르거나 원본 열을 가릴 때) 이어서 저장. 그 열은 비워 두고 알려 줌
  - 이미 있던 행의 번호가 바뀌면, 따로 떼어 둔 열에 예전 번호의 조각이 남지 않음
  - `단가 × 수량`인 `합계`처럼 다른 열로 계산할 수 있는 열도 앞서 만든 표에 있으면 저장. 지금까지는 그런 열을 빼고 저장해, 고친 행에 예전 합계가 남거나 새 행의 합계가 비거나 저장이 멈췄음. 이미 그렇게 저장한 DB는 새 DB에 앞서 저장한 파일부터 차례로 다시 저장하면 바로잡힘
  - 꼭 채워야 하는 열에 넣을 값이 없으면 내부 오류로 끝나지 않고, 표와 열의 이름과 할 일을 알리고 멈춤. 이 버전보다 먼저 만든 DB는 떼어 둔 열이 빈칸을 받지 않아 이 안내가 나오거나 그 열을 채우지 못한 행이 격리함에 남을 수 있으며, 새 DB에 앞서 저장한 파일부터 차례로 저장하면 됨
  - 이 버전보다 먼저 만든 DB에 처음 이어서 저장할 때는 열이 같아도 스키마 변경(드리프트) 알림이 한 번 나올 수 있음
- **앞서 만든 표에 이어서 저장할 때 그 표의 대표 키와 연결을 따름 (`core/append_plan.py`, `core/stored_tables.py`, `core/load_planner.py`, `core/db_loader.py`)**:
  - 지금까지는 파일마다 키를 새로 정했음. 그래서 행이 적거나 값이 겹치는 파일은 앞 파일과 키가 달라져, 저장이 내부 오류로 끝나거나 앞서 저장한 행을 엉뚱하게 고칠 수 있었음. 이제 DB에 있는 키로 같은 행을 찾아 고치고, 자동 번호는 이어서 매김
  - 표끼리 이어진 열도 DB에 있는 연결을 따름. 부모 표에 없는 값이 든 행은 그 행만 격리
  - 앞서 코드로 바꿔 저장한 키는 이번에도 같은 방법으로 바꿔 서로 이어짐
  - 따를 수 없는 파일은 저장하기 전에 멈추고 표와 열의 이름과 할 일을 알림. 키로 쓰는 열이 파일에 없거나, 같은 키가 한 파일에 두 번 이상 나오거나, DB가 스스로 계산하는 열이 파일에 있거나, 이어진 두 표 가운데 한쪽만 가리려 할 때임
  - 표에 키가 없으면 모두 새 행으로 더하고 그렇게 했다고 알림
  - DB의 제약에 걸려 저장하지 못하면 내부 오류로 끝나지 않고 걸린 열의 이름을 알림
- **앞서 만든 표에 이어서 저장할 때 그 표의 열 형식을 따름 (`core/append_types.py`, `core/stored_tables.py`, `core/db_loader.py`)**:
  - 지금까지는 정수·날짜·글자 같은 열의 형식도 파일마다 새로 정했음. 그래서 앞 파일에서 정수였던 열에 소수나 글자가 섞여 오면, DuckDB와 PostgreSQL에서는 저장이 내부 오류로 끝나거나 `1.25`가 `1`로 바뀔 수 있었음. 이제 이번 파일의 값을 DB에 있는 형식으로 바꿔 저장
  - 형식에 맞지 않는 값이 든 행은 그 행만 격리하고, 어느 열의 값이 몇 행에서 맞지 않는지 알림. SQLite는 형식이 다른 값도 받으므로 파일에 적힌 그대로 저장하고 몇 개인지 알림
  - 소수 자릿수에 맞춰 반올림하거나 날짜 열이라 시각을 뺀 값이 있으면 몇 개인지 알림
  - 새로 만드는 표가 이미 있는 표를 가리키면, 잇는 열을 그 표의 키와 같은 형식으로 만듦
  - 앞서 날짜나 숫자로 저장한 열을 이번에 가리려 하면 저장하기 전에 멈추고 할 일을 알림. 가린 값은 글자라서 그 열에 들어가지 않음(SQLite 제외)
  - 관리 표를 만들지 않는 설정(`--no-management-tables`)일 때 저장하지 않은 행을 격리함에 두었다고 잘못 알리지 않음
- **앞서 다른 열의 글에서 떼어 둔 열을 이어서 저장할 때도 같은 규칙으로 채움 (`core/append_pieces.py`, `core/split_rules.py`, `core/load_planner.py`, `core/db_loader.py`)**:
  - 지금까지는 글의 어느 자리를 떼어 따로 둘지도 파일마다 새로 정했음. 그래서 행이 몇 개뿐이거나 모양이 조금 다른 파일에서는 `회원번호_code_0` 같은 열이 비거나 앞 파일과 다른 자리의 값이 들어갔음. 이제 DB의 `_etl_column_registry`에 적어 둔 규칙으로 같은 자리를 떼어 채움. 이미 그렇게 저장한 DB는 새 DB에 앞서 저장한 파일부터 차례로 다시 저장하면 바로잡힘
  - 다른 표와 이은 열(`거래번호`에서 떼어 `지점` 표와 이은 `지점코드` 등)은 그 표의 파일이 없어도 채움. 이어진 표에 없는 값이 섞여 있으면 그 행에서만 비우고 몇 개인지 알림
  - 앞서 떼어 낸 것과 모양이 다른 값은 원본 열에 그대로 저장하고, 떼어 둔 열은 비운 뒤 몇 개인지 알림
  - 이렇게 이은 열을 코드로 바꿔 저장한 DB에는 이어서 저장할 수 없던 문제 수정
  - 관리 표 없이 저장한 DB처럼 무엇을 넣은 열인지 기록이 없으면, 고친 행에 앞서 저장한 값이 남는 열의 이름을 알림
- **`autoetl load --db postgresql://…`에서 `--engine postgres`를 빠뜨리면 그 주소를 이름으로 한 파일을 만들지 않고 알림 (`core/db_loader.py`)**
- **결과와 안내에 DB 주소를 적을 때 비밀번호를 `***`로 표시 (`core/db_loader.py`, `cli.py`)**: `autoetl load`와 `autoetl catalog`의 출력과 JSON, `DbLoadResult.db_target`에 적용. 파일 경로는 그대로 표시
- **개인정보를 가리고 저장해도 이름 등이 남던 경우 수정 (`core/load_planner.py`, `core/db_loader.py`, `core/embedded_values.py`, `core/ip_addresses.py`, `core/personal_values.py`, `core/stages/s07_sensitivity.py`, `ui/`)**:
  - **예전에 만든 DB는 다시 만들어야 함**: 이 버전보다 먼저 개인정보를 가리고 저장한 DB(`.sqlite`·`.duckdb`·PostgreSQL)에는 이름 등이 남아 있을 수 있으니, 원본 파일로 새 DB를 다시 만들어야 함. 예전 DB에 이어서 저장하면 이미 들어간 값은 바뀌지 않음
  - 표의 대표 키나 다른 표와 잇는 열이 개인정보면 `autoetl load --mask-pii`와 새 화면의 **가리고 저장하기**가 그 열을 알아볼 수 없는 코드로 바꿔 저장. 같은 값은 같은 코드가 되므로 표 사이의 연결은 그대로 유지
  - 파일 이름처럼 규칙이 있는 글 열에 보호하는 이름·전화번호·이메일 등이 들어 있으면 글 전체를 함께 코드로 바꿔 저장하고, 새 화면의 저장 확인 창과 표 구조에 그 열과 이유를 표시. 파일 이름·폴더 경로·웹 주소는 모양이 제각각이어도 살펴봄
  - `주문자`·`예약자`·`환자명`처럼 사람 이름을 담는 열 제목을 더 많이 알아보고, `성 명`처럼 띄어 쓴 제목도 알아봄
  - 제목만으로는 알 수 없는 열도 값의 모양을 보고 찾음. `고객`·`담당`·`직원`처럼 회사나 부서를 적기도 하는 열은 값에 한국 사람 이름이 들어 있으면, `배송지`처럼 제목에 `주소`가 없는 열은 값이 번지까지 적은 주소면 가림. 찾아낸 열 가운데 그대로 두어야 할 열이 있으면, 새 화면에서는 표 구조에서 가릴 열만 고른 뒤 **그대로 저장하기**를 누르고 명령어에서는 `--mask-pii` 대신 `--overrides`를 쓰면 됨
  - `생년 월일`·`계 좌 번 호`처럼 띄어 쓰거나, 줄을 바꾸거나, `생년.월.일`처럼 기호로 나누어 적은 제목도 붙여 쓴 제목과 똑같이 알아봄. 지금까지는 그런 열의 생년월일·계좌번호가 가리고 저장해도 남았음
  - `가상로 3길 12`처럼 길 이름을 띄어 쓴 주소와, `산 1-2`·`지하 12`처럼 번지 앞에 말이 붙은 주소도 제목이 `주소`가 아닌 열에서 찾음
  - 여권번호·운전면허번호·개인통관고유부호를 주민등록번호와 같은 등급(`L3`)으로 보고 가림(`SensitiveType`의 `identity_number`)
  - `가상로 12 101호`처럼 지역 이름 없이 적은 주소를 가릴 때 번지와 호수가 남지 않음
  - IP 주소를 이름·전화번호와 같은 등급(`L2`)으로 보고 가림. 지금까지는 `L1`이라 `autoetl load --mask-pii`로 저장해도 그대로 남았음. IPv4는 `192.0.2.***`, IPv6은 `2001:db8:0:***`처럼 앞부분만 남김. 파일 이름이나, 접속 기록처럼 모양이 일정한 글에 IP 주소 열의 값이 들어 있으면, 이름이나 전화번호처럼 그 글 전체를 코드로 바꿈. 자유롭게 쓴 글에 든 주소는 이름과 마찬가지로 남을 수 있으니 그런 열은 직접 골라 가려야 함
  - IPv6 주소와, 포트나 네트워크 길이가 붙은 주소(`192.0.2.8:443`)도 IP 주소로 알아봄. 제목이 버전이나 조항 번호인 열(`app_version`, `조항번호`)은 값이 `2.0.1.5`처럼 생겼어도 IP 주소로 보지 않음
  - IP 주소가 대표 키나 다른 표와 잇는 열이면 코드로 저장하므로, 주소를 그대로 저장해 둔 표에는 가리고 이어서 저장할 수 없음. 저장하기 전에 멈추고 알리며, 새 DB에 앞서 저장한 파일부터 차례로 저장하면 됨
  - 새 화면의 **표 연결**에서 저장한 DB에 만들지 않는 연결을 따로 표시하고, 예전 화면은 값이 실제로 바뀐 열에만 "보호 설정됨"을 표시
- **제목 줄과 칸 수가 다른 CSV 행은 저장하지 않고 몇 번째 줄인지 알림 (`core/csv_rows.py`, `core/multi_context.py`, `core/db_loader.py`)**:
  - 쉼표나 줄바꿈이 든 칸을 큰따옴표로 묶지 않으면 그 행의 칸 수가 달라짐. 지금까지는 그런 행을 알리지 않고 저장해 뒤의 값이 옆 열에 들어가거나 빠질 수 있었고, 옆 열로 간 이름·전화번호는 가리고 저장해도 가려지지 않을 수 있었음
  - 이제 그런 행은 저장하지 않고, 결과에 파일의 줄 번호와 할 일을 알림. 격리함에는 줄 번호와 칸 수만 남기고 행의 내용은 적지 않음(`error_category`의 `misaligned_row`)
  - 따옴표가 닫히지 않아 뒤의 행까지 한 칸으로 읽히거나 절반이 넘는 행의 칸 수가 제목 줄과 다르면, 저장하기 전에 멈추고 살펴볼 곳을 알림. 제목 줄에는 없는 쉼표가 모든 행의 끝에 하나씩 더 있는 파일도 이제 멈추므로, 그 쉼표를 지우거나 제목 줄 끝에도 쉼표를 넣어야 함
  - 어긋난 줄은 메모장 같은 글 편집기에서 고치라고 안내함. 엑셀 같은 프로그램에서 열어 그대로 다시 저장하면 줄마다 칸 수가 같아져, 값은 밀린 채로 남고 어긋난 자리를 찾을 수 없음. 새 화면도 멈춘 CSV는 고칠 줄이나 살펴볼 곳을 보여 줌(`frontend/src/features/database`)
  - 엑셀이 끝 열이 빈 구간에서 쉼표를 빼고 저장한 CSV는 모두 저장하고, 빈 칸으로 채운 줄이 몇 번째 줄인지 결과에 알림
  - **예전에 만든 DB는 살펴봐야 함**: 이 버전보다 먼저 이런 CSV를 저장한 DB에는 값이 다른 열에 들어 있을 수 있으니, CSV를 고친 뒤 새 DB를 다시 만들어야 함
- **첫 자료 줄이 열 제목으로 읽혀 사라지거나, 진짜 열 제목을 놓치던 문제 수정 (`core/header_rows.py`, `core/stages/s00_ingest.py`, `core/stages/s07_sensitivity.py`, `core/multi_context.py`, `core/db_loader.py`, `parser/xlsx/elements.py`)**:
  - 날짜·숫자 칸에 `미정`·`협의` 같은 글이 든 첫 자료 줄이나, 제목 줄이 없는 CSV와 엑셀 표의 첫 줄을 열 제목으로 읽을 수 있었음. 그 행은 알리지 않고 빠졌고, 거기 적힌 이름·전화번호는 열 이름이 되어 가리고 저장해도 남았음
  - 열 제목 위에 문서 이름, 작성일, 여러 열을 묶는 제목(`고객정보`, `실적`)이 있는 CSV와 엑셀 표는 그 줄을 열 제목으로 읽을 수 있었음. 열 이름이 `col_2`처럼 되고, 제목을 보고 찾는 이름·생년월일·계좌번호·주소가 가리고 저장해도 남았음
  - 이제 둘째 줄부터는 `1분기` 아래의 `매출`·`이익`처럼 제목이라는 근거가 있을 때만 제목으로 읽음. 첫 줄에 아래 자료와 모양이 같은 전화번호·이메일·날짜·코드가 있으면 제목 줄이 없는 표로 보고, 첫 줄부터 저장하며 열 이름을 `col_1`처럼 지음
  - 첫 줄이 문서 이름이나 묶음 제목이면 그 아래에서 열 제목을 찾음. 제목이 여러 줄이면 열마다 맨 아래에 적은 제목을 쓰고(지금까지는 마지막 줄이 빈 열은 `col_3` 같은 이름이 됨), 가려야 할 열은 그 위의 제목도 보고 찾음
  - 엑셀에서 옆으로 합친 제목은 그 아래 모든 열의 이름으로 씀(`주소`, `주소_2`). 지금까지는 둘째 열부터 `col_4` 같은 이름이 되어, 가려야 할 열인지 알아보지 못할 수 있었음
  - 제목을 두 줄 이상으로 읽었거나, 제목 줄이 없는 표로 보았거나, 제목이 빈 열이 절반 이상이면 저장 결과에 알림
  - **예전에 만든 DB는 살펴봐야 함**: 이 버전보다 먼저 저장한 DB에서 열 이름이 사람 이름이나 전화번호 같은 값이거나, `col_2`처럼 지은 열에 생년월일·계좌번호 같은 개인정보가 있으면, 원본 파일로 새 DB를 다시 만들어야 함

## [0.2.0-beta.4] — 2026-11-24 (`0.2.0b4`)

한컴/정부 보도자료 PDF의 점선 표·그림자 중복·Type0 CIDFont 폭·다단 오탐과 macOS NFD 한글 번들 파일명 문제를 해결한 베타 릴리스.

### Fixed

- **한컴/정부 보도자료 PDF 표·텍스트·레이아웃 파싱 및 한글 번들 다운로드 개선 (`parser/pdf/`, `parser/contracts.py`, `parser/exporters.py`, `parser/ui/server.py`)**:
  - `0.36pt` 점선 스트로크(`m ... l S`)로 그려진 표 내부 가로·세로 경계선 자동 복원 및 `m l l l h f*` 채움 다각형의 `RawVectorRect` 변환·셀 단위 음영/색상 경계 행 복원 구현
  - `col_span` 포함 묶음 행 분할 허용 및 다중 열 앵커 밴드 가드 도입으로 2줄 셀(`산업·중소기업 및 에너지`, 2줄 `비고`) 3행 파편화 및 강조 박스 내부 2행 합침(`부정수급 적발건수`/`적발금액`) 해소
  - 그림자·의사 볼드(faux-bold) 중복 텍스트(`참고참고 1 1`) 제거, Type0 CIDFont `/W`+`/ToUnicode` 실측 폭·숫자 `1` 고정폭·`Tz` 수평 축척·글꼴 전환 공백 보존으로 한국어 오공백(`2025 년`, `심의 ·의결 하였다 .`) 및 공백 탈락(`부처자체`) 해소
  - 한국어 한컴 위첨자(`1｣`, `**`, `※`) 인라인 병합, 전폭 표/시각 영역 기준 수평 밴드 분할로 표 중심 페이지의 다단(`multi_column_layout`) 오탐 차단, 한국어 제목(`참고 N`, `[❶ ...]`, `H2hdrM`) 및 목록 기호(`ㅇ `, `▸`, `➊~➍`) 인식 보강
  - `DocumentMetadata.source_path`·업로드 파일명 macOS NFD→NFC 정규화 및 `/api/download/` RFC 5987 `filename*=UTF-8''...` 헤더 적용으로 한글 ZIP 번들 파일명 깨짐(`___________2026...`) 수정

## [0.2.0-beta.3] — 2026-11-24 (`0.2.0b3`)

실제 DB 적재 엔진(SQLite·DuckDB·선택 PostgreSQL)·디폴트 데이터 관리 테이블 4종·인라인 스키마 확정·S7 PII 탐지·DuckDB 실제 시험 적재 검증·로컬 웹 UI 전면 개편을 포함한 베타 릴리스.

### Added

- **S7 결정론적 PII·민감 컬럼 탐지 엔진 구현 (`core/stages/s07_sensitivity.py`)**:
  - 주민등록번호·외국인등록번호·사업자등록번호·카드번호(Luhn)·계좌번호·전화번호·이메일·성명·생년월일·주소·IP를 원본 값 노출 없이 결정론 탐지해 `analyze` 리포트·`TableLoadStrategy.sensitive_columns`·`security_isolation` 점수에 연동
- **결정론 스키마 마지막 10% 확정(`SchemaOverrideSpec`) + 실제 DB 적재 엔진 및 디폴트 데이터 관리 테이블 4종 (`core/db_loader.py`, `load_planner.py`, `cli.py`, `parser/ui/`)**:
  - 추가 코어 의존성 0개로 **SQLite(`.sqlite`) · DuckDB(`.duckdb`) · 선택 PostgreSQL(`psycopg`)**에 실제 변환·캐스팅·PII 마스킹/해시·위상 적재(`UPSERT`/`WATERMARK`/`APPEND`)를 수행하는 `load_tables` / `autoetl load` 구현
  - 사용자가 UI·CLI·SDK에서 DB 저장 영문 컬럼명, 물리 `UNIQUE` 제약 확정(시험 적재 중복 검증 연동), 개인정보 보호 정책(`none`/`mask`/`hash`), 오류·고아 행 정책(`quarantine`/`reject_all`)을 확정·재검증할 수 있도록 확장
  - 모든 DB 적재 시 기본 생성되는 **데이터 관리·리니지 테이블 4종**(`_etl_load_batches` 적재 배치 이력, `_etl_datasets` 데이터 고유 ID·데이터 종류 자동 분류·원본 SHA-256·스키마 지문, `_etl_column_registry` 원본 한글명↔DB 영문명·역할·PII 사전, `_etl_quarantine_rows` 오류·고아 행 PII 안전 격리함)과 행 단위 출처 컬럼(`_etl_batch_id`, `_etl_dataset_id`, `_etl_loaded_at`) 기본 적용
  - 동일 파일 중복 적재 방지(SHA-256), 스키마 변경(드리프트) 감지 및 신규 컬럼 자동 진화, 카탈로그 조회(`inspect_db_catalog` / `autoetl catalog`), FK 무결성 보호 역순 배치 롤백(`rollback_batch` / `autoetl catalog --rollback`) 구현

### Changed

- **로컬 웹 UI 전면 개편 — 직관적 흐름·세부 설정 접기·쉬운 한국어 네이밍·1클릭 DB 저장 (`parser/ui/app.html`, `parser/ui/server.py`)**:
  - 상단 3모드를 `문서 글·표 추출` · `엑셀·CSV 구조 분석` · `문서 내용 검색`으로 단순화하고, 파일 드래그앤드롭과 단일 실행 버튼만 전면에 배치(페이지 범위·청크 크기·코드 분리·AI 리랭커·SQL 등 고급 옵션은 `세부 설정` 접이식으로 정리)
  - `OLTP/3NF`, `기수성`, `서로게이트 키`, `워터마크`, `EvidencePack`, `BM25` 등 전문 용어를 일상 한국어(`일반 서비스용`, `표 연결 관계`, `자동 번호 키`, `날짜 기준 추가`, `관련도 %`)로 전면 개선하고, DuckDB 검증·개인정보 감지 배지·동의어 입력·문서 속 표 즉시 미리보기 추가
  - `엑셀·CSV 구조 분석` 내 인라인 항목 확정(DB 저장 이름·중복 금지·개인정보 보호 정책, 재업로드 없는 세션 재검증) 및 `DB로 저장하기` 탭(`POST /api/etl/load-db`, `.sqlite`/`.duckdb` 내려받기, 데이터 관리 대장·격리함 실시간 조회) 추가

### Fixed

- **정형 ETL 실제 시험 적재 검증 및 정직한 무결성 채점 (`load_planner.py`, `multi_analyze.py`, `contracts/schema.py`)**:
  - `ValidationSummary`가 더 이상 DDL 파싱 성공만으로 `trial_load_ok=true`/`constraint_violation_count=0`을 하드코딩하지 않고, 격리 DuckDB에서 실제 변환·캐스팅·`VARCHAR` 길이·`INT4` 범위·PK 유일성·물리 FK anti-join 시험 적재를 수행해 `trial_load_executed`, `cast_failure_count`, `pk_violation_count`, `fk_violation_count`, `data_loss_rate`를 정직하게 산출
  - 물리 FK 고아 행(`orphan_rows > 0`)이 존재하면 `trial_load_ok=false`, 무결성 점수 감점, 고아 행 정제·격리 경고 자동 출력
- **PostgreSQL DDL · 적재 플랜 · ERD 정합성 및 실행 가능성 보완 (`core/ddl/postgres.py`, `load_planner.py`)**:
  - `DECIMAL` 물리 타입(`balance` 등 천단위 쉼표 포함 숫자)이 의미 타입과 무관하게 `strip_currency_and_comma` 변환식을 생성하도록 수정(`$` 통화 기호 포함)
  - 서로게이트 PK에 `BIGINT GENERATED ALWAYS AS IDENTITY NOT NULL`을 생성·검증해 실제 PostgreSQL `INSERT` 시 `23502` NOT NULL 오류 방지
  - 표본에서 우연히 유일한 컬럼(`postal_code` 등)을 `CREATE UNIQUE INDEX`로 자동 승격하지 않고 리포트·노트의 '표본 관측 유일 후보' 권고로 전환해 운영 적재 시 `23505` 충돌 방지
  - `resolve_postgres_column_types` 단일 진실 원천(SSOT)을 도입해 `ddl.sql`, `load_plan.json`의 `type_cast`, `erd.mmd`의 타입·정밀도·길이가 100% 일치하도록 통일
  - `C3_ANALYTICS` 선언적 파티셔닝을 실제 실행 가능한 `PARTITION BY RANGE (...)` DDL(파티션 키를 복합 PK에 포함, 하위 단일 FK 참조 부모 테이블은 보류)로 정합화
  - 해시 치환된 한글·비ASCII 컬럼에 `COMMENT ON COLUMN` DDL을 자동 생성하고 `TableLoadStrategy.source_encoding`에 감지 인코딩(CP949/UTF-8 등) 기록
- **엄격한 타입 판별·패턴 분해·예외 처리 개선 (`builtin.py`, `s03_types.py`, `string_pattern.py`, `column_classifier.py`, `multi_context.py`)**:
  - `BOOLEAN` 탐지를 정규 쌍(`{Y,N}`, `{Yes,No}`, `{예,아니오}`, `{O,X}`, `{True,False}`) 매칭으로 엄격화해 `{Y,N,x}`/`{x,y}` 오분류 차단
  - 단일 연도 표본(예: `2026`만 존재)에서도 연도·년월·년월일 토큰을 고정 리터럴로 묶지 않고 가변 슬롯 `{year}`(`([0-9]{4})`)로 유지하며, 추출식을 `NULLIF(regexp_extract(...), '')`로 감싸 미매칭 시 빈 문자열 대신 `NULL` 반환
  - 2자리 소수 고유값(`01`/`02`)의 `month` 오명명 방지, 전화번호 컬럼 과도 분해 차단, 1:1 단일 슬롯 중복 컬럼(`customer_id_code_0`) 및 OLTP 이행적 슬롯 FK 생략
  - 헤더만 존재하는 빈 CSV 입력 시 내부 오류 대신 명확한 한국어 안내 `InputError` 반환
- **PDF 배경색 헤더 표 첫 데이터 행 누락 수정 (`parser/pdf/geometry.py`, `extractor.py`, `tables.py`)**:
  - PDF 비선 색상 연산자(`g`/`rg`/`k`)를 추적해 흰색·연회색 바탕 및 표 전체 배경 사각형을 제외하고, 헤더 음영·색상·굵기·수치 신호를 종합 판정해 1행 헤더 표의 첫 데이터 행이 헤더로 흡수되는 현상 수정
- **원문 문서 인덱스 `--replace` 경로 교체 및 검색 투명성 보완 (`docindex/store.py`, `cli.py`)**:
  - `autoetl index --replace`가 `sha256`뿐 아니라 동일 `source_path` 구버전 문서도 단일 SQLite 트랜잭션 안에서 원자적으로 삭제·교체하도록 수정(파싱 실패 시 기존 버전 유지)
  - 소규모 코퍼스(문서 1~2건) 음수 IDF에 대한 어휘 커버리지 보정 및 BM25 소수점 4자리 출력, 도메인 동의어 확장(`synonyms`/`--synonyms`), 후보 0건 시 `fts5_no_candidates` 모드 및 안내 메시지 추가

## [0.2.0-beta.2] — 2026-11-24 (`0.2.0b2`)

로컬 웹 UI 3번째 탭(원문 문서 인덱스·검색·목차 뷰어·DuckDB 표 SQL)과 실측 기반 CPU ONNX 리랭커 최적화를 포함한 베타 릴리스.

### Added

- **로컬 웹 UI 3번째 모드 — 원문 문서 인덱스 · 검색 (`autoetl ui`)**:
  - 다중 문서(PDF·DOCX·PPTX·XLSX·HWPX·HWP·DOC·PPT) 업로드 및 SQLite FTS5 인덱스 구축(`POST /api/docindex/build`) + `.sqlite` 인덱스 다운로드(`/api/download/<token>`)
  - 0MB FTS5 및 선택 로컬 CPU ONNX 리랭커 전환 원문 검색(`POST /api/docindex/query`), 클릭형 목차 트리·원문 전체 뷰어(`POST /api/docindex/section`), 추출 표 격리 DuckDB 읽기 전용 SQL 플레이그라운드(`POST /api/docindex/table-sql`)
- **`autoetl doctor` 원문 문서 인덱스 및 선택 CPU ONNX 리랭커(`onnxruntime`·`tokenizers`) 준비 상태 점검 항목 추가**

### Changed

- **CPU ONNX Cross-Encoder 리랭커 실전 최적화 (`src/autoetl/docindex/reranker.py`)**:
  - HuggingFace 표준 `onnx/model_int8.onnx` 상위 폴더 `tokenizer.json` 자동 탐색 및 아키텍처별 패딩 토큰 ID(`XLM-RoBERTa <pad>=1`, `BERT [PAD]=0`) 동적 판별
  - 30KB 이상 장문 섹션 전체에서 질의 어휘 밀집 창을 우선 선별하는 질의 기반 슬라이딩 창(`max_windows=3`)과 길이 버킷 정렬 배치 + `ORT_ENABLE_ALL` 적용으로 2-코어 CPU 추론 속도 26~35% 단축 및 장문 후반부 재현율 개선
  - `jinaai/jina-reranker-v2-base-multilingual` (INT8 ~280MB, 한국어·다국어) 권장 모델 목록 추가

## [0.2.0-beta.1] — 2026-11-24 (`0.2.0b1`)

0MB 결정론 다중 테이블 ETL 엔진과 VectorDB 없는 원문 문서 인덱스·리트리벌 엔진을 추가한 두 번째 베타 릴리스.

### Added

- **결정론 다중 테이블 ETL 분석·관계도·최적 DB 적재 계획 엔진 (0MB AI, Milestones E1–E5)**:
  - 다중 파일·다중 시트 격리 DuckDB 컨텍스트(`MultiTableContext`): CSV·TSV·다중 시트 XLSX·메모리 표를 단일 잠금 DuckDB 세션의 스키마별(`t0..tN`) 테이블로 일괄 적재
  - 10종 정밀 칼럼 유형 분류 및 S4 심화 통계(`s04_stats`, `column_classifier`): 인덱스/순번, 이산·연속 수치형, 명목·서열 범주형, 날짜(한국어 날짜 포함), 규칙 문자열, 코드, 자유 텍스트, 불리언 및 결측치 프로파일링
  - 결정론 규칙 문자열 내부 분해기(`analyze_string_pattern`): 공통 고정부와 가변 슬롯 분리, 슬롯별 세부 유형·정규식·DuckDB/PostgreSQL `regexp_extract` 추출식 생성
  - 내부·교차 테이블 관계 분석 및 최적 PK 선정(`relations_multi`, `pk_selector`): FD·상관·산술 파생·범주 계층, 테이블 간 FK(규칙 문자열 가변 슬롯 속 숨은 FK 포함), 피참조 횟수 기반 단일/복합 PK 및 서로게이트 키 권고
  - 최적 DB 스키마 채점·위상 적재 플랜·번들 내보내기(`load_planner`, `analyze_tables`): 목적(`oltp`/`analytics`/`archive`)별 후보 채점, `sqlglot` 재파싱 검증 PostgreSQL DDL + 인덱스 DDL, Kahn 위상 적재 순서, `UPSERT`/`WATERMARK`/`APPEND` 증분 전략, Mermaid ERD(`erd.mmd`) 및 한국어 분석 리포트(`analysis_report.md`)
  - CLI(`autoetl analyze <dir|files...> --out ./etl_plan`), 최상위 Python SDK(`autoetl.analyze_tables`), 로컬 웹 UI(`autoetl ui` 다중 테이블 ETL 분석 모드 + `/api/analyze-tables` + ZIP 다운로드)
- **VectorDB 없는 원문 문서 인덱스·리트리벌 및 선택 초경량 CPU ONNX 리랭커 (Milestones D1–D2)**:
  - `src/autoetl/docindex/`: 0MB 기본 **SQLite FTS5(한글 2-gram + 공백 혼합 토크나이저) + 제목 계층 목차 트리 + 원문 섹션 전체 조회 + 격리 DuckDB 표 SQL(`SELECT/WITH` 읽기 전용 검증)** 엔진(`DocumentIndex`, `build_document_index`, `EvidencePack`)
  - 선택 초경량 CPU ONNX Cross-Encoder 리랭커(`OnnxCrossEncoderReranker`): `bge-reranker-v2-m3(-ko)` / `bge-reranker-base` 등 100M–280M INT8 모델 지연 로딩, 장문 슬라이딩 창 최대 점수 집계, 원문 전체 무손실 반환
  - 프레임워크 비종속 에이전트/MCP 표준 도구 인터페이스(`DocumentToolkit` — `search_documents`, `get_outline`, `read_section`, `list_tables`, `query_table` 5종 + JSON Schema 스펙 + 단일 디스패처) 및 CLI(`autoetl index`, `autoetl query`)

### Changed

- **서비스 아키텍처 다이어그램 v0.2 갱신**: `assets/architecture.svg`·`assets/architecture.en.svg`를 3-트랙 구조(정형 ETL 0MB · 비정형 파싱 + 선택 OCR/VLM · 원문 문서 인덱스 0MB + 선택 CPU ONNX 리랭커)로 전면 개편

### Fixed

- **공개 실무 데이터(Northwind 11 CSV · Financial Sample XLSX · PDF/DOCX/PPTX/HWPX/HWP) 실전 검증 보완**:
  - 비인용 쉼표가 섞인 비표준 CSV에서 DuckDB 기본 dialect 스니퍼 실패 시 완화 파서(`strict_mode=false, null_padding=true, ignore_errors=true`) 자동 복구 및 경고 기록
  - 영문 우편번호(`EC1 4SD`) 등이 첫 데이터 행에 있을 때 2행 다중 헤더로 오인하던 문제 해결(2행 이상 헤더 판정에 텍스트 엄격 과반 `> 0.5` 요구)
  - 영문 Title-Case 단어(`January`, `High`) 및 공백 2단어 인명(`Maria Anders`)이 규칙 문자열로 오분해되던 현상 차단
  - 고유값 20개 초과 반복 문자열 FK 코드(`orders.customerID`)가 `free_text`로 빠지지 않고 `code_identifier`로 인식돼 테이블 간 FK가 정확히 탐지되도록 보완
  - camelCase 키(`orderID`, `productID`) 정규화 및 연결 테이블 복합 FK·약한 개체 `(FK, line_no)` 복합 PK 가산·비식별 칼럼 불필요 `UNIQUE INDEX` 제거
  - PDF/문서 추출 표의 통화 기호(`$`, `₩`, `€`, `£`, `¥`) 포함 금액 칼럼을 `DOUBLE`/`BIGINT`로 자동 추론해 수동 `CAST` 없이 DuckDB `SUM`/`AVG` SQL 집계 지원

## [0.1.0-beta.1] — 2026-11-23 (`0.1.0b1`)

Auto Parser 중심의 첫 번째 베타 릴리스.

### Added

- **8개 문서 포맷 파서 (`src/autoetl/parser/`)**:
  - PDF (`.pdf`): `pypdf` + 자체 기하·표·이미지 추출기, 다단 읽기 순서, 격자/가로선/무선 표, 스캔 페이지 크롭, 선택 레이아웃 탐지(`Heuristic`/`ONNX PP-DocLayout`/`HTTP`) 및 OCR/VLM(`Tesseract`/`Ollama`/`OpenAI-compat`/`Hybrid`) 어댑터
  - PPTX (`.pptx`): 내장 순수 Python OOXML 파서 — 레이아웃 상속, 그룹 도형, 병합 표, 차트(`chart`/`chartEx`), 내장 `.xlsx`, SmartArt, 발표자 노트/주석, 선택 LibreOffice 렌더러
  - DOCX (`.docx`): 내장 순수 Python OOXML 파서 — 스타일 상속, 다단계 번호, 변경추적(`w:ins`/`w:del`), 병합/중첩 표, OMML 수식, 각주·미주·주석·머리글/바닥글
  - HWPX (`.hwpx`): 내장 순수 Python OWPML 파서 — 개요/번호, 격자 병합 표, 한컴 수식, 머리글/바닥글/각주/미주/숨은주석 분리, 차트·이미지
  - XLSX (`.xlsx`): 내장 순수 Python 스트리밍 파서 — `sharedStrings` 루비 제거, 날짜(1900/1904)·백분율·천단위·고정밀 소수 보존, 병합 셀·다단 헤더, 주석·차트·이미지, 암호화 OLE2 차단
  - 구형 바이너리 OLE2 (`.hwp`, `.doc`, `.ppt`): 내장 순수 Python MS-CFB 리더 + HWP 5.0 네이티브 파서 + Word/PowerPoint 97–2003 하이브리드 파서(LibreOffice 설치 시 자동 승격, 미설치 시 내장 폴백)
- **RAG 청킹 (`chunks.jsonl`)**: 제목 계층 경로(`section_path`), 페이지 범위, 표 행 무결성 분할(헤더 자동 반복), 제목 전용 섹션 보존, VLM 텍스트 통합
- **폴더 일괄 배치 (`parse_batch`)**: `autoetl parse <dir> --out <out>`, `--workers`, `--resume`(SHA-256), 오류 격리, 통합 `batch_summary.md`·`batch_manifest.json`·`all_chunks.jsonl`
- **로컬 웹 UI (`autoetl ui`)**: 무의존성 표준 라이브러리 `ThreadingHTTPServer`, `127.0.0.1` 루프백 전용 기본 강제, 오프라인 SPA, 5개 결과 탭 및 번들 ZIP 다운로드
- **환경 진단 및 Python SDK**: `autoetl doctor [--json]`, `autoetl --version`, 최상위 지연 로딩 SDK (`import autoetl`)
- **정형 CSV 분석 v0 (`autoetl analyze`)**: `--no-llm` 결정론 CSV 프로파일링 프로토타입
