"""지어낸 한국 공시와 미국 공시를 열어 값과 정보가 맞는지 본다."""

from __future__ import annotations

import socket
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import NoReturn

import pytest

from autoetl.xbrl import FilingError, FilingFact, OpenedFiling, open_filing
from tests import _xbrl_helpers as x


def _facts(filing: OpenedFiling, account_id: str) -> list[FilingFact]:
    return [fact for fact in filing.facts if fact.account_id == account_id]


def _one(filing: OpenedFiling, account_id: str) -> FilingFact:
    found = _facts(filing, account_id)
    assert len(found) == 1
    return found[0]


def _simple_body(facts: str) -> str:
    """2099년 말 시점 `now`, 2099년 한 해 `year`, 달러 `usd`가 있는 값 파일."""
    return (
        x.context("now", "2099-12-31")
        + x.context("year", "2099-01-01/2099-12-31")
        + x.unit("usd", "iso4217:USD")
        + facts
    )


SEC_BODY = (
    # 값을 기간과 단위보다 먼저 적는다. 차례가 정해져 있지 않다.
    '<us-gaap:Assets contextRef="now" unitRef="usd" decimals="-6">352583000000</us-gaap:Assets>'
    + x.context("now", "2099-12-31")
    + x.context("year", "2099-01-01/2099-12-31")
    + x.context(
        "widget",
        "2099-01-01/2099-12-31",
        members=x.member("srt:ProductOrServiceAxis", "acme:WidgetMember")
        + x.member("us-gaap:StatementBusinessSegmentsAxis", "acme:EastMember"),
    )
    + x.unit("usd", "iso4217:USD")
    + x.unit("eps", "iso4217:USD", per="xbrli:shares")
    + x.unit("shares", "xbrli:shares")
    + '<us-gaap:Revenues contextRef="widget" unitRef="usd" decimals="-6">-5</us-gaap:Revenues>'
    '<us-gaap:EarningsPerShareBasic contextRef="year" unitRef="eps" decimals="2">6.16'
    "</us-gaap:EarningsPerShareBasic>"
    '<acme:WidgetsSold contextRef="year" unitRef="shares" decimals="INF">12</acme:WidgetsSold>'
    '<us-gaap:PolicyTextBlock contextRef="year" xml:lang="en-US">&lt;p&gt;Text&lt;/p&gt;'
    "</us-gaap:PolicyTextBlock>"
    '<dei:EntityRegistrantName contextRef="year">Acme Example Corp.</dei:EntityRegistrantName>'
    '<dei:DocumentType contextRef="year">10-K/A</dei:DocumentType>'
    '<dei:AmendmentFlag contextRef="year">true</dei:AmendmentFlag>'
    '<dei:DocumentPeriodEndDate contextRef="year">2099-12-31</dei:DocumentPeriodEndDate>'
    '<dei:CityAreaCode contextRef="year">000</dei:CityAreaCode>'
    '<dei:LocalPhoneNumber contextRef="year">000-0000</dei:LocalPhoneNumber>'
    '<dei:ContactPersonnelName contextRef="year">Casey Example</dei:ContactPersonnelName>'
    '<ecd:TrdArrIndName contextRef="year">Riley Example</ecd:TrdArrIndName>'
)

