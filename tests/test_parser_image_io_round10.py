"""문서 속 그림 준비(`image_io`)의 압축 폭탄·가짜 스트림·저장 이름 회귀 테스트.

전부 지어낸 합성 값이다.
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

import pytest

from autoetl.parser import image_io
from autoetl.parser.image_io import (
    EncodedImage,
    decode_pdf_image_stream,
    decode_png,
    save_encoded_image,
)
from tests._parser_test_helpers import _chunk


def _gray_png(width: int, height: int) -> bytes:
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    raw = b"\x00" * ((width + 1) * height)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(raw))
        + _chunk(b"IEND", b"")
    )


def test_decode_png_rejects_decompressed_size_over_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    # 작은 파일이 크게 풀리는 PNG는 상한을 넘으면 풀지 않고 None으로 돌려준다.
    monkeypatch.setattr(image_io, "_MAX_PNG_DECODED_BYTES", 1024, raising=False)
    assert decode_png(_gray_png(64, 64)) is None
    # 상한 안의 그림은 종전대로 읽는다.
    small = decode_png(_gray_png(8, 8))
    assert small is not None
    assert (small.width, small.height, small.channels) == (8, 8, 1)


def test_decode_pdf_image_stream_rejects_empty_dct_and_jpx() -> None:
    # 빈 바이트를 .jpg/.jp2로 돌려주면 렌더러 폴백을 못 탄다.
    for filters in (["/DCTDecode"], ["/DCT"], ["/JPXDecode"]):
        assert (
            decode_pdf_image_stream(b"", filters=filters, color_space=None, width=8, height=8)
            is None
        )
    # Flate로 감싼 빈 내용도 마찬가지다.
    assert (
        decode_pdf_image_stream(
            zlib.compress(b""),
            filters=["/FlateDecode", "/DCTDecode"],
            color_space=None,
            width=8,
            height=8,
        )
        is None
    )
    # 진짜 모양의 JPEG·JP2·JPEG2000 코드스트림은 종전대로 통과한다.
    jpeg = b"\xff\xd8\xff\xe0synthetic\xff\xd9"
    img = decode_pdf_image_stream(jpeg, filters=["/DCTDecode"], color_space=None, width=8, height=8)
    assert img is not None
    assert img.data == jpeg
    codestream = b"\xff\x4f\xff\x51synthetic"
    img = decode_pdf_image_stream(
        codestream, filters=["/JPXDecode"], color_space=None, width=8, height=8
    )
    assert img is not None
    assert img.data == codestream


def test_save_encoded_image_keeps_names_inside_dir_and_avoids_overwrite(
    tmp_path: Path,
) -> None:
    target = tmp_path / "crops"
    first = save_encoded_image(EncodedImage(b"first", ".png"), target, "그림 1")
    second = save_encoded_image(EncodedImage(b"second", ".png"), target, "그림_1")
    # 띄어쓰기만 다른 이름이 같은 파일로 겹쳐 앞 그림을 덮으면 안 된다.
    assert first != second
    assert first.read_bytes() == b"first"
    assert second.read_bytes() == b"second"
    # 같은 내용을 다시 저장하면 같은 자리를 쓴다.
    assert save_encoded_image(EncodedImage(b"first", ".png"), target, "그림 1") == first

    # 확장자에 경로가 섞여도 저장 폴더 밖으로 나가면 안 된다.
    escaped = save_encoded_image(EncodedImage(b"x", "/../evil.png"), target, "region")
    assert escaped.parent == target
    assert escaped.read_bytes() == b"x"
    assert not (tmp_path / "evil.png").exists()

    # 빈 이름과 파일 이름 한도를 넘는 긴 한글 이름도 저장할 수 있어야 한다.
    empty = save_encoded_image(EncodedImage(b"y", ".png"), target, "")
    assert empty.parent == target
    assert empty.name != ".png"
    long_name = save_encoded_image(EncodedImage(b"z", ".png"), target, "가" * 100)
    assert long_name.parent == target
    assert len(long_name.name.encode("utf-8")) <= 255
    assert long_name.read_bytes() == b"z"
