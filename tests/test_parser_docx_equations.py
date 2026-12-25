"""DOCX Office Math 수식 변환의 의미 보존 회귀 테스트."""

from __future__ import annotations

import xml.etree.ElementTree as ET

import pytest

from autoetl.parser.docx.elements import _format_omath_node

_MATH_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"


def _math(xml: str) -> ET.Element:
    return ET.fromstring(f'<m:oMath xmlns:m="{_MATH_NS}">{xml}</m:oMath>')


def _run(text: str) -> str:
    return f"<m:r><m:t>{text}</m:t></m:r>"


def _frac(num: str, den: str) -> str:
    return f"<m:f><m:num>{num}</m:num><m:den>{den}</m:den></m:f>"


def test_nary_defaults_to_integral_and_keeps_explicit_signs() -> None:
    integral = f"<m:nary><m:e>{_run('a')}</m:e></m:nary>"
    assert _format_omath_node(_math(integral)) == "∫ a"

    bounded = (
        f"<m:nary><m:sub>{_run('0')}</m:sub><m:sup>{_run('1')}</m:sup>"
        f"<m:e>{_run('x dx')}</m:e></m:nary>"
    )
    assert _format_omath_node(_math(bounded)) == "∫_{0}^{1} x dx"

    summation = (
        f"<m:nary><m:naryPr><m:chr m:val='∑'/></m:naryPr>"
        f"<m:sub>{_run('i')}</m:sub><m:sup>{_run('n')}</m:sup>"
        f"<m:e>{_run('a')}</m:e></m:nary>"
    )
    assert _format_omath_node(_math(summation)) == "∑_{i}^{n} a"


def test_fraction_parentheses_preserve_nested_and_product_denominators() -> None:
    nested = _frac(_run("a"), _frac(_run("b"), _run("c")))
    assert _format_omath_node(_math(nested)) == "a/(b/c)"

    product = _frac(_run("1"), _run("2x"))
    assert _format_omath_node(_math(product)) == "1/(2x)"

    nested_num = _frac(_frac(_run("a"), _run("b")), _run("c"))
    assert _format_omath_node(_math(nested_num)) == "(a/b)/c"


@pytest.mark.parametrize(
    ("xml", "expected"),
    [
        (_frac(_run("1"), _run("2")), "1/2"),
        (_frac(_run("a+b"), _run("2")), "(a+b)/2"),
        (_frac(_run("1"), _run("10")), "1/10"),
        (
            _frac(
                _run("1"),
                f"<m:sSup><m:e>{_run('x')}</m:e><m:sup>{_run('2')}</m:sup></m:sSup>",
            ),
            "1/x^2",
        ),
    ],
)
def test_fraction_keeps_unambiguous_forms(xml: str, expected: str) -> None:
    assert _format_omath_node(_math(xml)) == expected


@pytest.mark.parametrize(
    ("den", "expected"),
    [
        ("자기자본", "순이익/자기자본"),
        ("자기자본x", "순이익/(자기자본x)"),
        ("log(x)", "순이익/log(x)"),
        ("a*b", "순이익/(a*b)"),
    ],
)
def test_a_korean_word_in_a_denominator_is_one_name(den: str, expected: str) -> None:
    assert _format_omath_node(_math(_frac(_run("순이익"), _run(den)))) == expected


def test_scripts_parenthesize_a_fraction_base() -> None:
    base = _frac(_run("a"), _run("b"))
    sup = f"<m:sSup><m:e>{base}</m:e><m:sup>{_run('2')}</m:sup></m:sSup>"
    sub = f"<m:sSub><m:e>{base}</m:e><m:sub>{_run('2')}</m:sub></m:sSub>"
    both = (
        f"<m:sSubSup><m:e>{base}</m:e><m:sub>{_run('2')}</m:sub>"
        f"<m:sup>{_run('3')}</m:sup></m:sSubSup>"
    )
    assert _format_omath_node(_math(sup)) == "(a/b)^2"
    assert _format_omath_node(_math(sub)) == "(a/b)_2"
    assert _format_omath_node(_math(both)) == "(a/b)_2^3"


@pytest.mark.parametrize(
    ("xml", "expected"),
    [
        (
            f"<m:limLow><m:e>{_run('lim')}</m:e><m:lim>{_run('n→∞')}</m:lim></m:limLow>"
            f"<m:d><m:e>{_run('a')}</m:e></m:d>",
            "lim_{n→∞}(a)",
        ),
        (
            f"<m:limUpp><m:e>{_run('lim')}</m:e><m:lim>{_run('n→∞')}</m:lim></m:limUpp>"
            f"<m:d><m:e>{_run('a')}</m:e></m:d>",
            "lim^{n→∞}(a)",
        ),
    ],
)
def test_limit_operators_keep_their_script(xml: str, expected: str) -> None:
    assert _format_omath_node(_math(xml)) == expected


def test_no_bar_fraction_becomes_binomial() -> None:
    no_bar = (
        "<m:f><m:fPr><m:type m:val='noBar'/></m:fPr>"
        f"<m:num>{_run('n')}</m:num><m:den>{_run('k')}</m:den></m:f>"
    )
    assert _format_omath_node(_math(no_bar)) == "binom(n, k)"


