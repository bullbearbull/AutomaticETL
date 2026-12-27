"""P1 분석 컨텍스트 — 원본 판독과 DuckDB 적재를 소유한다.

AnalysisContext 하나가 파이프라인 실행 전체의 입력 상태를 뜻한다(T-0021):

- 입력 추론은 S0의 probe_source(T-0023)가 맡는다: 인코딩(BOM → UTF-8 엄격 →
  charset-normalizer, 비 UTF-8은 임시 UTF-8 파일로 변환), 구분자, 헤더 행 수.
  오류 경로(빈 CSV·CSV 구문 오류 → InputError)는 v0 러너와 같다.
- 프로세스 안 DuckDB 연결 하나에 원본을 **전 값 VARCHAR** 테이블(`raw`)로
  적재한다. 원문은 바꾸지 않는다: 앞자리 0('007'), 지수 표기('1E5'),
  공백만 있는 값('  ')은 그대로 남고, 따옴표 없는 빈 칸은 NULL, 따옴표로
  감싼 빈 문자열("")은 ''로 구분해 남는다(allow_quoted_nulls=false).
- **파일에서 온 문자열은 SQL 문장에 넣지 않는다.** 적재할 때부터 컬럼 이름을
  코드가 만든 내부 식별자(c0, c1, …)로 지정하고, 원래 헤더 이름은 Python
  쪽(ContextColumn)에만 둔다. 조작된 헤더로 다른 SQL 문장을 실행시키거나
  특수문자(큰따옴표 등) 때문에 적재가 깨지는 일이 없다.
- 연결 기본값을 잠근다(심층 방어): 확장 자동 설치·자동 로드 끔, 원본 적재가
  끝나면 외부 접근(파일 함수·ATTACH) 끔. 이후 단계 쿼리는 메모리 테이블만
  볼 수 있다. 밖에서 만든 spec도 SQL에 넣기 전에 검사한다(구분자 후보·
  헤더 행 수 범위) — probe를 거치는 경로만 보호되면 안 된다.
- 적재 뒤 raw 행 수와 감지한 행 수를 대조해 다르면 멈춘다(빈 줄 건너뛰기가
  파일과 어긋나 헤더가 데이터로 들어가는 일을 잡는다). 안내에는 값이 없다.
- DuckDB 임시 폴더와 인코딩 변환 임시 파일은 close()(예외로 끝나도) 지운다.

이후 단계가 쓰는 자리: normalized_view(S3 타입 추론이 정규화 뷰 이름을
채운다), stage_artifacts(pipeline이 단계 산출물을 단계 키로 등록한다).
단계는 앞 단계 산출물을 함수 인자로 받는 게 기본 인터페이스다
(core/README.md 참조).
"""

from __future__ import annotations

import csv
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb

from autoetl.core.errors import InputError
from autoetl.core.stages.s00_ingest import (
    DELIMITER_CANDIDATES,
    HEADER_SCAN_LIMIT,
    SourceSpec,
    probe_source,
)

RAW_TABLE = "raw"
"""원본 테이블. 컬럼 이름은 코드가 만든 내부 식별자(c0, c1, …)다."""

INTERNAL_ID_OF_POSITION = "c{position}"
"""내부 식별자 형식. 위치가 곧 신원이다(헤더 문자열과 무관)."""


def quote_identifier(identifier: str) -> str:
    """SQL 식별자를 안전하게 큰따옴표로 감싼다(내부의 따옴표는 두 번).

    단계 쿼리에서 식별자를 인용해야 할 때는 반드시 이 함수를 쓴다
    (core/README.md 규약). 원본 헤더 문자열을 식별자로 쓰지 않는 규칙은
    그대로다 — 내부 식별자(c0, …)나 단계가 만든 이름에만 쓴다.
    """
    return '"' + identifier.replace('"', '""') + '"'


@dataclass(frozen=True)
class ContextColumn:
    """원본 컬럼 하나의 세 가지 이름."""

    position: int
    original_name: str
    column_id: str


