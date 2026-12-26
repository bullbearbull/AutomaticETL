"""행이 몇 개 없는 표의 제목 줄 판정."""

from __future__ import annotations

from pathlib import Path

import pytest

from autoetl.core.stages.s00_ingest import probe_source

_MIXED_DATES = """\
2014,2025년 12월 22일,김도별,2005.4.6,2016,총무
2000,2020년 5월 25일,윤나래,1979-03-26,2003,총무
2023,1988-06-03,정하린,82.09.04,2001,총무
2008,6/3,조민서,1973/02/17,2005,개발
합계,1984-04-07,,11/24,2023,
"""
_TWO_TITLE_LINES = """\
구분,,하반기,상반기,하반기
결제일,연도,부서,고객명,결제일
1982년 2월 20일,2026,영업,강나래,5/20
1993/11/12,2014,기획,강나래,89.07.24
11/23,2019,기획,최나래,2003-10-26
합계,2023,,,1984년 9월 4일
"""
_SUBTITLE_UNDER_NAMES = """\
전화번호,2026-01-05,담당자,결제일
전화번호,부재중,부재중,결제일
010-7865-3695,85.07.05,,
010-8951-3063,71.01.05,조준호,2019-04-11
010-1975-3494,76.08.03,최서준,2010-04-11
합계,25.05.21,,2022/06/18
"""


@pytest.mark.parametrize(
    ("text", "header_rows"),
    [(_MIXED_DATES, 0), (_TWO_TITLE_LINES, 2), (_SUBTITLE_UNDER_NAMES, 1)],
    ids=["no-title-line", "two-title-lines", "one-title-line"],
)
def test_short_table_title_lines(tmp_path: Path, text: str, header_rows: int) -> None:
    source = tmp_path / "표.csv"
    source.write_text(text, encoding="utf-8", newline="")

    assert probe_source(source).header_row_count == header_rows