DART_BODY = (
    x.context(
        "cfs",
        "2099-12-31",
        entity=x.DART_COMPANY,
        container="scenario",
        members=x.member(
            "ifrs-full:ConsolidatedAndSeparateFinancialStatementsAxis",
            "ifrs-full:ConsolidatedMember",
        ),
    )
    + x.context(
        "ofs",
        "2099-12-31",
        entity=x.DART_COMPANY,
        container="scenario",
        members=x.member(
            "ifrs-full:ConsolidatedAndSeparateFinancialStatementsAxis", "ifrs-full:SeparateMember"
        )
        + x.member("ifrs-full:SegmentsAxis", f"entity{x.DART_COMPANY}:EastMember"),
    )
    + x.unit("krw", "iso4217:KRW")
    + '<ifrs-full:Assets contextRef="cfs" unitRef="krw" decimals="0">1000</ifrs-full:Assets>'
    '<ifrs-full:Assets contextRef="ofs" unitRef="krw" decimals="0">700</ifrs-full:Assets>'
    '<dart:OperatingIncomeLoss contextRef="cfs" unitRef="krw" decimals="0">-30'
    "</dart:OperatingIncomeLoss>"
    f'<entity{x.DART_COMPANY}:OwnItem contextRef="cfs" unitRef="krw" decimals="0">9'
    f"</entity{x.DART_COMPANY}:OwnItem>"
    '<ifrs-full:NoteText contextRef="cfs" xml:lang="ko">주석</ifrs-full:NoteText>'
    '<ifrs-full:NoteText contextRef="cfs" xml:lang="en">Note</ifrs-full:NoteText>'
    '<dart-gcd:NameOfWriter contextRef="cfs">나담당</dart-gcd:NameOfWriter>'
    '<dart-gcd:Mail contextRef="cfs">writer@example.com</dart-gcd:Mail>'
    '<dart:TelephoneOfWriter contextRef="cfs">02-000-0000</dart:TelephoneOfWriter>'
)


# 값 -------------------------------------------------------------------------------


def test_us_filing_values_periods_units_and_dimensions(tmp_path: Path) -> None:
    filing = open_filing(x.sec_zip(tmp_path, SEC_BODY))

    assets = _one(filing, "us-gaap_Assets")
    assert assets.value_number == Decimal("352583000000")
    assert assets.value_text is None
    assert (assets.period_start, assets.period_end) == (None, date(2099, 12, 31))
    assert (assets.unit, assets.decimals, assets.dimensions) == ("USD", "-6", None)
    assert (assets.consolidation, assets.account_origin) == (None, "standard")

    revenue = _one(filing, "us-gaap_Revenues")
    assert revenue.value_number == Decimal(-5)
    assert (revenue.period_start, revenue.period_end) == (date(2099, 1, 1), date(2099, 12, 31))
    assert revenue.dimensions == (
        "srt_ProductOrServiceAxis=acme_WidgetMember"
        "|us-gaap_StatementBusinessSegmentsAxis=acme_EastMember"
    )

    per_share = _one(filing, "us-gaap_EarningsPerShareBasic")
    assert (per_share.value_number, per_share.unit) == (Decimal("6.16"), "USD/shares")

    sold = _one(filing, "acme_WidgetsSold")
    assert (sold.unit, sold.decimals, sold.account_origin) == ("shares", "INF", "company")

    policy = _one(filing, "us-gaap_PolicyTextBlock")
    assert (policy.value_number, policy.value_text) == (None, "<p>Text</p>")
    assert (policy.unit, policy.lang) == (None, "en-US")


def test_korean_filing_splits_consolidated_and_separate(tmp_path: Path) -> None:
    filing = open_filing(x.dart_zip(tmp_path, DART_BODY))

    assets = {fact.consolidation: fact for fact in _facts(filing, "ifrs-full_Assets")}
    assert assets["CFS"].value_number == Decimal(1000)
    assert assets["CFS"].dimensions is None
    assert assets["OFS"].value_number == Decimal(700)
    assert assets["OFS"].dimensions == f"ifrs-full_SegmentsAxis=entity{x.DART_COMPANY}_EastMember"
    assert assets["CFS"].unit == "KRW"

    assert _one(filing, "dart_OperatingIncomeLoss").account_origin == "standard"
    assert _one(filing, f"entity{x.DART_COMPANY}_OwnItem").account_origin == "company"
    notes = {fact.lang: fact.value_text for fact in _facts(filing, "ifrs-full_NoteText")}
    assert notes == {"ko": "주석", "en": "Note"}


