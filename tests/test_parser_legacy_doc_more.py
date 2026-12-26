"""구형 MS-DOC 파서 추가 회귀 시험."""

from __future__ import annotations

from pathlib import Path

from autoetl.parser.legacy.cfb import CfbFile
from autoetl.parser.legacy.doc import extract_doc_pages
from tests._parser_test_helpers import _write_cfb_v3
from tests.test_parser_legacy_doc_edges import _build_doc_streams


def test_repeated_footnotes_endnotes_and_comments_are_not_deduplicated(tmp_path: Path) -> None:
    """같은 내용의 각주·미주·주석은 서로 다른 항목으로 모두 남아야 한다."""
    streams = _build_doc_streams(
        "본문\r",
        ftn="같은 각주\r같은 각주\r",
        edn="같은 미주\r같은 미주\r",
        atn="같은 주석\r같은 주석\r",
    )
    path = _write_cfb_v3(tmp_path / "repeated_notes.doc", streams)

    with CfbFile(path) as cfb:
        pages, _summary = extract_doc_pages(cfb)

    assert pages[-1].footnotes == [("1", "같은 각주"), ("2", "같은 각주")]
    assert pages[-1].endnotes == [("1", "같은 미주"), ("2", "같은 미주")]
    assert [comment.text for comment in pages[-1].comments] == ["같은 주석", "같은 주석"]
