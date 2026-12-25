"""PDF 저수준 추출기 추가 회귀 시험."""

from __future__ import annotations

import zlib
from pathlib import Path

import pypdf
import pytest

from autoetl.parser.pdf.extractor import extract_page_primitives


def _build_form_with_image_pdf(path: Path) -> Path:
    """Form 안의 그림 다음 텍스트를 담은 최소 PDF를 만든다."""
    objects: list[bytes] = []

    def add(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    catalog = add(b"")
    pages = add(b"")
    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    pixels = zlib.compress(b"\xff\x00\x00" * 4)
    image = add(
        (
            f"<< /Type /XObject /Subtype /Image /Width 2 /Height 2 "
            f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /FlateDecode "
            f"/Length {len(pixels)} >>\nstream\n"
        ).encode()
        + pixels
        + b"\nendstream"
    )
    form_stream = (
        b"q 20 0 0 20 10 10 cm /Img Do Q\nBT /F1 12 Tf 1 0 0 1 10 50 Tm (AfterImage) Tj ET\n"
    )
    form = add(
        (
            f"<< /Type /XObject /Subtype /Form /BBox [0 0 200 200] "
            f"/Resources << /XObject << /Img {image} 0 R >> "
            f"/Font << /F1 {font} 0 R >> >> /Length {len(form_stream)} >>\nstream\n"
        ).encode()
        + form_stream
        + b"\nendstream"
    )
    content = b"q 1 0 0 1 100 100 cm /Box Do Q\n"
    content_id = add(f"<< /Length {len(content)} >>\nstream\n".encode() + content + b"\nendstream")
    page = add(
        (
            f"<< /Type /Page /Parent {pages} 0 R /MediaBox [0 0 300 400] "
            f"/Resources << /XObject << /Box {form} 0 R >> "
            f"/Font << /F1 {font} 0 R >> >> /Contents {content_id} 0 R >>"
        ).encode()
    )
    objects[catalog - 1] = f"<< /Type /Catalog /Pages {pages} 0 R >>".encode()
    objects[pages - 1] = f"<< /Type /Pages /Kids [{page} 0 R] /Count 1 >>".encode()

    buf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for number, body in enumerate(objects, 1):
        offsets.append(len(buf))
        buf.extend(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = len(buf)
    buf.extend(f"xref\n0 {len(objects) + 1}\n".encode())
    buf.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        buf.extend(f"{offset:010d} 00000 n \n".encode())
    buf.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root {catalog} 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n".encode()
    )
    path.write_bytes(bytes(buf))
    return path


def test_image_inside_form_does_not_end_form_coordinates(tmp_path: Path) -> None:
    """Form 안 그림 다음 텍스트도 Form의 이동·크기 좌표를 유지해야 한다."""
    path = _build_form_with_image_pdf(tmp_path / "form_image.pdf")
    reader = pypdf.PdfReader(str(path))

    page = extract_page_primitives(reader.pages[0], 1)

    assert len(page.images) == 1
    span = next(span for span in page.spans if span.text == "AfterImage")
    assert span.x0 == pytest.approx(110.0, abs=1.0)
    assert span.top == pytest.approx(240.0, abs=2.0)
