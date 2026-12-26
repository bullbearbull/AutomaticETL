"""아주 긴 조각이 든 값에서 만든 규칙을 읽고 넓히는지 본다. 값은 모두 지어냈다."""

from __future__ import annotations

import re

from autoetl.core.split_rules import read_rule
from autoetl.core.string_pattern import analyze_string_pattern


def test_rule_with_a_slot_of_a_thousand_letters_is_read_and_widened() -> None:
    """한 칸이 1000글자까지인 값에서 만든 규칙도 자리를 읽고 넓힐 수 있다."""
    values = [f"AB-{'X' * 4}-{i:03d}" for i in range(1, 20)]
    values.append(f"AB-{'X' * 1000}-999")

    pattern = analyze_string_pattern(values)
    assert pattern is not None
    hints = [segment.extract_sql_hint for segment in pattern.segments if segment.extract_sql_hint]
    assert any("{4,1000}" in hint for hint in hints)

    for hint in hints:
        rule = read_rule(hint)
        assert rule is not None
        assert rule.place is not None, rule
        wide = rule.widened(keep_length=False)
        assert wide is not None, rule
        assert wide.place == rule.place
        pieces, wide_pieces = [], []
        for value in values:
            found = re.search(rule.regex, value)
            wide_found = re.search(wide.regex, value)
            assert found is not None
            assert wide_found is not None
            pieces.append(found[rule.group])
            wide_pieces.append(wide_found[wide.group])
        assert wide_pieces == pieces
