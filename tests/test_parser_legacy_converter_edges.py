"""구형 오피스 변환기(`autoetl.parser.legacy.converter`) 오류·빈 입력·경계 값 엣지 테스트.

실제 LibreOffice 없이 `find_libreoffice_binary`와 `subprocess.run`을 가짜 객체로 대체해
변환 성공/실패/타임아웃/결과 누락 경로를 작은 합성 입력으로 검증한다.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from autoetl.parser.adapters import ParserInputError
from autoetl.parser.legacy import converter
from autoetl.parser.legacy.converter import convert_legacy_office_document


def _fake_completed(cmd: list[str], returncode: int) -> subprocess.CompletedProcess[bytes]:
    return subprocess.CompletedProcess(cmd, returncode, stdout=b"", stderr=b"")


def test_missing_source_file_raises(tmp_path: Path) -> None:
    """존재하지 않는 원본 파일은 즉시 `ParserInputError`로 차단된다."""
    with pytest.raises(ParserInputError, match="존재하지 않는다"):
        convert_legacy_office_document(tmp_path / "missing.doc", "docx", tmp_path / "out")


def test_source_path_must_be_a_file(tmp_path: Path) -> None:
    """디렉터리는 파일이 아니므로 변환 대상에서 제외된다."""
    with pytest.raises(ParserInputError, match="존재하지 않는다"):
        convert_legacy_office_document(tmp_path, "docx", tmp_path / "out")


@pytest.mark.parametrize("fmt", ["", "   ", ".", " . "])
def test_empty_target_format_raises(tmp_path: Path, fmt: str) -> None:
    """공백·점만 있는 대상 형식은 정규화 후 빈 문자열이 되어 차단된다."""
    src = tmp_path / "sample.doc"
    src.write_bytes(b"fake-doc-bytes")
    with pytest.raises(ParserInputError, match="비어 있다"):
        convert_legacy_office_document(src, fmt, tmp_path / "out")


def test_missing_libreoffice_binary_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """PATH에 LibreOffice가 없으면 변환을 시도하지 않고 차단한다."""
    src = tmp_path / "sample.doc"
    src.write_bytes(b"fake-doc-bytes")
    monkeypatch.setattr(converter, "find_libreoffice_binary", lambda _binary: None)
    with pytest.raises(ParserInputError, match="LibreOffice"):
        convert_legacy_office_document(src, "docx", tmp_path / "out")


def test_successful_conversion_normalizes_format_and_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """성공 경로: 형식 정규화(` .DOCX `→`docx`)·헤드리스 명령·중첩 출력 디렉터리 생성."""
    src = tmp_path / "sample.doc"
    src.write_bytes(b"fake-doc-bytes")
    out_dir = tmp_path / "nested" / "out"
    seen: dict[str, Any] = {}

    def fake_find(binary: str | None) -> str | None:
        seen["binary"] = binary
        return "/fake/bin/soffice"

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        seen["cmd"] = cmd
        seen["kwargs"] = kwargs
        fmt = cmd[cmd.index("--convert-to") + 1]
        target = Path(cmd[cmd.index("--outdir") + 1])
        (target / f"{src.stem}.{fmt}").write_bytes(b"converted-docx")
        return _fake_completed(cmd, 0)

    monkeypatch.setattr(converter, "find_libreoffice_binary", fake_find)
    monkeypatch.setattr(subprocess, "run", fake_run)

    result = convert_legacy_office_document(
        src, " .DOCX ", out_dir, binary="/custom/soffice", timeout_seconds=1.5
    )

    assert result == out_dir / "sample.docx"
    assert result.read_bytes() == b"converted-docx"
    assert seen["binary"] == "/custom/soffice"
    cmd = seen["cmd"]
    assert cmd[0] == "/fake/bin/soffice"
    assert "--headless" in cmd
    assert "--convert-to" in cmd
    assert cmd[cmd.index("--convert-to") + 1] == "docx"
    assert cmd[-1] == str(src)
    assert any(arg.startswith("-env:UserInstallation=file://") for arg in cmd)
    assert seen["kwargs"]["timeout"] == 1.5
    assert seen["kwargs"]["capture_output"] is True
    assert seen["kwargs"]["check"] is False


def test_str_paths_are_accepted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`Path` 대신 문자열 경로 입력도 동일하게 동작한다."""
    src = tmp_path / "strpath.ppt"
    src.write_bytes(b"fake-ppt-bytes")
    monkeypatch.setattr(converter, "find_libreoffice_binary", lambda _binary: "/fake/soffice")

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        target = Path(cmd[cmd.index("--outdir") + 1])
        (target / "strpath.pptx").write_bytes(b"converted")
        return _fake_completed(cmd, 0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    result = convert_legacy_office_document(str(src), "pptx", str(tmp_path / "out"))
    assert result == tmp_path / "out" / "strpath.pptx"


def test_nonzero_exit_code_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """변환 프로세스가 비정상 종료하면 종료 코드를 포함한 오류가 발생한다."""
    src = tmp_path / "broken.doc"
    src.write_bytes(b"fake-doc-bytes")
    monkeypatch.setattr(converter, "find_libreoffice_binary", lambda _binary: "/fake/soffice")
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kwargs: _fake_completed(cmd, 3))
    with pytest.raises(ParserInputError, match="exit=3"):
        convert_legacy_office_document(src, "docx", tmp_path / "out")


