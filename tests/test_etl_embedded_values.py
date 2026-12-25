"""Protecting a person column also protects the text columns that carry its values."""

from __future__ import annotations

import hmac
import re
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path

import duckdb
import pytest

from autoetl.contracts import (
    ColumnOverride,
    EmbeddedValueSource,
    MaskingPolicy,
    SchemaOverrideSpec,
    SensitiveType,
    SensitivityLevel,
)
from autoetl.core.db_loader import inspect_db_catalog, load_tables
from autoetl.core.embedded_values import (
    EMBEDDED_DETECTOR,
    find_embedded_values,
    with_embedded_columns,
)
from autoetl.core.multi_analyze import analyze_tables
from autoetl.core.multi_context import MultiTableContext, NamedTableInput, profile_all_tables
from autoetl.core.relations_multi import analyze_multi_table_relations
from autoetl.core.stages.s07_sensitivity import detect_table_sensitivity
from autoetl.security.masking_key import read_masking_key

ENGINES = pytest.mark.parametrize("engine", ["sqlite", "duckdb"])

# 지어낸 이름과 쓰이지 않는 번호
_NAMES = ("가온별", "나래솔", "다솜빛", "라온달", "마루한", "바다온")
_PHONES = tuple(f"010-0000-{1001 + index}" for index in range(len(_NAMES)))
_APPLICANTS = NamedTableInput(
    "applicants",
    ("이름", "전화번호", "applied_on"),
    tuple(
        (name, phone, f"2031-03-{index + 1:02d}")
        for index, (name, phone) in enumerate(zip(_NAMES, _PHONES, strict=True))
    ),
)
_FILES = NamedTableInput(
    "files",
    ("file_no", "file_name", "pages"),
    tuple(
        (f"F-{index + 1:03d}", f"신청서_{_NAMES[index % 6]}_{index % 3 + 1}.pdf", str(index % 4))
        for index in range(12)
    ),
)
_ONE_TABLE = NamedTableInput(
    "entries",
    ("entry_no", "이름", "file_name"),
    tuple(
        (f"E-{index + 1:03d}", name, f"{name}_신청서.pdf") for index, name in enumerate(_NAMES * 2)
    ),
)
# 여러 사람이 저마다 지은 파일 이름이라 모양에 규칙이 없다.
_FILE_SHAPES = (
    "신청서({name}).pdf",
    "{name}-통장사본.jpg",
    "203103{index:02d}_{name}_이력서.hwp",
    "{name} 이력서 최종.docx (235KB)",
    "이력서 {name}.pdf 외 2건",
)
_MIXED_SHAPES = NamedTableInput(
    "entries",
    ("entry_no", "이름", "file_name"),
    tuple(
        (f"E-{index + 1:03d}", name, _FILE_SHAPES[index % 5].format(name=name, index=index + 1))
        for index, name in enumerate(_NAMES * 5)
    ),
)
# 제목만으로는 무엇을 적었는지 알 수 없어 값을 보고 찾는 열
_BUYERS = ("강가온", "이나래", "박다솜", "최라온", "정마루", "윤보람")
_PASSPORTS = tuple(f"M{10_000_000 + index * 137}" for index in range(len(_BUYERS)))
_ORDERS = NamedTableInput(
    "orders",
    ("order_no", "고객", "배송지", "여권번호", "attachment", "scan_file"),
    tuple(
        (
            f"O-{index + 1:03d}",
            _BUYERS[index % 6],
            f"서울시 강남구 가상로 {index + 1}, {index + 101}호",
            _PASSPORTS[index % 6],
            f"신청서_{_BUYERS[index % 6]}_{index % 3 + 1}.pdf",
            f"scan_{_PASSPORTS[index % 6]}.png",
        )
        for index in range(18)
    ),
)
# 내부 대역과, 문서와 예시에 쓰라고 떼어 둔 대역의 주소
_IPV4 = tuple(f"10.0.{index % 3}.{index + 1}" for index in range(12))
_IPV6 = tuple(f"2001:db8:{index % 3}::{index + 8:x}" for index in range(12))
_LOCAL_IPV6 = tuple(f"fe80::{index + 1:x}" for index in range(12))
_ZERO_START_IPV6 = tuple(f"::abcd:{index % 3}:{index + 8:x}" for index in range(12))
_TEXT_KEY = NamedTableInput(
    "files",
    ("file_name", "pages"),
    tuple((f"신청서_{name}.pdf", str(index)) for index, name in enumerate(_NAMES)),
)


