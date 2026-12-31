"""공시 원본(XBRL)을 인터넷 없이 여는 모듈.

한국(DART)과 미국(SEC)의 공시 ZIP을 읽어 공시 정보와 값의 목록으로 바꾼다. 받는 일은
하지 않는다. 표준 라이브러리만 쓴다.
"""

from __future__ import annotations

from autoetl.xbrl.archive import filing_key_from_name
from autoetl.xbrl.filing import open_filing
from autoetl.xbrl.models import (
    FilingCounts,
    FilingError,
    FilingFact,
    FilingInfo,
    FilingKey,
    OpenedFiling,
)

__all__ = [
    "FilingCounts",
    "FilingError",
    "FilingFact",
    "FilingInfo",
    "FilingKey",
    "OpenedFiling",
    "filing_key_from_name",
    "open_filing",
]
