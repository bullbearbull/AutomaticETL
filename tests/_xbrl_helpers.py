"""지어낸 작은 공시 ZIP을 만드는 도우미. 실제 공시의 값이나 이름은 쓰지 않는다."""

from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path
from typing import Any

DART_ID = "20990320000045"
DART_COMPANY = "00999999"
SEC_ID = "0009999999-99-000106"
SEC_COMPANY = "0009999999"

US_GAAP = "http://fasb.org/us-gaap/2023"
DEI = "http://xbrl.sec.gov/dei/2023"
ECD = "http://xbrl.sec.gov/ecd/2023"
ACME = "http://www.example.com/20991231"
IFRS = "http://xbrl.ifrs.org/taxonomy/2023-03-23/ifrs-full"
DART = "http://dart.fss.or.kr/taxonomy/2023/dart"
DART_GCD = "http://dart.fss.or.kr/taxonomy/2023/dart-gcd"
#: 옛 한국 공시가 쓰는 IFRS 계정 체계의 주소.
OLD_IFRS = "http://xbrl.iasb.org/taxonomy/2010-04-30/ifrs"
ENTITY = f"http://dart.fss.or.kr/xbrl/entity{DART_COMPANY}"

STANDARD_ROLE = "http://www.xbrl.org/2003/role/label"

SEC_NAMESPACES = {
    "us-gaap": US_GAAP,
    "dei": DEI,
    "ecd": ECD,
    "acme": ACME,
    "srt": "http://fasb.org/srt/2023",
}
DART_NAMESPACES = {
    "ifrs-full": IFRS,
    "dart": DART,
    "dart-gcd": DART_GCD,
    f"entity{DART_COMPANY}": ENTITY,
}


def instance(body: str, namespaces: dict[str, str], *, attributes: str = "") -> str:
    """값 파일 하나. `body`에는 기간, 단위, 값을 적는다."""
    declared = "".join(f' xmlns:{prefix}="{uri}"' for prefix, uri in namespaces.items())
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance"'
        ' xmlns:link="http://www.xbrl.org/2003/linkbase"'
        ' xmlns:xlink="http://www.w3.org/1999/xlink"'
        ' xmlns:xbrldi="http://xbrl.org/2006/xbrldi"'
        ' xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'
        f' xmlns:iso4217="http://www.xbrl.org/2003/iso4217"{declared}{attributes}>'
        '<link:schemaRef xlink:type="simple" xlink:href="http://schema.example.com/acme.xsd"/>'
        f"{body}</xbrli:xbrl>"
    )


def inline(
    body: str,
    resources: str = "",
    *,
    schema_name: str = "acme-20991231.xsd",
    attributes: str = "",
) -> str:
    """값이 섞인 본문(iXBRL) 하나. `resources`에는 기간과 단위를 적는다."""
    declared = "".join(f' xmlns:{prefix}="{uri}"' for prefix, uri in SEC_NAMESPACES.items())
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml"'
        ' xmlns:ix="http://www.xbrl.org/2013/inlineXBRL"'
        ' xmlns:ixt="http://www.xbrl.org/inlineXBRL/transformation/2020-02-12"'
        ' xmlns:ixt-sec="http://www.sec.gov/inlineXBRL/transformation/2015-08-31"'
        ' xmlns:xbrli="http://www.xbrl.org/2003/instance"'
        ' xmlns:link="http://www.xbrl.org/2003/linkbase"'
        ' xmlns:xlink="http://www.w3.org/1999/xlink"'
        ' xmlns:xbrldi="http://xbrl.org/2006/xbrldi"'
        ' xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'
        f' xmlns:iso4217="http://www.xbrl.org/2003/iso4217"{declared}{attributes}>'
        '<head><title>Report</title></head><body><div style="display:none"><ix:header>'
        f'<ix:references><link:schemaRef xlink:type="simple" xlink:href="{schema_name}"/>'
        f"</ix:references><ix:resources>{resources}</ix:resources></ix:header></div>"
        f"{body}</body></html>"
    )


