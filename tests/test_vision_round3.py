"""이미지 MIME 판별 회귀 테스트."""

from __future__ import annotations

from autoetl.parser.vision import _detect_image_mime


def test_detect_image_mime_bmp_and_tiff() -> None:
    """BMP·TIFF 이미지의 매직 바이트와 확장자를 PNG로 오인하지 않아야 한다."""
    assert _detect_image_mime(b"BM\x00\x00\x00\x00") == "image/bmp"
    assert _detect_image_mime(b"II*\x00\x08\x00\x00\x00") == "image/tiff"
    assert _detect_image_mime(b"MM\x00*\x00\x00\x00\x08") == "image/tiff"
    assert _detect_image_mime(b"plain", ".bmp") == "image/bmp"
    assert _detect_image_mime(b"plain", ".tif") == "image/tiff"
    assert _detect_image_mime(b"plain", ".tiff") == "image/tiff"
