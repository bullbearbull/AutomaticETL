"""Behavior and runtime regression tests for core detector regular expressions."""

from __future__ import annotations

import random
import re
from time import perf_counter

from autoetl.adapters.detectors.builtin import _DECIMAL, _EMAIL
from autoetl.core.stages.s07_sensitivity import _EMAIL_RE, _strip_required_field_mark
from autoetl.core.string_pattern import _DELIM_SPLIT_RE

_EMAIL_REFERENCE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_EMAIL_ASCII_REFERENCE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", re.ASCII)
_REQUIRED_FIELD_MARK_REFERENCE = re.compile(
    r"[\s_\-()\[\]*]*(?:필수|required|mandatory)?[\s_\-()\[\]*]*$", re.IGNORECASE
)
_DELIM_SPLIT_REFERENCE = re.compile(r"([-_/:.| ]+)")
_DECIMAL_REFERENCE = re.compile(r"^[₩$\s]*[+-]?(\d{1,3}(,\d{3})+|\d+)(\.\d+)?[원]?[\s]*$", re.ASCII)


def _match_signature(pattern: re.Pattern[str], value: str) -> tuple[str, ...] | None:
    match = pattern.fullmatch(value)
    return None if match is None else match.groups()


def test_email_patterns_match_their_pre_change_languages() -> None:
    rng = random.Random(8786)
    alphabet = "abcXYZ@. \t\n\r한글\u2003"
    examples = (
        "a@b.c",
        "a@b.co",
        "a@.ab",
        "a@..a",
        "a@a..",
        "a@ab.",
        "a@@b.c",
        "a@b.c\u2003",
        "한글@도메인.한국",
    )
    values = list(examples)
    values.extend(
        "".join(rng.choice(alphabet) for _ in range(rng.randrange(50))) for _ in range(500)
    )

    for value in values:
        assert (_EMAIL_RE.fullmatch(value) is not None) == (
            _EMAIL_REFERENCE.fullmatch(value) is not None
        )
        assert (_EMAIL.fullmatch(value) is not None) == (
            _EMAIL_ASCII_REFERENCE.fullmatch(value) is not None
        )


def test_required_field_marker_stripping_matches_pre_change_regex() -> None:
    rng = random.Random(8786)
    alphabet = "abcXYZREQUIREDMANDATORY필수 _-()[]*\t\n\r\u2003\u0131\u017f\u0130"
    examples = (
        "성명_필수",
        "고객명 (필수)",
        "이름*",
        "name required",
        "name MANDATORY--",
        "이름\u2003필수",
        "unrelated suffix",
        "requiredx",
        "mandatory",
        "필수",
    )
    values = list(examples)
    values.extend(
        "".join(rng.choice(alphabet) for _ in range(rng.randrange(50))) for _ in range(500)
    )

    for value in values:
        expected = _REQUIRED_FIELD_MARK_REFERENCE.sub("", value, count=1)
        assert _strip_required_field_mark(value) == expected


def test_delimiter_split_results_match_pre_change_regex() -> None:
    rng = random.Random(8786)
    alphabet = "abcXYZ-_/:.| 한글\t"
    values = ["", "a-b_c/d:e.f|g", "---", "한 글", "a\tb"]
    values.extend(
        "".join(rng.choice(alphabet) for _ in range(rng.randrange(50))) for _ in range(500)
    )

    for value in values:
        assert _DELIM_SPLIT_RE.split(value) == _DELIM_SPLIT_REFERENCE.split(value)
        assert _match_signature(_DELIM_SPLIT_RE, value) == _match_signature(
            _DELIM_SPLIT_REFERENCE, value
        )


def test_decimal_pattern_matches_pre_change_groups() -> None:
    rng = random.Random(8786)
    alphabet = "$₩+-0123456789,.원abc \t"
    values = ["1", "1원", "1,234.50원", "₩-12.5", "원", "\uff11\uff12\uff13", "1 원"]
    values.extend(
        "".join(rng.choice(alphabet) for _ in range(rng.randrange(40))) for _ in range(500)
    )

    for value in values:
        assert _match_signature(_DECIMAL, value) == _match_signature(_DECIMAL_REFERENCE, value)


def test_pathological_email_and_required_field_inputs_finish_quickly() -> None:
    pathological_email = "a@" + "a" * 50_000 + " "
    started = perf_counter()
    assert _EMAIL_RE.fullmatch(pathological_email) is None
    assert perf_counter() - started < 1.0

    pathological_header = " " * 50_000 + "x"
    started = perf_counter()
    assert _strip_required_field_mark(pathological_header) == pathological_header
    assert perf_counter() - started < 1.0


def test_unchanged_delimiter_split_handles_a_long_delimiter_run_quickly() -> None:
    delimiters = "-_/:.| " * 7_000
    started = perf_counter()
    assert _DELIM_SPLIT_RE.split(delimiters) == ["", delimiters, ""]
    assert perf_counter() - started < 1.0