def test_consolidation_axis_stays_in_dimensions_for_us_filings(tmp_path: Path) -> None:
    axis = "ifrs-full:ConsolidatedAndSeparateFinancialStatementsAxis"
    body = (
        x.context("c", "2099-12-31", members=x.member(axis, "ifrs-full:SeparateMember"))
        + x.unit("usd", "iso4217:USD")
        + '<ifrs-full:Assets contextRef="c" unitRef="usd">1</ifrs-full:Assets>'
    )
    content = x.instance(body, {"ifrs-full": x.IFRS})
    filing = open_filing(x.write_zip(tmp_path / f"{x.SEC_ID}.zip", {"a_htm.xml": content}))
    fact = _one(filing, "ifrs-full_Assets")
    assert fact.consolidation is None
    assert fact.dimensions == (
        "ifrs-full_ConsolidatedAndSeparateFinancialStatementsAxis=ifrs-full_SeparateMember"
    )
    assert filing.info.taxonomy == "ifrs-full/2023-03-23"


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(SEC_BODY, id="us"),
        pytest.param(DART_BODY, id="korea"),
    ],
)
def test_contact_details_never_leave_the_file(tmp_path: Path, body: str) -> None:
    make = x.sec_zip if body is SEC_BODY else x.dart_zip
    filing = open_filing(make(tmp_path, body))

    shown = repr(filing)
    for secret in ("Casey", "Riley", "000-0000", "나담당", "writer@", "02-000"):
        assert secret not in shown
    prefixes = {fact.account_id.partition("_")[0] for fact in filing.facts}
    assert prefixes.isdisjoint({"dei", "ecd", "dart-gcd"})
    assert filing.counts.document_info > 0


def test_contact_accounts_are_dropped_whatever_prefix_the_file_uses(tmp_path: Path) -> None:
    body = _simple_body(
        '<d:LocalPhoneNumber contextRef="now">000-0000</d:LocalPhoneNumber>'
        '<us-gaap:Assets contextRef="now" unitRef="usd">1</us-gaap:Assets>'
    )
    content = x.instance(body, {"d": x.DEI, "us-gaap": x.US_GAAP})
    filing = open_filing(x.write_zip(tmp_path / f"{x.SEC_ID}.zip", {"a_htm.xml": content}))
    assert [fact.account_id for fact in filing.facts] == ["us-gaap_Assets"]
    assert filing.counts.document_info == 1


def test_account_prefix_comes_from_the_namespace(tmp_path: Path) -> None:
    body = _simple_body('<g:Assets contextRef="now" unitRef="usd">1</g:Assets>')
    content = x.instance(body, {"g": x.US_GAAP})
    filing = open_filing(x.write_zip(tmp_path / f"{x.SEC_ID}.zip", {"a.xml": content}))
    assert filing.facts[0].account_id == "us-gaap_Assets"


def test_numbers_keep_every_digit(tmp_path: Path) -> None:
    long = "12345678901234567890123456789012345678901234567890.123456789"
    body = _simple_body(
        f'<us-gaap:A contextRef="now" unitRef="usd">{long}</us-gaap:A>'
        '<us-gaap:B contextRef="now" unitRef="usd"> +1.50 </us-gaap:B>'
        '<us-gaap:C contextRef="now" unitRef="usd">1.5E3</us-gaap:C>'
    )
    filing = open_filing(x.sec_zip(tmp_path, body))
    assert str(_one(filing, "us-gaap_A").value_number) == long
    assert str(_one(filing, "us-gaap_B").value_number) == "1.50"
    assert _one(filing, "us-gaap_C").value_number == Decimal(1500)


@pytest.mark.parametrize("text", ["INF", "NaN", "1E9999", "1_000", "\uff11\uff12", "약 3"])
def test_unreadable_numbers_become_text(tmp_path: Path, text: str) -> None:
    body = _simple_body(f'<us-gaap:A contextRef="now" unitRef="usd">{text}</us-gaap:A>')
    filing = open_filing(x.sec_zip(tmp_path, body))
    fact = _one(filing, "us-gaap_A")
    assert (fact.value_number, fact.value_text) == (None, text)
    assert filing.counts.number_as_text == 1