def _fetch(db_path: Path, query: str) -> tuple[list[str], list[tuple[object, ...]]]:
    if db_path.suffix == ".sqlite":
        with closing(sqlite3.connect(db_path)) as db:
            cursor = db.execute(query)
            return [item[0] for item in cursor.description], cursor.fetchall()
    with duckdb.connect(str(db_path), read_only=True) as duck:
        result = duck.execute(query)
        return [item[0] for item in result.description], result.fetchall()


def _rows(db_path: Path, query: str) -> list[tuple[object, ...]]:
    return _fetch(db_path, query)[1]


def _cells_with(db_path: Path, values: Sequence[str]) -> set[tuple[str, str]]:
    """관리용 표까지 모든 표를 훑어, 원래 값이 하나라도 남은 (표, 열)을 찾는다."""
    listing = (
        "SELECT name FROM sqlite_master WHERE type = 'table'"
        if db_path.suffix == ".sqlite"
        else "SELECT table_name FROM information_schema.tables"
    )
    found = set()
    for (table,) in _rows(db_path, listing):
        columns, rows = _fetch(db_path, f'SELECT * FROM "{table}"')
        for row in rows:
            for column, cell in zip(columns, row, strict=True):
                if any(value in str(cell) for value in values):
                    found.add((str(table), column))
    return found


def _joined_counts(db_path: Path, engine: str) -> dict[tuple[str, str], int]:
    """저장한 외래 키마다 이어지는 행 수를 센다."""
    counts = {}
    for column in inspect_db_catalog(db_path, engine=engine)["columns"]:
        if column["foreign_key_ref"]:
            parent, parent_column = str(column["foreign_key_ref"]).rstrip(")").split("(")
            child, child_column = column["target_table"], column["target_column"]
            ((count,),) = _rows(
                db_path,
                f'SELECT count(*) FROM "{child}" c JOIN "{parent}" p '
                f'ON c."{child_column}" = p."{parent_column}"',
            )
            assert isinstance(count, int)
            counts[child, parent] = count
    return counts


def _code(tmp_path: Path, value: str) -> str:
    key = read_masking_key(tmp_path / "masking_key.json")
    assert key is not None
    return "h_" + hmac.digest(key.key, value.encode(), "sha256").hex()[:24]


@ENGINES
@pytest.mark.parametrize(
    "tables",
    [
        (_APPLICANTS,),
        (_APPLICANTS, _FILES),
        (_ONE_TABLE,),
        (_MIXED_SHAPES,),
        (_APPLICANTS, _TEXT_KEY),
    ],
    ids=["one-list", "linked-text", "text-beside-the-name", "text-of-many-shapes", "text-as-key"],
)
def test_auto_masking_leaves_no_original_value_in_any_table(
    tmp_path: Path, engine: str, tables: tuple[NamedTableInput, ...]
) -> None:
    raw_path, masked_path = tmp_path / f"raw.{engine}", tmp_path / f"masked.{engine}"
    _, raw = load_tables(extra_tables=tables, db_path=raw_path, engine=engine)
    _, masked = load_tables(
        extra_tables=tables, db_path=masked_path, engine=engine, auto_mask_pii=True
    )

    assert _cells_with(raw_path, _NAMES)
    assert _cells_with(masked_path, (*_NAMES, *_PHONES)) == set()
    assert (masked.status, masked.total_rows_quarantined) == ("succeeded", 0)
    assert masked.total_rows_loaded == raw.total_rows_loaded
    joined = _joined_counts(masked_path, engine)
    assert joined == _joined_counts(raw_path, engine)
    if len(tables) == 2:
        assert joined["files", "applicants"] == len(tables[1].rows)

    for table in masked.tables:
        assert table.masked_columns
        for column in table.masked_columns:
            query = f'SELECT "{column}" FROM "{table.target_table}"'
            before, after = _rows(raw_path, query), _rows(masked_path, query)
            assert set(before).isdisjoint(after), (table.target_table, column)


