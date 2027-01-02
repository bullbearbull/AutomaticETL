# 적재한 DB와 적재 계획의 형식

AutomaticETL로 만든 DB와 JSON을 다른 프로그램이 읽을 때 보는 문서입니다. 표와 열의 이름, 값의 뜻, 형식이 바뀔 때 알리는 방법을 적었습니다.

지금 형식 버전은 `0.3.0`입니다. 문서의 표와 예시는 자동 테스트(`tests/test_loaded_database_format_doc.py`)가 실제로 만든 DB와 코드에 맞춰 봅니다. 하나라도 다르면 테스트가 실패합니다.

| 결과물 | 얻는 방법 | 보는 곳 |
| --- | --- | --- |
| DB(SQLite·DuckDB 파일 또는 PostgreSQL) | `autoetl load`, 웹 화면의 **DB로 저장하기** | 1~6절 |
| 적재 계획 JSON | `autoetl analyze`에 `--out 폴더`를 붙이면 생기는 `load_plan.json` | 7절 |
| 적재 결과 JSON | `autoetl load`에 `--json`을 붙였을 때의 출력 | 8절 |
| 공시 표 | `autoetl load`에 공시 ZIP이나 그 폴더를 주면 생기는 표 | 11절 |

## 1. DB에 들어 있는 표

| 표 | 한 행의 뜻 | 있는 때 |
| --- | --- | --- |
| 업무 표(이름은 원본마다 다름) | 원본의 한 행 | 언제나 |
| 공시 표 두 개와 뷰 하나(11절) | 공시 하나, 공시에 적힌 값 하나 | 공시 원본(XBRL)을 저장한 뒤 |
| `_etl_load_batches` | 저장 한 번 | 관리 표를 끄지 않았을 때 |
| `_etl_datasets` | 그때 저장한 원본 표 하나 | 관리 표를 끄지 않았을 때 |
| `_etl_column_registry` | 그 표의 열 하나 | 관리 표를 끄지 않았을 때 |
| `_etl_quarantine_rows` | 저장하지 못해 따로 둔 원본 행 하나 | 관리 표를 끄지 않았을 때 |
| `_etl_masking_keys` | 값을 코드로 바꿀 때 쓴 비밀 키의 이름 | 값을 코드로 바꿔 저장한 뒤 |
| `_etl_key_hash_columns` | 코드로 바꿔 저장한 키 열 하나 | 키 열을 코드로 바꿔 저장한 뒤 |

- 저장 한 번을 **배치**, 그때 저장한 원본 표 하나를 **데이터셋**이라고 부릅니다. 배치는 `batch_id`로, 데이터셋은 `dataset_id`로 찾습니다.
- 이름이 `_etl_`로 시작하는 표와 열은 AutomaticETL이 관리합니다. 업무 표와 열의 이름은 언제나 글자로 시작하므로 서로 겹치지 않습니다.
- 관리 표 네 개는 `--no-management-tables`로 끌 수 있습니다. 비밀 키에 관한 표 두 개는 이 옵션과 상관없이 생깁니다.
- PostgreSQL에서는 연결의 기본 스키마에 표를 만듭니다.

## 2. 읽는 예시

지어낸 자료 두 파일을 저장하고, 이 문서에 적힌 이름만으로 읽어 봅니다. SQL은 세 DB에서 똑같이 쓸 수 있습니다.

`회원.csv`

```csv
회원번호,이름,전화번호
M001,홍길동,010-0000-0001
M002,김영희,010-0000-0002
M003,이철수,010-0000-0003
```

<details>
<summary>주문.csv (20행, 펼치기)</summary>

`주문.csv`

```csv
주문번호,회원번호,주문일,금액
1001,M002,2031-04-01,1500
1002,M003,2031-04-02,2500
1003,M001,2031-04-03,3500
1004,M002,2031-04-04,4500
1005,M003,2031-04-05,5500
1006,M001,2031-04-06,6500
1007,M002,2031-04-07,7500
1008,M003,2031-04-08,8500
1009,M001,2031-04-09,9500
1010,M002,2031-04-10,10500
1011,M003,2031-04-11,11500
1012,M001,2031-04-12,12500
1013,M002,2031-04-13,13500
1014,M003,2031-04-14,14500
1015,M001,2031-04-15,15500
1016,M002,2031-04-16,16500
1017,M003,2031-04-17,17500
1018,M001,2031-04-18,18500
1019,M009,2031-04-19,19500
1020,M003,2031-04-20,20500
```

</details>

```bash
autoetl load 회원.csv 주문.csv --db 가게.sqlite
```

1019번 주문의 회원 `M009`는 `회원.csv`에 없습니다. 그래서 그 행만 따로 두고 나머지를 저장합니다.

### 파일마다 몇 행을 저장했나

```sql
SELECT d."source_name", d."target_table", d."rows_read", d."rows_loaded", d."rows_quarantined"
FROM "_etl_datasets" AS d
JOIN "_etl_load_batches" AS b ON b."batch_id" = d."batch_id"
WHERE b."status" IN ('succeeded', 'partial')
ORDER BY d."loaded_at", d."load_order_index";
```

| source_name | target_table | rows_read | rows_loaded | rows_quarantined |
| --- | --- | --- | --- | --- |
| 회원.csv | 회원 | 3 | 3 | 0 |
| 주문.csv | 주문 | 20 | 19 | 1 |

### 주문 표에는 어떤 열이 있고 원본의 어느 열에서 왔나

```sql
SELECT "target_column", "source_column", "db_type", "data_role", "is_primary_key", "foreign_key_ref"
FROM "_etl_column_registry"
WHERE "dataset_id" = (
    SELECT d."dataset_id"
    FROM "_etl_datasets" AS d
    JOIN "_etl_load_batches" AS b ON b."batch_id" = d."batch_id"
    WHERE d."target_table" = '주문' AND b."status" IN ('succeeded', 'partial')
    ORDER BY d."loaded_at" DESC
    LIMIT 1
)
ORDER BY "column_order";
```

| target_column | source_column | db_type | data_role | is_primary_key | foreign_key_ref |
| --- | --- | --- | --- | --- | --- |
| 주문번호 | 주문번호 | int | index | 1 | NULL |
| 회원번호 | 회원번호 | varchar(24) | structured_string | 0 | 회원(회원번호) |
| 회원번호_code_0 | 회원번호 | varchar(24) | extracted_slot | 0 | NULL |
| 주문일 | 주문일 | date | temporal | 0 | NULL |
| 금액 | 금액 | decimal(7, 1) | discrete_numeric | 0 | NULL |

### 회원마다 얼마를 주문했나

```sql
SELECT m."회원번호", m."이름", COUNT(*) AS "주문수", SUM(o."금액") AS "금액합"
FROM "주문" AS o
JOIN "회원" AS m ON m."회원번호" = o."회원번호"
GROUP BY m."회원번호", m."이름"
ORDER BY m."회원번호";
```

| 회원번호 | 이름 | 주문수 | 금액합 |
| --- | --- | --- | --- |
| M001 | 홍길동 | 6 | 66000 |
| M002 | 김영희 | 6 | 54000 |
| M003 | 이철수 | 7 | 80500 |

### 어떤 행을 저장하지 못했나

```sql
SELECT "target_table", "source_row_number", "error_category", "error_column", "raw_row_json"
FROM "_etl_quarantine_rows"
ORDER BY "quarantine_id";
```

| target_table | source_row_number | error_category | error_column | raw_row_json |
| --- | --- | --- | --- | --- |
| 주문 | 19 | fk_orphan | 회원번호 | {"주문번호": "1019", "회원번호": "M009", "주문일": "2031-04-19", "금액": "19500"} |

### 이 행은 어느 파일에서 왔나

```sql
SELECT o."주문번호", d."source_name", b."status"
FROM "주문" AS o
JOIN "_etl_datasets" AS d ON d."dataset_id" = o."_etl_dataset_id"
JOIN "_etl_load_batches" AS b ON b."batch_id" = d."batch_id"
WHERE o."주문번호" = 1001;
```

| 주문번호 | source_name | status |
| --- | --- | --- |
| 1001 | 주문.csv | partial |

## 3. 업무 표

### 이름

