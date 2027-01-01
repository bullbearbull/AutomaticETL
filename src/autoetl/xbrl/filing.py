"""공시 ZIP 하나를 열어 공시 정보와 값의 목록으로 바꾼다."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Iterator
from datetime import date
from decimal import Decimal, localcontext
from itertools import chain, count
from pathlib import Path
from typing import NamedTuple, cast

from autoetl.xbrl.archive import (
    FilingArchive,
    Sidecar,
    filing_key_from_name,
    open_archive,
    parse_date,
    read_sidecar,
    unnamed_message,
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
    is_dart_document_info,
    is_document_info,
    item_id,
    taxonomy_of,
)
from autoetl.xbrl.xml_stream import QName, read_xml

#: 이름만 보고 건너뛰는 파일. 계산, 정의, 표시 순서, 참고 문헌이라 값도 계정 이름도 없다.
_SKIPPED_SUFFIXES = ("_cal.xml", "_def.xml", "_pre.xml", "_ref.xml")
_LANGUAGES: dict[FilingSource, tuple[str, ...]] = {"opendart": ("ko", "en"), "sec": ("en",)}
#: `taxonomy` 칸에 적을 계정 체계. 재무제표의 계정이 들어 있는 것만 적는다.
#: `ifrs`는 `ifrs-full`의 옛 이름이다.
_MAIN_TAXONOMIES = frozenset({"us-gaap", "ifrs-full", "ifrs"})

_NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d{1,4})?", re.ASCII | re.IGNORECASE)
#: 풀어 쓴 자릿수가 이보다 긴 숫자는 글자로 둔다.
_MAX_DIGITS = 1_000
_DECIMALS = re.compile(r"-?\d{1,3}", re.ASCII)

_DART_COMPANY = re.compile(r"entity(\d{8})", re.ASCII | re.IGNORECASE)
#: `entity<고유번호>_<기간의 마지막 날>.xbrl`. 옛 공시의 `<고유번호>_<날짜>.xbrl`은 회사의 계정
#: 체계를 만든 날이라 보고서의 기간이 아니다.
_DART_PERIOD = re.compile(r"entity\d{8}_(\d{4}-\d{2}-\d{2})\.xbrl$", re.ASCII | re.IGNORECASE)
_DART_REPORT = re.compile(r"(?:사업|반기|분기)보고서")
#: 문서 정보는 이번 기와 지난 기의 것이 함께 적혀 있다. 이번 보고서의 것에 붙은 나눔.
_DART_THIS_REPORT = (
    "PeriodAxis",
    "PeriodCoveredbytheReportofCurrentFiscalYearorQuarterorHalfYearMember",
)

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
        raise FilingError(unnamed_message(path))
    sidecar = read_sidecar(path, key)
    names = Names(_LANGUAGES[key.source])
    with open_archive(path, sidecar) as archive:
        instances = _read_members(archive, names)
        contents = _Contents(
            instances,
            [member.filename for member in archive.members],
            size=archive.size,
            sha256=archive.sha256,
        )
    if not instances:
        raise FilingError(_missing_instance_message(path.name, contents.members))
    info = _filing_info(key, sidecar, contents)
    builder = _FactBuilder(path.name, key.source, names, _main_entity(instances, key.source))
    builder.reserve_standard_prefixes(instances)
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


def _entity_id(entity: str, source: FilingSource) -> str:
    """회사 번호의 앞자리 0을 채워 같은 회사를 같은 번호로 본다."""
    width = 10 if source == "sec" else 8
    if re.fullmatch(r"\d+", entity, re.ASCII) and len(entity) <= width:
        return entity.zfill(width)
    return entity


def _main_entity(instances: list[Instance], source: FilingSource) -> str:
    """값이 가장 많은 회사의 번호. 적혀 있지 않으면 빈 글자."""
    counts = Counter(
        _entity_id(context.entity, source)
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


class _Contents(NamedTuple):
    """ZIP 하나에서 읽은 것."""

    instances: list[Instance]
    #: 든 파일의 이름.
    members: list[str]
    size: int
    sha256: str


def _filing_info(key: FilingKey, sidecar: Sidecar | None, contents: _Contents) -> FilingInfo:
    if sidecar is not None:
        return FilingInfo(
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
            zip_bytes=contents.size,
            zip_sha256=contents.sha256,
            taxonomy=_main_taxonomy(contents.instances),
            format=sidecar.format,
        )
    return _sec_info(key, contents) if key.source == "sec" else _dart_info(key, contents)


def _sec_info(key: FilingKey, contents: _Contents) -> FilingInfo:
    """손으로 둔 미국 공시의 정보를 표지 값에서 읽는다."""
    cover = _sec_cover(contents.instances)
    entity = _main_entity(contents.instances, key.source)
    form = cover.get("DocumentType")
    amended: bool | None = None
    if form is not None:
        amended = cover.get("AmendmentFlag", "").lower() in {"true", "1"}
        if form.upper().endswith("/A"):
            amended = True
            form = form[:-2].rstrip() or None
    return FilingInfo(
        source=key.source,
        filing_id=key.filing_id,
        company_id=entity.zfill(10) if re.fullmatch(r"\d{1,10}", entity, re.ASCII) else None,
        company_name=cover.get("EntityRegistrantName"),
        report=form,
        amended=amended,
        period_end=parse_date(cover.get("DocumentPeriodEndDate", "")),
        zip_bytes=contents.size,
        zip_sha256=contents.sha256,
        taxonomy=_main_taxonomy(contents.instances),
    )


def _cover_facts(instances: list[Instance]) -> Iterator[tuple[RawFact, Context]]:
    """글자가 적혀 있고 어느 기간의 것인지 아는 값."""
    for instance in instances:
        for fact in instance.facts:
            context = instance.contexts.get(fact.context)
            if fact.text and not fact.nil and context is not None:
                yield fact, context


def _sec_cover(instances: list[Instance]) -> dict[str, str]:
    """표지 값 가운데 공시 표에 쓸 것만 고른다. 담당자와 연락처는 읽지 않는다."""
    wanted = {"EntityRegistrantName", "DocumentType", "AmendmentFlag", "DocumentPeriodEndDate"}
    cover: dict[str, str] = {}
    for fact, context in _cover_facts(instances):
        taxonomy = taxonomy_of(fact.name.namespace)
        if taxonomy is None or taxonomy[0] != "dei" or fact.name.local not in wanted:
            continue
        if not context.dimensions:
            cover.setdefault(fact.name.local, " ".join(fact.text.split()))
    return cover


def _dart_info(key: FilingKey, contents: _Contents) -> FilingInfo:
    """손으로 둔 한국 공시의 정보. 접수번호, 문서 정보, 값 파일의 이름에서 읽는다.

    `amended`는 채우지 않는다. 문서 정보의 `Amendment`가 `false`인 정정공시가 있다.
    """
    cover = _dart_cover(contents.instances)
    entity = _main_entity(contents.instances, key.source)
    company_id = entity if re.fullmatch(r"\d{8}", entity, re.ASCII) else None
    report = _DART_REPORT.search("".join(cover.get("DocumentTitle", "").split()))
    period = parse_date(cover.get("DocumentPeriodEndDate", ""))
    filed = key.filing_id
    return FilingInfo(
        source=key.source,
        filing_id=filed,
        company_id=company_id or _first_group(_DART_COMPANY, contents.members),
        company_name=cover.get("EntityRegistrantName"),
        report=report[0] if report is not None else None,
        period_end=period or parse_date(_first_group(_DART_PERIOD, contents.members) or ""),
        filed_at=parse_date(f"{filed[:4]}-{filed[4:6]}-{filed[6:8]}"),
        zip_bytes=contents.size,
        zip_sha256=contents.sha256,
        taxonomy=_main_taxonomy(contents.instances),
    )


def _dart_cover(instances: list[Instance]) -> dict[str, str]:
    """문서 정보 가운데 공시 표에 쓸 것만 고른다. 담당자와 연락처는 읽지 않는다.

    한국어와 영어로 함께 적혀 있으면 한국어를 쓴다.
    """
    wanted = {"EntityRegistrantName", "DocumentTitle", "DocumentPeriodEndDate"}
    korean: dict[str, str] = {}
    english: dict[str, str] = {}
    for fact, context in _cover_facts(instances):
        if fact.name.local not in wanted or not is_dart_document_info(fact.name):
            continue
        if _is_this_report(context):
            cover = english if (fact.lang or "").strip().lower().startswith("en") else korean
            cover.setdefault(fact.name.local, " ".join(fact.text.split()))
    return english | korean


def _is_this_report(context: Context) -> bool:
    """지난 기가 아니라 이번 보고서에 대한 문서 정보인가."""
    return all(
        isinstance(dimension.member, QName)
        and (dimension.axis.local, dimension.member.local) == _DART_THIS_REPORT
        for dimension in context.dimensions
    )


def _first_group(pattern: re.Pattern[str], names: Iterable[str]) -> str | None:
    """이름들에서 처음 찾은 묶음."""
    return next((match.group(1) for name in names if (match := pattern.search(name))), None)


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


def _used_names(instance: Instance) -> list[QName]:
    """값과 나눔에 쓰인 이름."""
    names = [fact.name for fact in instance.facts]
    for context in instance.contexts.values():
        for dimension in context.dimensions:
            names.append(dimension.axis)
            if isinstance(dimension.member, QName):
                names.append(dimension.member)
    return names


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
        #: 회사가 만든 단위의 이름 공간에 붙인 접두어.
        self._unit_prefixes: dict[str, str] = {}
        #: 표준 계정이 이미 쓰는 접두어. 회사 계정에 다시 붙이지 않는다.
        self._reserved_prefixes: set[str] = set()
        self._facts: dict[FactKey, list[FilingFact]] = {}

    def reserve_standard_prefixes(self, instances: list[Instance]) -> None:
        """표준 계정과 나눔이 쓰는 접두어를 먼저 모아 둔다."""
        for instance in instances:
            for name in _used_names(instance):
                if account_origin(name, self._names.company_namespaces) == "standard":
                    taxonomy = taxonomy_of(name.namespace)
                    self._reserved_prefixes.add(
                        taxonomy[0] if taxonomy is not None else name.prefix
                    )

    def add(self, instance: Instance) -> None:
        places = {
            identifier: self._place(context) for identifier, context in instance.contexts.items()
        }
        units = {
            identifier: unit.label(self._measure_id) for identifier, unit in instance.units.items()
        }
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
        entity = _entity_id(context.entity, self._source)
        if entity and entity != self._entity:
            # 한 파일에 다른 회사의 값이 함께 있다. 이 공시 회사의 값과 섞이지 않게 적어 둔다.
            parts.append(f"{_ENTITY_AXIS}={escape_member(entity)}")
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
            taken = set(self._company_prefixes.values()) | self._reserved_prefixes
            base = name.prefix or "company"
            candidates = chain([base], (f"{base}-{index}" for index in count(2)))
            prefix = next(candidate for candidate in candidates if candidate not in taken)
            self._company_prefixes[name.namespace] = prefix
        return item_id(name._replace(prefix=prefix))

    def _measure_id(self, name: QName) -> str:
        """회사가 만든 단위. 계정처럼 이름 공간마다 접두어를 하나로 맞춘다."""
        prefix = self._unit_prefixes.get(name.namespace)
        if prefix is None:
            taken = set(self._unit_prefixes.values())
            # 접두어 없이(기본 이름 공간) 먼저 적힌 단위는 이름만 적는다.
            stem = name.prefix or "unit"
            candidates = chain([name.prefix], (f"{stem}-{index}" for index in count(2)))
            prefix = next(candidate for candidate in candidates if candidate not in taken)
            self._unit_prefixes[name.namespace] = prefix
        return f"{prefix}:{name.local}" if prefix else name.local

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
            lang=(raw.lang.strip() or None) if raw.unit is None and raw.lang else None,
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
            fact.lang.casefold() if fact.lang else None,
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
