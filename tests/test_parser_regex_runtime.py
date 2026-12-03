"""Behavior and runtime checks for parser regex hardening."""

from __future__ import annotations

import random
import re
from collections.abc import Callable
from time import perf_counter

from autoetl.parser.pdf.geometry import _cmap_block_matches
from autoetl.parser.pdf.layout import _CAPTION_FIGURE_RE, _CAPTION_TABLE_RE
from autoetl.parser.pdf.tables import _numeric_cell_match_end
from autoetl.parser.pptx.router import _LOCAL_PATH_RE, _normalize_heading_text
from autoetl.parser.vision import _deepseek_grounding_spans, _strip_deepseek_grounding_tags

# Original expressions are retained here to guard the exact pre-hardening behavior.
OLD_BFCHAR_BLOCK_RE = re.compile(r"beginbfchar\s+(.*?)\s+endbfchar", re.DOTALL)
OLD_BFRANGE_BLOCK_RE = re.compile(r"beginbfrange\s+(.*?)\s+endbfrange", re.DOTALL)
OLD_CAPTION_TABLE_RE = re.compile(
    r"^\s*(?:<|\[)?\s*(?:표|table|tbl\.?)\s*\d+(?:[-.]\d+)*\s*(?:>|\]|:|\.)?",
    re.IGNORECASE,
)
OLD_CAPTION_FIGURE_RE = re.compile(
    r"^\s*(?:<|\[)?\s*(?:그림|도표|차트|figure|fig\.?)\s*\d+(?:[-.]\d+)*\s*(?:>|\]|:|\.)?",
    re.IGNORECASE,
)
OLD_NUMERIC_CELL_RE = re.compile(r"^[\s₩$€¥£+\-±~≈(]*\d[\d,./:\-\s%]*[원개명건회배조억만천%)]*$")
OLD_LOCAL_PATH_RE = re.compile(
    r"^(?:[A-Za-z]:[\\/]|/(?:Users|home|var|tmp|mnt|opt)/|file://)",
    re.IGNORECASE,
)
OLD_HEADING_WHITESPACE_RE = re.compile(r"\s*\r?\n\s*")
OLD_DEEPSEEK_GROUNDING_RE = re.compile(
    r"<\|ref\|>.*?<\|/ref\|>\s*<\|det\|>.*?<\|/det\|>\s*",
    re.DOTALL,
)


def _signature(pattern: re.Pattern[str], text: str) -> tuple[object, ...] | None:
    match = pattern.match(text)
    if match is None:
        return None
    return match.span(), match.group(0), match.groups(), match.groupdict()


def _random_strings(seed: int, count: int) -> list[str]:
    rng = random.Random(seed)
    pieces = (
        "beginbfchar",
        "endbfchar",
        "beginbfrange",
        "endbfrange",
        "<|ref|>",
        "<|/ref|>",
        "<|det|>",
        "<|/det|>",
        "<",
        ">",
        "[",
        "]",
        "표",
        "Table",
        "tbl.",
        "그림",
        "Figure",
        "2.1",
        "A",
        "1",
        "%",
        ")",
        "원",
        " ",
        "\t",
        "\r",
        "\n",
        "\u00a0",
        "\u2003",
        "\x1c",
        "x",
        "\\",
        "/",
    )
    return ["".join(rng.choice(pieces) for _ in range(rng.randrange(30))) for _ in range(count)]


def test_cmap_block_matches_preserve_spans_and_groups() -> None:
    cases = [
        "beginbfchar\n<01> <0041>\nendbfchar",
        "beginbfchar \t\n<01> <0041>  \nendbfchar trailing",
        "beginbfchar beginbfchar\nbody\nendbfchar",
        "beginbfchar  endbfchar",
        "beginbfchar endbfchar",
        "beginbfrange\n<01> <03> <0041>\nendbfrange",
        "beginbfchar\n\nendbfchar beginbfchar\nnext\nendbfchar",
        "beginbfcharX beginbfchar \ncontent\nendbfchar",
    ]
    for text in [*cases, *_random_strings(8786, 500)]:
        for begin, end, old_pattern in (
            ("beginbfchar", "endbfchar", OLD_BFCHAR_BLOCK_RE),
            ("beginbfrange", "endbfrange", OLD_BFRANGE_BLOCK_RE),
        ):
            new = [
                ((start, finish), (group_start, group_end), group)
                for start, finish, group_start, group_end, group in _cmap_block_matches(
                    text, begin, end
                )
            ]
            old_with_group_spans = [
                (match.span(), match.span(1), match.group(1))
                for match in old_pattern.finditer(text)
            ]
            assert new == old_with_group_spans


def test_caption_regexes_preserve_match_and_sub_results() -> None:
    cases = [
        "Table 1: Revenue",
        "  [ 표 2-1 ] Notes",
        "<figure 3.2> Caption",
        "그림 4.1. 설명",
        "not a table 1",
        "    x",
    ]
    for text in [*cases, *_random_strings(6035, 500)]:
        for old, new in (
            (OLD_CAPTION_TABLE_RE, _CAPTION_TABLE_RE),
            (OLD_CAPTION_FIGURE_RE, _CAPTION_FIGURE_RE),
        ):
            assert _signature(new, text) == _signature(old, text)
            assert new.sub("#", text) == old.sub("#", text)


