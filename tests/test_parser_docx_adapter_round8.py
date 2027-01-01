"""DOCX·구형 DOC 어댑터 8차 회귀 시험."""

from __future__ import annotations

import struct
import zipfile
from pathlib import Path

import pytest

from autoetl.parser import ParseOptions, parse_document
from autoetl.parser.adapters import ParserInputError, VisionRequest, VisionResult
from autoetl.parser.image_io import encode_png
from autoetl.parser.legacy.doc import DocDocumentAdapter
from tests._parser_test_helpers import _write_cfb_v3

_NS = (
    'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
    'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"'
)


class _RecordingVision:
    @property
    def name(self) -> str:
        return "recording"

    def __init__(self) -> None:
        self.requests: list[VisionRequest] = []

    def parse_region(self, request: VisionRequest) -> VisionResult:
        self.requests.append(request)
        return VisionResult(adapter_name=self.name, succeeded=True, text="읽은 그림")


def _make_docx(path: Path) -> Path:
    document_xml = f"""<w:document {_NS}><w:body>
  <w:p><w:r><w:t>본문</w:t></w:r></w:p>
  <w:p><w:r><w:drawing><wp:inline>
    <wp:extent cx="914400" cy="685800"/>
    <a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">
      <pic:pic><pic:blipFill><a:blip r:embed="rIdImage"/></pic:blipFill></pic:pic>
    </a:graphicData></a:graphic>
  </wp:inline></w:drawing></w:r></w:p>
</w:body></w:document>"""
    rels = (
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rIdImage" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" '
        'Target="media/image1.png"/></Relationships>'
    )
    root_rels = (
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/></Relationships>'
    )
    content_types = (
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="png" ContentType="image/png"/>'
        '<Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.'
        'wordprocessingml.document.main+xml"/></Types>'
    )
    png = encode_png(bytes((200, 210, 220)) * (40 * 30), 40, 30)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("word/document.xml", document_xml)
        zf.writestr("word/_rels/document.xml.rels", rels)
        zf.writestr("word/media/image1.png", png)
    return path


def _make_doc(path: Path, body: str) -> Path:
    text_offset = 1024
    word_doc = bytearray(text_offset)
    struct.pack_into("<H", word_doc, 0, 0xA5EC)
    struct.pack_into("<H", word_doc, 10, 0x0200)
    struct.pack_into("<H", word_doc, 32, 14)
    cslw_off = 34 + 14 * 2
    struct.pack_into("<H", word_doc, cslw_off, 22)
    lw_base = cslw_off + 2
    struct.pack_into("<i", word_doc, lw_base + 3 * 4, len(body))
    fclcb_cnt_off = lw_base + 22 * 4
    struct.pack_into("<H", word_doc, fclcb_cnt_off, 93)
    fclcb_base = fclcb_cnt_off + 2
    word_doc.extend(body.encode("utf-16le"))
    plc_pcd = struct.pack("<2I", 0, len(body)) + struct.pack("<HIH", 0, text_offset, 0)
    clx = b"\x02" + struct.pack("<I", len(plc_pcd)) + plc_pcd
    struct.pack_into("<II", word_doc, fclcb_base + 33 * 8, 0, len(clx))
    return _write_cfb_v3(path, {"WordDocument": bytes(word_doc), "1Table": clx})


@pytest.mark.parametrize("pages", [(), (True,), (1.5,), ("1",)])
def test_docx_bad_page_selection_rejected(tmp_path: Path, pages: tuple[object, ...]) -> None:
    path = _make_docx(tmp_path / "a.docx")
    with pytest.raises(ParserInputError):
        parse_document(path, options=ParseOptions(pages=pages))  # type: ignore[arg-type]


@pytest.mark.parametrize("pages", [(), (True,), ("1",)])
def test_doc_bad_page_selection_rejected(tmp_path: Path, pages: tuple[object, ...]) -> None:
    path = _make_doc(tmp_path / "a.doc", "본문\r")
    adapter = DocDocumentAdapter(use_libreoffice=False)
    with pytest.raises(ParserInputError):
        adapter.parse(path, options=ParseOptions(pages=pages))  # type: ignore[arg-type]


def test_vision_gets_image_even_without_crop_saving(tmp_path: Path) -> None:
    path = _make_docx(tmp_path / "a.docx")
    vision = _RecordingVision()
    parse_document(
        path,
        options=ParseOptions(extract_crops=False),
        vision_adapter=vision,
    )
    assert len(vision.requests) == 1
    assert vision.requests[0].image_bytes