def test_empty_and_nested_values_are_counted_not_stored(tmp_path: Path) -> None:
    body = _simple_body(
        '<us-gaap:A contextRef="now" unitRef="usd" xsi:nil="true"/>'
        '<us-gaap:B contextRef="now"> </us-gaap:B>'
        '<us-gaap:C contextRef="now" unitRef="usd"><xbrli:numerator>1</xbrli:numerator>'
        "<xbrli:denominator>3</xbrli:denominator></us-gaap:C>"
    )
    filing = open_filing(x.sec_zip(tmp_path, body))
    assert filing.facts == ()
    assert (filing.counts.empty, filing.counts.unreadable) == (2, 1)


def test_repeated_values_are_merged_and_the_most_precise_kept(tmp_path: Path) -> None:
    body = _simple_body(
        '<us-gaap:A contextRef="now" unitRef="usd" decimals="-6">5000000</us-gaap:A>'
        '<us-gaap:A contextRef="now" unitRef="usd" decimals="0">5000000.0</us-gaap:A>'
        '<us-gaap:A contextRef="now" unitRef="usd" decimals="-3">5000000</us-gaap:A>'
    )
    filing = open_filing(x.sec_zip(tmp_path, body))
    assert _one(filing, "us-gaap_A").decimals == "0"
    assert (filing.counts.merged, filing.counts.conflicting) == (2, 0)


def test_different_values_are_all_kept_and_counted(tmp_path: Path) -> None:
    body = _simple_body(
        '<us-gaap:A contextRef="now" unitRef="usd" decimals="0">10</us-gaap:A>'
        '<us-gaap:A contextRef="now" unitRef="usd" decimals="0">12</us-gaap:A>'
        '<us-gaap:B contextRef="now" unitRef="usd" decimals="-6">5000000</us-gaap:B>'
        '<us-gaap:B contextRef="now" unitRef="usd" decimals="-3">4987000</us-gaap:B>'
        '<us-gaap:C contextRef="now">yes</us-gaap:C><us-gaap:C contextRef="now">no</us-gaap:C>'
    )
    filing = open_filing(x.sec_zip(tmp_path, body))
    assert [fact.value_number for fact in _facts(filing, "us-gaap_A")] == [10, 12]
    assert len(_facts(filing, "us-gaap_B")) == 2
    assert [fact.value_text for fact in _facts(filing, "us-gaap_C")] == ["yes", "no"]
    assert (filing.counts.conflicting, filing.counts.rounded) == (2, 1)


def test_same_dimensions_in_another_order_are_the_same_place(tmp_path: Path) -> None:
    first = x.member("acme:AAxis", "acme:OneMember")
    second = x.typed_member("acme:BAxis", " a|b=c% ")
    body = (
        x.context("one", "2099-12-31", members=first + second)
        + x.context("two", "2099-12-31", members=second + first)
        + x.unit("usd", "iso4217:USD")
        + '<us-gaap:A contextRef="one" unitRef="usd">1</us-gaap:A>'
        '<us-gaap:A contextRef="two" unitRef="usd">1</us-gaap:A>'
    )
    filing = open_filing(x.sec_zip(tmp_path, body))
    assert _one(filing, "us-gaap_A").dimensions == (
        "acme_AAxis=acme_OneMember|acme_BAxis=a%7Cb%3Dc%25"
    )
    assert filing.counts.merged == 1


def test_structured_dimension_values_stay_apart(tmp_path: Path) -> None:
    keys = {
        "a": "<acme:first>ab</acme:first><acme:second>c</acme:second>",
        "b": "<acme:first>a</acme:first>\n  <acme:second>bc</acme:second>",
        "c": "abc",
        "d": "a &lt; b",
    }
    body = x.unit("usd", "iso4217:USD") + "".join(
        x.context(name, "2099-12-31", members=x.typed_member("acme:KeyAxis", key))
        + f'<us-gaap:Assets contextRef="{name}" unitRef="usd">5</us-gaap:Assets>'
        for name, key in keys.items()
    )
    filing = open_filing(x.sec_zip(tmp_path, body))
    assert [fact.dimensions for fact in _facts(filing, "us-gaap_Assets")] == [
        "acme_KeyAxis=<first>ab</first><second>c</second>",
        "acme_KeyAxis=<first>a</first><second>bc</second>",
        "acme_KeyAxis=abc",
        "acme_KeyAxis=a &lt; b",
    ]
    assert filing.counts.merged == filing.counts.conflicting == 0