def context(
    identifier: str,
    period: str,
    *,
    entity: str = SEC_COMPANY,
    members: str = "",
    container: str = "segment",
) -> str:
    """기간 하나. `period`는 한 시점이면 `2099-12-31`, 기간이면 `2099-01-01/2099-12-31`."""
    start, _, end = period.rpartition("/")
    if start:
        when = f"<xbrli:startDate>{start}</xbrli:startDate><xbrli:endDate>{end}</xbrli:endDate>"
    else:
        when = f"<xbrli:instant>{end}</xbrli:instant>"
    segment = f"<xbrli:segment>{members}</xbrli:segment>" if container == "segment" else ""
    scenario = f"<xbrli:scenario>{members}</xbrli:scenario>" if container == "scenario" else ""
    if not members:
        segment = scenario = ""
    return (
        f'<xbrli:context id="{identifier}"><xbrli:entity>'
        f'<xbrli:identifier scheme="http://www.example.com/id">{entity}</xbrli:identifier>'
        f"{segment}</xbrli:entity><xbrli:period>{when}</xbrli:period>{scenario}</xbrli:context>"
    )


def member(axis: str, value: str) -> str:
    return f'<xbrldi:explicitMember dimension="{axis}">{value}</xbrldi:explicitMember>'


def typed_member(axis: str, value: str) -> str:
    return (
        f'<xbrldi:typedMember dimension="{axis}"><acme:key>{value}</acme:key></xbrldi:typedMember>'
    )


def unit(identifier: str, measure: str, per: str | None = None) -> str:
    if per is None:
        body = f"<xbrli:measure>{measure}</xbrli:measure>"
    else:
        body = (
            f"<xbrli:divide><xbrli:unitNumerator><xbrli:measure>{measure}</xbrli:measure>"
            f"</xbrli:unitNumerator><xbrli:unitDenominator><xbrli:measure>{per}</xbrli:measure>"
            "</xbrli:unitDenominator></xbrli:divide>"
        )
    return f'<xbrli:unit id="{identifier}">{body}</xbrli:unit>'


def labels(
    *entries: tuple[str, str, str, str], href: str = "http://schema.example.com/x.xsd"
) -> str:
    """이름 파일. 한 줄은 (계정 아이디, 언어, 역할, 이름)이다. 잇는 선을 이름보다 먼저 적는다."""
    arcs, locators, resources = [], [], []
    for index, (element_id, language, role, text) in enumerate(entries):
        locators.append(
            f'<link:loc xlink:type="locator" xlink:href="{href}#{element_id}"'
            f' xlink:label="loc{index}"/>'
        )
        arcs.append(
            '<link:labelArc xlink:type="arc"'
            ' xlink:arcrole="http://www.xbrl.org/2003/arcrole/concept-label"'
            f' xlink:from="loc{index}" xlink:to="lab{index}"/>'
        )
        resources.append(
            f'<link:label xlink:type="resource" xlink:label="lab{index}" xlink:role="{role}"'
            f' xml:lang="{language}">{text}</link:label>'
        )
    return (
        '<link:linkbase xmlns:link="http://www.xbrl.org/2003/linkbase"'
        ' xmlns:xlink="http://www.w3.org/1999/xlink">'
        '<link:labelLink xlink:type="extended">'
        f"{''.join(arcs)}{''.join(locators)}{''.join(resources)}</link:labelLink></link:linkbase>"
    )


def schema(target: str, elements: dict[str, str], *, embedded: str = "") -> str:
    """회사 스키마. `elements`는 {이름: 아이디}이고, `embedded`에는 이름 파일의 내용을 넣는다."""
    declared = "".join(
        f'<xsd:element name="{name}" id="{element_id}" abstract="false"/>'
        for name, element_id in elements.items()
    )
    note = (
        f"<xsd:annotation><xsd:appinfo>{embedded}</xsd:appinfo></xsd:annotation>"
        if embedded
        else ""
    )
    return (
        f'<xsd:schema xmlns:xsd="http://www.w3.org/2001/XMLSchema" targetNamespace="{target}">'
        f'<xsd:import namespace="{US_GAAP}" schemaLocation="http://schema.example.com/g.xsd"/>'
        f"{note}{declared}</xsd:schema>"
    )


