"""문서를 검색용 색인에 넣고 뺀다."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from autoetl.docindex import DocumentIndex
from autoetl.parser.adapters import ParseOptions
from autoetl.parser.contracts import ParsedPage
from autoetl.parser.pdf.extractor import skipped_page_warnings
from autoetl.parser.pipeline import parse_document

NO_TEXT_NOTE = "글자를 찾지 못했습니다. 글이 그림으로 들어 있는 문서일 수 있습니다."


def _has_text(page: ParsedPage) -> bool:
    return any(block.text.strip() for block in page.blocks)


def text_sheets(workbook: Path) -> list[str]:
    """글이 든 엑셀 시트의 이름. 표가 하나도 없는 엑셀을 어떻게 할지 물을 때 쓴다."""
    parsed = parse_document(workbook, options=ParseOptions(extract_crops=False))
    found: list[str] = []
    for page in parsed.pages:
        texts = [block for block in page.blocks if block.text.strip()]
        # 첫 블록은 시트 이름이다.
        if len(texts) > 1:
            found.append(texts[0].text.strip())
    return found


def put_document(
    index_path: Path, original: Path, snapshot: Path, *, old_doc_id: str = ""
) -> tuple[str, list[str]]:
    """문서를 읽어 색인에 넣는다. 같은 문서의 앞선 내용은 한 번에 바꾼다.

    Returns:
        (색인의 문서 번호, 사용자에게 알릴 것).
    """
    parsed = parse_document(snapshot, options=ParseOptions(extract_crops=False))
    document = parsed.document.model_copy(update={"source_path": str(original)})
    parsed = parsed.model_copy(update={"document": document})
    notes = skipped_page_warnings(parsed.warnings)
    if not any(page.tables or _has_text(page) for page in parsed.pages):
        notes.append(NO_TEXT_NOTE)
    with DocumentIndex(index_path) as index:
        doc_id = index.index_parsed_document(parsed, replace=True)[0]
        if old_doc_id and old_doc_id != doc_id:
            index.delete_document(old_doc_id)
    return doc_id, notes


def remove_documents(index_path: Path, doc_ids: Iterable[str]) -> None:
    """색인에서 문서를 뺀다."""
    listed = [doc_id for doc_id in doc_ids if doc_id]
    if not listed or not index_path.exists():
        return
    with DocumentIndex(index_path) as index:
        for doc_id in listed:
            index.delete_document(doc_id)


__all__ = ["NO_TEXT_NOTE", "put_document", "remove_documents", "text_sheets"]