def test_values_of_another_company_are_marked(tmp_path: Path) -> None:
    body = (
        _simple_body("")
        + x.context("other", "2099-12-31", entity="0008888888")
        + "".join(
            f'<us-gaap:{account} contextRef="{context}" unitRef="usd">{value}</us-gaap:{account}>'
            for account, context, value in (
                ("Assets", "other", 5),
                ("Assets", "now", 5),
                ("Liabilities", "now", 1),
            )
        )
    )
    filing = open_filing(x.sec_zip(tmp_path, body))
    assert filing.info.company_id == x.SEC_COMPANY
    assert [fact.dimensions for fact in _facts(filing, "us-gaap_Assets")] == [
        "xbrli_identifier=0008888888",
        None,
    ]


def test_company_accounts_follow_the_namespace_across_files(tmp_path: Path) -> None:
    def values(prefix: str, namespace: str, value: int) -> str:
        fact = f'<{prefix}:Profit contextRef="now" unitRef="usd">{value}</{prefix}:Profit>'
        return x.instance(_simple_body(fact), {prefix: namespace})

    path = x.write_zip(
        tmp_path / f"{x.SEC_ID}.zip",
        {
            "a_htm.xml": values("custom", "http://www.example.com/a", 1),
            "b_htm.xml": values("custom", "http://www.example.com/b", 1),
            "c_htm.xml": values("alias", "http://www.example.com/a", 2),
        },
    )
    filing = open_filing(path)
    found = [(fact.account_id, fact.value_number) for fact in filing.facts]
    assert found == [
        ("custom_Profit", Decimal(1)),
        ("custom_Profit", Decimal(2)),
        ("custom-2_Profit", Decimal(1)),
    ]
    assert (filing.counts.merged, filing.counts.conflicting) == (0, 1)


def test_old_style_segment_is_not_mixed_with_the_whole(tmp_path: Path) -> None:
    body = (
        x.context("all", "2099-12-31")
        + x.context("part", "2099-12-31", members="<acme:region>East</acme:region>")
        + x.unit("usd", "iso4217:USD")
        + '<us-gaap:A contextRef="all" unitRef="usd">3</us-gaap:A>'
        '<us-gaap:A contextRef="part" unitRef="usd">1</us-gaap:A>'
    )
    filing = open_filing(x.sec_zip(tmp_path, body))
    assert [fact.dimensions for fact in filing.facts] == [None, "acme_region=East"]
    assert filing.counts.conflicting == 0


@pytest.mark.parametrize(
    ("period", "start", "end"),
    [
        ("2099-01-01/2099-12-31", date(2099, 1, 1), date(2099, 12, 31)),
        ("2099-01-01T00:00:00/2100-01-01T00:00:00", date(2099, 1, 1), date(2099, 12, 31)),
        ("2100-01-01T00:00:00Z", None, date(2099, 12, 31)),
        ("2099-12-31T23:59:59", None, date(2099, 12, 31)),
        ("2099-12-31+09:00", None, date(2099, 12, 31)),
    ],
)
def test_periods_end_on_the_last_day(
    tmp_path: Path, period: str, start: date | None, end: date
) -> None:
    body = (
        x.context("c", period)
        + x.unit("usd", "iso4217:USD")
        + '<us-gaap:A contextRef="c" unitRef="usd">1</us-gaap:A>'
    )
    fact = _one(open_filing(x.sec_zip(tmp_path, body)), "us-gaap_A")
    assert (fact.period_start, fact.period_end) == (start, end)


