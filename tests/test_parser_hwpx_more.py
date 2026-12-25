"""HWPX 어댑터 추가 회귀 시험."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from autoetl.parser.pipeline import inspect_document


def _build_spine_ordered_hwpx(path: Path) -> Path:
    """파일 이름과 manifest spine 순서가 다른 12섹션 HWPX를 만든다."""
    order = [10, 2, 1, 11, 3, 4, 5, 6, 7, 8, 9, 0]
    items = "".join(
        f'<opf:item id="s{number}" href="Contents/section{number}.xml" '
        f'media-type="application/xml"/>'
        for number in order
    )
    spine = "".join(f'<opf:itemref idref="s{number}"/>' for number in order)
    content_hpf = (
        '<opf:package xmlns:opf="http://www.idpf.org/2007/opf/">'
        '<opf:manifest><opf:item id="header" href="Contents/header.xml" '
        f'media-type="application/xml"/>{items}</opf:manifest>'
        f"<opf:spine>{spine}</opf:spine></opf:package>"
    )
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("Contents/content.hpf", content_hpf)
        zf.writestr(
            "Contents/header.xml",
            '<hh:head xmlns:hh="http://www.hancom.co.kr/hwpml/2011/head"><hh:refList/></hh:head>',
        )
        for number in range(12):
            width = 10000 + number * 100
            zf.writestr(
                f"Contents/section{number}.xml",
                '<hs:sec xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" '
                'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph">'
                f'<hp:p><hp:run><hp:secPr><hp:pagePr width="{width}" '
                f'height="20000"/></hp:secPr><hp:t>S{number}</hp:t></hp:run></hp:p>'
                "</hs:sec>",
            )
    return path


def test_hwpx_page_sizes_follow_manifest_spine_order(tmp_path: Path) -> None:
    """12섹션 문서의 페이지 크기는 파일명이 아니라 manifest spine 순서를 따라야 한다."""
    path = _build_spine_ordered_hwpx(tmp_path / "spine_order.hwpx")
    order = [10, 2, 1, 11, 3, 4, 5, 6, 7, 8, 9, 0]

    plan = inspect_document(path)

    assert len(plan.pages) == 12
    for page, section_number in zip(plan.pages, order, strict=True):
        assert page.page == order.index(section_number) + 1
        assert page.metrics.width_pt == pytest.approx(100.0 + section_number, abs=0.01)
