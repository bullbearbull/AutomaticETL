"""Which rule fills a column that an earlier load split off a text column."""

from __future__ import annotations

from collections.abc import Collection, Mapping

import pytest

from autoetl.contracts import (
    ColumnMapping,
    DeduplicationRule,
    IncrementMode,
    NullHandling,
    PhysicalType,
    SchemaCandidate,
    SchemaPattern,
    TableLoadStrategy,
    TargetColumn,
    TargetTable,
)
from autoetl.core.append_pieces import (
    UNLINKED,
    UNMATCHED,
    FollowedPieces,
    PieceLink,
    blank_notices,
    filled_pieces,
    follow_pieces,
    with_recorded_types,
)
from autoetl.core.load_planner import _topological_order
from autoetl.core.split_rules import SplitRule
from autoetl.core.stored_tables import ColumnType, StoredPiece, StoredTable

_TEXT = PhysicalType.STRING
_SHOP = PieceLink("지점(지점코드)", _TEXT)
# 앞서 저장할 때 적어 둔 규칙과 그 규칙을 넓힌 것.
_SHOP_RULE = SplitRule(r"^TX\-([A-Za-z0-9]{4})\-([0-9]{4})$", 1)
_SHOP_WIDE = SplitRule(r"^[A-Z]+\-([A-Za-z0-9]+)\-([0-9]+)$", 1)
_NUMBER_RULE = SplitRule(r"^TX\-([A-Za-z0-9]{4})\-([0-9]{4})$", 2)
_NUMBER_WIDE = SplitRule(r"^[A-Z]+\-([A-Za-z0-9]+)\-([0-9]+)$", 2)
# 같은 글이지만 나누는 기호가 다른 파일에서 찾은 규칙.
_SLASHED = SplitRule(r"^([A-Z]{2}[0-9]{2})\/([0-9]{2})$", 1)


def _stored(
    pieces: Mapping[str, tuple[SplitRule | str, str | None]],
    *,
    key_hashes: Mapping[str, tuple[PhysicalType, bool]] | None = None,
    column_types: Mapping[str, ColumnType] | None = None,
) -> StoredTable:
    recorded = {
        name: StoredPiece(
            "거래번호", rule if isinstance(rule, str) else rule.text, "varchar(24)", link
        )
        for name, (rule, link) in pieces.items()
    }
    return StoredTable(
        name="거래",
        types=dict.fromkeys(["거래번호", "메모", *pieces], "varchar"),
        key_hashes=key_hashes or {},
        column_types=column_types or {},
        pieces=recorded,
    )


def _follow(
    stored: StoredTable | None,
    found: Mapping[SplitRule, PieceLink | None] | None = None,
    *,
    guarded: bool = False,
    taken: Collection[str] = (),
) -> FollowedPieces:
    texts = {rule.text: link for rule, link in (found or {}).items()}
    return follow_pieces(stored, "거래번호", "거래 번호", texts, guarded=guarded, taken=taken)


def _filled(followed: FollowedPieces) -> dict[str, tuple[SplitRule, str | None]]:
    return {column.name: (rule, column.foreign_key) for column, rule in followed.columns}


@pytest.mark.parametrize(
    "stored",
    [
        pytest.param(None, id="new-table"),
        pytest.param(_stored({}), id="no-record"),
        pytest.param(
            StoredTable(
                name="거래",
                types={"메모": "varchar", "메모_cat_0": "varchar"},
                pieces={"메모_cat_0": StoredPiece("메모", _SHOP_RULE.text, "varchar(24)")},
            ),
            id="piece-of-another-column",
        ),
    ],
)
def test_nothing_changes_without_a_recorded_piece_of_the_column(
    stored: StoredTable | None,
) -> None:
    assert _follow(stored, {_SHOP_RULE: _SHOP}) == FollowedPieces([], frozenset(), frozenset())


