"""decode_pdf_image_stream의 복합 필터 처리 회귀 테스트.

마지막 필터가 DCT/JPX일 때 앞선 Flate 계층을 해제해 원본 JPEG/JP2 바이트를
돌려주는지, 지원하지 않는 조합·손상 스트림은 None(페이지 렌더러 폴백)인지
합성 바이트로 검증한다. 실제 이미지 데이터가 아닌 전부 지어낸 값이다.
"""

from __future__ import annotations

import zlib

from autoetl.parser.image_io import decode_pdf_image_stream

# 합성 이미지 바이트(실제 이미지 아님).
_JPEG = b"\xff\xd8\xff\xe0synthetic-jpeg-payload\x00\x01\x02\xff\xd9"
_JP2 = b"\x00\x00\x00\x0cjP  \r\n\x87\nsynthetic-jp2-payload"
_CORRUPT_FLATE = b"\x78\x9cnot-a-valid-zlib-stream"


def test_single_dct_filter_returns_bytes_unchanged() -> None:
    for name in ("/DCTDecode", "/DCT"):
        img = decode_pdf_image_stream(_JPEG, filters=[name], color_space=None, width=8, height=8)
        assert img is not None
        assert (img.extension, img.data) == (".jpg", _JPEG)
        assert (img.width, img.height) == (8, 8)


def test_single_jpx_filter_returns_bytes_unchanged() -> None:
    img = decode_pdf_image_stream(_JP2, filters=["/JPXDecode"], color_space=None, width=4, height=4)
    assert img is not None
    assert (img.extension, img.data) == (".jp2", _JP2)
    assert (img.width, img.height) == (4, 4)


def test_flate_wrapped_dct_is_decompressed() -> None:
    img = decode_pdf_image_stream(
        zlib.compress(_JPEG),
        filters=["/FlateDecode", "/DCTDecode"],
        color_space=None,
        width=8,
        height=8,
    )
    assert img is not None
    assert (img.extension, img.data) == (".jpg", _JPEG)


def test_flate_wrapped_jpx_is_decompressed() -> None:
    img = decode_pdf_image_stream(
        zlib.compress(_JP2),
        filters=["/FlateDecode", "/JPXDecode"],
        color_space=None,
        width=4,
        height=4,
    )
    assert img is not None
    assert (img.extension, img.data) == (".jp2", _JP2)


def test_flate_alias_and_multiple_layers_are_decompressed() -> None:
    # /Fl 약칭과 두 겹 Flate 래핑도 순서대로 해제해야 한다.
    img = decode_pdf_image_stream(
        zlib.compress(zlib.compress(_JPEG)),
        filters=["/Fl", "/FlateDecode", "/DCT"],
        color_space=None,
        width=8,
        height=8,
    )
    assert img is not None
    assert (img.extension, img.data) == (".jpg", _JPEG)


def test_corrupt_flate_before_dct_returns_none() -> None:
    assert (
        decode_pdf_image_stream(
            _CORRUPT_FLATE,
            filters=["/FlateDecode", "/DCTDecode"],
            color_space=None,
            width=8,
            height=8,
        )
        is None
    )


def test_corrupt_flate_before_jpx_returns_none() -> None:
    assert (
        decode_pdf_image_stream(
            _CORRUPT_FLATE,
            filters=["/FlateDecode", "/JPXDecode"],
            color_space=None,
            width=4,
            height=4,
        )
        is None
    )


def test_non_flate_prefix_before_dct_returns_none() -> None:
    assert (
        decode_pdf_image_stream(
            _JPEG,
            filters=["/ASCII85Decode", "/DCTDecode"],
            color_space=None,
            width=8,
            height=8,
        )
        is None
    )


def test_non_flate_prefix_before_jpx_returns_none() -> None:
    assert (
        decode_pdf_image_stream(
            _JP2,
            filters=["/ASCII85Decode", "/JPXDecode"],
            color_space=None,
            width=4,
            height=4,
        )
        is None
    )


def test_mixed_prefix_chain_before_dct_returns_none() -> None:
    # Flate가 아닌 필터가 하나라도 섞여 있으면 해제하지 않고 폴백으로 넘긴다.
    assert (
        decode_pdf_image_stream(
            zlib.compress(_JPEG),
            filters=["/FlateDecode", "/ASCII85Decode", "/DCTDecode"],
            color_space=None,
            width=8,
            height=8,
        )
        is None
    )
