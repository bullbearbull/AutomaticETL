"""공시 원본(XBRL)을 연 결과를 담는 자료형."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from autoetl.core.errors import InputError

#: 공시를 받은 곳. `opendart`는 한국(DART), `sec`는 미국(SEC EDGAR)이다.
FilingSource = Literal["opendart", "sec"]

#: 계정을 만든 곳. 표준 계정 체계의 계정이면 `standard`, 회사가 만든 계정이면 `company`다.
AccountOrigin = Literal["standard", "company"]

#: 연결 재무제표의 값이면 `CFS`, 별도 재무제표의 값이면 `OFS`다.
Consolidation = Literal["CFS", "OFS"]


class FilingError(InputError):
    """공시 하나를 열지 못했다.

    메시지에는 파일 이름과 까닭만 담고, 공시에 적힌 값은 담지 않는다.
    """


@dataclass(frozen=True, slots=True)
class FilingKey:
    """공시 하나를 가리키는 키. 받은 곳과 접수번호다."""

    source: FilingSource
    filing_id: str


@dataclass(frozen=True, slots=True, kw_only=True)
class FilingInfo:
    """공시 하나의 정보(`xbrl_filings`의 한 줄).

    손으로 둔 ZIP이라 알 수 없는 칸은 None으로 둔다.
    """

    source: FilingSource
    filing_id: str
    company_id: str | None = None
    company_name: str | None = None
    report: str | None = None
    amended: bool | None = None
    period_end: date | None = None
    filed_at: date | None = None
    received_at: datetime | None = None
    source_urls: tuple[str, ...] = ()
    zip_bytes: int
    zip_sha256: str
    taxonomy: str | None = None
    #: 옆에 놓인 설명 JSON의 판. JSON이 없으면 None.
    format: int | None = None


@dataclass(frozen=True, slots=True)
class FilingFact:
    """공시에 적힌 값 하나(`xbrl_facts`의 한 줄).

    `value_number`와 `value_text`는 한쪽만 채운다.
    """

    account_id: str
    account_name: str | None
    account_origin: AccountOrigin
    period_start: date | None
    period_end: date | None
    consolidation: Consolidation | None
    dimensions: str | None
    unit: str | None
    value_number: Decimal | None
    value_text: str | None
    lang: str | None
    decimals: str | None


@dataclass(slots=True)
class FilingCounts:
    """공시를 열면서 센 것. 사용자에게 알릴 때 쓴다."""

    #: 같은 칸에 같은 값이 다시 나와 한 줄로 합친 값.
    merged: int = 0
    #: 서로 다른 값이 적혀 있어 모두 남긴 칸. 반올림한 자리만 다른 칸은 뺀다.
    conflicting: int = 0
    #: 반올림한 자리만 다른 값이 적혀 있어 모두 남긴 칸.
    rounded: int = 0
    #: 비어 있다고 적혀 넣지 않은 값.
    empty: int = 0
    #: 담당자 정보가 섞인 문서 정보라 넣지 않은 값.
    document_info: int = 0
    #: 숫자 칸인데 숫자로 읽을 수 없어 글자로 둔 값.
    number_as_text: int = 0
    #: 값 안에 다른 항목이 들어 있거나 모르는 방식으로 적혀 있어 읽지 못한 값.
    unreadable: int = 0


@dataclass(frozen=True, slots=True)
class OpenedFiling:
    """공시 하나를 연 결과."""

    info: FilingInfo
    facts: tuple[FilingFact, ...]
    counts: FilingCounts = field(default_factory=FilingCounts)