def test_language_of_the_whole_file_is_used_when_a_value_has_none(tmp_path: Path) -> None:
    body = _simple_body(
        '<us-gaap:A contextRef="now">가</us-gaap:A>'
        '<us-gaap:B contextRef="now" unitRef="usd">1</us-gaap:B>'
    )
    content = x.instance(body, x.SEC_NAMESPACES, attributes=' xml:lang="ko"')
    filing = open_filing(x.write_zip(tmp_path / f"{x.SEC_ID}.zip", {"a.xml": content}))
    assert [fact.lang for fact in filing.facts] == ["ko", None]


# 계정 이름 --------------------------------------------------------------------------


def test_names_from_label_file(tmp_path: Path) -> None:
    documentation = "http://www.xbrl.org/2003/role/documentation"
    terse = "http://www.xbrl.org/2003/role/terseLabel"
    lab = x.labels(
        ("us-gaap_Assets", "en-US", documentation, "Long explanation"),
        ("us-gaap_Assets", "en-US", terse, "Assets, short"),
        ("us-gaap_Assets", "en-US", x.STANDARD_ROLE, " Total\n assets "),
        ("acme_WidgetsSold", "en-US", terse, "Widgets"),
        ("us-gaap_Revenues", "en-US", documentation, "Only an explanation"),
    )
    filing = open_filing(x.sec_zip(tmp_path, SEC_BODY, lab=lab))
    assert _one(filing, "us-gaap_Assets").account_name == "Total assets"
    assert _one(filing, "acme_WidgetsSold").account_name == "Widgets"
    assert _one(filing, "us-gaap_Revenues").account_name is None


def test_withdrawn_names_are_not_used(tmp_path: Path) -> None:
    lab = x.labels(("us-gaap_Assets", "en-US", x.STANDARD_ROLE, "Old name")).replace(
        "<link:labelArc ", '<link:labelArc use="prohibited" '
    )
    filing = open_filing(x.sec_zip(tmp_path, SEC_BODY, lab=lab))
    assert _one(filing, "us-gaap_Assets").account_name is None


def test_names_inside_the_company_schema(tmp_path: Path) -> None:
    embedded = x.labels(
        ("us-gaap_Assets", "en-US", x.STANDARD_ROLE, "Total assets"),
        ("own-id-1", "en-US", x.STANDARD_ROLE, "Widgets sold"),
    )
    xsd = x.schema(x.ACME, {"WidgetsSold": "own-id-1"}, embedded=embedded)
    filing = open_filing(x.sec_zip(tmp_path, SEC_BODY, xsd=xsd))
    assert _one(filing, "us-gaap_Assets").account_name == "Total assets"
    sold = _one(filing, "acme_WidgetsSold")
    assert (sold.account_name, sold.account_origin) == ("Widgets sold", "company")


def test_korean_names_come_first(tmp_path: Path) -> None:
    own = f"entity{x.DART_COMPANY}_OwnItem"
    filing = open_filing(
        x.dart_zip(
            tmp_path,
            DART_BODY,
            lab_en=x.labels(
                ("ifrs-full_Assets", "en", x.STANDARD_ROLE, "Assets"),
                (own, "en", x.STANDARD_ROLE, "Own item"),
            ),
            lab_ko=x.labels(("ifrs-full_Assets", "ko", x.STANDARD_ROLE, "자산")),
        )
    )
    assert {fact.account_name for fact in _facts(filing, "ifrs-full_Assets")} == {"자산"}
    assert _one(filing, own).account_name == "Own item"


def test_accounts_from_an_unknown_place_follow_the_company_schema(tmp_path: Path) -> None:
    namespaces = {"other": "http://taxonomy.example.org/2099", "acme": x.ACME}
    body = _simple_body(
        '<other:A contextRef="now" unitRef="usd">1</other:A>'
        '<acme:B contextRef="now" unitRef="usd">1</acme:B>'
    )
    content = x.instance(body, namespaces)
    with_schema = x.write_zip(
        tmp_path / f"{x.SEC_ID}.zip",
        {"a_htm.xml": content, "a.xsd": x.schema(x.ACME, {"B": "acme_B"})},
    )
    origins = {fact.account_id: fact.account_origin for fact in open_filing(with_schema).facts}
    assert origins == {"other_A": "standard", "acme_B": "company"}


