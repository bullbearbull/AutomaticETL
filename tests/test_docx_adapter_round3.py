"""DOCX 어댑터의 시각 문맥 조립 회귀 테스트."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from autoetl.parser import ParseOptions, parse_document
from autoetl.parser.adapters import VisionRequest, VisionResult
from autoetl.parser.image_io import encode_png

_NS = (
    'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
    'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"'
)
_ROOT_RELS = (
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
    'Target="word/document.xml"/></Relationships>'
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


def _make_note_docx(path: Path, note_kind: str) -> Path:
    if note_kind == "footnote":
        part = "footnotes.xml"
        rel_type = "footnotes"
        reference = '<w:footnoteReference w:id="1"/>'
        note_xml = (
            '<w:footnotes xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:footnote w:id="1"><w:p><w:r><w:t>각주 내용</w:t></w:r></w:p></w:footnote>'
            "</w:footnotes>"
        )
    elif note_kind == "endnote":
        part = "endnotes.xml"
        rel_type = "endnotes"
        reference = '<w:endnoteReference w:id="1"/>'
        note_xml = (
            '<w:endnotes xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:endnote w:id="1"><w:p><w:r><w:t>미주 내용</w:t></w:r></w:p></w:endnote>'
            "</w:endnotes>"
        )
    else:
        part = "comments.xml"
        rel_type = "comments"
        reference = '<w:commentReference w:id="0"/>'
        note_xml = (
            '<w:comments xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:comment w:id="0" w:author="검토자"><w:p><w:r><w:t>주석 내용</w:t></w:r></w:p>'
            "</w:comment></w:comments>"
        )

    document_xml = f"""<w:document {_NS}><w:body>
  <w:p><w:r><w:t>앞 문맥</w:t></w:r><w:r>{reference}</w:r></w:p>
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
        'Target="media/image1.png"/>'
        f'<Relationship Id="rIdNote" '
        f'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/{rel_type}" '
        f'Target="{part}"/>'
        "</Relationships>"
    )
    content_types = (
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="png" ContentType="image/png"/>'
        '<Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.'
        'wordprocessingml.document.main+xml"/>'
        f'<Override PartName="/word/{part}" ContentType="application/xml"/>'
        "</Types>"
    )
    png = encode_png(bytes((220, 230, 240)) * (80 * 60), 80, 60)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", _ROOT_RELS)
        zf.writestr("word/document.xml", document_xml)
        zf.writestr("word/_rels/document.xml.rels", rels)
        zf.writestr(f"word/{part}", note_xml)
        zf.writestr("word/media/image1.png", png)
    return path


@pytest.mark.parametrize("note_kind", ["footnote", "endnote", "comment"])
def test_note_blocks_are_not_visual_context(tmp_path: Path, note_kind: str) -> None:
    path = _make_note_docx(tmp_path / f"{note_kind}.docx", note_kind)
    vision = _RecordingVision()

    doc = parse_document(
        path,
        options=ParseOptions(include_comments=True, extract_crops=False),
        vision_adapter=vision,
    )

    assert len(vision.requests) == 1
    request = vision.requests[0]
    assert request.context_before is not None
    assert request.context_before.startswith("앞 문맥")
    assert request.context_after is None
    assert doc.pages[0].visual_regions[0].vision_text == "읽은 그림"
