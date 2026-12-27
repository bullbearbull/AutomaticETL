"""자료 줄 뒤에 다시 나온 제목 줄이 자료와 함께 사라지지 않는다."""

from __future__ import annotations

import csv
from pathlib import Path

from autoetl.core.stages.s00_ingest import probe_source


def test_data_row_before_repeated_personal_titles_stays_a_row(tmp_path: Path) -> None:
    rows = [
        ["고객명", "연락처", "방문일", "방문횟수"],
        ["김하늘", "이메일", "방문 전", "3"],
        ["이름", "전화번호", "생년월일", "방문횟수"],
        *[
            [
                f"고객{number}",
                f"010-{5500 + number}-{7000 + number}",
                f"197{number}-01-01",
                str(number),
            ]
            for number in range(1, 6)
        ],
    ]
    path = tmp_path / "고객목록.csv"
    with path.open("w", encoding="utf-8", newline="") as handle:
        csv.writer(handle, lineterminator="\n").writerows(rows)

    spec = probe_source(path)

    assert (spec.header_row_count, spec.header, spec.row_count) == (
        1,
        ["고객명", "연락처", "방문일", "방문횟수"],
        7,
    )