def test_recorded_rule_is_used_even_if_the_file_yields_none() -> None:
    stored = _stored(
        {"거래번호_code_0": (_SHOP_RULE, None), "거래번호_seq_1": (_NUMBER_RULE, None)},
        column_types={"거래번호_seq_1": ColumnType(PhysicalType.INTEGER, "int", (31,))},
    )

    followed = _follow(stored)

    assert _filled(followed) == {
        "거래번호_code_0": (_SHOP_WIDE, None),
        "거래번호_seq_1": (_NUMBER_WIDE, None),
    }
    code, number = [column for column, _ in followed.columns]
    assert (code.physical_type, number.physical_type) == (_TEXT, PhysicalType.INTEGER)
    assert (code.source_columns, code.nullable, code.key_hash_source_type) == (
        ["거래 번호"],
        True,
        None,
    )
    assert followed.covered == frozenset()
    assert followed.reserved == {"거래번호", "메모", "거래번호_code_0", "거래번호_seq_1"}


@pytest.mark.parametrize(
    ("name", "wide"),
    [
        ("접수번호_date", r"^[A-Z]+\-([0-9]{8})\-([0-9]+)$"),
        ("접수번호_year_2", r"^[A-Z]+\-([0-9]{8})\-([0-9]+)$"),
        ("접수번호_month", r"^[A-Z]+\-([0-9]{8})\-([0-9]+)$"),
        ("접수번호_seq_0", r"^[A-Z]+\-([0-9]+)\-([0-9]+)$"),
        ("접수번호_year_end", r"^[A-Z]+\-([0-9]+)\-([0-9]+)$"),
    ],
)
def test_dates_years_and_months_keep_their_length(name: str, wide: str) -> None:
    stored = _stored({name: (SplitRule(r"^R\-([0-9]{8})\-([0-9]{2})$", 1), None)})

    assert _filled(_follow(stored)) == {name: (SplitRule(wide, 1), None)}


# ── 다른 표와 이은 조각 ──────────────────────────────────────────────────


def test_link_found_at_the_same_place_keeps_the_recorded_rule() -> None:
    stored = _stored({"지점코드": (_SHOP_RULE, _SHOP.target)})
    longer = SplitRule(r"^TX\-([A-Za-z0-9]{5})\-([0-9]{3,4})$", 1)
    number = PieceLink(_SHOP.target, PhysicalType.INTEGER)

    followed = _follow(stored, {longer: number})

    assert _filled(followed) == {"지점코드": (_SHOP_WIDE, _SHOP.target)}
    # 이어진 표가 이번 파일에 있으면 그 키의 형식을 따른다.
    assert followed.columns[0][0].physical_type is PhysicalType.INTEGER
    assert followed.covered == {longer.text}


def test_link_found_at_another_place_brings_its_own_rule() -> None:
    stored = _stored({"지점코드": (_SHOP_RULE, _SHOP.target), "차례": (_NUMBER_RULE, None)})

    followed = _follow(stored, {_SLASHED: _SHOP})

    assert _filled(followed) == {
        "지점코드": (_SLASHED, _SHOP.target),
        "차례": (_NUMBER_WIDE, None),
    }
    assert followed.covered == {_SLASHED.text}


def test_rule_that_cannot_be_read_is_replaced_only_through_its_link() -> None:
    stored = _stored({"지점코드": ("NULLIF(regexp_extract(code, '^(.+)-', 1), '')", _SHOP.target)})

    assert _filled(_follow(stored, {_SLASHED: _SHOP})) == {"지점코드": (_SLASHED, _SHOP.target)}
    assert _filled(_follow(stored, {_SLASHED: None})) == {}


