"""넓힐 수 없는 조각 규칙은 같은 자리에서 찾은 새 규칙으로 채운다."""

from __future__ import annotations

import re

from autoetl.contracts import PhysicalType
from autoetl.core.append_pieces import PieceLink, follow_pieces
from autoetl.core.split_rules import SplitRule
from autoetl.core.stored_tables import StoredPiece, StoredTable


def test_unwidenable_rule_uses_the_rule_found_at_the_same_place() -> None:
    recorded = SplitRule(r"^([A-Z]+)([A-Za-z]+)$", 1)
    found = SplitRule(r"^([A-Z]{2})([A-Za-z0-9]+)$", 1)
    link = PieceLink("고객(고객코드)", PhysicalType.STRING)
    stored = StoredTable(
        name="거래",
        types={"거래번호": "varchar", "고객코드": "varchar"},
        pieces={"고객코드": StoredPiece("거래번호", recorded.text, "varchar(24)", link.target)},
    )

    followed = follow_pieces(
        stored,
        "거래번호",
        "거래 번호",
        {found.text: link},
        guarded=False,
        taken=(),
    )

    assert [(column.name, rule) for column, rule in followed.columns] == [("고객코드", found)]
    match = re.fullmatch(followed.columns[0][1].regex, "ABcd34")
    assert match is not None
    assert match.group(1) == "AB"
