"""Filling the columns an earlier load split off a text column, from files of another shape."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest

from autoetl.contracts import (
    ColumnOverride,
    DbLoadResult,
    MaskingPolicy,
    OrphanPolicy,
    SchemaOverrideSpec,
)
from autoetl.core.db_loader import load_tables, rollback_batch
from autoetl.core.errors import InputError
from tests._append_db import ENGINES, AppendDb, choose, open_append_db, saved

_BRANCHES = ("BR01", "BR02", "BR03", "BR04", "BR05", "BR06")
_HASH_SHOPS = choose("지점", "지점코드", masking=MaskingPolicy.HASH)


@pytest.fixture(params=ENGINES)
def db(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[AppendDb]:
    with open_append_db(request.param, tmp_path) as opened:
        yield opened


def _shops(db: AppendDb, *codes: str) -> Path:
    rows = [f"{code},{code[2:]}점" for code in codes or _BRANCHES]
    return db.write(rows, header="지점코드,지점명", name="지점")


def _sales(
    db: AppendDb, numbers: Iterable[int], *branches: str, shape: str = "TX-{}-{:04d}"
) -> Path:
    codes = branches or _BRANCHES
    rows = [f"{shape.format(codes[i % len(codes)], i)},글{i},{i}" for i in numbers]
    return db.write(rows, header="거래번호,메모,차례", name="거래")


def _goods(db: AppendDb, codes: Iterable[str]) -> Path:
    rows = [f"{code},이름{i},{i * 10}" for i, code in enumerate(codes, 1)]
    return db.write(rows, header="상품코드,이름,가격", name="상품")


def _notices(result: DbLoadResult) -> list[str]:
    return [warning for warning in result.warnings if "떼어" in warning]


def _set_aside(db: AppendDb) -> list[tuple[Any, ...]]:
    return db.rows('SELECT "error_category", "error_column" FROM "_etl_quarantine_rows"')


def _load(db: AppendDb, table: str, *paths: Path) -> tuple[DbLoadResult, bool, list[str]]:
    """저장한 결과와, 시험 적재가 통과했는지, `table`의 어느 열에 색인을 두는지를 함께 본다."""
    bundle, result = load_tables(paths, db_path=db.target, engine=db.engine)
    plan = bundle.load_plan
    chosen = next(c for c in plan.candidates if c.id == plan.selected_candidate_id)
    score = next(s for s in plan.scorecards if s.candidate_id == chosen.id)
    index = next(t.index for t in chosen.tables if t.name == table)
    return result, score.validation.trial_load_ok, index


def _split_wrong(db: AppendDb) -> list[tuple[Any, ...]]:
    """거래번호에 적힌 지점과 떼어 낸 지점이 다른 행."""
    rows = db.rows('SELECT "거래번호", "지점코드" FROM "거래" ORDER BY 1')
    return [row for row in rows if row[0].split("-")[1] != row[1]]


# ── 다른 표와 이은 조각 ──────────────────────────────────────────────────


def test_later_files_are_split_at_the_same_place(db: AppendDb) -> None:
    db.load(_shops(db), _sales(db, range(1, 61)))
    columns = db.columns("거래")

    # 한 지점의 거래만 든 파일, 번호가 길어진 파일, 한 행뿐인 파일.
    for later in (_sales(db, range(101, 131), "BR03"), _sales(db, [12345, 12346]), _sales(db, [7])):
        result = db.load(later)
        assert (result.status, _notices(result)) == ("succeeded", [])

    assert (db.count("거래"), _split_wrong(db)) == (92, [])
    assert db.columns("거래") == columns


@pytest.mark.parametrize("with_shops", [False, True], ids=["alone", "with-the-other-table"])
def test_only_the_row_without_a_parent_gets_a_blank(db: AppendDb, with_shops: bool) -> None:
    db.load(_shops(db), _sales(db, range(1, 61)))
    known = ["BR01"] * 29
    paths = [_sales(db, range(100, 130), *known, "BR99")]
    if with_shops:
        paths.insert(0, _shops(db, "BR01", "BR07"))

    strict = SchemaOverrideSpec(orphan_policy=OrphanPolicy.REJECT_ALL)
    result = db.load(*paths, overrides=strict)

    assert (result.status, saved(result)["거래"]) == ("succeeded", (30, 0))
    (notice,) = _notices(result)
    assert "`지점` 표와 이은 열인데 `지점` 표에 없는 값이 1개 있어" in notice
    assert [row[1] for row in _split_wrong(db)] == [None]

    # 없던 지점이 생기면 그 행을 다시 저장할 때 채운다.
    result = db.load(_shops(db, "BR99"), _sales(db, [119], "BR99"))
    assert (_notices(result), _split_wrong(db)) == ([], [])


def test_row_without_a_parent_is_set_aside_if_the_files_confirm_the_link(db: AppendDb) -> None:
    kinds = ("FOOD", "TOOL", "BOOK", "TOYS")

    def files(numbers: range, last: str, *more: str) -> list[Path]:
        codes = [*(kinds[i % 4] for i in numbers[:-1]), last]
        rows = [f"{code}-{i:04d},item {i},{i}" for code, i in zip(codes, numbers, strict=True)]
        parents = [f"{code},kind of {code}" for code in (*kinds, *more)]
        return [
            db.write(parents, header="category_code,label", name="category"),
            db.write(rows, header="goods_code,label,seq", name="goods"),
        ]

    db.load(*files(range(1, 41), "FOOD"))

    # 새 DB에 저장할 때와 같다.
    result = db.load(*files(range(101, 141), "GAME", "FARM"))

    assert (saved(result)["goods"], _notices(result)) == ((39, 1), [])
    assert _set_aside(db) == [("fk_orphan", "category_code")]


def test_row_is_set_aside_if_an_older_db_requires_the_link(db: AppendDb) -> None:
    # 앞선 버전은 표본에 빈칸이 없으면 떼어 낸 열이 빈칸을 받지 않게 만들었다.
    db.run(
        'CREATE TABLE "지점" ("지점코드" VARCHAR PRIMARY KEY, "지점명" VARCHAR NOT NULL)',
        'CREATE TABLE "거래" ("거래번호" VARCHAR PRIMARY KEY, '
        '"지점코드" VARCHAR NOT NULL REFERENCES "지점" ("지점코드"), '
        '"메모" VARCHAR NOT NULL, "차례" INTEGER NOT NULL)',
    )
    db.load(_shops(db), _sales(db, range(1, 61)))

    result = db.load(_sales(db, [100, 101], "BR01", "BR99"))

    assert (saved(result)["거래"], _notices(result)) == ((1, 1), [])
    assert _set_aside(db) == [("fk_orphan", "지점코드")]


def test_same_shape_is_planned_like_the_first_time(db: AppendDb) -> None:
    first = _load(db, "거래", _shops(db), _sales(db, range(1, 61)))
    alone = _load(db, "거래", _sales(db, range(61, 81)))
    later = _load(db, "거래", _shops(db, *_BRANCHES, "BR07"), _sales(db, range(81, 99)))

    # 색인은 연결을 확인한 열에만 권한다.
    expected = [(True, ["지점코드"]), (True, []), (True, ["지점코드"])]
    for (result, sound, index), plan in zip((first, alone, later), expected, strict=True):
        assert (result.status, result.warnings, (sound, index)) == ("succeeded", [], plan)


def test_two_columns_that_link_to_one_table(db: AppendDb) -> None:
    def moves(numbers: Sequence[int]) -> Path:
        rows = [f"{_BRANCHES[i % 6]}-{_BRANCHES[(5 * i + 1) % 6]}-{i:04d},{i}" for i in numbers]
        return db.write(rows, header="이동번호,수량", name="이동")

    db.load(_shops(db), moves(range(1, 61)))
    db.load(moves(range(101, 104)))
    result = db.load(_shops(db, "BR01", "BR07"), moves(range(201, 231)))

    assert (result.status, _notices(result)) == ("succeeded", [])
    ends = db.rows('SELECT "이동번호", "지점코드", "이동번호_지점코드" FROM "이동"')
    assert len(ends) == 93
    assert [row for row in ends if row[0].split("-")[:2] != list(row[1:])] == []


def test_another_column_that_links_to_the_same_table_gets_its_own_name(db: AppendDb) -> None:
    db.load(_shops(db), _sales(db, range(1, 61)))

    ends = [(_BRANCHES[i % 6], _BRANCHES[(i + 1) % 6], i) for i in range(101, 161)]
    rows = [f"{left}/{i:04d},TX-{right}-{i:04d},글{i},{i}" for left, right, i in ends]
    receipts = db.write(rows, header="영수증번호,거래번호,메모,차례", name="거래")
    db.load(_shops(db, *_BRANCHES, "BR07"), receipts)

    sql = (
        'SELECT "영수증번호_지점코드", "지점코드", "차례" FROM "거래" WHERE "차례" > 100 ORDER BY 3'
    )
    assert db.rows(sql) == ends


def test_link_to_a_table_saved_later_gets_its_own_column(db: AppendDb) -> None:
    db.load(_sales(db, range(1, 61)))
    plain = "거래번호_cat_0"
    assert db.columns("거래")[:2] == ["거래번호", plain]

    db.load(_shops(db), _sales(db, range(101, 161)))
    db.load(_sales(db, [201]))

    assert db.rows(
        f'SELECT "거래번호", "{plain}", "지점코드" FROM "거래" '
        "WHERE \"거래번호\" IN ('TX-BR02-0001', 'TX-BR06-0101', 'TX-BR04-0201') ORDER BY 2"
    ) == [
        ("TX-BR02-0001", "BR02", None),
        ("TX-BR04-0201", "BR04", "BR04"),
        ("TX-BR06-0101", "BR06", "BR06"),
    ]


def test_link_the_db_does_not_keep_is_checked_too(db: AppendDb) -> None:
    # 표를 만든 뒤에 더한 열에는 외래 키가 없어, 어느 표와 이었는지 기록에만 남는다.
    db.load(_sales(db, range(1, 61)))
    db.load(_shops(db), _sales(db, range(101, 161)))

    alone = db.load(_sales(db, [201, 202], "BR01", "BR99"))
    # 지점 파일이 함께 있으면 지점부터 저장해, 처음 나온 지점도 찾는다.
    branches = [*["BR01"] * 28, "BR07", "BR99"]
    both = db.load(_shops(db, "BR01", "BR07"), _sales(db, range(300, 330), *branches))
    for result in (alone, both):
        (notice,) = _notices(result)
        assert "`지점` 표와 이은 열인데 `지점` 표에 없는 값이 1개 있어" in notice
    # 이은 표가 없어졌으면 견줄 것이 없으므로 떼어 낸 값을 그대로 둔다.
    db.run('DROP TABLE "지점"')
    result = db.load(_sales(db, [401], "BR98"))
    assert (result.status, _notices(result)) == ("succeeded", [])

    blank = [row for row in _split_wrong(db) if int(row[0][-4:]) > 100]
    assert blank == [("TX-BR99-0201", None), ("TX-BR99-0329", None)]


def test_codes_of_a_new_shape_are_split_through_the_link(db: AppendDb) -> None:
    db.load(_shops(db), _sales(db, range(1, 61)))
    columns = db.columns("거래")

    result = db.load(_shops(db, *_BRANCHES, "BR07"), _sales(db, range(100, 130), shape="{}/{:04d}"))

    assert (result.status, _notices(result)) == ("succeeded", [])
    assert db.columns("거래") == columns
    assert db.rows('SELECT COUNT("지점코드") FROM "거래"') == [(90,)]

    # 지점 파일이 없으면 새 모양에서 어느 자리가 지점인지 알 수 없다. 앞서 뗀 값은 남긴다.
    rows = ["BR04/0129,글129,129", "BR05/0130,글130,130", "BR06/0131,,131"]
    slashed = db.write(rows, header="거래번호,메모,차례", name="거래")
    result, sound, _ = _load(db, "거래", slashed)
    (notice,) = _notices(result)
    # 메모가 비어서 저장하지 않은 행은 세지 않는다.
    assert (saved(result)["거래"], _set_aside(db)) == ((2, 1), [("not_null_violation", "메모")])
    assert sound
    assert "모양이 다른 값이 2개 있어" in notice
    assert db.rows('SELECT "거래번호", "지점코드" FROM "거래" WHERE "차례" IN (129, 130)') == [
        ("BR04/0129", "BR04"),
        ("BR05/0130", None),
    ]


def test_hashed_link_is_filled_again(db: AppendDb) -> None:
    db.load(_shops(db), _sales(db, range(1, 61)), overrides=_HASH_SHOPS)
    later = _sales(db, range(101, 131))

    with pytest.raises(InputError, match=r"`거래\.거래번호`에 hash를 다시 지정해 주세요"):
        db.load(later)
    assert db.count("거래") == 60

    db.load(later, overrides=choose("거래", "거래번호", masking=MaskingPolicy.HASH))
    both = SchemaOverrideSpec(
        columns=[
            ColumnOverride(table=table, source_column=column, masking=MaskingPolicy.HASH)
            for table, column in (("지점", "지점코드"), ("거래", "거래번호"))
        ]
    )
    db.load(_shops(db, "BR01", "BR07"), _sales(db, range(201, 231), "BR07"), overrides=both)

    assert db.rows(
        'SELECT s."지점명", COUNT(*) FROM "거래" t JOIN "지점" s '
        'ON t."지점코드" = s."지점코드" GROUP BY 1 ORDER BY 1'
    ) == [*((f"{i:02d}점", 15) for i in range(1, 7)), ("07점", 30)]
    assert not {"BR01", "BR07"} & {row[0] for row in db.rows('SELECT "지점코드" FROM "거래"')}


# ── 파일 안에서만 뜻이 있는 조각 ─────────────────────────────────────────


def test_parts_do_not_trade_places_when_one_of_them_is_constant(db: AppendDb) -> None:
    kinds = ["FOOD", "TOOL"]
    db.load(_goods(db, [f"{kinds[i % 2]}-{'ABC'[i % 3]}-{i:03d}" for i in range(1, 31)]))

    result = db.load(_goods(db, [f"FOOD-{'ABC'[i % 3]}-{i:03d}" for i in range(101, 131)]))

    assert (result.status, result.warnings) == ("succeeded", [])
    parts = db.rows('SELECT "상품코드", "상품코드_cat_0", "상품코드_cat_1" FROM "상품"')
    assert len(parts) == 60
    assert [row for row in parts if row[0].split("-")[:2] != list(row[1:])] == []


def test_part_that_starts_to_vary_gets_its_own_column(db: AppendDb) -> None:
    kinds = ["FOOD", "TOOL"]
    db.load(_goods(db, [f"FOOD-{'ABC'[i % 3]}-{i:03d}" for i in range(1, 31)]))

    db.load(_goods(db, [f"{kinds[i % 2]}-{'ABC'[i % 3]}-{i:03d}" for i in range(101, 131)]))
    db.load(_goods(db, ["FOOD-C-201"]))

    assert db.rows(
        'SELECT "상품코드", "상품코드_cat_0", "상품코드_cat_0_2" FROM "상품" '
        "WHERE \"상품코드\" IN ('FOOD-B-001', 'TOOL-C-101', 'FOOD-C-201') ORDER BY 1"
    ) == [
        ("FOOD-B-001", "B", None),
        ("FOOD-C-201", "C", "FOOD"),
        ("TOOL-C-101", "C", "TOOL"),
    ]


def test_name_of_a_column_added_by_hand_is_not_taken(db: AppendDb) -> None:
    kinds = ["FOOD", "TOOL"]
    db.load(_goods(db, [f"FOOD-{'ABC'[i % 3]}-{i:03d}" for i in range(1, 31)]))
    db.run('ALTER TABLE "상품" ADD COLUMN "상품코드_cat_0_2" VARCHAR')

    db.load(_goods(db, [f"{kinds[i % 2]}-{'ABC'[i % 3]}-{i:03d}" for i in range(101, 131)]))

    counts = 'SELECT COUNT("상품코드_cat_0_2"), COUNT("상품코드_cat_0_3") FROM "상품"'
    assert db.rows(counts) == [(0, 30)]


def test_part_that_does_not_fit_its_column_is_left_blank(db: AppendDb) -> None:
    def receipts(first: int, days: Sequence[int]) -> Path:
        rows = [f"R-202604{day:02d}-{i:02d},글{i},{i}" for i, day in enumerate(days, first)]
        return db.write(rows, header="접수번호,메모,차례", name="접수")

    db.load(receipts(1, [i % 28 + 1 for i in range(40)]))

    # 4월 31일은 없는 날이다.
    result = db.load(receipts(51, [30, 31]))

    # SQLite는 한 열에 다른 형식의 값도 담으므로 파일에 적힌 대로 둔다.
    kept = db.engine == "sqlite"
    (warning,) = result.warnings
    assert "에 맞지 않는 값 1개를" in warning
    assert ("파일에 적힌 그대로 저장했습니다" if kept else "비워 두었습니다") in warning
    days = db.rows('SELECT "접수번호_date" FROM "접수" WHERE "차례" > 50 ORDER BY "차례"')
    assert [str(day) for (day,) in days] == ["2026-04-30", "20260431" if kept else "None"]


def test_protecting_a_value_inside_the_text_clears_its_parts(db: AppendDb) -> None:
    names = ("가온별", "나래솔", "다솜빛", "라온달")

    def files(numbers: range) -> Path:
        rows = [f"{i},{names[i % 4]},신청서_{names[i % 4]}_{i % 3 + 1}" for i in numbers]
        return db.write(rows, header="번호,이름,첨부", name="신청")

    db.load(files(range(1, 41)))
    db.load(files(range(41, 81)), overrides=choose("신청", "이름", masking=MaskingPolicy.MASK))

    parts = db.rows('SELECT "번호", "첨부_cat_0" FROM "신청" WHERE "번호" IN (40, 41) ORDER BY 1')
    assert parts == [(40, "가온별"), (41, None)]
    assert db.rows('SELECT COUNT(*) FROM "신청" WHERE "첨부" LIKE \'신청서%\'') == [(40,)]


def test_column_of_the_file_is_not_replaced_by_a_piece(db: AppendDb) -> None:
    db.load(_goods(db, [f"FOOD-{'ABC'[i % 3]}-{i:03d}" for i in range(1, 31)]))

    result = db.load(
        db.write(
            ["FOOD-A-101,직접,가,1", "FOOD-B-102,적음,나,2"],
            header="상품코드,상품코드_cat_0,이름,가격",
            name="상품",
        )
    )

    assert result.total_rows_loaded == 2
    assert db.rows('SELECT "상품코드_cat_0" FROM "상품" WHERE "이름" IN (\'가\', \'나\')') == [
        ("직접",),
        ("적음",),
    ]


def test_undone_load_does_not_set_the_rule(db: AppendDb) -> None:
    undone = db.load(_goods(db, [f"FOOD-{'ABC'[i % 3]}-{i:03d}" for i in range(1, 31)]))
    rollback_batch(db.target, undone.batch_id, engine=db.engine)
    kinds = ["FOOD", "TOOL"]

    for codes in ([f"{kinds[i % 2]}-A-{i:03d}" for i in range(1, 31)], ["GARDEN-A-031"]):
        db.load(_goods(db, codes))

    parts = db.rows('SELECT "상품코드", "상품코드_cat_0" FROM "상품"')
    assert len(parts) == 31
    assert [row for row in parts if row[0].split("-")[0] != row[1]] == []


def test_load_that_splits_nothing_leaves_the_pieces_blank(db: AppendDb) -> None:
    db.load(_shops(db), _sales(db, range(1, 61)))

    result = db.load(_sales(db, [60, 61]), decompose_strings=False)

    (notice,) = _notices(result)
    assert "떼어 둔 열인데 이번에는 만들지 않아" in notice
    assert db.rows('SELECT "지점코드" FROM "거래" WHERE "차례" >= 60 ORDER BY "차례"') == [
        ("BR01",),
        (None,),
    ]


# ── 무엇을 넣은 열인지 기록이 없는 표 ────────────────────────────────────


def test_old_values_beside_changed_rows_are_announced(db: AppendDb) -> None:
    plain = SchemaOverrideSpec(include_management_tables=False)
    header, piece = "주문번호,회원번호,금액", "회원번호_code_0"
    orders = [f"{1000 + i},M00{i % 3 + 1},{i}" for i in range(1, 21)]
    # 빈칸이 있으면 조각 열이 빈칸을 받으므로, 조각이 없는 파일도 이어서 저장된다.
    db.load(db.write([*orders, "1021,,21"], header=header), overrides=plain)
    # 값이 하나도 없는 열은 알리지 않는다.
    db.run('ALTER TABLE "주문" ADD COLUMN "비고" VARCHAR')

    def leftovers(*rows: str, overrides: SchemaOverrideSpec | None = None) -> list[str]:
        result = db.load(db.write(rows, header=header), overrides=overrides)
        assert result.status == "succeeded"
        return [w for w in result.warnings if "앞서 저장한 값이 그대로 남아" in w]

    assert leftovers("2001,M001,1", overrides=plain) == []
    for overrides in (plain, None):
        (notice,) = leftovers("1002,M009,7", overrides=overrides)
        assert f"`주문` 표의 `{piece}` 열은 이번 파일로 채우지 않아" in notice
    # 조각을 떼는 파일을 기록과 함께 저장하고 나면, 짧은 파일도 그 규칙으로 채운다.
    assert leftovers(*(row.replace("10", "30", 1) for row in orders)) == []
    assert leftovers("1002,M008,7") == []
    assert db.rows(f'SELECT "{piece}" FROM "주문" WHERE "주문번호" = 1002') == [("008",)]
    # 글이 빈칸이면 떼어 낼 것이 없을 뿐이다.
    result = db.load(db.write(["1002,,7", "2002,M007,7"], header=header))
    assert _notices(result) == []
    assert db.rows(f'SELECT "{piece}" FROM "주문" WHERE "주문번호" = 1002') == [(None,)]


def test_recorded_column_missing_from_a_file_needs_no_notice(db: AppendDb) -> None:
    header = "주문번호,회원번호,비고"
    db.load(db.write([f"{i},M{i:03d},메모{i}" for i in range(1, 21)] + ["21,M021,"], header=header))

    result = db.load(db.write(["2,M002", "3,M030"], header="주문번호,회원번호"))

    assert [w for w in result.warnings if "드리프트" not in w] == []
    assert db.rows('SELECT "비고" FROM "주문" WHERE "주문번호" = 3') == [("메모3",)]