def test_two_links_to_one_table_are_not_mixed_up() -> None:
    sender = SplitRule(r"^([A-Z]{2})\-([A-Z]{2})$", 1)
    receiver = SplitRule(r"^([A-Z]{2})\-([A-Z]{2})$", 2)
    wide = r"^([A-Z]+)\-([A-Z]+)$"
    stored = _stored({"보낸곳": (sender, _SHOP.target), "받는곳": (receiver, _SHOP.target)})

    assert _filled(_follow(stored, {sender: _SHOP, receiver: _SHOP})) == {
        "보낸곳": (SplitRule(wide, 1), _SHOP.target),
        "받는곳": (SplitRule(wide, 2), _SHOP.target),
    }
    # 모양이 다른 글에서는 어느 열의 조각인지 알 수 없어 앞의 규칙을 그대로 쓴다.
    followed = _follow(stored, {_SLASHED: _SHOP})
    assert _filled(followed) == {
        "보낸곳": (SplitRule(wide, 1), None),
        "받는곳": (SplitRule(wide, 2), None),
    }
    assert followed.covered == {_SLASHED.text}


def test_two_links_in_the_file_are_not_mixed_up() -> None:
    stored = _stored({"지점코드": (_SHOP_RULE, _SHOP.target)})
    other_end = SplitRule(_SLASHED.regex, 2)

    assert _filled(_follow(stored, {_SLASHED: _SHOP, other_end: _SHOP})) == {
        "지점코드": (_SHOP_WIDE, None)
    }


# ── 새로 더할 조각 ───────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("rule", "link", "is_new"),
    [
        pytest.param(_SHOP_RULE, None, False, id="same-place"),
        pytest.param(SplitRule(r"^([A-Z]{2})([0-9]{2})\-([0-9]{4})$", 1), None, False, id="shape"),
        pytest.param(_NUMBER_RULE, None, True, id="another-field"),
        pytest.param(SplitRule("(", 1), None, False, id="unreadable"),
        pytest.param(_SLASHED, _SHOP, False, id="same-link"),
        pytest.param(_SHOP_RULE, PieceLink("구역(구역코드)", _TEXT), True, id="another-link"),
    ],
)
def test_only_another_field_or_another_link_becomes_a_new_column(
    rule: SplitRule, link: PieceLink | None, is_new: bool
) -> None:
    stored = _stored({"지점코드": (_SHOP_RULE, _SHOP.target)})

    assert _follow(stored, {rule: link}).covered == (
        frozenset() if is_new else frozenset({rule.text})
    )


# ── 가려서 저장하는 글, 이미 쓰는 이름 ───────────────────────────────────


def test_guarded_text_only_fills_pieces_that_link() -> None:
    stored = _stored(
        {
            "지점코드": (_SHOP_RULE, _SHOP.target),
            "거래번호_seq_1": (_NUMBER_RULE, None),
            "구역코드": (_NUMBER_RULE, "구역(구역코드)"),
        },
        key_hashes={"구역코드": (PhysicalType.INTEGER, True)},
    )

    followed = _follow(stored, {_SHOP_RULE: _SHOP}, guarded=True)

    assert _filled(followed) == {
        "지점코드": (_SHOP_WIDE, _SHOP.target),
        "구역코드": (_NUMBER_WIDE, None),
    }
    linked, hashed = [column for column, _ in followed.columns]
    assert (linked.key_hash_source_type, linked.key_hash_currency) == (None, False)
    # 해시한 값은 글자이지만, 해시하기 전에 값을 맞춘 형식은 앞서 저장할 때와 같아야 한다.
    assert hashed.physical_type is _TEXT
    assert (hashed.key_hash_source_type, hashed.key_hash_currency) == (PhysicalType.INTEGER, True)
    assert _filled(_follow(stored, guarded=True)) == {"구역코드": (_NUMBER_WIDE, None)}


def test_column_of_the_file_comes_before_a_piece_of_the_same_name() -> None:
    stored = _stored({"지점코드": (_SHOP_RULE, _SHOP.target)})

    followed = _follow(stored, {_SHOP_RULE: _SHOP}, taken=["거래번호", "지점코드"])

    assert followed.columns == []
    assert followed.covered == {_SHOP_RULE.text}


# ── 적재할 때 ────────────────────────────────────────────────────────────