@ENGINES
def test_auto_masking_hides_columns_that_only_their_values_give_away(
    tmp_path: Path, engine: str
) -> None:
    raw_path, masked_path = tmp_path / f"raw.{engine}", tmp_path / f"masked.{engine}"
    load_tables(extra_tables=[_ORDERS], db_path=raw_path, engine=engine)
    _, masked = load_tables(
        extra_tables=[_ORDERS], db_path=masked_path, engine=engine, auto_mask_pii=True
    )

    personal = (*_BUYERS, "가상로", *_PASSPORTS)
    assert {column for _, column in _cells_with(raw_path, personal)} >= set(_ORDERS.headers[1:])
    assert _cells_with(masked_path, personal) == set()
    assert (masked.status, masked.total_rows_quarantined) == ("succeeded", 0)
    assert set(masked.tables[0].masked_columns) == set(_ORDERS.headers[1:])


@ENGINES
@pytest.mark.parametrize("addresses", [_IPV4, _IPV6], ids=["v4", "v6"])
def test_auto_masking_leaves_no_ip_address_in_any_table(
    tmp_path: Path, engine: str, addresses: tuple[str, ...]
) -> None:
    hosts = NamedTableInput(
        "hosts",
        ("client_ip", "place"),
        tuple((address, f"지점{index % 5}") for index, address in enumerate(addresses)),
    )
    visits = NamedTableInput(
        "visits",
        ("visit_no", "client_ip", "message"),
        tuple(
            (f"V-{index + 1:03d}", address, f"{address}에서 접속함")
            for index, address in enumerate(addresses * 2)
        ),
    )
    raw_path, masked_path = tmp_path / f"raw.{engine}", tmp_path / f"masked.{engine}"
    load_tables(extra_tables=[hosts, visits], db_path=raw_path, engine=engine)
    _, masked = load_tables(
        extra_tables=[hosts, visits], db_path=masked_path, engine=engine, auto_mask_pii=True
    )

    assert _cells_with(raw_path, addresses)
    assert _cells_with(masked_path, addresses) == set()
    assert (masked.status, masked.total_rows_quarantined) == ("succeeded", 0)
    assert _joined_counts(masked_path, engine) == {("visits", "hosts"): len(visits.rows)}
    assert {table.target_table: table.masked_columns for table in masked.tables} == {
        "hosts": ["client_ip"],
        "visits": ["client_ip", "message"],
    }


@ENGINES
def test_masked_text_keeps_only_the_code_that_links_the_tables(tmp_path: Path, engine: str) -> None:
    db_path = tmp_path / f"linked.{engine}"
    bundle, result = load_tables(
        extra_tables=[_APPLICANTS, _FILES], db_path=db_path, engine=engine, auto_mask_pii=True
    )

    columns = [
        (c["target_column"], c["source_column"], c["masking_policy"], c["foreign_key_ref"])
        for c in inspect_db_catalog(db_path, engine=engine)["columns"]
        if c["target_table"] == "files"
    ]
    assert columns == [
        ("file_no", "file_no", "none", None),
        ("file_name", "file_name", "hash", None),
        ("이름", "file_name", "hash", "applicants(이름)"),
        ("pages", "pages", "none", None),
    ]
    assert _rows(db_path, 'SELECT file_name, "이름" FROM files ORDER BY file_no LIMIT 1') == [
        (_code(tmp_path, "신청서_가온별_1.pdf"), _code(tmp_path, "가온별"))
    ]
    assert {t.target_table: t.masked_columns for t in result.tables} == {
        "applicants": ["이름", "전화번호"],
        "files": ["file_name"],
    }
    plan = next(p for p in bundle.load_plan.table_plans if p.source_table == "files")
    assert plan.embedded_values == [
        EmbeddedValueSource(column="file_name", source_table="applicants", source_column="이름")
    ]
    assert plan.sensitive_columns == ["file_name"]
    assert any("글 전체를 해시로 저장" in note for note in plan.notes)
    notice = "가린 값이 글 속에 든 열도 해시로 저장합니다. 'files'.'file_name'"
    assert notice in bundle.warnings
    assert notice in result.warnings
    for warning in (*bundle.warnings, *result.warnings):
        assert all(value not in warning for value in (*_NAMES, *_PHONES))


