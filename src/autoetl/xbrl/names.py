"""계정, 나눔, 단위의 이름을 정하는 규칙.

이름은 접두어가 아니라 이름 공간을 보고 정한다. 접두어는 파일마다 다르게 붙일 수 있다.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from functools import lru_cache
from urllib.parse import urlsplit

from autoetl.xbrl.models import AccountOrigin, Consolidation
from autoetl.xbrl.xml_stream import QName

#: 주소에서 표준 계정 체계의 이름과 판을 바로 읽을 수 있는 곳.
#: 예: `http://fasb.org/us-gaap/2023`, `http://xbrl.ifrs.org/taxonomy/2023-03-23/ifrs-full`.
#: `xbrl.iasb.org`는 IFRS 계정 체계의 옛 주소이고, 옛 한국 공시에 있다.
_NAMED_HOSTS = frozenset({"fasb.org", "xbrl.sec.gov", "xbrl.ifrs.org", "xbrl.iasb.org", "xbrl.us"})
#: 표준 계정 체계를 내는 그 밖의 곳. 이름은 파일에 적힌 접두어를 쓴다.
_OTHER_HOSTS = frozenset({"dart.fss.or.kr", "xbrl.fss.or.kr", "xbrl.org"})
_STANDARD_PREFIXES = frozenset({"dart", "dart-gcd", "ifrs-full"})

_VERSION = re.compile(r"\d{4}(?:-\d{2}-\d{2})?", re.ASCII)
_COMPANY_ENTITY = re.compile(r"entity\d{8}", re.ASCII | re.IGNORECASE)

#: 담당자의 이름, 이메일, 전화번호나 임원의 이름이 섞여 있어 값을 저장하지 않는 계정 체계.
#: `dei`와 `dart-gcd`는 문서 정보이고, `ecd`는 임원의 보수와 주식 거래 계획이다.
_PERSONAL_PREFIXES = frozenset({"dei", "dart-gcd", "ecd"})
_DOCUMENT_NAMESPACE = re.compile(r"(?:^|[/_-])gcd(?:[/_-]|$)", re.IGNORECASE)
#: 어느 계정 체계에 있든 글자 값이면 연락처로 보는 계정 이름.
_CONTACT_NAME = re.compile(
    r"E-?mail|Telephone|PhoneNumber|MobilePhone|FaxNumber|ContactPerson|PersonInCharge",
    re.IGNORECASE,
)

_CONSOLIDATION_AXIS = "ConsolidatedAndSeparateFinancialStatementsAxis"
_CONSOLIDATION_MEMBERS: dict[str, Consolidation] = {
    "ConsolidatedMember": "CFS",
    "SeparateMember": "OFS",
}


def _host(namespace: str) -> str:
    try:
        host = urlsplit(namespace).hostname or ""
    except ValueError:
        return ""
    return host.removeprefix("www.")


@lru_cache(maxsize=1024)
def taxonomy_of(namespace: str) -> tuple[str, str] | None:
    """표준 계정 체계의 (이름, 판). 주소에서 읽을 수 없으면 None."""
    if _host(namespace) not in _NAMED_HOSTS:
        return None
    parts = [part for part in urlsplit(namespace).path.split("/") if part]
    versions = [part for part in parts if _VERSION.fullmatch(part)]
    names = [part for part in parts if not _VERSION.fullmatch(part)]
    if not versions or not names:
        return None
    return names[-1], versions[-1]


def item_id(name: QName) -> str:
    """계정이나 나눔의 ID. `us-gaap:Assets`를 `us-gaap_Assets`로 적는다."""
    taxonomy = taxonomy_of(name.namespace)
    prefix = taxonomy[0] if taxonomy is not None else name.prefix
    return f"{prefix}_{name.local}" if prefix else name.local


def account_origin(name: QName, company_namespaces: Collection[str]) -> AccountOrigin:
    """표준 계정인지 회사가 만든 계정인지 가린다.

    `company_namespaces`는 공시에 함께 든 스키마가 정의한 이름 공간이다. 비어 있으면
    스키마가 함께 들지 않은 것이다.
    """
    if _COMPANY_ENTITY.search(name.prefix) or _COMPANY_ENTITY.search(name.namespace):
        return "company"
    if _host(name.namespace) in _NAMED_HOSTS | _OTHER_HOSTS or name.prefix in _STANDARD_PREFIXES:
        return "standard"
    if company_namespaces and name.namespace not in company_namespaces:
        return "standard"
    return "company"


def is_dart_document_info(name: QName) -> bool:
    """한국 공시의 문서 정보(`dart-gcd`) 계정인가."""
    return _DOCUMENT_NAMESPACE.search(name.namespace) is not None


def is_document_info(name: QName, *, numeric: bool) -> bool:
    """사람의 이름이나 연락처가 섞여 있어 값을 저장하지 않을 계정인가."""
    prefixes = {name.prefix.lower(), item_id(name).partition("_")[0].lower()}
    if not prefixes.isdisjoint(_PERSONAL_PREFIXES) or is_dart_document_info(name):
        return True
    return not numeric and _CONTACT_NAME.search(name.local) is not None


def consolidation_of(axis: QName, member: QName) -> Consolidation | None:
    """연결이면 `CFS`, 별도면 `OFS`. 연결과 별도를 가르는 나눔이 아니면 None."""
    if axis.local != _CONSOLIDATION_AXIS:
        return None
    return _CONSOLIDATION_MEMBERS.get(member.local)


def escape_member(value: str) -> str:
    """글자로 적힌 나눔의 값에서 구분자로 쓰는 글자를 바꾼다."""
    text = " ".join(value.split())
    return text.replace("%", "%25").replace("|", "%7C").replace("=", "%3D")
