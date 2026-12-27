"""구형 오피스 변환기 6차 회귀 테스트."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from autoetl.parser.adapters import ParserInputError
from autoetl.parser.legacy import converter
from autoetl.parser.legacy.converter import convert_legacy_office_document


def _write_output(cmd: list[str], data: bytes) -> None:
    """가짜 LibreOffice처럼 출력 폴더에 변환 파일을 쓴다."""
    out_dir = Path(cmd[cmd.index("--outdir") + 1])
    fmt = cmd[cmd.index("--convert-to") + 1]
    (out_dir / f"{Path(cmd[-1]).stem}.{fmt}").write_bytes(data)


def test_leading_dash_source_is_not_passed_as_an_option(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """대시로 시작하는 상대 경로 원본이 옵션처럼 넘어가지 않는다."""
    monkeypatch.chdir(tmp_path)
    src = Path("-가상 문서.doc")
    src.write_bytes(b"fake-doc")
    seen: dict[str, Any] = {}

    def fake_run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        seen["cmd"] = cmd
        _write_output(cmd, b"converted")
        return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(converter, "find_libreoffice_binary", lambda _b: "/fake/soffice")
    monkeypatch.setattr(subprocess, "run", fake_run)

    result = convert_legacy_office_document(src, "docx", tmp_path / "out")

    assert not seen["cmd"][-1].startswith("-")
    assert Path(seen["cmd"][-1]).is_file()
    assert result.read_bytes() == b"converted"


def test_failed_run_does_not_delete_another_runs_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """동시에 끝난 다른 실행의 성공 결과를 실패한 실행이 지우지 않는다."""
    src = tmp_path / "가상 문서.doc"
    src.write_bytes(b"fake-doc")
    out_dir = tmp_path / "out"
    calls = 0

    def fake_run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        nonlocal calls
        calls += 1
        if calls == 1:
            # 바깥 실행이 도는 동안 같은 출력으로 다른 실행이 먼저 성공한다.
            convert_legacy_office_document(src, "docx", out_dir)
            return subprocess.CompletedProcess(cmd, 3, stdout=b"", stderr=b"")
        _write_output(cmd, b"other-run")
        return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(converter, "find_libreoffice_binary", lambda _b: "/fake/soffice")
    monkeypatch.setattr(subprocess, "run", fake_run)

    with pytest.raises(ParserInputError, match="exit=3"):
        convert_legacy_office_document(src, "docx", out_dir)

    assert (out_dir / "가상 문서.docx").read_bytes() == b"other-run"


def test_empty_conversion_output_is_rejected_and_stale_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """종료 코드 0이어도 빈 결과 파일은 성공으로 보지 않는다."""
    src = tmp_path / "가상 문서.doc"
    src.write_bytes(b"fake-doc")
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    stale = out_dir / "가상 문서.docx"
    stale.write_bytes(b"stale")

    def fake_run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        _write_output(cmd, b"")
        return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(converter, "find_libreoffice_binary", lambda _b: "/fake/soffice")
    monkeypatch.setattr(subprocess, "run", fake_run)

    with pytest.raises(ParserInputError, match="비어 있다"):
        convert_legacy_office_document(src, "docx", out_dir)

    assert stale.read_bytes() == b"stale"


def test_symlinked_source_keeps_its_own_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """이름이 다른 심볼릭 링크를 넘겨도 링크 이름으로 결과를 받는다."""
    original = tmp_path / "원본.doc"
    original.write_bytes(b"fake-doc")
    alias = tmp_path / "별칭.doc"
    try:
        alias.symlink_to(original)
    except OSError:
        pytest.skip("심볼릭 링크를 만들 수 없는 환경")

    def fake_run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        _write_output(cmd, b"converted")
        return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(converter, "find_libreoffice_binary", lambda _b: "/fake/soffice")
    monkeypatch.setattr(subprocess, "run", fake_run)

    result = convert_legacy_office_document(alias, "docx", tmp_path / "out")

    assert result.name == "별칭.docx"
    assert result.read_bytes() == b"converted"