@pytest.mark.parametrize("decompose", [True, False], ids=["decomposed", "whole-text"])
@pytest.mark.parametrize("text_policy", [None, MaskingPolicy.NONE], ids=["unset", "none"])
def test_hashing_only_the_name_column_also_hashes_the_text(
    tmp_path: Path, decompose: bool, text_policy: MaskingPolicy | None
) -> None:
    columns = [ColumnOverride(table="applicants", source_column="이름", masking=MaskingPolicy.HASH)]
    if text_policy is not None:
        columns.append(
            ColumnOverride(table="files", source_column="file_name", masking=text_policy)
        )
    db_path = tmp_path / "chosen.sqlite"

    _, result = load_tables(
        extra_tables=[_APPLICANTS, _FILES],
        db_path=db_path,
        overrides=SchemaOverrideSpec(columns=columns),
        decompose_strings=decompose,
    )

    assert {t.target_table: t.masked_columns for t in result.tables} == {
        "applicants": ["이름"],
        "files": ["file_name"],
    }
    assert _cells_with(db_path, _NAMES) == set()
    assert _joined_counts(db_path, "sqlite") == ({("files", "applicants"): 12} if decompose else {})


def test_masking_a_name_that_is_not_a_key_hashes_the_text_beside_it(tmp_path: Path) -> None:
    db_path = tmp_path / "beside.sqlite"
    load_tables(
        extra_tables=[_ONE_TABLE],
        db_path=db_path,
        overrides=SchemaOverrideSpec(
            columns=[
                ColumnOverride(table="entries", source_column="이름", masking=MaskingPolicy.MASK)
            ]
        ),
    )

    assert _rows(db_path, 'SELECT "이름", file_name FROM entries ORDER BY entry_no LIMIT 1') == [
        ("가*별", _code(tmp_path, "가온별_신청서.pdf"))
    ]
    assert _cells_with(db_path, _NAMES) == set()


def test_mask_that_is_not_applied_to_a_key_leaves_the_text_alone(tmp_path: Path) -> None:
    """키 열의 `mask`는 적용되지 않는다. 바뀌지 않은 값 때문에 글을 해시하지 않는다."""
    db_path = tmp_path / "skipped.sqlite"
    _, result = load_tables(
        extra_tables=[_APPLICANTS, _FILES],
        db_path=db_path,
        overrides=SchemaOverrideSpec(
            columns=[
                ColumnOverride(table="applicants", source_column="이름", masking=MaskingPolicy.MASK)
            ]
        ),
    )

    assert [t.masked_columns for t in result.tables] == [[], []]
    assert any("키 열 가리기 미적용" in warning for warning in result.warnings)
    assert not any("글 속에 든 열" in warning for warning in result.warnings)
    assert _rows(db_path, "SELECT file_name FROM files ORDER BY file_no LIMIT 1") == [
        ("신청서_가온별_1.pdf",)
    ]


