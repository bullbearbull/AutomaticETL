"""다중 테이블 컨텍스트 회귀 테스트 — 한 열 파일의 빈 줄 처리."""

from __future__ import annotations

from pathlib import Path

from autoetl.core.multi_context import MultiTableContext


def test_multi_table_single_column_blank_lines_do_not_fail_or_become_rows(tmp_path: Path) -> None:
    """한 열 CSV의 빈 줄은 probe처럼 행으로 세지 않고, 따옴표 빈 값은 유지한다."""
    source = tmp_path / "이름.csv"
    source.write_text('name\n가나\n\n""\n나다\n\n', encoding="utf-8", newline="")

    with MultiTableContext(source, threads=1) as mctx:
        assert mctx.connection is not None
        assert mctx.slots[0].row_count == 3
        assert mctx.connection.execute("SELECT * FROM t0.raw").fetchall() == [
            ("가나",),
            ("",),
            ("나다",),
        ]
