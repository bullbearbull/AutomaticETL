"""차트 캐시의 `ptCount`가 터무니없이 큰 파일."""

from __future__ import annotations

import xml.etree.ElementTree as ET

from autoetl.parser.pptx.elements import _read_chart_cache
from autoetl.parser.pptx.ooxml import NS_C


def test_huge_point_count_is_not_padded() -> None:
    ref = ET.fromstring(
        f'<c:cat xmlns:c="{NS_C}"><c:strRef><c:strCache><c:ptCount val="4294967295"/>'
        '<c:pt idx="1"><c:v>둘</c:v></c:pt></c:strCache></c:strRef></c:cat>'
    )

    assert _read_chart_cache(ref) == ["", "둘"]
