"""Appending a file whose columns already carry the names the table gave them."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from tests._append_db import ENGINES, AppendDb, open_append_db

_PURCHASES = "회원,상품,수량"
# 같은 값이 되풀이되어 자동 번호를 매기게 되는 구매 기록.
_REPEATING = [
    f"{'가나다라마'[i % 5]}{'갑을병'[i % 3]},{('연필', '공책', '자')[i % 3]},{i % 4 + 1}"
    for i in range(30)
]


@pytest.fixture(params=ENGINES)
def db(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[AppendDb]:
    with open_append_db(request.param, tmp_path) as opened:
        yield opened


def test_exported_columns_stay_in_the_columns_of_the_same_name(db: AppendDb) -> None:
    # 파일의 `구매_id`가 자동 번호와 이름이 같아 앞서 저장할 때 `구매_id_2`로 따로 두었다.
    rows = [f"{i % 7},{row}" for i, row in enumerate(_REPEATING)]
    db.load(db.write(rows, header=f"구매_id,{_PURCHASES}", name="구매"))
    assert db.columns("구매")[:2] == ["구매_id", "구매_id_2"]
    before = db.columns("구매")

    # 표에서 내보낸 파일은 열 이름이 DB의 열 이름과 같다. 그 이름대로 값이 들어가야 한다.
    exported = db.write(
        ["1,3,새회원,연필,99", "6,2,새회원,공책,98", "31,4,새회원,자,97"],
        header=f"구매_id,구매_id_2,{_PURCHASES}",
        name="구매",
    )
    result = db.load(exported)

    assert result.status == "succeeded"
    assert db.columns("구매") == before
    assert db.rows(
        'SELECT "구매_id", "구매_id_2", "수량" FROM "구매" WHERE "구매_id" IN (1, 6, 31) ORDER BY 1'
    ) == [(1, 3, 99), (6, 2, 98), (31, 4, 97)]
    assert db.count("구매") == 31


def test_source_that_already_has_both_names_keeps_each_in_its_own_column(db: AppendDb) -> None:
    # 원본에 처음부터 `구매_id`와 `구매_id_2`가 다 있어 `_2`, `_2_2`로 따로 두었다.
    header = f"구매_id,구매_id_2,{_PURCHASES}"
    rows = [f"{i % 2},{i % 2},{row}" for i, row in enumerate(_REPEATING)]
    db.load(db.write(rows, header=header, name="구매"))
    assert db.columns("구매")[:3] == ["구매_id", "구매_id_2", "구매_id_2_2"]
    before = db.columns("구매")

    result = db.load(db.write(["3,4,새회원,연필,99"], header=header, name="구매"))

    assert result.status == "succeeded"
    assert db.columns("구매") == before
    assert db.rows('SELECT "구매_id_2", "구매_id_2_2" FROM "구매" WHERE "구매_id" = 31') == [(3, 4)]