@ENGINES
def test_text_keeps_its_link_to_a_table_that_is_not_masked(tmp_path: Path, engine: str) -> None:
    branches = NamedTableInput("branches", ("branch_code",), (("KRA",), ("USB",), ("JPC",)))
    codes = [row[0] for row in branches.rows]
    files = NamedTableInput(
        "files",
        ("file_no", "file_name"),
        tuple(
            (f"F-{index + 1:03d}", f"{codes[index % 3]}_{_NAMES[index % 6]}_신청서.pdf")
            for index in range(12)
        ),
    )
    db_path = tmp_path / f"branches.{engine}"

    _, result = load_tables(
        extra_tables=[branches, _APPLICANTS, files],
        db_path=db_path,
        engine=engine,
        auto_mask_pii=True,
    )

    assert _joined_counts(db_path, engine) == {
        ("files", "branches"): 12,
        ("files", "applicants"): 12,
    }
    assert _rows(db_path, "SELECT branch_code FROM branches ORDER BY branch_code") == [
        ("JPC",),
        ("KRA",),
        ("USB",),
    ]
    assert _rows(
        db_path, 'SELECT file_name, branch_code, "이름" FROM files ORDER BY file_no LIMIT 1'
    ) == [
        (_code(tmp_path, "KRA_가온별_신청서.pdf"), "KRA", _code(tmp_path, "가온별")),
    ]
    assert {t.target_table: t.masked_columns for t in result.tables}["files"] == ["file_name"]
    assert _cells_with(db_path, _NAMES) == set()


@pytest.mark.parametrize("policy", [MaskingPolicy.MASK, MaskingPolicy.HASH])
def test_policy_chosen_for_the_text_itself_drops_its_links(
    tmp_path: Path, policy: MaskingPolicy
) -> None:
    db_path = tmp_path / "sealed.sqlite"
    load_tables(
        extra_tables=[_APPLICANTS, _FILES],
        db_path=db_path,
        overrides=SchemaOverrideSpec(
            columns=[
                ColumnOverride(table="files", source_column="file_name", masking=policy),
            ]
        ),
        auto_mask_pii=True,
    )

    assert _joined_counts(db_path, "sqlite") == {}
    raw = "신청서_가온별_1.pdf"
    # 이름이 글의 어디에 있든 남지 않게 첫 글자와 끝 글자만 둔다.
    expected = (
        f"신{'*' * (len(raw) - 2)}f" if policy is MaskingPolicy.MASK else _code(tmp_path, raw)
    )
    columns, rows = _fetch(db_path, "SELECT * FROM files ORDER BY file_no LIMIT 1")
    assert dict(zip(columns, rows[0], strict=True))["file_name"] == expected
    assert "이름" not in columns
    assert _cells_with(db_path, _NAMES) == set()


@ENGINES
def test_rejected_rows_do_not_keep_the_name_in_their_text(tmp_path: Path, engine: str) -> None:
    db_path = tmp_path / f"rejected.{engine}"
    _, result = load_tables(
        extra_tables=[_APPLICANTS, _FILES],
        db_path=db_path,
        engine=engine,
        overrides=SchemaOverrideSpec(
            columns=[ColumnOverride(table="files", source_column="pages", unique=True)]
        ),
        auto_mask_pii=True,
    )

    assert result.total_rows_quarantined == 8
    assert len(inspect_db_catalog(db_path, engine=engine)["quarantine"]) == 8
    assert _cells_with(db_path, (*_NAMES, *_PHONES)) == set()


def test_text_is_stored_as_is_when_nothing_is_masked(tmp_path: Path) -> None:
    db_path = tmp_path / "plain.sqlite"
    bundle, result = load_tables(extra_tables=[_APPLICANTS, _FILES], db_path=db_path)

    assert [t.masked_columns for t in result.tables] == [[], []]
    assert _rows(db_path, 'SELECT file_name, "이름" FROM files ORDER BY file_no LIMIT 1') == [
        ("신청서_가온별_1.pdf", "가온별")
    ]
    # 가리기 전에도 화면이 함께 바뀔 열을 미리 알릴 수 있게 계획에 적어 둔다.
    plan = next(p for p in bundle.load_plan.table_plans if p.source_table == "files")
    assert [item.source_column for item in plan.embedded_values] == ["이름"]
    assert not any("글 속에 든 열" in warning for warning in result.warnings)


