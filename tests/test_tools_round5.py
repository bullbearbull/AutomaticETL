"""문서 도구에서 모르는 이름과 인자 모양을 조용히 넘기지 않는지 본다."""

from __future__ import annotations

import zipfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from autoetl.docindex import DocumentToolkit, build_document_index
from autoetl.parser.adapters import ParserInputError


def _write_docx(path: Path) -> None:
    """제목 하나와 본문 한 줄만 있는 작은 문서를 만든다."""
    document = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr>'
        "<w:r><w:t>출장 규정</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>출장비는 영수증으로 정산한다.</w:t></w:r></w:p>"
        "</w:body></w:document>"
    )
    styles = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/></w:style>'
        "</w:styles>"
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", document)
        archive.writestr("word/styles.xml", styles)


@pytest.fixture()
def kit(tmp_path: Path) -> Iterator[DocumentToolkit]:
    """문서 하나가 들어 있는 도구 모음을 만든다."""
    docs = tmp_path / "docs"
    docs.mkdir()
    _write_docx(docs / "규정.docx")
    db_path = tmp_path / "index.sqlite"
    build_document_index(docs, db_path)
    toolkit = DocumentToolkit(db_path)
    yield toolkit
    toolkit.close()


def test_unknown_doc_id_is_an_error_not_an_empty_result(kit: DocumentToolkit) -> None:
    """지워졌거나 잘못 적은 문서는 빈 결과 대신 찾을 수 없다고 알려야 한다."""
    with pytest.raises(ParserInputError, match="doc_id"):
        kit.get_outline(doc_id="doc_없는문서")
    with pytest.raises(ParserInputError, match="doc_id"):
        kit.list_tables(doc_id="doc_없는문서")
    with pytest.raises(ParserInputError, match="doc_id"):
        kit.search_documents("출장비", doc_id="doc_없는문서")


def test_empty_doc_id_means_every_document(kit: DocumentToolkit) -> None:
    """빈 doc_id는 제한 없음으로 보아 전체 문서를 돌려줘야 한다."""
    outline = kit.get_outline(doc_id="")
    assert len(outline["documents"]) == 1
    assert outline["sections"]
    assert kit.dispatch("get_outline", {"doc_id": "  "})["documents"]


def test_unknown_argument_name_is_not_ignored(kit: DocumentToolkit) -> None:
    """인자 이름 오타는 조용히 버리지 말고 이름을 적어 막아야 한다."""
    with pytest.raises(ParserInputError, match="docid"):
        kit.dispatch("get_outline", {"docid": "doc_없는문서"})
    with pytest.raises(ParserInputError, match="topk"):
        kit.dispatch("search_documents", {"query": "출장비", "topk": 1})


def test_dispatch_accepts_json_string_arguments(kit: DocumentToolkit) -> None:
    """도구 호출 인자가 JSON 문자열로 와도 사전과 똑같이 실행해야 한다."""
    outline = kit.dispatch("get_outline", '{"doc_id": null}')
    assert len(outline["documents"]) == 1
    assert kit.dispatch("get_outline", "")["documents"]


def test_dispatch_rejects_non_object_arguments(kit: DocumentToolkit) -> None:
    """인자가 목록처럼 객체가 아니면 AttributeError 대신 입력 오류로 막아야 한다."""
    with pytest.raises(ParserInputError, match="arguments"):
        kit.dispatch("get_outline", ["doc_id"])  # type: ignore[arg-type]
    with pytest.raises(ParserInputError, match="arguments"):
        kit.dispatch("get_outline", "[1, 2]")