def test_bar_position_selects_overline_or_underline() -> None:
    top = f"<m:bar><m:e>{_run('x')}</m:e></m:bar>"
    bottom = f"<m:bar><m:barPr><m:pos m:val='bot'/></m:barPr><m:e>{_run('x')}</m:e></m:bar>"
    assert _format_omath_node(_math(top)) == "overline(x)"
    assert _format_omath_node(_math(bottom)) == "underline(x)"


def test_accents_use_combining_marks_and_readable_group_names() -> None:
    default = f"<m:acc><m:e>{_run('x')}</m:e></m:acc>"
    tilde = f"<m:acc><m:accPr><m:chr m:val='\u0303'/></m:accPr><m:e>{_run('x')}</m:e></m:acc>"
    grouped = f"<m:acc><m:e>{_run('ab')}</m:e></m:acc>"
    grouped_tilde = f"<m:acc><m:accPr><m:chr m:val='~'/></m:accPr><m:e>{_run('ab')}</m:e></m:acc>"
    assert _format_omath_node(_math(default)) == "x\u0302"
    assert _format_omath_node(_math(tilde)) == "x\u0303"
    assert _format_omath_node(_math(grouped)) == "hat(ab)"
    assert _format_omath_node(_math(grouped_tilde)) == "tilde(ab)"


def test_prescript_places_subscript_before_superscript() -> None:
    prescript = (
        f"<m:sPre><m:sub>{_run('6')}</m:sub><m:sup>{_run('14')}</m:sup>"
        f"<m:e>{_run('C')}</m:e></m:sPre>"
    )
    assert _format_omath_node(_math(prescript)) == "_6^{14}C"


@pytest.mark.parametrize(
    ("xml", "expected"),
    [
        (f"<m:sSup><m:e>{_run('x')}</m:e><m:sup>{_run('2')}</m:sup></m:sSup>", "x^2"),
        (
            f"<m:sSup><m:e>{_run('x')}</m:e><m:sup>{_run('10')}</m:sup></m:sSup>",
            "x^{10}",
        ),
        (
            f"<m:sSup><m:e>{_run('mc')}</m:e><m:sup>{_run('2')}</m:sup></m:sSup>",
            "mc^2",
        ),
        (
            _run("E=")
            + _frac(
                f"<m:sSup><m:e>{_run('mc')}</m:e><m:sup>{_run('2')}</m:sup></m:sSup>",
                f"<m:rad><m:e>{_run('1-v')}</m:e></m:rad>",
            ),
            "E=mc^2/sqrt(1-v)",
        ),
        (_run("E=mc^2/sqrt(1-v)"), "E=mc^2/sqrt(1-v)"),
    ],
)
def test_existing_equation_spellings_do_not_change(xml: str, expected: str) -> None:
    assert _format_omath_node(_math(xml)) == expected


def _delimited(value: str, begin: str, end: str) -> str:
    return (
        f"<m:d><m:dPr><m:begChr m:val='{begin}'/><m:endChr m:val='{end}'/></m:dPr>"
        f"<m:e>{_run(value)}</m:e></m:d>"
    )


def _func(name: str, arg: str) -> str:
    return f"<m:func><m:fName>{_run(name)}</m:fName><m:e>{_run(arg)}</m:e></m:func>"


@pytest.mark.parametrize(
    ("denominator", "expected"),
    [
        (_func("exp", "x"), "1/exp(x)"),
        (_func("f", "x+1"), "1/f(x+1)"),
        (_run("exp(x)"), "1/exp(x)"),
        (f"<m:rad><m:deg>{_run('3')}</m:deg><m:e>{_run('x')}</m:e></m:rad>", "1/sqrt[3](x)"),
        (_run("2.5"), "1/2.5"),
        (_run("x²"), "1/x²"),
        (_run("x₁\u2032"), "1/x₁\u2032"),
        (_run("x\u0302"), "1/x\u0302"),
        (_delimited("x+1", "|", "|"), "1/|x+1|"),
    ],
)
def test_one_unit_denominators_have_no_extra_parentheses(denominator: str, expected: str) -> None:
    assert _format_omath_node(_math(_frac(_run("1"), denominator))) == expected


@pytest.mark.parametrize(
    ("denominator", "expected"),
    [
        (_run("a(b+c)"), "1/(a(b+c))"),
        (_run("2.5x"), "1/(2.5x)"),
        (_run("x²y"), "1/(x²y)"),
        (_run("2") + _func("exp", "x"), "1/(2exp(x))"),
        (_delimited("x+1", "", ""), "1/(x+1)"),
        (f"<m:func><m:fName/><m:e>{_run('x+1')}</m:e></m:func>", "1/(x+1)"),
    ],
)
def test_product_and_sum_denominators_keep_parentheses(denominator: str, expected: str) -> None:
    assert _format_omath_node(_math(_frac(_run("1"), denominator))) == expected


@pytest.mark.parametrize("tag", ["limLow", "limUpp"])
def test_limit_without_a_base_has_no_dangling_marker(tag: str) -> None:
    xml = f"<m:{tag}><m:e/><m:lim>{_run('n→∞')}</m:lim></m:{tag}>"
    assert _format_omath_node(_math(xml)) == "n→∞"