def test_analysis_reports_the_text_without_its_values() -> None:
    bundle = analyze_tables(
        extra_tables=[_ONE_TABLE],
        overrides=SchemaOverrideSpec(
            columns=[
                ColumnOverride(table="entries", source_column="이름", masking=MaskingPolicy.HASH)
            ]
        ),
    )

    (plan,) = bundle.load_plan.table_plans
    assert plan.column_masking == {"이름": MaskingPolicy.HASH, "file_name": MaskingPolicy.HASH}
    assert plan.embedded_values == [
        EmbeddedValueSource(column="file_name", source_table="entries", source_column="이름")
    ]
    dumped = bundle.load_plan.model_dump_json()
    assert all(name not in dumped for name in _NAMES)


def _found(*tables: NamedTableInput) -> dict[tuple[str, str], set[tuple[str, str]]]:
    with MultiTableContext(extra_tables=tables) as mctx:
        bundles = profile_all_tables(mctx)
        relations = analyze_multi_table_relations(mctx, bundles)
        sensitivity = {
            bundle.source.table_name: detect_table_sensitivity(
                bundle, mctx.activate(bundle.source.table_id)
            )
            for bundle in bundles
        }
        found = find_embedded_values(mctx, bundles, relations, sensitivity)
    return {text: set(sources) for text, sources in found.items()}


def _entries(names: Sequence[str], texts: Sequence[str], header: str = "이름") -> NamedTableInput:
    return NamedTableInput(
        "entries",
        ("entry_no", header, "file_name"),
        tuple(
            (f"E-{index + 1:03d}", name, text)
            for index, (name, text) in enumerate(zip(names, texts, strict=True))
        ),
    )


@pytest.mark.parametrize(
    "pattern",
    [
        "신청서_{name}_{index}.pdf",
        "{name}신청서.pdf",
        "신분증({name}).jpg",
        "203103{index:02d}_{name}.pdf",
        "/files/{name}/{index}.pdf",
    ],
)
def test_names_are_found_however_the_file_name_is_written(pattern: str) -> None:
    names = _NAMES * 2
    texts = [pattern.format(name=name, index=index + 1) for index, name in enumerate(names)]

    assert _found(_entries(names, texts)) == {
        ("entries", "file_name"): {("entries", "이름")},
    }


def _irregular(
    values: Sequence[str], patterns: Sequence[str], header: str = "이름"
) -> NamedTableInput:
    """값마다 다른 모양을 돌아가며 써서, 규칙이 보이지 않는 글 열이 든 표를 만든다."""
    texts = [
        patterns[index % len(patterns)].format(name=value.replace(":", "-"), index=index + 1)
        for index, value in enumerate(values)
    ]
    table = _entries(values, texts, header)
    with MultiTableContext(extra_tables=[table]) as mctx:
        (bundle,) = profile_all_tables(mctx)
    assert bundle.classifications[-1].string_pattern is None
    return table


@pytest.mark.parametrize(
    "patterns",
    [
        _FILE_SHAPES,
        ("{name}.PDF ({index}KB)", "이력서 {name}.hwp 외 {index}건", "{index}_{name}_사본.JPG(2)"),
        ("access_{name}.log.{index}", "203103{index:02d}-{name}.log.gz", "{name}.log-{index}"),
        (
            "https://example.com/{name}/신청 서류",
            "http://files.example.org/down?name={name}&no={index}",
            "https://example.com/{index}/{name} 자료",
        ),
        ("C:\\내 문서\\{name}", "d:/신청/{index}/{name} 서류", "E:\\{index} 서류\\{name}"),
        ("/home/files/{index}/{name}", "~/{name}/신청 서류", "\\\\files\\{name} 자료"),
        ("인사/203103{index:02d}/{name}", "{name}\\신청\\{index}", "자료/{name}/서류/{index}/"),
    ],
    ids=["files", "with-notes", "old-logs", "web-addresses", "drives", "from-the-top", "folders"],
)
def test_names_are_found_in_file_names_of_many_shapes(patterns: tuple[str, ...]) -> None:
    assert _found(_irregular(_NAMES * 5, patterns)) == {
        ("entries", "file_name"): {("entries", "이름")},
    }