def test_missing_conversion_output_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """종료 코드 0이어도 결과 파일이 없으면 오류로 처리한다."""
    src = tmp_path / "no_output.doc"
    src.write_bytes(b"fake-doc-bytes")
    monkeypatch.setattr(converter, "find_libreoffice_binary", lambda _binary: "/fake/soffice")
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kwargs: _fake_completed(cmd, 0))
    with pytest.raises(ParserInputError, match="찾을 수 없다"):
        convert_legacy_office_document(src, "docx", tmp_path / "out")


def test_subprocess_oserror_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """프로세스 실행 자체가 실패(OSError)하면 원인을 연결해 차단한다."""
    src = tmp_path / "exec_fail.hwp"
    src.write_bytes(b"fake-hwp-bytes")
    monkeypatch.setattr(converter, "find_libreoffice_binary", lambda _binary: "/fake/soffice")

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        raise OSError("exec format error")

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(ParserInputError, match="변환이 실패했다") as excinfo:
        convert_legacy_office_document(src, "pdf", tmp_path / "out")
    assert isinstance(excinfo.value.__cause__, OSError)


def test_subprocess_timeout_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """변환 타임아웃도 `ParserInputError`로 승격된다."""
    src = tmp_path / "slow.doc"
    src.write_bytes(b"fake-doc-bytes")
    monkeypatch.setattr(converter, "find_libreoffice_binary", lambda _binary: "/fake/soffice")

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        raise subprocess.TimeoutExpired(cmd="soffice", timeout=0.01)

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(ParserInputError, match="변환이 실패했다") as excinfo:
        convert_legacy_office_document(src, "docx", tmp_path / "out", timeout_seconds=0.01)
    assert isinstance(excinfo.value.__cause__, subprocess.TimeoutExpired)


def test_default_binary_lookup_and_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """기본값 호출은 binary=None 탐색과 60초 타임아웃을 사용한다."""
    src = tmp_path / "defaults.doc"
    src.write_bytes(b"fake-doc-bytes")
    seen: dict[str, Any] = {}

    def fake_find(binary: str | None) -> str | None:
        seen["binary"] = binary
        return "/fake/soffice"

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        seen["timeout"] = kwargs["timeout"]
        (tmp_path / "out" / "defaults.docx").write_bytes(b"ok")
        return _fake_completed(cmd, 0)

    monkeypatch.setattr(converter, "find_libreoffice_binary", fake_find)
    monkeypatch.setattr(subprocess, "run", fake_run)
    result = convert_legacy_office_document(src, "docx", tmp_path / "out")
    assert result.is_file()
    assert seen["binary"] is None
    assert seen["timeout"] == 60.0