# 공시 정보 --------------------------------------------------------------------------


def test_filing_info_from_the_json(tmp_path: Path) -> None:
    path = x.dart_zip(tmp_path, DART_BODY)
    x.write_sidecar(path, amended=True)
    info = open_filing(path).info
    assert (info.source, info.filing_id, info.company_id) == ("opendart", x.DART_ID, "00999999")
    assert (info.company_name, info.report, info.amended) == ("가나다전자", "사업보고서", True)
    assert (info.period_end, info.filed_at) == (date(2099, 12, 31), date(2099, 3, 20))
    assert info.received_at == datetime(2099, 3, 21, 8, 5, tzinfo=timezone.utc)
    assert info.source_urls == ("https://filings.example.com/a",)
    assert info.zip_bytes == path.stat().st_size
    assert info.taxonomy == "ifrs-full/2023-03-23"


def test_filing_info_of_a_hand_placed_us_zip(tmp_path: Path) -> None:
    info = open_filing(x.sec_zip(tmp_path, SEC_BODY, name=f"{x.SEC_ID}-xbrl")).info
    assert (info.source, info.filing_id, info.company_id) == ("sec", x.SEC_ID, "0009999999")
    assert (info.company_name, info.report, info.amended) == ("Acme Example Corp.", "10-K", True)
    assert (info.period_end, info.filed_at, info.received_at) == (date(2099, 12, 31), None, None)
    assert info.source_urls == ()
    assert info.taxonomy == "us-gaap/2023"


def test_filing_info_of_a_hand_placed_korean_zip(tmp_path: Path) -> None:
    info = open_filing(x.dart_zip(tmp_path, DART_BODY)).info
    assert (info.company_id, info.company_name, info.report) == ("00999999", None, None)
    assert (info.period_end, info.filed_at) == (date(2099, 12, 31), date(2099, 3, 20))
    assert info.amended is None


def _old_korean_zip(folder: Path, document_info: str) -> Path:
    """옛 한국 공시. 값 파일의 이름에 보고서의 기간이 아닌 날짜가 있다."""
    body = (
        document_info
        + x.context("now", "2099-12-31", entity=x.DART_COMPANY)
        + x.unit("krw", "iso4217:KRW")
        + '<ifrs:Assets contextRef="now" unitRef="krw" decimals="0">1000</ifrs:Assets>'
    )
    namespaces = {"ifrs": x.OLD_IFRS, "dart-gcd": x.DART_GCD}
    return x.write_zip(
        folder / f"{x.DART_ID}.zip",
        {f"{x.DART_COMPANY}_2091-05-24.xbrl": x.instance(body, namespaces)},
    )


def test_korean_filing_info_is_read_from_the_document_info(tmp_path: Path) -> None:
    filing = open_filing(_old_korean_zip(tmp_path, x.dart_document_info()))
    info = filing.info
    assert (info.company_id, info.company_name) == ("00999999", "가나다전자")
    assert (info.report, info.period_end) == ("사업보고서", date(2099, 12, 31))
    # 정정이 아니라고 적힌 정정공시가 있어 믿을 수 없다.
    assert info.amended is None
    assert info.taxonomy == "ifrs/2010-04-30"
    assert [(fact.account_id, fact.account_origin) for fact in filing.facts] == [
        ("ifrs_Assets", "standard")
    ]


def test_date_in_an_old_korean_file_name_is_not_the_period(tmp_path: Path) -> None:
    assert open_filing(_old_korean_zip(tmp_path, "")).info.period_end is None


@pytest.mark.parametrize(
    ("title", "report"),
    [
        ("3분기보고서", "분기보고서"),
        ("반 기 보 고 서", "반기보고서"),
        ("[기재정정]사업보고서", "사업보고서"),
        ("그 밖의 문서", None),
    ],
)
def test_korean_report_kind(tmp_path: Path, title: str, report: str | None) -> None:
    path = _old_korean_zip(tmp_path, x.dart_document_info(title=title))
    assert open_filing(path).info.report == report