@pytest.mark.parametrize("addresses", [_IPV4, _IPV6], ids=["v4", "v6"])
def test_addresses_are_found_in_file_names_of_many_shapes(addresses: tuple[str, ...]) -> None:
    patterns = ("access_{name}.log.{index}", "{index} {name} 접속 기록.txt", "{name}.gz")

    assert _found(_irregular(addresses * 2, patterns, "client_ip")) == {
        ("entries", "file_name"): {("entries", "client_ip")},
    }


@pytest.mark.parametrize(("memos", "expected"), [(2, True), (3, False)])
def test_texts_that_are_mostly_memos_are_left_readable(memos: int, expected: bool) -> None:
    files = ("{index}번 {name}.pdf", "{name}-{index}.jpg")
    writings = (
        "{index}번 {name}님 방문",
        "담당 확인 {name} {index}",
        "{name}님 신청서.pdf {index}쪽",
    )

    assert bool(_found(_irregular(_NAMES * 4, files + writings[:memos]))) is expected


@pytest.mark.parametrize(
    "pattern",
    [
        "{address} 주소에서 접속함",
        "{address}에서 접속함",
        "log_{address}.txt",
        "203103{index:02d}_{address}_{index}.log",
        "[{address}] login",
    ],
)
@pytest.mark.parametrize(
    "addresses",
    [_IPV4, _IPV6, _LOCAL_IPV6, _ZERO_START_IPV6],
    ids=["v4", "v6", "v6-local", "v6-zero-start"],
)
@pytest.mark.parametrize("rewritten", [False, True], ids=["as-is", "with-hyphens-in-capitals"])
def test_addresses_are_found_however_the_text_is_written(
    pattern: str, addresses: tuple[str, ...], rewritten: bool
) -> None:
    in_text = [re.sub("[.:]", "-", a).upper() if rewritten else a for a in addresses]
    texts = [pattern.format(address=a, index=index + 1) for index, a in enumerate(in_text)]

    assert _found(_entries(addresses, texts, "client_ip")) == {
        ("entries", "file_name"): {("entries", "client_ip")},
    }


def test_ipv4_addresses_are_found_between_letters() -> None:
    texts = [f"ip{address}port login" for address in _IPV4]

    assert _found(_entries(_IPV4, texts, "client_ip")) == {
        ("entries", "file_name"): {("entries", "client_ip")},
    }


@pytest.mark.parametrize(
    ("addresses", "column"),
    [
        (_IPV4, "{address}:{index}"),
        (_IPV4, "{address}/24"),
        (_IPV4, "::ffff:{address}"),
        (_IPV4, " {address} "),
        (_IPV6, "[{address}]:{index}"),
        (_LOCAL_IPV6, "{address}%eth0"),
    ],
    ids=["port", "network", "mapped", "spaces", "v6-port", "v6-device"],
)
def test_addresses_are_compared_without_what_is_written_around_them(
    addresses: tuple[str, ...], column: str
) -> None:
    cells = [column.format(address=a, index=50001 + i) for i, a in enumerate(addresses)]
    texts = [f"log_{address}.txt" for address in addresses]

    assert _found(_entries(cells, texts, "client_ip")) == {
        ("entries", "file_name"): {("entries", "client_ip")},
    }


@pytest.mark.parametrize(
    "texts",
    [
        # 숫자를 이어 붙이면 `10.0.1.11`과 같아지는 번호
        [f"FILE-100111{index:02d}.pdf" for index in range(12)],
        # 앞이나 뒤가 다른 주소
        [f"log_10.0.1.{110 + index}.txt" for index in range(12)],
        [f"log_{110 + index}.0.1.11.txt" for index in range(12)],
        [f"2031-03-{index + 1:02d}_::1_unknown.txt" for index in range(12)],
    ],
    ids=["joined-digits", "longer-end", "longer-start", "too-short"],
)
def test_texts_with_other_numbers_are_not_taken_for_addresses(texts: list[str]) -> None:
    addresses = ["10.0.1.11", "10.0.1.1", "10.0.1.12", "::1", "unknown", "10.0.1.13"] * 2

    assert _found(_entries(addresses, texts, "client_ip")) == {}


