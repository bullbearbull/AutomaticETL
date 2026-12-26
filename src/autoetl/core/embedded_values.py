"""규칙이 보이는 글과 파일 이름·경로·웹 주소 속에 든 다른 열의 값을 찾는다.

이름 열을 가려도 파일 이름에 그 이름이 남으면 가린 뜻이 없다. 그래서 어느 글 열에 어느
열의 값이 들어 있는지 미리 찾고, 적재 계획이 그 글 열도 함께 가리게 한다.

원본 셀 값은 돌려주지 않고 로그·예외에도 넣지 않는다. 돌려주는 것은 열 이름과 비율뿐이다.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from autoetl.contracts import (
    MultiTableRelationAnalysis,
    PhysicalType,
    SensitiveType,
    SensitivityAssignment,
    SensitivityLevel,
    SensitivityMap,
    TableProfileBundle,
)
from autoetl.core.context import quote_identifier

if TYPE_CHECKING:
    from autoetl.core.multi_context import MultiTableContext

ColumnKey = tuple[str, str]
"""(원본 표 이름, 원본 열 이름)."""

EMBEDDED_DETECTOR = "embedded_value"

TEXT_SAMPLE_LIMIT = 1000
"""글 열 하나에서 살펴보는 서로 다른 값의 최대 개수."""

MIN_TEXT_SHARE = 0.3
"""다른 열의 값이 든 글이 이 비율보다 적으면 우연히 겹친 것으로 본다."""

MIN_MATCHED_VALUES = 2
"""서로 다른 값이 이만큼은 보여야 한다. 모든 글에 같은 낱말이 있는 경우를 거른다."""

MIN_FILE_SHARE = 0.5
"""규칙이 보이지 않는 글 열은 파일 이름·경로·웹 주소가 이만큼은 되어야 살펴본다."""

_PROTECTED_LEVELS = frozenset({SensitivityLevel.L2, SensitivityLevel.L3})

# 값만 보고 사람을 알 수 있는 유형. 주소(`서울시 강남구`)와 생년월일은 지점 이름이나 주문
# 번호에도 흔히 들어 있어 글 속에서는 찾지 않는다.
_IDENTIFYING_TYPES = frozenset(
    {
        SensitiveType.NAME,
        SensitiveType.PHONE_NUMBER,
        SensitiveType.EMAIL,
        SensitiveType.RESIDENT_REGISTRATION_NUMBER,
        SensitiveType.FOREIGNER_REGISTRATION_NUMBER,
        SensitiveType.IDENTITY_NUMBER,
        SensitiveType.CARD_NUMBER,
        SensitiveType.BANK_ACCOUNT,
        SensitiveType.IP_ADDRESS,
    }
)

_NOT_WORD = r"[^\p{L}\p{N}]+"
_NOT_ASCII_WORD = r"[^a-z0-9]+"

# `신청서.pdf`, `신청서.pdf (235KB)`, `신청서.pdf 외 2건`, `access.log.1`
_FILE_NAME = r"\.(7z|[a-z][a-z0-9]{1,9})([.-][0-9]+)*(\s*\([^()]*\)|\s*외\s*[0-9]+\s*[건개])?$"
# `https://…`, `C:\…`, `\\서버\…`, `/…`, `~/…`, 띄어쓰기 없이 세 단계 이상인 `자료/신청/…`
_PATH = r"^([a-z][a-z0-9+.-]*://|[a-z]:[\\/]|[~.]{0,2}[\\/]|[^\s\\/]+[\\/][^\s\\/]+[\\/]\S*$)"

# IP 주소에서 앞의 `[`와 `::`(IPv4를 뜻하는 `::ffff:`까지), 뒤의 포트·장치 이름·네트워크 길이.
# `::1`처럼 `::` 뒤에 한 묶음뿐인 주소는 너무 짧아, 떼고 나면 아래 모양에 맞지 않는다.
_AROUND_ADDRESS = r"^\[?(?:::(?:ffff:)?)?|[\]%/].*$"
_IPV4_WITH_PORT = r"^([0-9.]+):[0-9]+$"
_ADDRESS_SHAPE = "[0-9a-f]+[.:]+[0-9a-f][0-9a-f.:]*"


@dataclass(frozen=True)
class _Column:
    key: ColumnKey
    name: str
    view: str
    is_address: bool = False
    has_pattern: bool = False


def find_embedded_values(
    mctx: MultiTableContext | None,
    bundles: Sequence[TableProfileBundle],
    relations: MultiTableRelationAnalysis,
    sensitivity: Mapping[str, SensitivityMap],
) -> dict[ColumnKey, dict[ColumnKey, float]]:
    """글 열마다 그 속에 값이 든 열과, 그 값이 보인 비율을 돌려준다.

    글에서 떼어 낸 조각이 다른 표의 키와 이어진 경우와, 이름·전화번호처럼 사람을 바로
    가리키는 열의 값이 글 속에 보이는 경우를 모은다. ``mctx``가 없으면 앞의 것만 찾는다.
    """
    found: dict[ColumnKey, dict[ColumnKey, float]] = {}
    for fk in relations.foreign_keys:
        if fk.child_slot_name is not None:
            text = (fk.child_table, fk.child_columns[0])
            source = (fk.parent_table, fk.parent_columns[0])
            found.setdefault(text, {})[source] = fk.inclusion_rate
    if mctx is None:
        return found

    texts: list[_Column] = []
    sources: list[_Column] = []
    for bundle in bundles:
        table_texts, table_sources = _columns_to_search(mctx, bundle, sensitivity)
        texts += table_texts
        sources += table_sources
    for text, source, share in _search(mctx, texts, sources):
        found.setdefault(text, {}).setdefault(source, share)
    return found


def _columns_to_search(
    mctx: MultiTableContext,
    bundle: TableProfileBundle,
    sensitivity: Mapping[str, SensitivityMap],
) -> tuple[list[_Column], list[_Column]]:
    """표 하나에서 살펴볼 글 열과, 글 속에서 찾을 값이 든 열을 나눠 돌려준다."""
    texts: list[_Column] = []
    sources: list[_Column] = []
    table = bundle.source.table_name
    slot = mctx.get_by_id(bundle.source.table_id)
    position = {col.name: col.index for col in bundle.ingest.columns}
    personal = {
        item.column: item
        for item in sensitivity[table].assignments
        if item.level in _PROTECTED_LEVELS
    }
    for cls in bundle.classifications:
        column = _Column(
            key=(table, cls.column),
            name=quote_identifier(slot.column_id_of(position[cls.column])),
            view=f"{bundle.source.table_id}.normalized",
        )
        item = personal.get(cls.column)
        if item is not None:
            if not _IDENTIFYING_TYPES.isdisjoint(item.types):
                is_address = SensitiveType.IP_ADDRESS in item.types
                sources.append(replace(column, is_address=is_address))
        elif cls.string_pattern is not None:
            texts.append(replace(column, has_pattern=True))
        elif cls.physical_type is PhysicalType.STRING:
            texts.append(column)
    return texts, sources


def with_embedded_columns(
    sensitivity: Mapping[str, SensitivityMap],
    embedded: Mapping[ColumnKey, Mapping[ColumnKey, float]],
) -> dict[str, SensitivityMap]:
    """개인정보 열의 값이 든 글 열도 개인정보 열로 더한 민감도 지도를 만든다."""
    personal = {
        (table, item.column): item
        for table, smap in sensitivity.items()
        for item in smap.assignments
    }
    extended = dict(sensitivity)
    for (table, column), sources in embedded.items():
        held = [
            (personal[source], share)
            for source, share in sources.items()
            if source in personal and personal[source].level in _PROTECTED_LEVELS
        ]
        if not held or (table, column) in personal:
            continue
        levels = {item.level for item, _ in held}
        assignment = SensitivityAssignment(
            column=column,
            types=list(dict.fromkeys(stype for item, _ in held for stype in item.types)),
            level=SensitivityLevel.L3 if SensitivityLevel.L3 in levels else SensitivityLevel.L2,
            detector=EMBEDDED_DETECTOR,
            confidence=min(item.confidence for item, _ in held),
            matched_rate=round(max(share for _, share in held), 4),
        )
        smap = extended[table]
        extended[table] = smap.model_copy(update={"assignments": [*smap.assignments, assignment]})
    return extended


def _joined(expr: str) -> str:
    """소문자로 바꾸고 띄어쓰기·`-`·`_`·`.` 같은 구분 기호를 뺀 비교용 글."""
    return f"regexp_replace(lower(CAST({expr} AS VARCHAR)), '{_NOT_WORD}', '', 'g')"


def _grouped(expr: str) -> str:
    """소문자로 바꾸고 숫자 묶음과 영문 묶음을 `.`으로 나눈 비교용 글.

    구분 기호를 모두 빼면 `10.0.1.11`이 날짜나 번호와 섞이므로, IP 주소는 묶음끼리 견준다.
    `10-0-1-11`로 적거나 앞뒤에 글자가 붙어도 같은 묶음이 된다.
    """
    text = f"regexp_replace(lower(CAST({expr} AS VARCHAR)), '[^0-9a-z]', '.', 'g')"
    text = f"regexp_replace({text}, '([a-z])([0-9])', '\\1.\\2', 'g')"
    text = f"regexp_replace({text}, '([0-9])([a-z])', '\\1.\\2', 'g')"
    return f"'.' || {text} || '.'"


def _texts_of(col: _Column) -> str:
    """글 열 하나에서 살펴볼 글을 고르는 질의.

    규칙이 보이지 않는 열은 파일 이름이나 경로가 많을 때만 고른다. 메모처럼 자유롭게 쓴
    글까지 통째로 바꾸면 읽을 내용이 남지 않는다.
    """
    sample = (
        f"SELECT DISTINCT CAST({col.name} AS VARCHAR) AS text FROM {col.view} "
        f"WHERE {col.name} IS NOT NULL ORDER BY hash(text), text LIMIT {TEXT_SAMPLE_LIMIT}"
    )
    if col.has_pattern:
        return sample
    is_file = f"regexp_matches(lower(trim(text)), '{_FILE_NAME}|{_PATH}')"
    return (
        f"SELECT text FROM ({sample}) "
        f"QUALIFY avg(CAST({is_file} AS INTEGER)) OVER () >= {MIN_FILE_SHARE}"
    )


def _values_of(col: _Column) -> str:
    """값 열 하나에서 비교할 값을 고르는 질의. IP 주소는 앞뒤에 붙은 것을 떼고 고른다."""
    if not col.is_address:
        return f"SELECT false AS grouped, {_joined(col.name)} AS value FROM {col.view}"
    bare = f"lower(trim(CAST({col.name} AS VARCHAR)))"
    bare = f"regexp_replace({bare}, '{_AROUND_ADDRESS}', '', 'g')"
    bare = f"regexp_replace({bare}, '{_IPV4_WITH_PORT}', '\\1')"
    return (
        f"SELECT true AS grouped, {_grouped('address')} AS value "
        f"FROM (SELECT {bare} AS address FROM {col.view}) "
        f"WHERE regexp_full_match(address, '{_ADDRESS_SHAPE}')"
    )


def _search(
    mctx: MultiTableContext,
    texts: Sequence[_Column],
    sources: Sequence[_Column],
) -> list[tuple[ColumnKey, ColumnKey, float]]:
    """글 열과 값 열의 모든 짝을 DuckDB에서 한 번에 견준다."""
    if not texts or not sources:
        return []
    assert mctx.connection is not None
    text_rows = " UNION ALL ".join(
        f"SELECT {index} AS id, text FROM ({_texts_of(col)})" for index, col in enumerate(texts)
    )
    value_rows = " UNION ALL ".join(
        f"SELECT {index} AS source, * FROM ({_values_of(col)})" for index, col in enumerate(sources)
    )
    # `홍길동신청서`처럼 붙여 쓴 글에서도 찾는다(anywhere). 짧은 영문·숫자는 `annual` 안의
    # `ann`처럼 다른 낱말에 묻히기 쉬워 낱말 전체가 같을 때만 센다(whole_word).
    # IP 주소(grouped)는 글도 같은 묶음으로 나눠 견준다.
    rows = mctx.connection.execute(
        f"""
        WITH texts AS ({text_rows}),
        source_values AS (
            SELECT DISTINCT source, grouped, value FROM ({value_rows})
            WHERE length(value) >= 3 AND NOT regexp_full_match(value, '[0-9]{{1,6}}')
        ),
        anywhere AS (
            SELECT source, grouped, value, length(value) AS size FROM source_values
            WHERE length(value) >= 7 OR NOT regexp_full_match(value, '[a-z0-9]+')
        ),
        whole_word AS (SELECT * FROM source_values ANTI JOIN anywhere USING (source, value)),
        pieces AS (
            SELECT id, text, grouped, reading, size,
                unnest(range(1, length(reading) - size + 2)) AS start
            FROM (
                SELECT id, text, false AS grouped, {_joined("text")} AS reading FROM texts
                UNION ALL
                SELECT id, text, true, {_grouped("text")} FROM texts
            )
            JOIN (SELECT DISTINCT grouped, size FROM anywhere) USING (grouped)
            WHERE length(reading) >= size
        ),
        words AS (
            SELECT id, text, unnest(string_split_regex(lower(text), '{_NOT_ASCII_WORD}')) AS word
            FROM texts
        ),
        hits AS (
            SELECT p.id, p.text, v.source, v.value FROM pieces p
            JOIN anywhere v ON v.grouped = p.grouped AND v.size = p.size
                AND v.value = substr(p.reading, p.start, p.size)
            WHERE v.grouped
                OR NOT regexp_full_match(v.value, '[a-z0-9]+')
                OR regexp_matches(
                    lower(p.text),
                    '(^|[^a-z0-9])'
                    || regexp_replace(v.value, '(.)', '\\1[^a-z0-9]*', 'g')
                    || '($|[^a-z0-9])'
                )
            UNION
            SELECT w.id, w.text, v.source, v.value FROM words w
            JOIN whole_word v ON v.value = w.word
        )
        SELECT id, source, count(DISTINCT text) / any_value(total)
        FROM hits
        JOIN (SELECT id, count(*) AS total FROM texts GROUP BY id) USING (id)
        JOIN (SELECT source, count(*) AS known FROM source_values GROUP BY source) USING (source)
        GROUP BY id, source
        HAVING count(DISTINCT text) >= {MIN_TEXT_SHARE} * any_value(total)
           AND count(DISTINCT value) >= least({MIN_MATCHED_VALUES}, any_value(known))
        ORDER BY id, source
        """
    ).fetchall()
    return [(texts[text].key, sources[source].key, float(share)) for text, source, share in rows]


__all__ = [
    "EMBEDDED_DETECTOR",
    "ColumnKey",
    "find_embedded_values",
    "with_embedded_columns",
]
