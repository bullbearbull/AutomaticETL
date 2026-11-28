"""파서 엣지 테스트 공용 헬퍼(전부 지어낸 합성 값).

여러 테스트 파일에 동일하게 중복돼 있던 작은 조립 함수만 모은다.
시그니처·기본값·결과가 서로 다른 헬퍼(예: 파일별 `_png`, 매개변수화 `_bbox`)는
각 테스트 파일에 그대로 둔다.
"""

from __future__ import annotations

import struct
import zlib

from autoetl.parser import BBox
from autoetl.parser.image_io import encode_png


def _chunk(ctype: bytes, payload: bytes) -> bytes:
    """PNG 청크 조립: 길이 + 타입 + 페이로드 + CRC32."""
    crc = zlib.crc32(payload, zlib.crc32(ctype)) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", crc)


def _bbox() -> BBox:
    return BBox(
        x0=10.0,
        top=20.0,
        x1=110.0,
        bottom=120.0,
        norm_x0=0.05,
        norm_top=0.05,
        norm_x1=0.55,
        norm_bottom=0.55,
    )


def _png_bytes() -> bytes:
    return encode_png(bytes([200, 210, 220] * 4), 2, 2, channels=3)
