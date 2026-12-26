"""PDF 저수위 추출기의 Form 좌표와 점선 복원을 검증한다."""

from __future__ import annotations

from pathlib import Path

import pytest
from pypdf import PdfWriter
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
    NumberObject,
)

from autoetl.parser.pdf.extractor import extract_page_primitives, extract_pdf_document
from tests.test_parser_pdf import _build_pdf_bytes, _PdfPageSpec


def _form_page_with_image_then_text() -> object:
    writer = PdfWriter()
    page = writer.add_blank_page(width=300, height=300)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    font_ref = writer._add_object(font)
    image = DecodedStreamObject()
    image.set_data(bytes((80, 140, 210)) * 4)
    image.update(
        {
            NameObject("/Type"): NameObject("/XObject"),
            NameObject("/Subtype"): NameObject("/Image"),
            NameObject("/Width"): NumberObject(2),
            NameObject("/Height"): NumberObject(2),
            NameObject("/ColorSpace"): NameObject("/DeviceRGB"),
            NameObject("/BitsPerComponent"): NumberObject(8),
        }
    )
    image_ref = writer._add_object(image)
    form = DecodedStreamObject()
    form.set_data(b"q 20 0 0 20 0 0 cm /Im1 Do Q\nBT /F1 12 Tf 1 0 0 1 10 50 Tm (AfterImage) Tj ET")
    form.update(
        {
            NameObject("/Type"): NameObject("/XObject"),
            NameObject("/Subtype"): NameObject("/Form"),
            NameObject("/BBox"): ArrayObject(
                [NumberObject(0), NumberObject(0), NumberObject(300), NumberObject(300)]
            ),
            NameObject("/Matrix"): ArrayObject(
                [
                    NumberObject(1),
                    NumberObject(0),
                    NumberObject(0),
                    NumberObject(1),
                    NumberObject(100),
                    NumberObject(50),
                ]
            ),
            NameObject("/Resources"): DictionaryObject(
                {
                    NameObject("/Font"): DictionaryObject({NameObject("/F1"): font_ref}),
                    NameObject("/XObject"): DictionaryObject({NameObject("/Im1"): image_ref}),
                }
            ),
        }
    )
    form_ref = writer._add_object(form)
    content = DecodedStreamObject()
    content.set_data(b"q 2 0 0 2 10 20 cm /Fm Do Q")
    content_ref = writer._add_object(content)
    page[NameObject("/Resources")] = DictionaryObject(
        {
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font_ref}),
            NameObject("/XObject"): DictionaryObject({NameObject("/Fm"): form_ref}),
        }
    )
    page[NameObject("/Contents")] = content_ref
    return page


def test_form_ctm_survives_an_image_inside_the_form() -> None:
    """Form 안의 그림을 그린 뒤의 글자도 Form의 이동·크기 변환을 유지해야 한다."""
    raw = extract_page_primitives(_form_page_with_image_then_text(), 1)  # type: ignore[arg-type]
    assert len(raw.images) == 1
    assert len(raw.spans) == 1
    span = raw.spans[0]
    assert span.text == "AfterImage"
    assert span.x0 == pytest.approx(230.0, abs=0.2)
    assert span.top == pytest.approx(60.32, abs=0.2)


def test_dashed_line_is_not_also_emitted_as_individual_dashes(tmp_path: Path) -> None:
    """한 번 복원한 파선은 원래 파선 조각도 선 목록에 남기지 않아야 한다."""
    page = _PdfPageSpec(width=200, height=200)
    for x in range(10, 100, 6):
        page.add_line(x, 100, x + 3, 100)
    path = tmp_path / "dashed.pdf"
    path.write_bytes(_build_pdf_bytes([page]))

    raw = extract_pdf_document(path).pages[0]

    assert len(raw.lines) == 1
    assert raw.lines[0].x0 == pytest.approx(10.0)
    assert raw.lines[0].x1 == pytest.approx(97.0)
    assert raw.lines[0].top == pytest.approx(100.0)