def test_phone_numbers_are_found_without_their_hyphens() -> None:
    phones = _PHONES * 2
    texts = [f"203103{i + 1:02d}_{p.replace('-', '')}.wav" for i, p in enumerate(phones)]

    assert ("entries", "전화번호") in _found(_entries(phones, texts, "전화번호"))[
        "entries", "file_name"
    ]


def test_latin_names_match_whole_words_only() -> None:
    names = ("Ann", "Lee", "Kim", "Roy", "Eva", "Tom") * 2
    inside_other_words = [f"annual-{index:03d}.pdf" for index in range(len(names))]
    as_words = [f"form-{name.lower()}-{index:03d}.pdf" for index, name in enumerate(names)]

    assert _found(_entries(names, inside_other_words, "full_name")) == {}
    assert _found(_entries(names, as_words, "full_name")) == {
        ("entries", "file_name"): {("entries", "full_name")},
    }


@pytest.mark.parametrize(
    "texts",
    [
        [f"FILE-{index:04d}.pdf" for index in range(12)],
        # 모든 글에 같은 사람 이름이 든 것은 양식 이름일 때가 많다.
        [f"가온별양식_{index:03d}.pdf" for index in range(12)],
        # 이름이 든 글이 드물면 우연히 겹친 것으로 본다.
        ["신청서_가온별.pdf", "신청서_나래솔.pdf", *(f"신청서_{i:03d}.pdf" for i in range(10))],
    ],
    ids=["numbers-only", "one-name-everywhere", "rare-names"],
)
def test_texts_without_people_are_left_alone(texts: list[str]) -> None:
    assert _found(_entries(_NAMES * 2, texts)) == {}


def test_only_the_links_are_used_without_the_source_rows() -> None:
    with MultiTableContext(extra_tables=[_APPLICANTS, _FILES, _ONE_TABLE]) as mctx:
        bundles = profile_all_tables(mctx)
        relations = analyze_multi_table_relations(mctx, bundles)
        sensitivity = {b.source.table_name: detect_table_sensitivity(b, None) for b in bundles}
        found = find_embedded_values(None, bundles, relations, sensitivity)

    linked = {
        (fk.child_table, fk.child_columns[0])
        for fk in relations.foreign_keys
        if fk.child_slot_name is not None
    }
    assert ("files", "file_name") in linked
    assert set(found) == linked


def test_text_takes_the_strictest_level_of_the_values_it_holds() -> None:
    with MultiTableContext(extra_tables=[_APPLICANTS, _FILES]) as mctx:
        bundles = profile_all_tables(mctx)
        sensitivity = {b.source.table_name: detect_table_sensitivity(b, None) for b in bundles}
    names, phones = sensitivity["applicants"].assignments
    raised = phones.model_copy(update={"level": SensitivityLevel.L3})
    sensitivity["applicants"] = sensitivity["applicants"].model_copy(
        update={"assignments": [names, raised]}
    )
    text = ("files", "file_name")

    extended = with_embedded_columns(
        sensitivity,
        {text: {("applicants", "이름"): 0.5, ("applicants", "전화번호"): 0.75}},
    )

    (assignment,) = extended["files"].assignments
    assert assignment.column == "file_name"
    assert assignment.types == [SensitiveType.NAME, SensitiveType.PHONE_NUMBER]
    assert assignment.level is SensitivityLevel.L3
    assert assignment.detector == EMBEDDED_DETECTOR
    assert assignment.matched_rate == 0.75
    assert sensitivity["files"].assignments == []
    # 개인정보가 아닌 열의 값이 든 글은 개인정보 열로 세지 않는다.
    assert with_embedded_columns(sensitivity, {text: {("applicants", "applied_on"): 1.0}}) == (
        sensitivity
    )