def write_zip(path: Path, members: dict[str, str | bytes]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in members.items():
            archive.writestr(name, content)
    return path


def write_sidecar(zip_path: Path, **changes: Any) -> Path:
    """ZIP 옆에 설명 JSON을 쓴다. 값이 `...`인 칸은 뺀다."""
    raw = zip_path.read_bytes()
    korean = zip_path.stem.isdigit()
    data: dict[str, Any] = {
        "format": 1,
        "source": "opendart" if korean else "sec",
        "filing_id": zip_path.stem,
        "company_id": DART_COMPANY if korean else SEC_COMPANY,
        "company_name": "가나다전자" if korean else "Acme Example Corp.",
        "report": "사업보고서" if korean else "10-K",
        "amended": False,
        "period_end": "2099-12-31",
        "filed_at": "2099-03-20",
        "received_at": "2099-03-21T08:05:00Z",
        "source_urls": ["https://filings.example.com/a"],
        "zip_bytes": len(raw),
        "zip_sha256": hashlib.sha256(raw).hexdigest(),
    }
    data.update(changes)
    kept = {key: value for key, value in data.items() if value is not ...}
    path = zip_path.with_suffix(".json")
    path.write_text(json.dumps(kept, ensure_ascii=False), encoding="utf-8")
    return path


def sec_zip(folder: Path, body: str, *, name: str = SEC_ID, **extra: str | bytes) -> Path:
    """미국 공시. `body`가 값 파일의 내용이고, `extra`는 {확장자를 뺀 이름: 내용}이다."""
    members: dict[str, str | bytes] = {"acme-20991231_htm.xml": instance(body, SEC_NAMESPACES)}
    members.update({f"acme-20991231{key}": value for key, value in _with_suffix(extra).items()})
    return write_zip(folder / f"{name}.zip", members)


def dart_zip(folder: Path, body: str, *, name: str = DART_ID, **extra: str | bytes) -> Path:
    """한국 공시."""
    stem = f"entity{DART_COMPANY}_2099-12-31"
    members: dict[str, str | bytes] = {f"{stem}.xbrl": instance(body, DART_NAMESPACES)}
    members.update({f"{stem}{key}": value for key, value in _with_suffix(extra).items()})
    return write_zip(folder / f"{name}.zip", members)


def dart_document_info(
    *,
    title: str = "사업보고서",
    period_end: str = "2099-12-31",
    last_period_end: str = "2098-12-31",
) -> str:
    """한국 공시의 문서 정보. 이번 기보다 지난 기를, 한국어보다 영어를 먼저 적는다."""
    year = "2099-01-01/2099-12-31"
    this_report = "PeriodCoveredbytheReportofCurrentFiscalYearorQuarterorHalfYearMember"
    axis = "dart-gcd:PeriodAxis"
    return (
        context("info", year, entity=DART_COMPANY)
        + context(
            "last",
            year,
            entity=DART_COMPANY,
            members=member(axis, "dart-gcd:PeriodCoveredbyLastFiscalYearMember"),
        )
        + context(
            "this", year, entity=DART_COMPANY, members=member(axis, f"dart-gcd:{this_report}")
        )
        + _document_fact("EntityRegistrantName", "info", "GND Electronics", "en")
        + _document_fact("EntityRegistrantName", "info", "가나다전자", "ko")
        + _document_fact("AuthorName", "info", "나담당", "ko")
        + _document_fact("DocumentPeriodEndDate", "last", last_period_end)
        + _document_fact("DocumentPeriodEndDate", "this", period_end)
        + _document_fact("DocumentTitle", "this", "Annual Report", "en")
        + _document_fact("DocumentTitle", "this", title, "ko")
        + _document_fact("Amendment", "this", "false")
    )


def _document_fact(name: str, context_id: str, value: str, language: str | None = None) -> str:
    lang = f' xml:lang="{language}"' if language is not None else ""
    return f'<dart-gcd:{name} contextRef="{context_id}"{lang}>{value}</dart-gcd:{name}>'


def _with_suffix(extra: dict[str, str | bytes]) -> dict[str, str | bytes]:
    suffixes = {
        "lab": "_lab.xml",
        "lab_ko": "_lab-ko.xml",
        "lab_en": "_lab-en.xml",
        "pre": "_pre.xml",
        "xsd": ".xsd",
    }
    return {suffixes[key]: value for key, value in extra.items()}