def test_cover_only_filing_has_no_facts_but_a_taxonomy(tmp_path: Path) -> None:
    body = x.context("c", "2099-01-01/2099-12-31") + (
        '<dei:DocumentType contextRef="c">10-K/A</dei:DocumentType>'
    )
    filing = open_filing(x.sec_zip(tmp_path, body))
    assert filing.facts == ()
    assert filing.info.taxonomy == "us-gaap/2023"
    assert (filing.info.report, filing.info.amended) == ("10-K", True)


# 거절하는 것 --------------------------------------------------------------------------


def test_nothing_is_fetched(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_: object, **__: object) -> NoReturn:
        raise AssertionError("연결을 시도했다")

    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    lab = x.labels(("us-gaap_Assets", "en", x.STANDARD_ROLE, "Assets"))
    xsd = x.schema(x.ACME, {"WidgetsSold": "acme_WidgetsSold"})
    assert open_filing(x.sec_zip(tmp_path, SEC_BODY, lab=lab, xsd=xsd)).facts


@pytest.mark.parametrize("where", ["value", "names"])
def test_doctype_is_refused(tmp_path: Path, where: str) -> None:
    bomb = '<!DOCTYPE x [<!ENTITY a "boom"><!ENTITY b "&a;&a;">]>'
    if where == "value":
        content = x.instance(SEC_BODY, x.SEC_NAMESPACES).replace("?>\n", f"?>{bomb}", 1)
        path = x.write_zip(tmp_path / f"{x.SEC_ID}.zip", {"a_htm.xml": content})
    else:
        path = x.sec_zip(tmp_path, SEC_BODY, lab=bomb + x.labels())
    with pytest.raises(FilingError, match="DTD"):
        open_filing(path)


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("<xbrl", "올바른 XML"),
        ('<?xml version="1.0" encoding="euc-kr"?><a/>', "올바른 XML"),
        ('<?xml version="1.0" encoding="no-such"?><a/>', "올바른 XML"),
        ("<a/>", "값 파일이 없습니다"),
    ],
)
def test_broken_value_files_are_refused(tmp_path: Path, content: str, message: str) -> None:
    path = x.write_zip(tmp_path / f"{x.SEC_ID}.zip", {"a_htm.xml": content})
    with pytest.raises(FilingError, match=message):
        open_filing(path)


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (x.context("a", "2099-13-01"), "읽을 수 없는 기간"),
        (x.context("a", "someday"), "읽을 수 없는 기간"),
        (x.context("a", "2099-12-31") * 2, "겹친"),
        ('<us-gaap:A contextRef="nowhere">가</us-gaap:A>', "찾을 수 없는 값"),
        (
            x.context("a", "2099-12-31") + '<us-gaap:A contextRef="a" unitRef="no">1</us-gaap:A>',
            "찾을 수 없는 값",
        ),
    ],
)
def test_inconsistent_value_files_are_refused(tmp_path: Path, body: str, message: str) -> None:
    with pytest.raises(FilingError, match=message):
        open_filing(x.sec_zip(tmp_path, body))


def test_message_says_what_to_add_when_only_the_document_is_there(tmp_path: Path) -> None:
    path = x.write_zip(tmp_path / f"{x.SEC_ID}.zip", {"a.htm": "<html/>", "a.xsd": "<a/>"})
    with pytest.raises(FilingError, match=r"_htm\.xml"):
        open_filing(path)


def test_files_that_are_not_part_of_the_filing_are_ignored(tmp_path: Path) -> None:
    path = x.write_zip(
        tmp_path / f"{x.SEC_ID}.zip",
        {
            "a_htm.xml": x.instance(SEC_BODY, x.SEC_NAMESPACES),
            "__MACOSX/._a_htm.xml": b"\x00\x05",
            ".hidden.xml": "<broken",
            "a_pre.xml": "<broken",
            "R1.htm": "<html>",
            "notes.xml": "<notes/>",
        },
    )
    assert _one(open_filing(path), "us-gaap_Assets")
