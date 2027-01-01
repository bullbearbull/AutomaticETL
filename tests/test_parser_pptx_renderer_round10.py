"""PPTX 렌더러와 엑셀 쓰기의 경계 입력 회귀 테스트."""

from __future__ import annotations

import subprocess
import zipfile
from pathlib import Path

import pytest

from autoetl.parser.adapters import ParserInputError
from autoetl.parser.pptx.renderer import LibreOfficePptxRenderer, convert_ppt_to_pptx
from autoetl.parser.xlsx_writer import XlsxSheet, XlsxText, write_xlsx_workbook


def test_dash_relative_ppt_path_is_not_read_as_an_option(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """대시로 시작하는 상대 경로는 LibreOffice 옵션이 아니라 파일로 넘긴다."""
    monkeypatch.chdir(tmp_path)
    source = Path("-deck.ppt")
    source.write_bytes(b"fake-ppt")
    binary = tmp_path / "soffice"
    binary.write_text("stub", encoding="utf-8")

    def _fake_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        if cmd[-1].startswith("-"):
            return subprocess.CompletedProcess(cmd, 1, stdout=b"", stderr=b"")
        out_dir = Path(cmd[cmd.index("--outdir") + 1])
        (out_dir / "-deck.pptx").write_bytes(b"converted")
        return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(subprocess, "run", _fake_run)

    converted = convert_ppt_to_pptx(source, Path("-out"), binary=str(binary))

    assert converted.read_bytes() == b"converted"


@pytest.mark.parametrize("timeout", [0, -1, float("nan"), float("inf"), True, "30"])
def test_invalid_timeout_is_rejected_before_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, timeout: object
) -> None:
    """잘못된 제한 시간은 외부 도구를 부르기 전에 거절한다."""
    source = tmp_path / "deck.ppt"
    source.write_bytes(b"fake-ppt")
    binary = tmp_path / "soffice"
    binary.write_text("stub", encoding="utf-8")
    calls: list[list[str]] = []

    def _fake_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(subprocess, "run", _fake_run)

    with pytest.raises(ParserInputError):
        convert_ppt_to_pptx(
            source,
            tmp_path / "out",
            binary=str(binary),
            timeout_seconds=timeout,  # type: ignore[arg-type]
        )
    with pytest.raises(ParserInputError):
        LibreOfficePptxRenderer(
            binary=str(binary),
            timeout_seconds=timeout,  # type: ignore[arg-type]
        )
    assert calls == []


def test_xlsx_write_follows_symlink_and_keeps_readonly_file(tmp_path: Path) -> None:
    """링크는 따라가 대상에 쓰고, 쓰기를 막아 둔 파일은 바꾸지 않는다."""
    target = tmp_path / "target.xlsx"
    target.write_bytes(b"old")
    link = tmp_path / "link.xlsx"
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("이 환경에서는 심볼릭 링크를 만들 수 없다.")

    write_xlsx_workbook(link, [XlsxSheet("s", [[XlsxText("값")]])])

    assert link.is_symlink()
    with zipfile.ZipFile(target) as zf:
        assert "xl/workbook.xml" in zf.namelist()

    readonly = tmp_path / "readonly.xlsx"
    readonly.write_bytes(b"old")
    readonly.chmod(0o444)
    sheets = [XlsxSheet("s", [[XlsxText("값")]])]
    with pytest.raises(PermissionError):
        write_xlsx_workbook(readonly, sheets)
    assert readonly.read_bytes() == b"old"
