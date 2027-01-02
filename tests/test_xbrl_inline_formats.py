"""본문에 적힌 글자를 값으로 바꾸는 규칙이 맞는지 본다."""

from __future__ import annotations

import pytest

from autoetl.xbrl.inline_formats import read_value
from autoetl.xbrl.xml_stream import QName

STANDARD = "http://www.xbrl.org/inlineXBRL/transformation/2020-02-12"
OLD_STANDARD = "http://www.xbrl.org/inlineXBRL/transformation/2015-02-26"
SEC = "http://www.sec.gov/inlineXBRL/transformation/2015-08-31"


def _read(namespace: str, name: str, text: str) -> str | None:
    return read_value(QName(namespace, "", name), text)


@pytest.mark.parametrize(
    ("name", "text", "value"),
    [
        ("num-dot-decimal", "1,234", "1234"),
        ("num-dot-decimal", "1 234.50", "1234.50"),
        ("num-dot-decimal", ".5", "0.5"),
        ("num-dot-decimal", "", None),
        ("num-dot-decimal", "(5)", None),
        ("num-dot-decimal", "1.2.3", None),
        ("num-dot-decimal-apos", "1'234.5", "1234.5"),
        ("num-comma-decimal", "1.234,5", "1234.5"),
        ("num-comma-decimal-apos", "1\u2019234,5", "1234.5"),
        ("fixed-zero", "\u2014", "0"),
        ("fixed-empty", "N/A", ""),
        ("fixed-true", "\u2612", "true"),
        ("fixed-false", "\u2612", "false"),
        ("date-monthname-day-year-en", "September 30, 2099", "2099-09-30"),
        ("date-monthname-day-year-en", "Sept. 3, 99", "2099-09-03"),
        ("date-monthname-day-year-en", "February 30, 2099", None),
        ("date-monthname-day-year-en", "9 30 2099", None),
        ("date-monthname-day-year-en", "September 30", None),
        ("date-monthname-day-year-en", "September 30, 209", None),
        ("date-monthname-day-year-en", "Se 30, 2099", None),
        ("date-monthname-day-en", "February 29", "--02-29"),
        ("date-monthname-year-en", "May 2099", "2099-05"),
        ("date-day-monthname-year-en", "30 September 2099", "2099-09-30"),
        ("date-month-day-year", "12/31/2099", "2099-12-31"),
        ("date-month-day-year", "13/31/2099", None),
        ("date-year-month-day", "2099-12-31", "2099-12-31"),
        ("date-day-monthname-year-fr", "30 septembre 2099", None),
    ],
)
def test_standard_rules(name: str, text: str, value: str | None) -> None:
    assert _read(STANDARD, name, text) == value


@pytest.mark.parametrize(
    ("name", "text", "value"),
    [
        ("numdotdecimal", "1,234.5", "1234.5"),
        ("zerodash", "-", "0"),
        ("nocontent", "none", ""),
        ("booleantrue", "yes", "true"),
        ("datemonthdayyearen", "September 30, 2099", "2099-09-30"),
    ],
)
def test_older_names_of_the_same_rules(name: str, text: str, value: str) -> None:
    assert _read(OLD_STANDARD, name, text) == value


@pytest.mark.parametrize(
    ("name", "text", "value"),
    [
        ("duryear", "1", "P1Y"),
        ("duryear", "2.5", "P2Y6M"),
        ("duryear", "10.6", "P10Y7M6D"),
        ("duryear", "-1", "-P1Y"),
        ("duryear", "-0", "P0Y"),
        ("duryear", "one", None),
        ("durmonth", "18", "P18M"),
        ("durmonth", "1.5", "P1M15D"),
        ("durweek", "1.5", "P10D"),
        ("durday", "1.5", "P1DT12H"),
        ("durhour", "36", "PT36H"),
        ("durwordsen", "five years, two months", "P5Y2M"),
        ("durwordsen", "18 months", "P18M"),
        ("durwordsen", "one year and ten days", "P1Y10D"),
        ("durwordsen", "no years", "P0D"),
        ("durwordsen", "two months, five years", None),
        ("durwordsen", "99999 months", None),
        ("durwordsen", "five", None),
        ("durwordsen", "five years two", None),
        ("durwordsen", "five years (renewable)", None),
        ("numwordsen", "three", "3"),
        ("numwordsen", "No", "0"),
        ("numwordsen", "forty-two", "42"),
        ("numwordsen", "two hundred and five", "205"),
        ("numwordsen", "one million two thousand", "1002000"),
        ("numwordsen", "two thousand one million", None),
        ("numwordsen", "thousand", None),
        ("numwordsen", "hundred", None),
        ("numwordsen", "twenty thirty", None),
        ("numwordsen", "five six", None),
        ("numwordsen", "several", None),
        ("numwordsen", "1.5 million", None),
        ("numwordsen", "", None),
        ("numinf", "unlimited", "INF"),
        ("numneginf", "unlimited", "-INF"),
        ("numnan", "n/a", "NaN"),
        ("datequarterend", "third quarter of 2099", "2099-09-30"),
        ("datequarterend", "1st quarter, 2099", "2099-03-31"),
        ("datequarterend", "2099", None),
        ("boolballotbox", "\u2612", "true"),
        ("boolballotbox", "\u2610", "false"),
        ("boolballotbox", "X", None),
        ("yesnoballotbox", "\u2611", "Yes"),
        ("exchnameen", "Example Exchange", None),
    ],
)
def test_sec_rules(name: str, text: str, value: str | None) -> None:
    assert _read(SEC, name, text) == value


def test_rules_of_an_unknown_list_are_not_guessed() -> None:
    assert _read("http://www.example.com/rules", "num-dot-decimal", "1") is None


def test_very_long_texts_are_not_read_as_numbers() -> None:
    assert _read(STANDARD, "num-dot-decimal", "1" * 1_001) is None