- 표 이름은 파일 이름, 열 이름은 제목 줄에서 만듭니다. 규칙은 [README의 DB 테이블·칼럼 이름 규칙](../README.md#db-테이블칼럼-이름-규칙)에 있습니다. 제목이 여러 줄이면 열마다 맨 아래에 적은 제목을 쓰고, 엑셀에서 합친 묶음 제목은 그 앞에 붙입니다(`상반기_매출`). 제목이 빈 열은 `col_3`처럼 자리 번호로 짓고, 제목 줄이 없는 표는 모든 열을 그렇게 짓습니다.
- 엑셀은 그 파일 하나만 저장하면 시트 이름(`상품`)이 표 이름이고, 다른 파일과 함께 저장하면 앞에 파일 이름이 붙습니다(`가게_상품`). 그래서 같은 엑셀이라도 혼자 저장할 때와 함께 저장할 때 서로 다른 표에 들어갑니다. 한 시트에 표가 여러 개면 뒤에 `_1`, `_2`가 붙습니다.
- 원본 이름과 DB 이름의 짝은 `_etl_column_registry`의 `source_column`과 `target_column`에 있습니다. 이름을 짐작하지 말고 여기에서 찾아 주세요.
- 이름에 한글이 들어갈 수 있으니 SQL에서는 큰따옴표로 감쌉니다.
- 열은 순서가 아니라 이름으로 읽어 주세요. 나중에 저장한 파일에 새 열이 있으면 표의 맨 뒤에 더해지고, 앞서 저장한 행의 그 칸은 NULL입니다. 새 파일에 없는 열은 지우지 않고, 이미 있던 값도 그대로 둡니다.

### 행마다 붙는 이력 열

| 열 | 형식 | NULL | 뜻 |
| --- | --- | --- | --- |
| `_etl_batch_id` | 글자 | 없음 | 이 행을 마지막으로 쓴 배치 |
| `_etl_dataset_id` | 글자 | 없음 | 이 행을 마지막으로 쓴 데이터셋 |
| `_etl_loaded_at` | 글자 | 없음 | 그 배치의 `loaded_at`과 같은 시각 |

`--no-audit-columns`를 붙이면 이력 열 없이 표를 만듭니다. 그렇게 만든 표에 나중에 이력 열을 더하면, 먼저 있던 행의 세 칸은 다시 저장할 때까지 NULL입니다. 외래 키는 걸지 않습니다.

### 값의 형식

첫째 열은 적재 계획의 `physical_type`입니다.

| 값 | SQLite | DuckDB | PostgreSQL |
| --- | --- | --- | --- |
| `integer` | INTEGER | INTEGER, BIGINT | INT, BIGINT |
| `decimal` | REAL | DECIMAL(p, s), DOUBLE | DECIMAL(p, s), DECIMAL |
| `float` | REAL | DOUBLE | DOUBLE PRECISION |
| `boolean` | INTEGER | BOOLEAN | BOOLEAN |
| `string` | TEXT | VARCHAR | VARCHAR(n), TEXT |
| `date` | TEXT | DATE | DATE |
| `time` | TEXT | TIME | TIME |
| `timestamp` | TEXT | TIMESTAMP | TIMESTAMP |
| `timestamptz` | TEXT | TIMESTAMPTZ | TIMESTAMPTZ |
| `json` | TEXT | VARCHAR | JSONB |
| `binary` | BLOB | BLOB | BYTEA |

- SQLite에서는 예/아니요를 1과 0으로, 날짜와 시각을 `2031-04-01`, `01:30:00`, `2031-04-01T10:01:00` 모양의 글자로 저장합니다.
- SQLite는 `decimal`도 실수로 저장합니다. 정해 둔 자릿수는 `_etl_column_registry`의 `db_type`(예: `decimal(7, 1)`)에 있습니다.
- `decimal`의 자릿수를 알 수 없으면 DuckDB는 DOUBLE로, PostgreSQL은 자릿수를 정하지 않은 DECIMAL로 만듭니다.
- `timestamptz`, `json`, `binary`는 형식에만 있고, 지금은 자동으로 고르지 않습니다. `+09:00`처럼 시간대가 붙은 시각은 글자로 남습니다.
- 빈 칸과 `-`, `N/A`, `n/a`, `NULL`, `null`, `해당없음`은 NULL로 저장합니다.
- 자음과 모음이 나뉘어 저장된 한글은 한 글자로 합쳐 저장합니다. 다른 글자는 바꾸지 않습니다.
- 나중에 저장하는 파일의 값은 이미 있는 열의 형식에 맞추고, 맞지 않는 값이 든 행은 따로 둡니다. 다만 SQLite에서는 파일에 적힌 글자 그대로 저장하기도 하므로, 숫자나 날짜 열에도 글자가 있을 수 있습니다.
- DuckDB와 PostgreSQL에서는 소수 자릿수가 열보다 많은 값은 반올림하고, 날짜 열에 온 시각은 떼고 저장합니다. 이런 행은 따로 두지 않고, 몇 개인지만 결과의 `warnings`에 적습니다. 저장할 때 메모를 적지 않았으면 배치의 `notes`에도 적습니다.

### 키와 연결

- 대표 키는 PRIMARY KEY로, 표 사이의 연결은 FOREIGN KEY로 만듭니다. 표를 처음 만들 때만 걸고, 나중에 찾은 연결이나 나중에 더해진 열에는 걸지 않습니다.
- 나중에 저장하는 파일도 그 표의 대표 키와 연결을 그대로 따릅니다.
- 원본에서 대표 키로 쓸 열을 찾지 못하면 `<표 이름>_id`라는 번호 열을 만들어 대표 키로 씁니다. 이 번호는 원본에 없는 값입니다.
- 원본에 없던 열이 더 있을 수 있습니다. `M001`처럼 규칙이 있는 글자에서 떼어 낸 조각이며, `_etl_column_registry`의 `data_role`이 `extracted_slot`입니다. 원본 값이 그 규칙에 맞지 않으면 NULL입니다.

### 여러 파일을 이은 표

`autoetl folder`로 만든 DB에는 열이 같은 파일 여러 개를 이은 표가 있을 수 있습니다.

- 첫 열 `원본_파일`에 그 행이 든 파일의 경로를 자료 폴더에서부터 적습니다. 엑셀은 `창고.xlsx::재고`처럼 시트 이름이 붙고, 한 시트의 둘째 표부터는 `창고.xlsx::재고[2]`처럼 번호도 붙습니다. 원본에 같은 이름의 열이 있으면 뒤에 번호가 붙으니, `_etl_column_registry`에서 `data_role`이 `source_file`인 열을 찾아 주세요.
- 파일마다 데이터셋이 하나이고, 데이터셋의 `target_table`은 모두 이은 표입니다.
- 대표 키와 연결은 걸지 않습니다. 파일마다 값의 모양이 다르면 열의 형식을 모두 담을 수 있는 것으로 넓힙니다(`INTEGER` → `REAL` → `TEXT`). `REAL`에 넣으면 끝자리가 바뀌는 큰 정수(2의 53제곱 초과)가 소수와 함께 있으면 `NUMERIC`으로 둡니다.

## 4. 관리 표

| 이 절의 형식 | SQLite | DuckDB | PostgreSQL |
| --- | --- | --- | --- |
| 글자 | TEXT | VARCHAR | TEXT |
| 정수 | INTEGER | BIGINT | BIGINT |
| 작은 정수 | INTEGER | INTEGER | INTEGER |

시각은 모두 UTC이고 `2031-04-01T09:15:00Z` 모양의 글자입니다. 예/아니요는 1과 0입니다.

### `_etl_load_batches`: 배치

| 열 | 형식 | NULL | 키 | 뜻 |
| --- | --- | --- | --- | --- |
| `batch_id` | 글자 | 없음 | 기본 키 | 배치 번호. 시작 시각과 임의의 여덟 자리로 만듦(`batch_20310401T091500Z_1a2b3c4d`) |
| `loaded_at` | 글자 | 없음 | | 저장을 시작한 시각 |
| `purpose` | 글자 | 없음 | | 고른 용도(`Purpose`) |
| `selected_candidate_id` | 글자 | 없음 | | 고른 표 구조(`selected_candidate_id`) |
| `db_engine` | 글자 | 없음 | | DB 종류(`db_engine`) |
| `status` | 글자 | 없음 | | 결과(`status`) |
| `table_count` | 정수 | 없음 | | 저장하려던 표의 수. 이미 저장한 파일이라 건너뛴 표도 셈 |
| `total_rows_read` | 정수 | 없음 | | 읽은 행의 합 |
| `total_rows_loaded` | 정수 | 없음 | | 저장한 행의 합 |
| `total_rows_quarantined` | 정수 | 없음 | | 따로 둔 행의 합 |
| `overrides_json` | 글자 | 없음 | | 고른 설정. `SchemaOverrideSpec`(8절) 모양의 JSON이며, 개인정보로 보고 자동으로 가린 열도 들어 있음 |
| `notes` | 글자 | 없음 | | 저장할 때 적은 메모. 메모가 없으면 경고를 이어 붙인 글, `failed`면 멈춘 이유 |

### `_etl_datasets`: 데이터셋

| 열 | 형식 | NULL | 키 | 뜻 |
| --- | --- | --- | --- | --- |
| `dataset_id` | 글자 | 없음 | 기본 키 | 데이터셋 번호. 표 이름, 시작 시각, 임의의 여섯 자리로 만듦(`ds_회원_20310401T091500Z_1a2b3c`) |
| `batch_id` | 글자 | 없음 | → `_etl_load_batches` | 이 데이터셋을 저장한 배치 |
| `load_order_index` | 정수 | 없음 | | 배치 안에서 저장한 순서. 0부터 |
| `target_table` | 글자 | 없음 | | 업무 표의 이름 |
| `dataset_kind` | 글자 | 없음 | | 자동으로 나눈 자료의 종류(`DatasetKind`) |
| `source_name` | 글자 | 없음 | | 원본 이름. 폴더 경로 없이 파일 이름만 적고, 엑셀은 `파일.xlsx::시트` 모양. 한 시트에 표가 여러 개면 뒤에 `_1`, `_2`가 붙음 |
| `source_format` | 글자 | 없음 | | 원본의 종류(`TableSourceKind`) |
| `source_encoding` | 글자 | 없음 | | 원본의 글자 인코딩(`utf-8`, `cp949` 등). 엑셀은 언제나 `utf-8` |
| `source_sha256` | 글자 | 있음 | | 원본 파일의 SHA-256. 이미 저장한 파일인지 알아볼 때 씀. 파일이 아닌 표면 NULL |
| `schema_fingerprint` | 글자 | 없음 | | 열의 이름, 형식, NULL 규칙으로 만든 열여섯 자리. `varchar(24)`의 길이까지 보므로 열이 같아도 달라질 수 있음 |
| `increment_mode` | 글자 | 없음 | | 같은 표에 다시 저장하는 방식(`IncrementMode`) |
| `primary_key_columns` | 글자 | 없음 | | 대표 키 열의 DB 이름. JSON 목록 |
| `rows_read` | 정수 | 없음 | | 읽은 행. CSV의 빈 줄은 세지 않음 |
| `rows_loaded` | 정수 | 없음 | | 저장한 행. 새로 넣은 행과, 이미 있던 행을 새 값으로 바꾼 행을 더한 수. 값이 그대로인 행도 셈 |
| `rows_quarantined` | 정수 | 없음 | | 따로 둔 행 |
| `schema_drift_detected` | 정수 | 없음 | | 같은 표의 앞선 저장과 `schema_fingerprint`가 다르면 1 |
| `loaded_at` | 글자 | 없음 | | 이 데이터셋을 기록한 시각. 초 아래 여섯 자리까지 적고, 같은 표에서는 나중에 저장한 것이 언제나 큼 |
| `rows_updated` | 정수 | 없음 | | `rows_loaded` 가운데 대표 키가 같은 행이 이미 있던 수. 새 값이 앞의 값과 같아도 셈 |
| `rollback_snapshots_json` | 글자 | 있음 | | 되돌리기에 쓰는 기록. 바꾸기 전의 값이 들어 있음 |
| `snapshot_source_batches_json` | 글자 | 있음 | | 되돌리기에 쓰는 기록 |

- `rows_read`가 `rows_loaded`와 `rows_quarantined`의 합보다 크면, 그 차이는 한 파일 안에서 대표 키가 같은 행 가운데 마지막 행만 남기고 뺀 수입니다.
- 되돌리기에 쓰는 두 열은 프로그램이 안에서만 씁니다. 모양이 언제든 바뀔 수 있으니 읽지 말아 주세요.

### `_etl_column_registry`: 컬럼 사전

| 열 | 형식 | NULL | 키 | 뜻 |
| --- | --- | --- | --- | --- |
| `dataset_id` | 글자 | 없음 | 기본 키, → `_etl_datasets` | 이 열이 들어 있는 데이터셋 |
| `target_table` | 글자 | 없음 | | 업무 표의 이름 |
| `column_order` | 정수 | 없음 | | 열의 순서. 1부터. 이은 표의 원본 파일 열은 0 |
| `source_column` | 글자 | 없음 | | 원본의 열 제목. 프로그램이 만든 번호 열이면 `__surrogate__`, 이은 표의 원본 파일 열이면 `__source_file__` |
| `target_column` | 글자 | 없음 | 기본 키 | DB의 열 이름 |
| `data_role` | 글자 | 없음 | | 열의 역할(`data_role`) |
| `db_type` | 글자 | 없음 | | 이 데이터셋에 맞춰 고른 형식. DB 종류와 상관없이 3절 표의 PostgreSQL 칸에 있는 이름을 소문자로 적음(`int`, `varchar(24)`, `decimal(7, 1)`) |
| `is_primary_key` | 정수 | 없음 | | 대표 키에 들어가면 1 |
| `is_unique` | 정수 | 없음 | | 같은 값이 두 번 들어가지 못하면 1. 혼자서 대표 키인 열과 사용자가 유일하다고 정한 열 |
| `foreign_key_ref` | 글자 | 있음 | | 가리키는 표와 열(`회원(회원번호)`) |
| `transform_rule` | 글자 | 없음 | | 원본 값을 바꾼 규칙(`transform`) |
| `pii_level` | 글자 | 없음 | | 개인정보 등급(`SensitivityLevel`) |
| `pii_types` | 글자 | 없음 | | 개인정보의 종류(`SensitiveType`). JSON 목록이고 없으면 `[]` |
| `masking_policy` | 글자 | 없음 | | 실제로 저장한 방식(`MaskingPolicy`) |

- 원본 열 하나에서 DB 열이 여러 개 나올 수 있어 `source_column`은 겹칠 수 있습니다.
- DB 열의 형식은 표를 처음 만들 때 정해집니다. 다시 저장한 데이터셋의 `db_type`은 실제 열의 형식과 다를 수 있습니다.
- 떼어 낸 열의 `transform_rule`은 데이터셋마다 다를 수 있습니다. 나중에 저장한 파일에서는 앞서 적어 둔 규칙을 조금 넓혀 같은 자리를 떼어 냅니다.
- `foreign_key_ref`에는 그때 함께 저장한 표와의 연결만 적습니다. 가리키는 표의 파일 없이 저장한 데이터셋에서는 NULL이므로, 연결은 같은 표의 다른 데이터셋까지 함께 찾아 주세요.

### `_etl_quarantine_rows`: 따로 둔 행

| 열 | 형식 | NULL | 키 | 뜻 |
| --- | --- | --- | --- | --- |
| `quarantine_id` | 정수 | 없음 | 기본 키 | 번호 |
| `batch_id` | 글자 | 없음 | | 배치. 외래 키는 걸지 않음 |
| `dataset_id` | 글자 | 없음 | | 데이터셋. 외래 키는 걸지 않음 |
| `target_table` | 글자 | 없음 | | 들어가려던 업무 표 |
| `source_row_number` | 정수 | 없음 | | 원본의 몇 번째 행인지. 자료의 첫 행이 1. CSV의 빈 줄은 세지 않으므로 파일의 줄 번호와 다를 수 있음 |
| `error_category` | 글자 | 없음 | | 저장하지 못한 까닭(`error_category`) |
| `error_column` | 글자 | 없음 | | 문제가 된 DB 열. 여러 개면 쉼표로 이음. 어느 열인지 알 수 없으면 빈 글자 |
| `error_detail` | 글자 | 없음 | | 사람이 읽는 설명. 글은 바뀔 수 있음 |
| `raw_row_json` | 글자 | 없음 | | 원본 행. 원본의 열 제목과 값으로 만든 JSON이고, 값은 글자이거나 `null` |
| `quarantined_at` | 글자 | 없음 | | 배치의 `loaded_at`과 같은 시각 |

`raw_row_json`에서는 개인정보로 보이는 열을 언제나 가립니다. 가리지 않고 저장하기를 골랐어도 그렇습니다. 코드로 바꿔 저장하는 키 열은 여기서도 코드이고, 원본 열 하나가 키 열 여러 개가 되었으면 `{"DB 열": "코드"}` 모양입니다.

CSV에서 제목 줄과 칸 수가 다른 행(`misaligned_row`)은 어느 값이 어느 열의 것인지 알 수 없어 가릴 수도 없습니다. 그래서 `raw_row_json`은 언제나 `{}`이고, 파일의 몇 번째 줄인지와 칸이 몇 개인지만 `error_detail`에 적습니다.

### `_etl_masking_keys`: 비밀 키의 이름

| 열 | 형식 | NULL | 키 | 뜻 |
| --- | --- | --- | --- | --- |
| `key_id` | 글자 | 없음 | 기본 키 | 코드를 만든 비밀 키의 이름. `k_`와 열두 자리. 비밀 키 자체는 DB에 없음 |
| `scheme` | 글자 | 없음 | | 코드를 만드는 방법. 지금은 `hmac-sha256-24` 하나 |
| `first_batch_id` | 글자 | 없음 | | 이 키를 처음 쓴 배치 |
| `registered_at` | 글자 | 없음 | | 그 배치의 `loaded_at`과 같은 시각 |

한 DB는 비밀 키를 하나만 쓰므로 행은 많아야 하나입니다.

### `_etl_key_hash_columns`: 코드로 바꾼 키 열

| 열 | 형식 | NULL | 키 | 뜻 |
| --- | --- | --- | --- | --- |
| `target_table` | 글자 | 없음 | 기본 키 | 업무 표의 이름 |
| `target_column` | 글자 | 없음 | 기본 키 | 코드로 바꿔 저장한 키 열 |
| `source_type` | 글자 | 없음 | | 코드로 바꾸기 전에 값을 맞춘 형식. 글자 열은 `string-preserve-whitespace-v2`, 나머지는 `physical_type`의 값 |
| `currency_integer` | 작은 정수 | 없음 | | 통화 기호와 쉼표를 떼고 정수로 읽은 열이면 1 |

## 5. 개인정보를 가린 값

`_etl_column_registry`의 `masking_policy`가 어떻게 저장했는지 알려 줍니다.

**`mask`인 열**에는 일부 글자만 남아 있습니다. 서로 다른 값이 같은 글자가 될 수 있으니 표를 잇거나 사람을 셀 때 쓰지 말아 주세요.

| 종류 | 원래 값 | 저장한 값 |
| --- | --- | --- |
| `name` | 홍길동 | 홍\*동 |
| `phone_number` | 010-0000-0001 | 010-\*\*\*\*-0001 |
| `email` | hong@example.com | ho\*\*\*@example.com |
| `ip_address` | 192.0.2.8 | 192.0.2.\*\*\* |
| `ip_address` | 2001:db8::8 | 2001:db8:0:\*\*\* |

**`hash`인 열**에는 `h_`와 스물네 자리로 된 코드가 있습니다.

- 비밀 키로 만든 HMAC-SHA256의 앞 스물네 자리입니다. 비밀 키가 같으면 같은 값은 언제나 같은 코드이므로 표를 이을 수 있습니다.
- 키 열은 값을 맞춘 뒤 코드로 바꿉니다. 정수 `01`과 `1`은 같은 코드이고, 글자는 앞뒤 공백까지 다른 값으로 봅니다.
- 두 DB를 코드로 이으려면 `_etl_masking_keys`의 `key_id`와 `scheme`, `_etl_key_hash_columns`의 `source_type`과 `currency_integer`가 서로 같아야 합니다.
- 코드로 바꾼 열의 형식은 언제나 글자입니다.

## 6. 다시 저장하거나 되돌렸을 때

| 있었던 일 | 배치의 `status` | `_etl_datasets` | 업무 표 |
| --- | --- | --- | --- |
| 모두 저장 | `succeeded` | 표마다 한 행 | 새 행을 넣고, 대표 키가 같은 행은 새 값으로 바꿈 |
| 일부 행을 따로 둠 | `partial` | 표마다 한 행 | 나머지 행만 저장 |
| 모두 이미 저장한 파일 | `skipped_duplicate` | 없음 | 그대로 |
| 일부가 이미 저장한 파일 | `succeeded` 또는 `partial` | 건너뛴 표만 없음 | 건너뛴 표만 그대로 |
| `--on-error reject_all`로 멈춤 | `failed` | 없음 | 그대로 |
| 앞서 만든 표에 맞출 수 없는 파일이라 저장하기 전에 멈춤 | 배치를 남기지 않음 | 없음 | 그대로 |
| 저장한 배치를 되돌림 | `rolled_back` | 남아 있음 | 넣은 행을 지우고, 바꾼 행을 앞의 값으로 되살림. 더해진 열은 남음 |

- 지금 들어 있는 자료를 알고 싶으면 `status`가 `succeeded`나 `partial`인 배치만 보세요.
- 되돌려도 따로 둔 행(`_etl_quarantine_rows`)과 컬럼 사전(`_etl_column_registry`)은 그대로 남습니다.
- DuckDB에서는 서로 이어진 표를 함께 저장한 배치를 되돌릴 수 없습니다. SQLite와 PostgreSQL에서는 되돌릴 수 있습니다.
- `failed`인 배치는 `_etl_load_batches`의 한 행만 남깁니다. 따로 둔 행은 남기지 않고, `total_rows_read`에는 멈추기 전에 읽은 표의 행만 들어 있습니다.
- 표 하나에 데이터셋이 여러 개면 `_etl_datasets`의 `loaded_at`이 가장 큰 것이 마지막입니다. 2절의 두 번째 예시가 그렇게 찾습니다.
- 같은 표에 넣을 파일의 내용(`source_sha256`)이 앞서 저장한 것과 같으면 이미 저장한 파일로 보고 건너뜁니다. `--force`를 붙이면 건너뛰지 않습니다. 내용이 같아도 파일 이름이 달라 다른 표에 들어가면 새로 저장합니다.
- 대표 키가 번호 열인 표에는 같은 내용이 다시 쌓일 수 있습니다. `increment_mode`가 `append`인 표입니다.
- `autoetl folder`로 만든 DB에는 파일의 지금 내용만 있습니다. 파일이 바뀌면 그 파일의 행, 데이터셋, 컬럼 사전, 따로 둔 행을 지우고 새로 넣습니다. 앞의 내용은 남기지 않으므로 배치를 되돌려도 앞의 내용이 돌아오지 않습니다.

## 7. 적재 계획 JSON

`load_plan.json`은 `MultiTableLoadPlan` 하나입니다. DB에는 저장하지 않습니다. 개인정보로 보이는 열의 값은 빼고 내보냅니다.

- 형식의 `string`, `integer`, `number`, `boolean`은 JSON의 형식입니다. 뒤에 `[]`가 붙으면 목록이고, `?`가 붙으면 `null`일 수 있습니다.
- 대문자로 시작하는 이름은 이 문서에 따로 적은 묶음이거나 9절의 정해진 값입니다. `PhysicalType`의 값은 3절의 표에 있습니다.

### `MultiTableLoadPlan`: 계획 전체

| 항목 | 형식 | 뜻 |
| --- | --- | --- |
| `contract_version` | string | 형식 버전(10절) |
| `purpose` | Purpose | 고른 용도 |
| `selected_candidate_id` | string | 고른 후보의 `id` |
| `candidates` | SchemaCandidate[] | 견주어 본 표 구조. 점수가 높은 것부터이고, 첫째가 고른 후보 |
| `scorecards` | Scorecard[] | 후보의 점수. `candidates`와 같은 순서 |
| `load_order` | LoadOrder[] | 표를 저장하는 순서. 다른 표가 가리키는 표가 먼저 |
| `table_plans` | TableLoadStrategy[] | 표마다의 저장 방법. `load_order`와 같은 순서 |
| `ddl_sql` | string | 업무 표를 만드는 PostgreSQL `CREATE TABLE`. 이력 열과 관리 표는 들어 있지 않음 |
| `index_ddl_sql` | string | 인덱스를 만드는 PostgreSQL `CREATE INDEX` |
| `comment_ddl_sql` | string | 원본과 이름이 다른 열에 원래 이름을 적는 PostgreSQL `COMMENT` |
| `erd_mermaid` | string | 표와 연결을 그린 Mermaid `erDiagram` |
| `cycle_warnings` | string[] | 표 사이의 연결에 관한 경고. 서로 물고 도는 연결, 짝이 없는 행 등 |

`ddl.sql` 파일은 `ddl_sql`, `index_ddl_sql`, `comment_ddl_sql`을 이어 붙인 것입니다.

### `SchemaCandidate`: 표 구조 후보

| 항목 | 형식 | 뜻 |
| --- | --- | --- |
| `contract_version` | string | 형식 버전 |
| `id` | string | 후보의 이름(`selected_candidate_id`) |
| `pattern` | SchemaPattern | 구조를 만든 방식 |
| `tables` | TargetTable[] | 만들 표 |
| `rationale` | string | 이 후보를 만든 이유 |
| `source` | string | 만든 주체. 지금은 언제나 `code` |

### `TargetTable`: 만들 표

| 항목 | 형식 | 뜻 |
| --- | --- | --- |
| `name` | string | DB의 표 이름 |
| `columns` | TargetColumn[] | 열 |
| `partition` | string? | 날짜로 나누는 방법(`RANGE (주문일)`). `ddl_sql`에만 쓰고, 실제로 저장할 때는 나누지 않음 |
| `index` | string[] | 인덱스를 만들면 좋은 열 |
| `is_sensitive_isolated` | boolean | 개인정보를 따로 뗀 표인지. 지금은 언제나 `false` |

### `TargetColumn`: 만들 열

| 항목 | 형식 | 뜻 |
| --- | --- | --- |
| `name` | string | DB의 열 이름 |
| `physical_type` | PhysicalType | 값의 형식(3절) |
| `precision` | integer? | 원본에서 본 소수의 전체 자릿수. 저장할 때는 여유를 더한 `type_cast`를 씀 |
| `scale` | integer? | 원본에서 본 소수점 아래 자릿수 |
| `source_columns` | string[] | 원본의 열 제목. 프로그램이 만든 번호 열이면 `__surrogate__` |
| `nullable` | boolean | 비어 있어도 되는지 |
| `is_primary_key` | boolean | 대표 키에 들어가는지 |
| `is_identity` | boolean | 프로그램이 만든 번호 열인지 |
| `foreign_key` | string? | 가리키는 표와 열(`회원(회원번호)`) |
| `key_hash_source_type` | PhysicalType? | 코드로 바꿔 저장하는 키 열이면 바꾸기 전 값의 형식 |
| `key_hash_currency` | boolean | 그 키가 통화 기호와 쉼표를 떼고 읽은 정수인지 |
| `description` | string | 사람이 읽는 설명 |

### `Scorecard`: 후보의 점수

| 항목 | 형식 | 뜻 |
| --- | --- | --- |
| `contract_version` | string | 형식 버전 |
| `candidate_id` | string | 후보의 `id` |
| `integrity` | CriterionScore | 키와 연결로 자료를 얼마나 지키는지 |
| `redundancy` | CriterionScore | 겹치는 값이 얼마나 적은지 |
| `fitness` | CriterionScore | 고른 용도에 얼마나 맞는지 |
| `load_simplicity` | CriterionScore | 저장하기가 얼마나 간단한지 |
| `storage_efficiency` | CriterionScore | 자리를 얼마나 적게 쓰는지 |
| `extensibility` | CriterionScore | 나중에 늘리기가 얼마나 쉬운지 |
| `security_isolation` | CriterionScore | 개인정보를 얼마나 잘 떼어 두었는지 |
| `weighted_total` | number | 용도에 맞춰 더한 점수. 0~100 |
| `purpose` | Purpose | 점수를 매긴 용도 |
| `validation` | ValidationSummary | 시험 저장의 결과 |

### `CriterionScore`: 점수 하나

| 항목 | 형식 | 뜻 |
| --- | --- | --- |
| `score` | number | 0~100 |
| `detail` | string | 사람이 읽는 설명 |

### `ValidationSummary`: 시험 저장의 결과

| 항목 | 형식 | 뜻 |
| --- | --- | --- |
| `ddl_parse_ok` | boolean | `CREATE TABLE`에 문법 문제가 없는지 |
| `trial_load_ok` | boolean | 시험 저장에서 문제가 없었는지 |
| `trial_load_executed` | boolean | 시험 저장을 실제로 했는지 |
| `constraint_violation_count` | integer | 키나 연결의 규칙을 어긴 행 |
| `cast_failure_count` | integer | 형식을 바꾸지 못한 칸 |
| `pk_violation_count` | integer | 대표 키가 비었거나 겹친 행 |
| `fk_violation_count` | integer | 가리키는 값이 없는 행 |
| `data_loss_rate` | number | 저장하지 못하는 비율. 0~1 |

### `LoadOrder`: 저장 순서

| 항목 | 형식 | 뜻 |
| --- | --- | --- |
| `table` | string | DB의 표 이름 |
| `depends_on` | string[] | 먼저 저장해야 하는 표 |

### `TableLoadStrategy`: 표 하나를 저장하는 방법

| 항목 | 형식 | 뜻 |
| --- | --- | --- |
| `source_table` | string | 원본 표의 이름. 지금은 언제나 `target_table`과 같음 |
| `target_table` | string | DB의 표 이름 |
| `source_encoding` | string | 원본의 글자 인코딩 |
| `load_order_index` | integer | 저장하는 순서. 0부터 |
| `depends_on` | string[] | 먼저 저장해야 하는 표 |
| `primary_key` | string[] | 대표 키 열의 DB 이름 |
| `uses_surrogate_key` | boolean | 프로그램이 만든 번호 열을 대표 키로 쓰는지 |
| `increment_mode` | IncrementMode | 같은 표에 다시 저장하는 방식 |
| `upsert_keys` | string[] | 같은 행인지 견주는 열의 DB 이름 |
| `watermark_column` | string? | 빈칸이 없는 날짜 열의 DB 이름 |
| `deduplication` | DeduplicationRule | 한 파일 안에서 겹치는 행을 다루는 방법 |
| `column_mappings` | ColumnMapping[] | 열마다의 변환 규칙. DB 열의 순서와 같음 |
| `recommended_indexes` | IndexRecommendation[] | 저장할 때 만드는 인덱스 |
| `sensitive_columns` | string[] | 개인정보로 보이는 열의 원본 제목 |
| `column_masking` | {string: MaskingPolicy} | 가리기로 정한 열. 원본 제목과 가리는 방식 |
| `embedded_values` | EmbeddedValueSource[] | 다른 열의 값이 글 속에 들어 있는 열 |
| `confirmed_unique_columns` | string[] | 사용자가 유일하다고 정한 열의 DB 이름 |
| `expected_row_count` | integer | 원본의 행 수 |
| `notes` | string[] | 사람이 읽는 설명 |

### `DeduplicationRule`: 겹치는 행

| 항목 | 형식 | 뜻 |
| --- | --- | --- |
| `enabled` | boolean | 겹치는 행을 하나로 줄이는지 |
| `keys` | string[] | 같은 행인지 견주는 열의 DB 이름 |
| `keep` | string | 남기는 행. `first`(처음) 또는 `last`(마지막) |

### `ColumnMapping`: 열 하나의 변환 규칙

| 항목 | 형식 | 뜻 |
| --- | --- | --- |
| `source_column` | string | 원본의 열 제목. 프로그램이 만든 번호 열이면 `__surrogate__` |
| `target_table` | string | DB의 표 이름 |
| `target_column` | string | DB의 열 이름 |
| `transform` | string | 원본 값을 바꾸는 규칙 |
| `type_cast` | string | 3절 표의 PostgreSQL 칸에 있는 이름을 소문자로 적은 형식. `_etl_column_registry`의 `db_type`이 됨 |
| `null_handling` | NullHandling | 빈칸을 다루는 방법 |
| `default_value` | string? | 빈칸에 넣을 값. 지금은 언제나 `null` |

### `IndexRecommendation`: 인덱스

| 항목 | 형식 | 뜻 |
| --- | --- | --- |
| `table` | string | DB의 표 이름 |
| `columns` | string[] | DB의 열 이름 |
| `unique` | boolean | 같은 값이 두 번 들어가지 못하게 막는지 |
| `reason` | string | 사람이 읽는 이유 |

### `EmbeddedValueSource`: 글 속에 든 값

| 항목 | 형식 | 뜻 |
| --- | --- | --- |
| `column` | string | 글이 들어 있는 열의 원본 제목 |
| `source_table` | string | 그 값이 원래 있던 표 |
| `source_column` | string | 그 값이 원래 있던 열의 원본 제목 |

값이 원래 있던 열을 하나라도 가리면 글이 든 열은 통째로 코드로 바꿔 저장합니다.

## 8. 적재 결과 JSON

`autoetl load --json`은 `DbLoadResult` 하나를 출력합니다. `status`가 `failed`면 명령의 종료 코드가 1입니다.

공시 원본(XBRL)을 저장했으면 항목이 하나 더 있습니다. 공시만 저장하면 `FilingLoadResult`를, 표 파일과 공시를 함께 저장하면 `TableAndFilingLoadResult`를 출력합니다. 둘 다 `DbLoadResult`의 항목을 모두 가지고 있습니다.

### `DbLoadResult`: 배치 하나의 결과

| 항목 | 형식 | 뜻 |
| --- | --- | --- |
| `contract_version` | string | 형식 버전(10절) |
| `batch_id` | string | 배치 번호 |
| `loaded_at` | string | 저장을 시작한 시각(UTC) |
| `db_engine` | string | DB 종류 |
| `db_target` | string | 저장한 곳. `--db`에 준 값이고, DB 주소에 든 비밀번호는 `***`로 바꿔 적음 |
| `status` | string | 결과. `rolled_back`은 나오지 않음 |
| `purpose` | Purpose | 고른 용도 |
| `selected_candidate_id` | string | 고른 표 구조 |
| `management_tables_created` | string[] | 관리 표 네 개의 이름. 관리 표를 껐으면 빈 목록 |
| `tables` | TableLoadOutcome[] | 표마다의 결과. `failed`면 빈 목록 |
| `total_rows_read` | integer | 읽은 행의 합 |
| `total_rows_loaded` | integer | 저장한 행의 합 |
| `total_rows_quarantined` | integer | 따로 둔 행의 합 |
| `elapsed_seconds` | number | 걸린 시간(초) |
| `warnings` | string[] | 사람이 읽는 경고 |

`db_target`과 `warnings`에는 이 컴퓨터의 폴더 경로가 들어 있을 수 있습니다. 다른 곳으로 보내기 전에 확인해 주세요.

### `TableLoadOutcome`: 표 하나의 결과

| 항목 | 형식 | 뜻 |
| --- | --- | --- |
| `dataset_id` | string | 데이터셋 번호. 건너뛴 표의 번호는 DB에 없음 |
| `target_table` | string | DB의 표 이름 |
| `dataset_kind` | DatasetKind | 자료의 종류 |
| `source_name` | string | 원본 이름 |
| `source_sha256` | string? | 원본 파일의 SHA-256 |
| `schema_fingerprint` | string | 열의 이름, 형식, NULL 규칙으로 만든 열여섯 자리 |
| `increment_mode` | IncrementMode | 같은 표에 다시 저장하는 방식 |
| `rows_read` | integer | 읽은 행. 건너뛴 표는 0 |
| `rows_loaded` | integer | 저장한 행. 건너뛴 표는 0 |
| `rows_quarantined` | integer | 따로 둔 행. 건너뛴 표는 0 |
| `skipped_duplicate_file` | boolean | 이미 저장한 파일이라 건너뛰었는지 |
| `schema_drift_detected` | boolean | 같은 표의 앞선 저장과 구조가 다른지 |
| `masked_columns` | string[] | 가려서 저장한 열의 원본 제목 |

### `FilingLoadResult`: 공시를 저장한 배치의 결과

| 항목 | 형식 | 뜻 |
| --- | --- | --- |
| `contract_version` | string | 형식 버전(10절) |
| `batch_id` | string | 배치 번호 |
| `loaded_at` | string | 저장을 시작한 시각(UTC) |
| `db_engine` | string | DB 종류 |
| `db_target` | string | 저장한 곳. `--db`에 준 값이고, DB 주소에 든 비밀번호는 `***`로 바꿔 적음 |
| `status` | string | 결과. `rolled_back`은 나오지 않음 |
| `purpose` | Purpose | 고른 용도 |
| `selected_candidate_id` | string | 고른 표 구조 |
| `management_tables_created` | string[] | 관리 표 네 개의 이름. 관리 표를 껐으면 빈 목록 |
| `tables` | TableLoadOutcome[] | 공시 표 두 개의 결과. 새로 저장한 공시가 없으면 빈 목록 |
| `total_rows_read` | integer | 읽은 행의 합 |
| `total_rows_loaded` | integer | 저장한 행의 합 |
| `total_rows_quarantined` | integer | 따로 둔 행의 합 |
| `elapsed_seconds` | number | 걸린 시간(초) |
| `warnings` | string[] | 사람이 읽는 경고 |
| `filings` | FilingLoadOutcome[] | 공시마다의 결과 |

### `TableAndFilingLoadResult`: 표 파일과 공시를 함께 저장한 결과

앞의 항목은 표 파일을 저장한 배치의 것입니다. 공시는 배치가 따로 있습니다.

| 항목 | 형식 | 뜻 |
| --- | --- | --- |
| `contract_version` | string | 형식 버전(10절) |
| `batch_id` | string | 배치 번호 |
| `loaded_at` | string | 저장을 시작한 시각(UTC) |
| `db_engine` | string | DB 종류 |
| `db_target` | string | 저장한 곳. `--db`에 준 값이고, DB 주소에 든 비밀번호는 `***`로 바꿔 적음 |
| `status` | string | 결과. `rolled_back`은 나오지 않음 |
| `purpose` | Purpose | 고른 용도 |
| `selected_candidate_id` | string | 고른 표 구조 |
| `management_tables_created` | string[] | 관리 표 네 개의 이름. 관리 표를 껐으면 빈 목록 |
| `tables` | TableLoadOutcome[] | 표마다의 결과. `failed`면 빈 목록 |
| `total_rows_read` | integer | 읽은 행의 합 |
| `total_rows_loaded` | integer | 저장한 행의 합 |
| `total_rows_quarantined` | integer | 따로 둔 행의 합 |
| `elapsed_seconds` | number | 걸린 시간(초) |
| `warnings` | string[] | 사람이 읽는 경고 |
| `filing_batch` | FilingLoadResult | 공시를 저장한 배치의 결과 |

### `FilingLoadOutcome`: 공시 하나의 결과

| 항목 | 형식 | 뜻 |
| --- | --- | --- |
| `source` | string? | 공시를 받은 곳(`opendart`, `sec`). ZIP의 이름이 접수번호가 아니면 `null` |
| `filing_id` | string? | 접수번호. ZIP의 이름이 접수번호가 아니면 `null` |
| `source_name` | string | ZIP 파일의 이름 |
| `status` | FilingLoadStatus | 저장했는지 |
| `facts_loaded` | integer | 저장한 값의 수 |
| `error_detail` | string? | 열지 못한 까닭. 사람이 읽는 글 |

### `SchemaOverrideSpec`: 고른 설정

`_etl_load_batches`의 `overrides_json`에 들어 있고, `--overrides`로 주는 파일도 같은 모양입니다.

| 항목 | 형식 | 뜻 |
| --- | --- | --- |
| `columns` | ColumnOverride[] | 열마다의 설정 |
| `orphan_policy` | OrphanPolicy | 저장하지 못하는 행을 다루는 방법 |
| `include_audit_columns` | boolean | 업무 표에 이력 열을 붙이는지 |
| `include_management_tables` | boolean | 관리 표를 만드는지 |

### `ColumnOverride`: 열 하나의 설정

| 항목 | 형식 | 뜻 |
| --- | --- | --- |
| `table` | string | 표의 이름 |
| `source_column` | string | 원본의 열 제목 |
| `target_column` | string? | 사용자가 정한 DB 열 이름 |
| `unique` | boolean? | 사용자가 유일하다고 정했으면 `true` |
| `masking` | MaskingPolicy | 가리는 방식 |

## 9. 정해진 값

### `status`: 배치의 결과

| 값 | 뜻 |
| --- | --- |
| `succeeded` | 모두 저장함 |
| `partial` | 일부 행을 따로 두고 나머지를 저장함. 공시는 일부를 열지 못했거나 저장하다가 끊긴 것 |
| `skipped_duplicate` | 모두 이미 저장한 파일이라 아무것도 저장하지 않음 |
| `failed` | 저장하지 못하는 행을 만나 모두 취소함(`--on-error reject_all`). 공시는 하나도 열지 못한 것도 |
| `rolled_back` | 저장한 뒤에 되돌림 |

### `Purpose`: 용도

| 값 | 뜻 |
| --- | --- |
| `oltp` | 업무용. 자주 넣고 고치는 자료 |
| `analytics` | 분석용 |
| `archive` | 보관용 |

### `selected_candidate_id`: 표 구조

| 값 | 뜻 |
| --- | --- |
| `C1_RELATIONAL` | 원본의 열을 모두 두고, 규칙이 있는 글자에서 떼어 낸 열을 더한 구조 |
| `C2_NORMALIZED` | 다른 열로 계산할 수 있는 열을 뺀 구조. 이미 있는 표에 그 열이 있으면 빼지 않음 |
| `C2_COMPACT_RAW` | 떼어 낸 열 없이 원본의 열만 둔 구조 |
| `C3_ANALYTICS` | 분석용 구조. 대표 키에 날짜 열이 함께 들어갈 수 있음 |
| `XBRL_FILINGS` | 공시 표. 표와 열이 정해져 있음(11절) |

### `db_engine`: DB 종류

| 값 | 뜻 |
| --- | --- |
| `sqlite` | SQLite |
| `duckdb` | DuckDB |
| `postgres` | PostgreSQL |

### `DatasetKind`: 자료의 종류

| 값 | 뜻 |
| --- | --- |
| `master_reference` | 다른 표가 가리키는 기준 자료(회원, 상품) |
| `transaction_event` | 다른 표를 가리키고 날짜가 있는 기록(주문, 결제) |
| `relation_fact` | 다른 표를 가리키지만 날짜는 없는 자료 |
| `log_append` | 대표 키로 쓸 열이 없어 번호를 붙여 쌓는 자료 |
| `standalone` | 다른 표와 이어지지 않는 자료 |

### `TableSourceKind`: 원본의 종류

| 값 | 뜻 |
| --- | --- |
| `csv` | CSV 파일 |
| `tsv` | TSV 파일 |
| `xlsx_sheet` | 엑셀의 시트 |
| `extracted_table` | 문서에서 뽑은 표처럼 파일이 아닌 표 |
| `xbrl_zip` | 공시 원본(XBRL) ZIP |

### `FilingLoadStatus`: 공시 하나의 결과

| 값 | 뜻 |
| --- | --- |
| `loaded` | 저장함 |
| `skipped` | 이미 저장한 공시라 ZIP을 열지 않고 건너뜀 |
| `failed` | 열지 못함 |

### `IncrementMode`: 다시 저장하는 방식

| 값 | 뜻 |
| --- | --- |
| `append` | 대표 키가 번호 열이라 언제나 새 행으로 넣음 |
| `upsert` | 대표 키가 같은 행은 새 값으로 바꾸고 나머지는 새 행으로 넣음 |
| `watermark` | `upsert`와 같게 저장함. 빈칸이 없는 날짜 열이 있다는 표시 |

### `data_role`: 열의 역할

| 값 | 뜻 |
| --- | --- |
| `index` | 겹치지 않는 정수 번호 |
| `discrete_numeric` | 정수처럼 띄엄띄엄한 수 |
| `continuous_numeric` | 소수가 있는 수 |
| `categorical_nominal` | 순서가 없는 갈래(지역, 종류) |
| `categorical_ordinal` | 순서가 있는 갈래(등급) |
| `temporal` | 날짜와 시각 |
| `structured_string` | 규칙이 있는 글자(`M001`) |
| `code_identifier` | 코드나 식별 글자 |
| `free_text` | 자유롭게 쓴 글 |
| `boolean` | 예/아니요 |
| `surrogate_key` | 프로그램이 만든 번호 열 |
| `extracted_slot` | 규칙이 있는 글자에서 떼어 낸 열 |
| `source_file` | 이은 표에서 그 행이 든 파일을 적은 열 |
| `unknown` | 역할을 알 수 없는 열 |

### `transform`: 원본 값을 바꾼 규칙

| 값 | 뜻 |
| --- | --- |
| `identity` | 그대로 두고 형식만 맞춤 |
| `strip_currency_and_comma` | 통화 기호와 쉼표를 떼고 수로 바꿈 |
| `normalize_boolean` | `Y`/`N`, `예`/`아니오` 등을 예/아니요로 바꿈 |
| `parse_korean_date` | `2031년 4월 1일` 모양의 날짜를 읽음 |
| `parse_iso_temporal` | `2031-04-01` 모양의 날짜와 시각을 읽음 |
| `cast_to_<형식>` | 가리키는 열의 형식에 맞춤(`cast_to_string`) |
| `pii_mask` | 일부 글자만 남김 |
| `pii_hash` | 코드로 바꿈 |
| `NULLIF(regexp_extract(…), '')` | 규칙이 있는 글자에서 한 조각을 떼어 냄 |
| `pii_pattern_redacted` | 위와 같지만 개인정보로 보이는 열이라 식을 뺀 표시. 적재 계획 JSON에만 나옴 |
| `generated_always_as_identity` | 프로그램이 만든 번호 |

키 열을 코드로 바꿔 저장했을 때는 `transform`이 아니라 `masking_policy`의 `hash`로 알 수 있습니다.

### `NullHandling`: 빈칸을 다루는 방법

| 값 | 뜻 |
| --- | --- |
| `reject_row` | 비어 있으면 그 행을 저장하지 않음 |
| `null` | NULL로 저장함 |
| `empty_string` | 빈 글자로 저장함. 지금은 쓰지 않음 |
| `default_value` | `default_value`를 넣음. 지금은 쓰지 않음 |

### `MaskingPolicy`: 가리는 방식

| 값 | 뜻 |
| --- | --- |
| `none` | 가리지 않음 |
| `mask` | 일부 글자만 남김 |
| `hash` | 코드로 바꿈 |

### `SensitivityLevel`: 개인정보 등급

| 값 | 뜻 |
| --- | --- |
| `L0` | 개인정보로 보이지 않음 |
| `L1` | 낮음. 사업자등록번호 |
| `L2` | 중간. 이름, 전화번호, 이메일, 주소, 생년월일, 계좌번호, IP 주소 |
| `L3` | 높음. 주민등록번호, 외국인등록번호, 여권번호, 운전면허번호, 개인통관고유부호, 카드번호 |

### `SensitiveType`: 개인정보의 종류

| 값 | 뜻 |
| --- | --- |
| `resident_registration_number` | 주민등록번호 |
| `foreigner_registration_number` | 외국인등록번호 |
| `identity_number` | 여권번호, 운전면허번호, 개인통관고유부호 |
| `business_registration_number` | 사업자등록번호 |
| `card_number` | 카드번호 |
| `phone_number` | 전화번호 |
| `email` | 이메일 |
| `bank_account` | 계좌번호 |
| `ip_address` | IP 주소 |
| `name` | 이름 |
| `address` | 주소 |
| `date_of_birth` | 생년월일 |

### `error_category`: 저장하지 못한 까닭

| 값 | 뜻 |
| --- | --- |
| `misaligned_row` | CSV 행의 칸 수가 제목 줄과 다름 |
| `cast_error` | 값을 열의 형식으로 바꾸지 못함 |
| `not_null_violation` | 비어 있으면 안 되는 칸이 비어 있음 |
| `pk_duplicate` | 한 파일 안에서 대표 키가 겹침 |
| `unique_violation` | 사용자가 유일하다고 정한 열의 값이 겹침 |
| `fk_orphan` | 가리키는 표에 그 값이 없음 |

### `OrphanPolicy`: 저장하지 못하는 행을 다루는 방법

| 값 | 뜻 |
| --- | --- |
| `quarantine` | 그 행만 `_etl_quarantine_rows`에 따로 둠 |
| `reject_all` | 모두 취소함 |

### `SchemaPattern`: 구조를 만든 방식

| 값 | 뜻 |
| --- | --- |
| `3nf` | 겹치는 값을 줄인 구조(`C1_RELATIONAL`, `C2_NORMALIZED`) |
| `wide` | 원본의 열을 그대로 둔 구조(`C2_COMPACT_RAW`) |
| `star` | 분석용 구조(`C3_ANALYTICS`) |
| `timeseries` | 지금은 쓰지 않음 |
| `hybrid_jsonb` | 지금은 쓰지 않음 |

## 10. 형식 버전과 바뀔 때 알리는 방법

형식 버전은 계획과 결과 JSON의 `contract_version`입니다. 프로그램 버전과는 따로 셉니다. DB 안에는 형식 버전이 없으므로, DB만 받았을 때는 아래 표에 적힌 표와 열이 있는지로 구분해 주세요.

**바꾸는 쪽의 규칙**

- 새 프로그램 버전을 낼 때, 앞서 낸 버전과 형식이 다르면 형식 버전을 한 번 올립니다.
- 읽는 쪽이 고쳐야 하면 가운데 자리를 올립니다. 이름이나 뜻이 바뀌거나 무엇이 없어졌을 때입니다.
- 더해지기만 했으면 끝자리를 올립니다. 새 표, 새 열, 새 항목, 새 값이 여기에 들어갑니다.
- 바뀐 내용은 아래 표와 [CHANGELOG](../CHANGELOG.md)에 적습니다.
- 아직 내지 않은 코드로 만든 결과물에는 마지막으로 낸 형식 버전이 적혀 있습니다.

**읽는 쪽에서 지켜 주세요**

- 모르는 표, 열, 항목, 값이 있어도 멈추지 말고 넘어가 주세요. 끝자리만 오른 버전은 고치지 않고 읽을 수 있습니다.
- 사람이 읽는 글(`notes`, `warnings`, `error_detail`, `rationale`, `description`, `reason`, `detail`)로 무엇을 판단하지 말아 주세요. 글은 버전을 올리지 않고 바꿀 수 있습니다.

| 형식 버전 | 프로그램 버전 | 바뀐 것 |
| --- | --- | --- |
| `0.2.0` | 0.2.0b4 | 이 문서의 기준 |
| `0.3.0` | 0.3.0b1 | **읽는 쪽이 고쳐야 할 것**: 표와 열의 이름에 한글이 그대로 남음(전에는 한글을 지우고 `table_1`, `c0_0ed72a` 같은 이름을 붙임). 코드가 열여섯 자리에서 스물네 자리로 길어지고 비밀 키로 만들어, 전에 만든 코드와 이어지지 않음. 키 열도 코드로 바꿔 저장할 수 있음. IP 주소의 등급이 `L1`에서 `L2`로 바뀌어, 가리고 저장하면 이름이나 전화번호처럼 가려짐. 떼어 낸 열(`extracted_slot`)에는 원본에 빈칸이 없어도 NULL이 있을 수 있음. 적재 결과 JSON의 `db_target`에서 비밀번호를 `***`로 바꿔 적음<br>**더해진 것**: `_etl_masking_keys`, `_etl_key_hash_columns`, `_etl_datasets`의 `rows_updated`·`rollback_snapshots_json`·`snapshot_source_batches_json`, `TableLoadStrategy`의 `embedded_values`, `TargetColumn`의 `key_hash_source_type`·`key_hash_currency`, `transform`의 `pii_pattern_redacted`, `error_category`의 `misaligned_row`, `SensitiveType`의 `identity_number` |

이름을 만드는 방법이 바뀌었으니, 앞선 버전으로 만든 DB에는 이어서 저장하지 말고 새 DB에 저장해 주세요. 원본의 이름이 모두 영어여서 이름이 그대로인 DB에 이어서 저장하면, 먼저 `_etl_datasets`에 새 열 세 개가 더해집니다.

## 11. 공시 원본(XBRL)을 저장한 표

`autoetl load`에 한국 DART나 미국 SEC의 공시 원본 ZIP, 또는 그런 ZIP이 든 폴더를 주면 생깁니다. 표와 열의 이름은 언제나 같고, 원본의 이름이나 `--name-style`을 따르지 않습니다.

### 공시 열의 형식

| 이 절의 형식 | SQLite | DuckDB | PostgreSQL |
| --- | --- | --- | --- |
| 글자 | TEXT | VARCHAR | TEXT |
| 날짜 | TEXT | DATE | DATE |
| 정수 | INTEGER | BIGINT | BIGINT |
| 예/아니요 | INTEGER | BOOLEAN | BOOLEAN |
| 숫자 | (정하지 않음) | DECIMAL(38, 10) | NUMERIC |

숫자는 부호와 단위를 바꾸지 않고, 실수(REAL, DOUBLE)로 저장하지 않습니다.

- **SQLite**에는 십진수 형식이 없습니다. 64비트에 담기는 정수는 INTEGER로, 소수와 그보다 큰 정수는 적힌 그대로 글자로 저장합니다. 크기를 견주거나 더할 때는 `CAST("value_number" AS REAL)`로 바꿔 쓰되, 이때는 끝자리가 조금 달라질 수 있습니다.
- **DuckDB**에서 정수 28자리나 소수 10자리를 넘는 숫자는 `value_text`에 넣고 `warnings`로 알립니다.

### `xbrl_filings`: 공시

대표 키는 `source`와 `filing_id`입니다.

| 공시 열 | 형식 | 빈칸 | 뜻 |
| --- | --- | --- | --- |
| `format` | 정수 | 있음 | ZIP 옆에 놓인 설명 JSON의 판. JSON이 없으면 NULL |
| `source` | 글자 | 없음 | 받은 곳. 한국 DART는 `opendart`, 미국 SEC는 `sec` |
| `filing_id` | 글자 | 없음 | 접수번호 |
| `company_id` | 글자 | 있음 | 회사 번호. DART 고유번호 여덟 자리나 SEC CIK 열 자리 |
| `company_name` | 글자 | 있음 | 회사 이름 |
| `report` | 글자 | 있음 | 보고서의 종류(`사업보고서`, `10-K`) |
| `amended` | 예/아니요 | 있음 | 정정공시인지 |
| `period_end` | 날짜 | 있음 | 보고서가 다루는 기간의 마지막 날 |
| `filed_at` | 날짜 | 있음 | 낸 날 |
| `received_at` | 글자 | 있음 | ZIP을 받은 시각(UTC) |
| `source_urls` | 글자 | 있음 | 받은 주소. JSON 목록 |
| `zip_bytes` | 정수 | 없음 | ZIP의 크기 |
| `zip_sha256` | 글자 | 없음 | ZIP의 SHA-256 |
| `taxonomy` | 글자 | 있음 | 값에 가장 많이 쓴 재무 계정 체계와 판(`us-gaap/2023`) |

ZIP 옆에 이름이 같은 설명 JSON이 없으면, ZIP과 접수번호에서 알 수 있는 칸만 채우고 나머지는 NULL입니다. 이때 한국 공시의 `amended`는 언제나 NULL입니다. 정정공시인데도 파일 안에는 정정이 아니라고 적힌 것이 있어 믿을 수 없습니다.

### `xbrl_facts`: 공시에 적힌 값

대표 키는 없습니다. 한 공시의 같은 자리에 서로 다른 값이 적혀 있으면 모두 저장하고 `warnings`로 알립니다.

| 공시 열 | 형식 | 빈칸 | 뜻 |
| --- | --- | --- | --- |
| `source` | 글자 | 없음 | 받은 곳 |
| `filing_id` | 글자 | 없음 | 접수번호. `source`와 함께 `xbrl_filings`의 한 행을 가리킴 |
| `company_id` | 글자 | 있음 | 공시를 낸 회사의 번호 |
| `account_id` | 글자 | 없음 | 계정 ID(`us-gaap_Assets`, `ifrs-full_Assets`) |
| `account_name` | 글자 | 있음 | 공시에 든 계정 이름. 없으면 NULL |
| `account_origin` | 글자 | 없음 | 표준 계정이면 `standard`, 회사가 만든 계정이면 `company` |
| `period_start` | 날짜 | 있음 | 기간의 첫날. 한 시점의 값이면 NULL |
| `period_end` | 날짜 | 있음 | 기간의 마지막 날이나 그 시점 |
| `consolidation` | 글자 | 있음 | 한국 공시에서 연결이면 `CFS`, 별도면 `OFS`. 적혀 있지 않으면 NULL |
| `dimensions` | 글자 | 있음 | 그 밖의 나눔(부문, 제품). `기준=구성원`을 `\|`로 이은 글. 전체의 값이면 NULL |
| `unit` | 글자 | 있음 | 단위(`KRW`, `USD`, `shares`, `USD/shares`). 숫자 값에는 언제나 있고 글자 값이면 NULL |
| `value_number` | 숫자 | 있음 | 숫자 값 |
| `value_text` | 글자 | 있음 | 글자 값. `value_number`와 둘 중 하나만 있음 |
| `lang` | 글자 | 있음 | 글자 값의 언어(`ko`, `en-US`) |
| `decimals` | 글자 | 있음 | 적힌 정확도. `-6`이면 백만 단위로 반올림한 값, `INF`면 정확한 값 |

- 재무제표의 합계를 보려면 `dimensions`가 NULL인 행을 고르세요. 한국 공시는 `consolidation`도 함께 고릅니다.
- 옛 한국 공시는 IFRS 계정을 `ifrs-full_Assets`가 아니라 `ifrs_Assets`로 적습니다. 여러 해를 함께 볼 때는 둘 다 찾으세요.
- 옛 한국 공시에는 계정 이름이 일부만 들어 있습니다. 이름이 들어 있지 않은 표준 계정의 `account_name`은 NULL입니다.
- `dimensions`에 `xbrli_identifier=<번호>`가 있으면 이 공시를 낸 회사가 아닌 다른 회사의 값입니다.
- 문서 정보 계정(`dei_`, `dart-gcd_`)과 임원의 보수 계정(`ecd_`)에는 담당자나 임원의 이름과 연락처가 있어 값을 저장하지 않습니다.
- 값을 뽑아 둔 파일(`_htm.xml`)이 ZIP에 없는 미국 공시는 본문(HTML)에 표시된 값을 읽습니다. 본문에는 `1,234`처럼 적혀 있어도 표시된 자릿수와 부호를 붙인 값을 저장합니다. 본문에 적힌 방식을 알 수 없는 값은 저장하지 않고 `warnings`로 몇 개인지 알립니다.
- 두 표에도 `--no-audit-columns`를 붙이지 않으면 3절의 이력 열이 있습니다.
- `--mask-pii`를 붙이면 `value_text`에 든 이메일과 전화번호를 가립니다. 글에 든 사람 이름은 찾지 못합니다. 한 번 가려 저장한 DB에 이 옵션 없이 공시를 더 넣으려 하면, 저장하지 않고 옵션을 붙이라고 알립니다.

### `xbrl_latest_filings`: 볼 공시를 고르는 뷰

`xbrl_filings`와 열이 같습니다(이력 열은 없음). 받은 곳, 회사, 보고서, 기간이 같은 공시 가운데 숫자 값이 든 가장 최근의 공시 하나만 보여 줍니다. 표지만 고친 정정공시는 숫자 값이 없어 고르지 않습니다. 값마다 가장 최근 것을 고르지는 않으므로, 정정공시에서 빠진 값이 되살아나지 않습니다. 회사, 보고서, 기간 가운데 하나라도 모르는 공시는 다른 공시와 견주지 않고 모두 보여 줍니다.

```sql
SELECT f."company_name", f."period_end", v."account_name", v."value_number", v."unit"
FROM "xbrl_latest_filings" AS f
JOIN "xbrl_facts" AS v ON v."source" = f."source" AND v."filing_id" = f."filing_id"
WHERE v."account_id" IN ('ifrs-full_Assets', 'ifrs_Assets', 'us-gaap_Assets')
  AND v."period_end" = f."period_end" AND v."dimensions" IS NULL
```

### 공시를 다시 저장하거나 되돌렸을 때

- 이미 저장한 공시인지는 `source`와 접수번호로 알아봅니다. 저장한 공시의 ZIP은 다시 열지 않습니다.
- 공시 하나를 저장할 때마다 확정합니다. 도중에 끊기면 그 배치의 `status`는 `partial`이고, 다시 실행하면 나머지 공시만 저장합니다.
- 열지 못한 공시가 있어도 나머지는 저장합니다. 무엇을 왜 열지 못했는지는 `filings`와 `warnings`에 있습니다. `--on-error reject_all`을 붙이면 하나라도 열지 못했을 때 모두 취소합니다.
- 관리 표의 데이터셋은 공시마다가 아니라 표마다 하나이고, `source_name`은 `공시 3건`처럼 적습니다. `source_sha256`은 NULL입니다. 공시마다의 SHA-256은 `xbrl_filings`에 있습니다.
- `--force`를 붙이면 앞서 저장한 값을 지우고 다시 넣습니다. 이렇게 다시 넣은 공시가 든 배치는 되돌릴 수 없습니다.
