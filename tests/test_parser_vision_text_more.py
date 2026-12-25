"""OCR/VLM 응답 정리의 경계 회귀 테스트."""

from __future__ import annotations

from autoetl.parser.vision import _parse_tesseract_tsv

_HEADER = (
    "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\t"
    "left\ttop\twidth\theight\tconf\ttext\n"
)


def _row(word_num: int, conf: int, text: str) -> str:
    return f"5\t1\t1\t1\t1\t{word_num}\t0\t0\t10\t10\t{conf}\t{text}"


def test_tesseract_tsv_preserves_quotes_and_tabs_in_words() -> None:
    """TSV 텍스트의 따옴표·탭은 행 구분이나 다른 열로 해석되지 않아야 한다."""
    tsv = _HEADER + "\n".join(
        [
            _row(0, 90, "Hello"),
            _row(1, 95, '"world'),
            _row(2, 85, "left\tright"),
        ]
    )

    assert _parse_tesseract_tsv(tsv, min_word_confidence=30.0) == (
        'Hello "world left\tright',
        90.0,
        3,
    )


def test_tesseract_tsv_orders_words_by_word_number() -> None:
    """한 줄의 단어는 TSV 행 순서가 아니라 word_num 순서로 이어져야 한다."""
    tsv = _HEADER + "\n".join(
        [
            _row(1, 90, "world"),
            _row(0, 95, "Hello"),
        ]
    )

    assert _parse_tesseract_tsv(tsv, min_word_confidence=30.0) == (
        "Hello world",
        92.5,
        2,
    )