def test_numeric_cell_scanner_preserves_match_semantics() -> None:
    cases = [
        "1",
        " ₩-1,234.50%",
        "1%2",
        "1%원%)",
        "1원2",
        "١٢٣",
        "\uff11\uff12\uff13",
        "1원\n",
        "1\n",
        "(약) 2",
        "",
    ]
    for text in [*cases, *_random_strings(6353, 1_000)]:
        match = OLD_NUMERIC_CELL_RE.match(text)
        old = None if match is None else (match.span(), match.group(0), match.groups())
        end = _numeric_cell_match_end(text)
        new = None if end is None else ((0, end), text[:end], ())
        assert new == old


def test_local_path_regex_preserves_match_semantics() -> None:
    cases = [
        "C:\\Users\\a.png",
        "C:/Users/a.png",
        "/tmp/a",
        "file://x",
        "x\\y",
        "\u212a:\\Users\\a.png",
        "\u017f:\\Users\\a.png",
        "D:/data/a.pdf",
    ]
    for text in [*cases, *_random_strings(5869, 500)]:
        assert _signature(_LOCAL_PATH_RE, text) == _signature(OLD_LOCAL_PATH_RE, text)
        assert _LOCAL_PATH_RE.sub("#", text) == OLD_LOCAL_PATH_RE.sub("#", text)


def test_heading_normalization_preserves_sub_results() -> None:
    cases = ["a\nb", "a\r\nb", "a\n\n b", "a\rb", "  a\t\n b  ", "\n"]
    for text in [*cases, *_random_strings(8787, 1_000)]:
        old = OLD_HEADING_WHITESPACE_RE.sub(" ", text).strip()
        assert _normalize_heading_text(text) == old


def test_deepseek_grounding_removal_preserves_spans_and_sub_results() -> None:
    cases = [
        "before<|ref|>label<|/ref|><|det|>box<|/det|>after",
        "<|ref|>x<|/ref|> \t<|det|>y<|/det|> \n tail",
        "<|ref|><|ref|>x<|/ref|><|det|><|/det|>",
        "<|ref|>incomplete<|det|>box<|/det|>",
        "<|ref|>a<|/ref|> nope <|/ref|><|det|>box<|/det|>",
    ]
    for text in [*cases, *_random_strings(8788, 1_000)]:
        old_spans = [match.span() for match in OLD_DEEPSEEK_GROUNDING_RE.finditer(text)]
        assert _deepseek_grounding_spans(text) == old_spans
        assert _strip_deepseek_grounding_tags(text) == OLD_DEEPSEEK_GROUNDING_RE.sub("", text)


def test_deepseek_grounding_removal_handles_tag_heavy_input() -> None:
    pieces = (
        "<|ref|>label<|/ref|><|det|>box<|/det|>",
        "<|ref|>",
        "<|/ref|>",
        "<|det|>",
        "<|/det|>",
        "<|ref|>x<|/ref|> \t",
        "<|det|>y<|/det|> \n",
        "<|grounding|>",
        "text",
        " ",
    )
    rng = random.Random(9137)
    cases = ["".join(rng.choice(pieces) for _ in range(400)) for _ in range(50)]
    cases.append("<|ref|><|/ref|><|det|><|/det|>" * 500)
    cases.append("<|ref|>a<|/ref|><|det|>b<|/det|> " * 500)
    for text in cases:
        old_spans = [match.span() for match in OLD_DEEPSEEK_GROUNDING_RE.finditer(text)]
        assert _deepseek_grounding_spans(text) == old_spans
        assert _strip_deepseek_grounding_tags(text) == OLD_DEEPSEEK_GROUNDING_RE.sub("", text)


def _assert_completes_under_one_second(operation: Callable[[], object]) -> None:
    start = perf_counter()
    operation()
    assert perf_counter() - start < 1.0


def test_hardened_patterns_complete_quickly_on_pathological_inputs() -> None:
    long_spaces = " " * 50_000 + "x"
    repeated_cmap_starts = "beginbfchar " * 5_000
    repeated_range_starts = "beginbfrange " * 5_000
    repeated_ref_starts = "<|ref|>" * 5_000
    repeated_percent = "1" + "%" * 50_000 + "x"

    _assert_completes_under_one_second(lambda: _CAPTION_TABLE_RE.match(long_spaces))
    _assert_completes_under_one_second(lambda: _CAPTION_FIGURE_RE.match(long_spaces))
    _assert_completes_under_one_second(lambda: _normalize_heading_text(long_spaces))
    _assert_completes_under_one_second(lambda: _numeric_cell_match_end(repeated_percent))
    _assert_completes_under_one_second(
        lambda: _cmap_block_matches(repeated_cmap_starts, "beginbfchar", "endbfchar")
    )
    _assert_completes_under_one_second(
        lambda: _cmap_block_matches(repeated_range_starts, "beginbfrange", "endbfrange")
    )
    _assert_completes_under_one_second(lambda: _strip_deepseek_grounding_tags(repeated_ref_starts))