class AnalysisContext:
    """한 번의 파이프라인 실행이 공유하는 입력 상태와 DuckDB 연결.

    컨텍스트 매니저로 쓴다(`with AnalysisContext(path) as ctx:`). 블록이
    끝나면(예외로 끝나도) 연결을 닫고 임시 폴더와 인코딩 변환 임시 파일을 지운다.

    입력 추론(spec)을 넘기지 않으면 probe_source(S0 추론)로 직접 판정한다
    (T-0023: 인코딩·구분자·헤더 행 수). pipeline은 probe 결과를 재사용해
    두 번 판정하지 않는다.
    """

    def __init__(
        self,
        input_path: Path,
        *,
        spec: SourceSpec | None = None,
        memory_limit: str | None = None,
        threads: int | None = None,
    ) -> None:
        self.input_path = input_path
        self.source_name = input_path.name
        self.spec = probe_source(input_path) if spec is None else spec
        self._validate_spec(self.spec, input_path)
        self.header = list(self.spec.header)
        self.row_count = self.spec.row_count
        self.size_bytes = self.spec.size_bytes
        self.columns = tuple(
            ContextColumn(
                position=position,
                original_name=name,
                column_id=INTERNAL_ID_OF_POSITION.format(position=position),
            )
            for position, name in enumerate(self.header)
        )
        # 이후 단계가 채우는 자리(모듈 docstring 참조).
        self.normalized_view: str | None = None
        self.stage_artifacts: dict[str, object] = {}

        self._temp_dir = Path(tempfile.mkdtemp(prefix="autoetl-duckdb-"))
        config: dict[str, Any] = {
            "temp_directory": str(self._temp_dir),
            # P1 규칙: core는 네트워크·확장 없이 돈다. 확장 자동 설치·로드 잠금.
            "autoinstall_known_extensions": False,
            "autoload_known_extensions": False,
        }
        if memory_limit is not None:
            config["memory_limit"] = memory_limit
        if threads is not None:
            config["threads"] = threads
        try:
            self.connection = duckdb.connect(database=":memory:", config=config)
            try:
                # 파일에서 온 문자열(헤더)은 SQL에 넣지 않는다. 컬럼 이름을 코드가
                # 만든 내부 식별자(c0, c1, …)로 지정해 적재하고 원래 헤더 이름은
                # ContextColumn(Python)에만 남는다. 식별자는 [c][0-9] 글자뿐이라
                # 문장 조립이 안전하다. 구분자도 후보 집합(, ; 탭 |) 안의 한 글자다.
                # skip은 헤더가 끝나는 물리 줄 위치(빈 줄 포함)라 맨 앞 빈 줄이
                # 있어도 헤더가 데이터로 적재되지 않는다(T-0023).
                columns_spec = ", ".join(
                    f"'{column.column_id}': 'VARCHAR'" for column in self.columns
                )
                if self.row_count == 0:
                    column_definitions = ", ".join(
                        f"{quote_identifier(column.column_id)} VARCHAR" for column in self.columns
                    )
                    self.connection.execute(f"CREATE TABLE {RAW_TABLE} ({column_definitions})")
                else:
                    load_query = (
                        f"CREATE TABLE {RAW_TABLE} AS SELECT * FROM read_csv(?, "
                        f"header=false, skip={self.spec.skip_lines}, "
                        f"columns={{{columns_spec}}}, "
                        f"allow_quoted_nulls=false, delim='{self.spec.delimiter}'"
                    )
                    try:
                        self.connection.execute(load_query + ")", [str(self.spec.load_path)])
                    except duckdb.Error:
                        # strict_mode(기본 true)는 \r\n·\r·\n이 섞인 줄바꿈을
                        # 거부해 probe(csv 모듈)가 받아들인 파일을 적재하지 못한다.
                        # 그럴 때만 strict_mode=false로 한 번 더 읽는다. 이때
                        # 감지기는 이스케이프를 ''로 골라 ""를 풀지 않으므로
                        # quote·escape를 csv 모듈처럼 못 박는다.
                        self._load_mixed_newlines(load_query)
                    if len(self.columns) == 1:
                        # 한 열 파일은 DuckDB가 빈 줄을 값이 NULL인 행으로 읽는다.
                        # probe는 빈 줄을 데이터 행으로 세지 않으므로 지운다
                        # (따옴표로 감싼 빈 값 ''은 NULL이 아니라 남는다).
                        self.connection.execute(
                            f"DELETE FROM {RAW_TABLE} "
                            f"WHERE {quote_identifier(self.columns[0].column_id)} IS NULL"
                        )
                # 적재한 행 수와 감지한 행 수가 같은지 대조한다. 어긋나면 빈 줄
                # 건너뛰기가 파일과 다르게 흘러 헤더가 데이터로 들어갔다는 뜻이다.
                loaded = self.connection.execute(f"SELECT COUNT(*) FROM {RAW_TABLE}").fetchone()
                if loaded is None or loaded[0] != self.spec.row_count:
                    raise InputError(
                        f"적재한 행 수가 감지한 행 수와 다르다({input_path}). "
                        "헤더 행·빈 행 건너뛰기가 파일과 어긋났다."
                    )
            except duckdb.Error as exc:
                # 적재 실패(행마다 컬럼 수가 다른 등)도 입력 문제다. DuckDB 오류
                # 원문에 파일 내용이 섞일 수 있으므로 종류만 안내한다(금지 패턴 1·6).
                raise InputError(
                    f"입력 CSV를 적재하지 못했다({input_path}). 이유: "
                    f"{type(exc).__name__} — 행마다 컬럼 수가 다르거나 읽을 수 "
                    "없는 형식이다."
                ) from exc
            # 원본 적재가 끝났으니 외부 접근(파일 함수·ATTACH)을 끈다. 이후 단계
            # 쿼리는 메모리 테이블만 볼 수 있다(심층 방어).
            self.connection.execute("SET enable_external_access = false")
        except BaseException:
            self.close()
            raise

    def _load_mixed_newlines(self, load_query: str) -> None:
        """strict_mode를 끄고 읽되, 읽은 칸이 csv 모듈과 하나라도 다르면 멈춘다.

        strict_mode=false는 컬럼 수보다 많은 칸을 말없이 버리고, `\\r`만 쓴 줄 뒤의
        첫 글자를 먹기도 한다. 그런 파일은 값이 빠진 채 적재하지 않는다.
        """
        self.connection.execute(
            load_query + ", strict_mode=false, quote='\"', escape='\"')",
            [str(self.spec.load_path)],
        )
        if not any(self._matches_csv_reading(spaced=spaced) for spaced in (False, True)):
            raise InputError(
                f"입력 CSV를 적재하지 못했다({self.input_path}). 이유: "
                "행마다 컬럼 수가 다르거나 읽을 수 없는 형식이다."
            )

    def _matches_csv_reading(self, *, spaced: bool) -> bool:
        """적재한 표가 csv 모듈로 읽은 데이터 행과 칸까지 같은가."""
        query = f"SELECT * FROM {RAW_TABLE}"
        if len(self.columns) == 1:
            # 한 열 파일의 빈 줄은 NULL 행으로 읽힌다. csv 모듈은 빈 줄을 세지 않는다.
            query += f" WHERE {quote_identifier(self.columns[0].column_id)} IS NOT NULL"
        loaded = self.connection.execute(query)
        with open(self.spec.load_path, encoding="utf-8-sig", newline="") as handle:
            reader = csv.reader(handle, delimiter=self.spec.delimiter, skipinitialspace=spaced)
            try:
                for record in reader:
                    if not record or reader.line_num <= self.spec.skip_lines:
                        continue
                    row = loaded.fetchone()
                    if row is None or [value or "" for value in row] != record:
                        return False
            except csv.Error:
                return False
        return loaded.fetchone() is None

    @staticmethod
    def _validate_spec(spec: SourceSpec, input_path: Path) -> None:
        """심층 방어: probe를 거치지 않은 spec도 SQL 조립 전에 검사한다.

        delimiter와 header_row_count는 SQL 문장에 들어가는 값이라 후보 집합과
        허용 범위를 여기서도 확인한다(probe의 검사는 probe 경로에만 작동한다).
        """
        if spec.delimiter not in DELIMITER_CANDIDATES:
            raise InputError(f"spec의 구분자가 후보 집합(, ; 탭 |)에 없다({input_path}).")
        header_rows = spec.header_row_count
        if not isinstance(header_rows, int) or not 0 <= header_rows <= HEADER_SCAN_LIMIT:
            raise InputError(
                f"spec의 헤더 행 수가 허용 범위(0~{HEADER_SCAN_LIMIT})를 벗어났다({input_path})."
            )
        if not isinstance(spec.skip_lines, int) or spec.skip_lines < 0:
            raise InputError(f"spec의 건너뛸 줄 수가 0보다 작다({input_path}).")

    def column_id_of(self, position: int) -> str:
        """위치 → 내부 식별자. 단계 쿼리는 이 이름으로 원본 컬럼을 가리킨다."""
        return self.columns[position].column_id

    def close(self) -> None:
        """연결을 닫고 임시 폴더와 변환 임시 파일을 지운다. 여러 번 불러도 안전하다."""
        connection = getattr(self, "connection", None)
        if connection is not None:
            connection.close()
        temp_dir = getattr(self, "_temp_dir", None)
        if temp_dir is not None and temp_dir.exists():
            shutil.rmtree(temp_dir, ignore_errors=True)
        spec = getattr(self, "spec", None)
        if spec is not None and spec.converted:
            spec.load_path.unlink(missing_ok=True)

    def __enter__(self) -> AnalysisContext:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
