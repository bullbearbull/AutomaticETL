"""값 파일 없이 본문(HTML)만 든 미국 공시 ZIP을 열어, 값 파일이 있을 때와 같은지 본다."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from autoetl.xbrl import FilingError, FilingFact, OpenedFiling, inline, open_filing
from tests import _xbrl_helpers as x

RESOURCES = (
    x.context("now", "2099-12-31")
    + x.context("year", "2099-01-01/2099-12-31")
    + x.unit("usd", "iso4217:USD")
    + x.unit("eps", "iso4217:USD", per="xbrli:shares")
)
NUMBER = 'contextRef="now" unitRef="usd" decimals="0"'
ASSETS = f'<ix:nonFraction name="us-gaap:Assets" {NUMBER}>7</ix:nonFraction>'


def _open(tmp_path: Path, *documents: str, **others: str | bytes) -> OpenedFiling:
    members: dict[str, str | bytes] = {f"doc{at}.htm": one for at, one in enumerate(documents)}
    return open_filing(x.write_zip(tmp_path / f"{x.SEC_ID}-xbrl.zip", members | others))


def _read(tmp_path: Path, body: str) -> OpenedFiling:
    return _open(tmp_path, x.inline(body, RESOURCES))


def _one(filing: OpenedFiling, account_id: str) -> FilingFact:
    found = [fact for fact in filing.facts if fact.account_id == account_id]
    assert len(found) == 1
    return found[0]


def _text(attributes: str, content: str, *, name: str = "acme:Note") -> str:
    return f'<ix:nonNumeric name="{name}" contextRef="year" {attributes}>{content}</ix:nonNumeric>'


def test_document_gives_the_same_filing_as_the_value_file(tmp_path: Path) -> None:
    values = (
        '<us-gaap:Assets contextRef="now" unitRef="usd" decimals="-6">1234000000</us-gaap:Assets>'
        '<us-gaap:ProfitLoss contextRef="year" unitRef="usd" decimals="-6">-56000000'
        "</us-gaap:ProfitLoss>"
        '<us-gaap:EarningsPerShareBasic contextRef="year" unitRef="eps" decimals="2">6.10'
        "</us-gaap:EarningsPerShareBasic>"
        '<acme:Term contextRef="year">P5Y</acme:Term>'
        '<us-gaap:PolicyTextBlock contextRef="year">&lt;p class="a"&gt;A &amp;amp; B&lt;br/&gt;'
        "&lt;/p&gt;</us-gaap:PolicyTextBlock>"
        '<dei:EntityRegistrantName contextRef="year">Acme Example Corp.</dei:EntityRegistrantName>'
        '<dei:ContactPersonnelName contextRef="year">Example Person</dei:ContactPersonnelName>'
        '<dei:DocumentType contextRef="year">10-K</dei:DocumentType>'
        '<dei:AmendmentFlag contextRef="year">false</dei:AmendmentFlag>'
        '<dei:DocumentPeriodEndDate contextRef="year">2099-12-31</dei:DocumentPeriodEndDate>'
    )
    thousands = 'format="ixt:num-dot-decimal"'
    body = (
        '<p>Assets <ix:nonFraction name="us-gaap:Assets" contextRef="now" unitRef="usd"'
        f' decimals="-6" scale="6" {thousands}>1,234</ix:nonFraction>, loss'
        ' (<ix:nonFraction name="us-gaap:ProfitLoss" contextRef="year" unitRef="usd"'
        f' decimals="-6" scale="6" sign="-" {thousands}>56</ix:nonFraction>),'
        ' <ix:nonFraction name="us-gaap:EarningsPerShareBasic" contextRef="year" unitRef="eps"'
        f' decimals="2" {thousands}>6.10</ix:nonFraction></p>'
        + _text('format="ixt-sec:durwordsen"', "five years", name="acme:Term")
        + _text(
            'escape="true"',
            '<p class="a">A &amp; B<br/></p>',
            name="us-gaap:PolicyTextBlock",
        )
        + _text("", "Acme Example Corp.", name="dei:EntityRegistrantName")
        + _text("", "Example <b>Person</b>", name="dei:ContactPersonnelName")
        + _text("", "10-K", name="dei:DocumentType")
        + _text('format="ixt:fixed-false"', "\u2610", name="dei:AmendmentFlag")
        + _text(
            'format="ixt:date-monthname-day-year-en"',
            "December 31, 2099",
            name="dei:DocumentPeriodEndDate",
        )
    )
    language = ' xml:lang="en-US"'
    from_document = _open(tmp_path / "a", x.inline(body, RESOURCES, attributes=language))
    path = x.write_zip(
        tmp_path / "b" / f"{x.SEC_ID}.zip",
        {"acme_htm.xml": x.instance(RESOURCES + values, x.SEC_NAMESPACES, attributes=language)},
    )
    from_values = open_filing(path)

    assert from_document.facts == from_values.facts
    assert from_document.counts == from_values.counts
    assert len(from_document.facts) == 5
    assert from_document.info.company_name == "Acme Example Corp."
    assert from_document.info.report == "10-K"
    assert from_document.info.amended is False
    assert from_document.info.period_end == from_values.info.period_end
    assert not any("Person" in (fact.value_text or "") for fact in from_document.facts)


@pytest.mark.parametrize(
    ("attributes", "shown", "value"),
    [
        ("", "12", "12"),
        ("", " .5 ", "0.5"),
        ('scale="3"', "1.25", "1250"),
        ('scale="-2"', "4.5", "0.045"),
        ('scale="2" sign="-"', "4", "-400"),
        ('scale="6" format="ixt:num-dot-decimal"', "9" * 40, "9" * 40 + "000000"),
        ('scale="6" format="ixt:fixed-zero"', "\u2014", "0"),
        ('format="ixt-sec:numwordsen"', "twelve", "12"),
    ],
)
def test_numbers_get_their_scale_and_sign(
    tmp_path: Path, attributes: str, shown: str, value: str
) -> None:
    body = f'<ix:nonFraction name="us-gaap:Assets" {NUMBER} {attributes}>{shown}</ix:nonFraction>'
    assert _one(_read(tmp_path, body), "us-gaap_Assets").value_number == Decimal(value)


@pytest.mark.parametrize(
    "fact",
    [
        f'<ix:nonFraction name="us-gaap:Debt" {NUMBER}>1,234</ix:nonFraction>',
        f'<ix:nonFraction name="us-gaap:Debt" {NUMBER} scale="x">1</ix:nonFraction>',
        f'<ix:nonFraction name="us-gaap:Debt" {NUMBER} scale="9999">1</ix:nonFraction>',
        f'<ix:nonFraction name="us-gaap:Debt" {NUMBER} format="ixt:unknown">1</ix:nonFraction>',
        f'<ix:nonFraction name="us-gaap:Debt" {NUMBER} format="ixt-sec:numinf" sign="-">1'
        "</ix:nonFraction>",
        '<ix:nonNumeric name="us-gaap:Debt" contextRef="now" format="ixt-sec:durwordsen">soon'
        "</ix:nonNumeric>",
        '<ix:fraction name="us-gaap:Debt" contextRef="now" unitRef="usd"><ix:numerator>1'
        "</ix:numerator>/<ix:denominator>3</ix:denominator></ix:fraction>",
    ],
)
def test_values_written_in_an_unknown_way_are_counted_not_guessed(
    tmp_path: Path, fact: str
) -> None:
    filing = _read(tmp_path, fact + ASSETS)
    assert [one.account_id for one in filing.facts] == ["us-gaap_Assets"]
    assert filing.counts.unreadable == 1


def test_number_that_is_not_finite_is_kept_as_text(tmp_path: Path) -> None:
    body = (
        f'<ix:nonFraction name="us-gaap:Debt" {NUMBER} scale="6" format="ixt-sec:numinf">no limit'
        "</ix:nonFraction>"
    )
    fact = _one(_read(tmp_path, body), "us-gaap_Debt")
    assert (fact.value_number, fact.value_text) == (None, "INF")


def test_values_inside_a_value_are_read_too(tmp_path: Path) -> None:
    body = _text(
        "",
        'Debt of <b><ix:nonFraction name="us-gaap:Debt" '
        f'{NUMBER} scale="3"><ix:nonFraction name="us-gaap:Loans" {NUMBER} scale="3">5'
        "</ix:nonFraction></ix:nonFraction> thousand</b>.",
    )
    filing = _read(tmp_path, body)
    assert [fact.account_id for fact in filing.facts] == [
        "acme_Note",
        "us-gaap_Debt",
        "us-gaap_Loans",
    ]
    assert _one(filing, "acme_Note").value_text == "Debt of 5 thousand."
    assert _one(filing, "us-gaap_Debt").value_number == 5000
    assert _one(filing, "us-gaap_Loans").value_number == 5000


def test_text_continues_in_other_places_and_files(tmp_path: Path) -> None:
    first = _text('continuedAt="c1"', "One ") + '<ix:continuation id="c2">three</ix:continuation>'
    second = '<ix:continuation id="c1" continuedAt="c2">two <i>and</i> </ix:continuation>' + ASSETS
    filing = _open(tmp_path, x.inline(first), x.inline(second, RESOURCES))
    assert _one(filing, "acme_Note").value_text == "One two and three"


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("acme.xsd", "./acme.xsd"),
        ("acme.xsd", "../filing/acme.xsd"),
        ("http://www.example.com/a/acme.xsd", "http://www.example.com/a/b/../acme.xsd"),
        ("http://[acme.xsd", "http://[acme.xsd"),
    ],
)
def test_the_same_schema_may_be_written_in_two_ways(
    tmp_path: Path, first: str, second: str
) -> None:
    path = x.write_zip(
        tmp_path / f"{x.SEC_ID}.zip",
        {
            "filing/a.htm": x.inline(_text('continuedAt="c"', "One "), schema_name=first),
            "filing/b.htm": x.inline(
                '<ix:continuation id="c">two</ix:continuation>', RESOURCES, schema_name=second
            ),
        },
    )
    assert _one(open_filing(path), "acme_Note").value_text == "One two"


def test_documents_may_repeat_a_context_with_other_prefixes(tmp_path: Path) -> None:
    members = [
        x.member("srt:ProductOrServiceAxis", "acme:WidgetMember"),
        x.member("us-gaap:StatementBusinessSegmentsAxis", "acme:EastMember"),
    ]
    first = x.inline(ASSETS, x.context("now", "2099-12-31", members="".join(members)))
    second = x.inline(
        ASSETS.replace("Assets", "Debt"),
        x.context("now", "2099-12-31", members="".join(reversed(members)))
        + x.unit("usd", "iso4217:USD"),
    )
    for name in ("us-gaap", "srt", "acme"):
        second = second.replace(f"{name}:", f"{name}-b:").replace(f":{name}=", f":{name}-b=")
    filing = _open(tmp_path, first, second)
    assert len({fact.dimensions for fact in filing.facts}) == 1
    assert [fact.account_id.rpartition("_")[2] for fact in filing.facts] == ["Assets", "Debt"]


def test_excluded_parts_are_left_out_but_their_values_are_read(tmp_path: Path) -> None:
    body = _text(
        'escape="true"',
        f"<p>a<ix:exclude>x<ix:exclude>y</ix:exclude>{ASSETS}</ix:exclude>b"
        "<ix:exclude>z</ix:exclude>c</p>",
    )
    filing = _read(tmp_path, body)
    assert _one(filing, "acme_Note").value_text == "<p>abc</p>"
    assert _one(filing, "us-gaap_Assets").value_number == 7


def test_markup_is_written_the_way_the_sec_writes_it(tmp_path: Path) -> None:
    content = (
        '<div style="a" class="b" title="&quot;1&quot; &amp; &lt;"><br></br><p></p><hr/>'
        '<link:x xlink:href="u" xml:lang="ko" id="i"/>1 &lt; 2 &gt; 0</div>'
    )
    filing = _read(tmp_path, _text('escape="true"', content))
    assert _one(filing, "acme_Note").value_text == (
        '<div class="b" style="a" title="&quot;1&quot; &amp; <"><br/><p></p><hr/>'
        '<link:x id="i" xlink:href="u" xml:lang="ko"></link:x>1 &lt; 2 &gt; 0</div>'
    )


def test_language_comes_from_the_nearest_element(tmp_path: Path) -> None:
    body = (
        '<div xml:lang="ko">' + _text("", "가", name="acme:A") + "</div>"
        '<p><span xml:lang="">'
        + _text("", "-", name="acme:B")
        + "</span></p>"
        + _text("", "c", name="acme:C")
    )
    filing = _open(tmp_path, x.inline(body, RESOURCES, attributes=' xml:lang="en-US"'))
    assert [fact.lang for fact in filing.facts] == ["ko", None, "en-US"]


def test_empty_values_are_counted(tmp_path: Path) -> None:
    body = (
        f'<ix:nonFraction name="us-gaap:Debt" {NUMBER} xsi:nil="true"></ix:nonFraction>'
        + _text('format="ixt:fixed-empty"', "None")
        + ASSETS
    )
    filing = _read(tmp_path, body)
    assert [fact.account_id for fact in filing.facts] == ["us-gaap_Assets"]
    assert filing.counts.empty == 2


def test_other_documents_in_the_zip_are_skipped(tmp_path: Path) -> None:
    filing = _open(
        tmp_path,
        x.inline(ASSETS, RESOURCES),
        "<html><body>Exhibit<br></body></html>",
        "<!DOCTYPE html><html><body><p>Exhibit</p></body></html>",
        '<html xmlns="http://www.w3.org/1999/xhtml"><body><p>No values</p></body></html>',
        "",
        **{"__MACOSX/._doc0.htm": "\x00\x05", ".hidden.htm": "<broken"},
    )
    assert _one(filing, "us-gaap_Assets").value_number == 7


def test_value_file_is_used_when_both_are_there(tmp_path: Path) -> None:
    values = x.instance(
        RESOURCES + '<us-gaap:Assets contextRef="now" unitRef="usd">8</us-gaap:Assets>',
        x.SEC_NAMESPACES,
    )
    filing = _open(tmp_path, x.inline(ASSETS, RESOURCES), **{"doc0_htm.xml": values})
    assert _one(filing, "us-gaap_Assets").value_number == 8


def test_documents_of_another_set_may_reuse_an_identifier(tmp_path: Path) -> None:
    fees = x.context("now", "2098-06-30") + x.unit("usd", "iso4217:EUR")
    fee = f'<ix:nonFraction name="acme:Fee" {NUMBER}>3</ix:nonFraction>'
    filing = _open(
        tmp_path,
        x.inline(fee, fees, schema_name="fees.xsd"),
        x.inline(ASSETS + ASSETS.replace("Assets", "Debt"), RESOURCES),
    )
    assert (_one(filing, "us-gaap_Assets").unit, _one(filing, "acme_Fee").unit) == ("USD", "EUR")
    assert _one(filing, "acme_Fee").period_end != _one(filing, "us-gaap_Assets").period_end


def test_document_without_a_schema_belongs_to_the_largest_set(tmp_path: Path) -> None:
    loose = x.inline(ASSETS).replace("link:schemaRef", "link:other")
    filing = _open(tmp_path, loose, x.inline(ASSETS.replace("Assets", "Debt"), RESOURCES))
    assert _one(filing, "us-gaap_Assets").unit == "USD"


def test_only_a_document_without_a_schema(tmp_path: Path) -> None:
    loose = x.inline(ASSETS, RESOURCES).replace("link:schemaRef", "link:other")
    assert _one(_open(tmp_path, loose), "us-gaap_Assets").value_number == 7


@pytest.mark.parametrize(
    ("documents", "message"),
    [
        ([x.inline(_text('continuedAt="no"', "a"), RESOURCES)], "이어지는 글을 찾을 수 없는"),
        (
            # 이어지는 글이 서로를 가리킨다.
            [
                x.inline(
                    _text('continuedAt="a"', "1")
                    + '<ix:continuation id="a" continuedAt="a">2</ix:continuation>',
                    RESOURCES,
                )
            ],
            "이어지는 글을 찾을 수 없는",
        ),
        (
            [x.inline(ASSETS + '<ix:continuation id="a">1</ix:continuation>' * 2, RESOURCES)],
            "아이디가 겹친",
        ),
        (
            [x.inline(ASSETS, RESOURCES), x.inline("", x.context("now", "2098-12-31"))],
            "아이디가 같고 내용이 다른",
        ),
        ([x.inline(ASSETS.replace("us-gaap:", "nowhere:"), RESOURCES)], "계정을 알 수 없는"),
        ([x.inline(ASSETS.replace('unitRef="usd"', ""), RESOURCES)], "찾을 수 없는 값"),
        ([x.inline(ASSETS + "<br>", RESOURCES)], "올바른 XML이 아닙니다"),
        ([x.inline("no values", RESOURCES)], "찾지 못했고"),
    ],
)
def test_broken_documents_are_refused(tmp_path: Path, documents: list[str], message: str) -> None:
    with pytest.raises(FilingError, match=message):
        _open(tmp_path, *documents)


def test_values_nested_too_deeply_are_refused(tmp_path: Path) -> None:
    opening = '<ix:nonNumeric name="acme:Note" contextRef="year">'
    with pytest.raises(FilingError, match="너무 여러 겹"):
        _read(tmp_path, opening * 101 + "</ix:nonNumeric>" * 101)


def test_text_repeated_by_nested_values_is_limited(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(inline, "MAX_TOTAL_BYTES", 5_000)
    _read(tmp_path / "a", _text("", "a" * 1_000))
    opening = '<ix:nonNumeric name="acme:Note" contextRef="year">'
    with pytest.raises(FilingError, match="한도를 넘습니다"):
        _read(tmp_path / "b", opening * 10 + "a" * 1_000 + "</ix:nonNumeric>" * 10)