def _plan(**transforms: str) -> TableLoadStrategy:
    return TableLoadStrategy(
        source_table="거래",
        target_table="거래",
        load_order_index=0,
        increment_mode=IncrementMode.UPSERT,
        deduplication=DeduplicationRule(enabled=False),
        expected_row_count=1,
        column_mappings=[
            ColumnMapping(
                source_column="거래번호",
                target_table="거래",
                target_column=column,
                transform=transform,
                type_cast="varchar(32)",
                null_handling=NullHandling.NULL,
            )
            for column, transform in transforms.items()
        ],
    )


def test_only_columns_split_in_this_load_count_as_pieces() -> None:
    stored = _stored({"지점코드": (_SHOP_RULE, None), "거래번호_seq_1": (_NUMBER_RULE, None)})
    plan = _plan(거래번호="identity", 지점코드=_SHOP_WIDE.text, 거래번호_seq_1="identity")

    assert list(filled_pieces(stored, plan)) == ["지점코드"]
    assert filled_pieces(None, plan) == {}


def test_type_noted_at_the_first_load_stands_for_a_piece() -> None:
    stored = _stored({"지점코드": (_SHOP_RULE, None)})
    plan = _plan(거래번호="identity", 지점코드=_SHOP_WIDE.text)

    assert [m.type_cast for m in with_recorded_types(stored, plan).column_mappings] == [
        "varchar(32)",
        "varchar(24)",
    ]
    assert [m.type_cast for m in plan.column_mappings] == ["varchar(32)", "varchar(32)"]
    assert with_recorded_types(None, plan) == plan


def test_notices_say_why_a_piece_is_blank() -> None:
    pieces = _stored({"지점코드": (_SHOP_RULE, _SHOP.target)}).pieces

    unmatched, unlinked = blank_notices(
        "거래",
        pieces,
        {"지점코드": "지점"},
        {("지점코드", UNMATCHED): 1234, ("지점코드", UNLINKED): 1},
    )

    assert unmatched == (
        "`거래` 표에서 `지점코드` 열은 `거래번호` 값의 일부를 떼어 둔 열인데 앞서 떼어 낸 것과 "
        "모양이 다른 값이 1,234개 있어, 그 값이 든 새 행과 바뀐 행에서는 비워 두었습니다."
    )
    assert unlinked == (
        "`거래` 표에서 `지점코드` 열은 `거래번호` 값의 일부를 떼어 `지점` 표와 이은 열인데 "
        "`지점` 표에 없는 값이 1개 있어, 그 값이 든 새 행과 바뀐 행에서는 비워 두었습니다."
    )
    assert blank_notices("거래", pieces, {}, {}) == []


@pytest.mark.parametrize(
    ("kept_by_db", "recorded"),
    [
        pytest.param({}, {"거래": "지점(지점코드)"}, id="only-recorded"),
        # 그 차례를 어기면 행이 들어가지 않으므로 DB가 지키는 연결을 따른다.
        pytest.param({"거래": "지점"}, {"지점": "거래(거래번호)"}, id="both-ways"),
    ],
)
def test_table_that_another_points_at_is_saved_first(
    kept_by_db: Mapping[str, str], recorded: Mapping[str, str]
) -> None:
    names = ("거래", "지점")
    stored = {
        name: StoredTable(
            name=name,
            types={},
            links={"이은열": (kept_by_db[name], "번호")} if name in kept_by_db else {},
            pieces={"조각": StoredPiece("글", _SHOP_RULE.text, "text", recorded.get(name))},
        )
        for name in names
    }
    column = TargetColumn(name="번호", physical_type=_TEXT, source_columns=["번호"], nullable=False)
    tables = [TargetTable(name=name, columns=[column]) for name in names]
    candidate = SchemaCandidate(
        id="C1", pattern=SchemaPattern.WIDE, tables=tables, rationale="시험"
    )

    order = _topological_order(candidate, stored)

    assert [step.table for step in order] == ["지점", "거래"]
