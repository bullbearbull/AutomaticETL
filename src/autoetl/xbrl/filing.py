"""공시 ZIP 하나를 열어 공시 정보와 값의 목록으로 바꾼다."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import replace
from datetime import date
from decimal import Decimal, localcontext
from itertools import chain, count
from pathlib import Path
from typing import cast

from autoetl.xbrl.archive import (
    FilingArchive,
    Sidecar,
    filing_key_from_name,
    open_archive,
    parse_date,
    read_sidecar,
)
from autoetl.xbrl.instance import Context, Dimension, Instance, InstanceHandler, RawFact
from autoetl.xbrl.linkbase import Names, NamesHandler
from autoetl.xbrl.models import (
    Consolidation,
    FilingCounts,
    FilingError,
    FilingFact,
    FilingInfo,
    FilingKey,
    FilingSource,
    OpenedFiling,
)
from autoetl.xbrl.names import (
    account_origin,
    consolidation_of,
    escape_member,
    is_document_info,
    item_id,
    taxonomy_of,
)
from autoetl.xbrl.xml_stream import QName, read_xml

#: 이름만 보고 건너뛰는 파일. 계산, 정의, 표시 순서, 참고 문헌이라 값도 계정 이름도 없다.
_SKIPPED_SUFFIXES = ("_cal.xml", "_def.xml", "_pre.xml", "_ref.xml")
_LANGUAGES: dict[FilingSource, tuple[str, ...]] = {"opendart": ("ko", "en"), "sec": ("en",)}
#: `taxonomy` 칸에 적을 계정 체계. 재무제표의 계정이 들어 있는 것만 적는다.
_MAIN_TAXONOMIES = frozenset({"us-gaap", "ifrs-full"})

_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,4})?")
#: 풀어 쓴 자릿수가 이보다 긴 숫자는 글자로 둔다.
_MAX_DIGITS = 1_000
_DECIMALS = re.compile(r"-?[0-9]{1,3}")

_DART_COMPANY = re.compile(r"entity([0-9]{8})", re.IGNORECASE)
_DART_PERIOD = re.compile(r"_([0-9]{4}-[0-9]{2}-[0-9]{2})\.xbrl$", re.IGNORECASE)
_AMENDED_FORM = re.compile(r"\s*/A$", re.IGNORECASE)

#: 이 공시의 회사가 아닌 다른 회사의 값에 붙이는 나눔.
_ENTITY_AXIS = "xbrli_identifier"

#: 값 하나를 가르는 칸. 글자 값은 언어까지 본다.
FactKey = tuple[str, date | None, date | None, str | None, str | None, str | None, str | None]

#: 값이 놓인 자리: 기간, 연결과 별도, 그 밖의 나눔.
Place = tuple[Context, Consolidation | None, str | None]


def open_filing(path: Path) -> OpenedFiling:
    """공시 ZIP 하나를 연다. 인터넷에 연결하지 않고, 파일을 디스크에 풀지 않는다.

    Args:
        path: 이름이 접수번호인 ZIP 파일. 옆에 같은 이름의 JSON이 있으면 함께 읽는다.

    Raises:
        FilingError: 열 수 없을 때. 메시지에 까닭이 있다.
    """
    key = filing_key_from_name(path)
    if key is None:
        raise FilingError(
            f"{path.name}은 이름이 접수번호가 아니라 어느 공시인지 알 수 없습니다. "
            "이름을 접수번호로 바꿔 주세요. 예: 20260320000045.zip, 0000320193-23-000106.zip"
        )
    sidecar = read_sidecar(path, key)
    names = Names(_LANGUAGES[key.source])
    with open_archive(path, sidecar) as archive:
        instances = _read_members(archive, names)
        members = [member.filename for member in archive.members]
        size, sha256 = archive.size, archive.sha256
    if not instances:
        raise FilingError(_missing_instance_message(path.name, members))
    info = _filing_info(key, sidecar, instances, members, size=size, sha256=sha256)
    builder = _FactBuilder(path.name, key.source, names, _main_entity(instances))
    for instance in instances:
        builder.add(instance)
    return OpenedFiling(info, builder.facts(), builder.counts)


def _read_members(archive: FilingArchive, names: Names) -> list[Instance]:
    """ZIP에 든 값 파일을 모두 읽고, 계정 이름을 `names`에 모은다."""
    instances: list[Instance] = []
    for member in archive.members:
        filename = member.filename.rpartition("/")[2]
        lowered = filename.lower()
        if filename.startswith((".", "~$")) or "__MACOSX/" in member.filename:
            continue
        if lowered.endswith(_SKIPPED_SUFFIXES):
            continue
        label = f"{archive.name}의 {filename}"
        if lowered.endswith((".xbrl", ".xml")):
            handler = InstanceHandler(label)
            read_xml(archive.chunks(member), handler, name=label)
            if handler.is_instance:
                instances.append(handler.result())
                continue
        if lowered.endswith((".xsd", ".xml")):
            read_xml(archive.chunks(member), NamesHandler(names), name=label)
    return instances


def _main_entity(instances: list[Instance]) -> str:
    """값이 가장 많은 회사의 번호. 적혀 있지 않으면 빈 글자."""
    counts = Counter(
        context.entity
        for instance in instances
        for fact in instance.facts
        if (context := instance.contexts.get(fact.context)) is not None and context.entity
    )
    return min(counts, key=lambda entity: (-counts[entity], entity)) if counts else ""


def _missing_instance_message(name: str, members: Iterable[str]) -> str:
    if any(member.lower().endswith((".htm", ".html")) for member in members):
        return (
            f"{name}에는 값이 섞인 본문(HTML)만 있고 값을 뽑아 둔 파일이 없습니다. "
            "공시 폴더에서 이름이 _htm.xml로 끝나는 파일을 받아 함께 넣어 주세요."
        )
    return f"{name}에 XBRL 값 파일이 없습니다."


# 공시 정보 --------------------------------------------------------------------


def _filing_info(
    key: FilingKey,
    sidecar: Sidecar | None,
    instances: list[Instance],
    members: list[str],
    *,
    size: int,
    sha256: str,
) -> FilingInfo:
    if sidecar is not None:
        info = FilingInfo(
            source=key.source,
            filing_id=key.filing_id,
            company_id=sidecar.company_id,
            company_name=sidecar.company_name,
            report=sidecar.report,
            amended=sidecar.amended,
            period_end=sidecar.period_end,
            filed_at=sidecar.filed_at,
            received_at=sidecar.received_at,
            source_urls=sidecar.source_urls,
            zip_bytes=size,
            zip_sha256=sha256,
            taxonomy=None,
        )
    elif key.source == "sec":
        info = _sec_info(key, instances, size=size, sha256=sha256)
    else:
        info = _dart_info(key, instances, members, size=size, sha256=sha256)
    return replace(info, taxonomy=_main_taxonomy(instances))


def _unknown_info(key: FilingKey, *, size: int, sha256: str) -> FilingInfo:
    return FilingInfo(
        source=key.source,
        filing_id=key.filing_id,
        company_id=None,
        company_name=None,
        report=None,
        amended=None,
        period_end=None,
        filed_at=None,
        received_at=None,
        source_urls=(),
        zip_bytes=size,
        zip_sha256=sha256,
        taxonomy=None,
    )


def _sec_info(key: FilingKey, instances: list[Instance], *, size: int, sha256: str) -> FilingInfo:
    """손으로 둔 미국 공시의 정보를 표지 값에서 읽는다."""
    cover = _sec_cover(instances)
    entity = _main_entity(instances)
    company_id = entity.zfill(10) if re.fullmatch(r"[0-9]{1,10}", entity) else None
    form = cover.get("DocumentType")
    amended: bool | None = None
    if form is not None:
        flagged = cover.get("AmendmentFlag", "").lower() in {"true", "1"}
        amended = flagged or _AMENDED_FORM.search(form) is not None
        form = _AMENDED_FORM.sub("", form) or None
    return replace(
        _unknown_info(key, size=size, sha256=sha256),
        company_id=company_id,
        company_name=cover.get("EntityRegistrantName"),
        report=form,
        amended=amended,
        period_end=parse_date(cover.get("DocumentPeriodEndDate", "")),
    )


def _sec_cover(instances: list[Instance]) -> dict[str, str]:
    """표지 값 가운데 공시 표에 쓸 것만 고른다. 담당자와 연락처는 읽지 않는다."""
    wanted = {"EntityRegistrantName", "DocumentType", "AmendmentFlag", "DocumentPeriodEndDate"}
    cover: dict[str, str] = {}
    for instance in instances:
        for fact in instance.facts:
            taxonomy = taxonomy_of(fact.name.namespace)
            if taxonomy is None or taxonomy[0] != "dei" or fact.name.local not in wanted:
                continue
            context = instance.contexts.get(fact.context)
            if fact.nil or not fact.text or context is None or context.dimensions:
                continue
            cover.setdefault(fact.name.local, " ".join(fact.text.split()))
    return cover


def _dart_info(
    key: FilingKey, instances: list[Instance], members: list[str], *, size: int, sha256: str
) -> FilingInfo:
    """손으로 둔 한국 공시의 정보. 접수번호와 값 파일의 이름에서 알 수 있는 것만 채운다."""
    entity = _main_entity(instances)
    found = next((match for name in members if (match := _DART_COMPANY.search(name))), None)
    company_id = entity if re.fullmatch(r"[0-9]{8}", entity) else None
    if company_id is None and found is not None:
        company_id = found.group(1)
    period = next((match for name in members if (match := _DART_PERIOD.search(name))), None)
    filed = key.filing_id
    return replace(
        _unknown_info(key, size=size, sha256=sha256),
        company_id=company_id,
        period_end=parse_date(period.group(1)) if period is not None else None,
        filed_at=parse_date(f"{filed[:4]}-{filed[4:6]}-{filed[6:8]}"),
    )


def _main_taxonomy(instances: list[Instance]) -> str | None:
    """값에 가장 많이 쓴 재무 계정 체계의 판. 표지 값만 있으면 파일이 선언한 것을 적는다."""
    counts: Counter[tuple[str, str]] = Counter()
    for instance in instances:
        for fact in instance.facts:
            taxonomy = taxonomy_of(fact.name.namespace)
            if taxonomy is not None and taxonomy[0] in _MAIN_TAXONOMIES:
                counts[taxonomy] += 1
    if not counts:
        declared = {uri for instance in instances for uri in instance.declared_namespaces}
        known = {taxonomy for uri in declared if (taxonomy := taxonomy_of(uri)) is not None}
        counts.update(taxonomy for taxonomy in known if taxonomy[0] in _MAIN_TAXONOMIES)
    if not counts:
        return None
    name, version = min(counts, key=lambda taxonomy: (-counts[taxonomy], taxonomy))
    return f"{name}/{version}"


# 값 ---------------------------------------------------------------------------


class _FactBuilder:
    """값 파일에 적힌 값을 표의 줄로 바꾸고, 겹친 값을 정리한다."""

    def __init__(self, name: str, source: FilingSource, names: Names, entity: str) -> None:
        self.counts = FilingCounts()
        self._name = name
        self._source = source
        self._names = names
        self._entity = entity
        #: 회사가 만든 이름 공간에 붙인 접두어. 공시 안에서 하나씩만 쓴다.
        self._company_prefixes: dict[str, str] = {}
        self._facts: dict[FactKey, list[FilingFact]] = {}

    def add(self, instance: Instance) -> None:
        places = {
            identifier: self._place(context) for identifier, context in instance.contexts.items()
        }
        units = {identifier: unit.label() for identifier, unit in instance.units.items()}
        for raw in instance.facts:
            if is_document_info(raw.name, numeric=raw.unit is not None):
                self.counts.document_info += 1
            elif raw.nested:
                self.counts.unreadable += 1
            elif raw.nil or not raw.text:
                self.counts.empty += 1
            else:
                self._add_fact(raw, places, units)

    def facts(self) -> tuple[FilingFact, ...]:
        """모은 값. 서로 다른 값이 적힌 칸을 센다."""
        for group in self._facts.values():
            if len(group) > 1:
                if _differ_only_by_rounding(group):
                    self.counts.rounded += 1
                else:
                    self.counts.conflicting += 1
        return tuple(fact for group in self._facts.values() for fact in group)

    def _place(self, context: Context) -> Place:
        """기간의 나눔을 연결·별도와 나머지로 가른다."""
        consolidation: Consolidation | None = None
        rest: list[Dimension] = []
        for dimension in context.dimensions:
            found = None
            if self._source == "opendart" and isinstance(dimension.member, QName):
                found = consolidation_of(dimension.axis, dimension.member)
            if found is None:
                rest.append(dimension)
            else:
                consolidation = found
        parts = [self._dimension_text(dimension) for dimension in rest]
        if context.entity and context.entity != self._entity:
            # 한 파일에 다른 회사의 값이 함께 있다. 이 공시 회사의 값과 섞이지 않게 적어 둔다.
            parts.append(f"{_ENTITY_AXIS}={escape_member(context.entity)}")
        return context, consolidation, "|".join(sorted(parts)) or None

    def _dimension_text(self, dimension: Dimension) -> str:
        if isinstance(dimension.member, QName):
            member = self._item_id(dimension.member)
        else:
            member = escape_member(dimension.member)
        return f"{self._item_id(dimension.axis)}={member}"

    def _item_id(self, name: QName) -> str:
        """계정이나 나눔의 ID. 회사가 만든 이름은 이름 공간마다 접두어를 하나로 맞춘다.

        접두어는 파일마다 다르게 붙일 수 있어, 그대로 쓰면 서로 다른 계정이 같은 ID가 되거나
        같은 계정이 다른 ID가 된다.
        """
        origin = account_origin(name, self._names.company_namespaces)
        if not name.namespace or origin == "standard":
            return item_id(name)
        prefix = self._company_prefixes.get(name.namespace)
        if prefix is None:
            taken = set(self._company_prefixes.values())
            candidates = chain([name.prefix], (f"{name.prefix}-{index}" for index in count(2)))
            prefix = next(candidate for candidate in candidates if candidate not in taken)
            self._company_prefixes[name.namespace] = prefix
        return item_id(name._replace(prefix=prefix))

    def _add_fact(
        self,
        raw: RawFact,
        places: dict[str, Place],
        units: dict[str, str],
    ) -> None:
        place = places.get(raw.context)
        if place is None or (raw.unit is not None and raw.unit not in units):
            raise FilingError(f"{self._name}에 기간이나 단위를 찾을 수 없는 값이 있습니다.")
        context, consolidation, dimensions = place
        number = _parse_number(raw.text) if raw.unit is not None else None
        if raw.unit is not None and number is None:
            self.counts.number_as_text += 1
        account_id = self._item_id(raw.name)
        element_id = self._names.element_ids.get((raw.name.namespace, raw.name.local), "")
        fact = FilingFact(
            account_id=account_id,
            account_name=self._names.label_of(
                element_id, account_id, f"{raw.name.prefix}_{raw.name.local}"
            ),
            account_origin=account_origin(raw.name, self._names.company_namespaces),
            period_start=context.period_start,
            period_end=context.period_end,
            consolidation=consolidation,
            dimensions=dimensions,
            unit=units[raw.unit] if raw.unit is not None else None,
            value_number=number,
            value_text=raw.text if number is None else None,
            lang=raw.lang if raw.unit is None else None,
            decimals=raw.decimals,
        )
        self._merge(fact)

    def _merge(self, fact: FilingFact) -> None:
        """같은 칸에 같은 값이 있으면 합치고, 다른 값이면 함께 남긴다."""
        key: FactKey = (
            fact.account_id,
            fact.period_start,
            fact.period_end,
            fact.consolidation,
            fact.dimensions,
            fact.unit,
            fact.lang,
        )
        group = self._facts.setdefault(key, [])
        for index, known in enumerate(group):
            if (known.value_number, known.value_text) == (fact.value_number, fact.value_text):
                self.counts.merged += 1
                if _precision(fact) > _precision(known):
                    group[index] = fact
                return
        group.append(fact)


def _parse_number(text: str) -> Decimal | None:
    """숫자를 적힌 그대로 읽는다. 무한대처럼 숫자가 아니거나 지나치게 길면 None."""
    if _NUMBER.fullmatch(text) is None:
        return None
    number = Decimal(text)
    exponent = cast(int, number.as_tuple().exponent)
    if len(number.as_tuple().digits) + abs(exponent) > _MAX_DIGITS:
        return None
    return number


def _precision(fact: FilingFact) -> float:
    """적힌 정확도. 클수록 자세하다."""
    if fact.decimals is None:
        return float("-inf")
    if fact.decimals.upper() == "INF":
        return float("inf")
    return float(fact.decimals) if _DECIMALS.fullmatch(fact.decimals) else float("-inf")


def _differ_only_by_rounding(group: list[FilingFact]) -> bool:
    """값들이 저마다 적힌 정확도로 반올림한 같은 값일 수 있는가."""
    lows: list[Decimal] = []
    highs: list[Decimal] = []
    with localcontext() as context:
        context.prec = 2 * _MAX_DIGITS
        for fact in group:
            if fact.value_number is None:
                return False
            precision = _precision(fact)
            half = Decimal(0)
            if abs(precision) != float("inf"):
                half = Decimal(5).scaleb(-int(precision) - 1)
            lows.append(fact.value_number - half)
            highs.append(fact.value_number + half)
        return max(lows) <= min(highs)
