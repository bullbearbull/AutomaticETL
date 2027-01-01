"""`autoetl folder` 명령."""

from __future__ import annotations

import json
import time
import unicodedata
from pathlib import Path

import pytest

from autoetl import cli
from autoetl.folder import command, sync
from autoetl.folder.lock import writer_lock
from autoetl.folder.places import read_settings, workspace_for
from tests._folder_helpers import FORM, write_docx, write_xlsx


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("AUTOETL_FOLDERS_DIR", str(tmp_path / "stores"))
    monkeypatch.setattr(sync, "_ANSWER_WAIT_SECONDS", 0.0)
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)
    real = sync.FolderSync

    def quick(workspace: object, *, mask_personal: bool) -> object:
        return real(workspace, mask_personal=mask_personal, settle_seconds=0.0)  # type: ignore[arg-type]

    monkeypatch.setattr(command, "FolderSync", quick)
    folder = tmp_path / "자료"
    folder.mkdir()
    for month in (1, 2):
        text = f"날짜,전화번호\n2031-0{month}-01,010-0000-000{month}\n"
        (folder / f"상담_{month}월.csv").write_text(text, encoding="utf-8")
    return folder


def _run(*args: str) -> int:
    return cli.main(["folder", *args])


def _status(capsys: pytest.CaptureFixture[str]) -> dict[str, list[dict[str, object]]]:
    capsys.readouterr()
    assert _run("status", "--json") == 0
    found: dict[str, list[dict[str, object]]] = json.loads(capsys.readouterr().out)
    return found


def test_choosing_a_folder_then_tidying_it(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run("set", str(folder)) == 0
    assert "가려 저장" in capsys.readouterr().out
    write_docx(folder / "안내.docx", "지어낸 글")
    write_xlsx(folder / "양식.xlsx", 신청서=FORM)
    (folder / "사본.csv").write_bytes((folder / "상담_1월.csv").read_bytes())
    (folder / "메모.txt").write_text("글", encoding="utf-8")
    assert _run("sync") == 0

    out = capsys.readouterr().out
    for text in ("표 2개", "가린 컬럼: 전화번호", "문서 1개", "확인할 것 2개", "넣지 못함 1개"):
        assert text in out
    assert "상담_1월.csv: 사본.csv와 내용이 같음" in out
    status = _status(capsys)
    (join,) = [one for one in status["questions"] if one["kind"] == "join"]
    assert f"autoetl folder answer {join['id']} together" in out

    assert _run("answer", str(join["id"]), "together", "--name", "상담") == 0
    out = capsys.readouterr().out
    assert "상담: 2행" in out
    assert f"autoetl folder answer {join['id']} apart" in out
    assert _run("answer", "gone", "nothing") == 1
    assert "답해 주세요" in capsys.readouterr().err


def test_a_deleted_file_can_be_kept_by_name(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _run("set", str(folder))
    _run("sync")
    for file in folder.iterdir():
        file.unlink()
    assert _run("sync") == 0
    assert _run("answer", "gone", "keep", "--file", "상담_1월.csv") == 0
    assert _run("answer", "gone", "remove") == 0
    assert "폴더에는 없지만 그대로 둔 파일 1개" in capsys.readouterr().out
    assert [table["files"] for table in _status(capsys)["tables"]] == [["상담_1월.csv"]]


def test_names_made_on_a_mac_are_printed_whole(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (folder / unicodedata.normalize("NFD", "깨진.xlsx")).write_text("엑셀이 아님", "utf-8")
    file = folder / unicodedata.normalize("NFD", "비용.csv")
    file.write_text("번호,비용\n1,2\n2,3\n", "utf-8")
    _run("set", str(folder))
    _run("sync")
    file.unlink()
    capsys.readouterr()
    _run("sync")
    out = capsys.readouterr().out
    assert "  깨진.xlsx: " in out
    assert "      - 비용.csv" in out


def test_masking_can_be_turned_off(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run("set", str(folder), "--no-mask-pii") == 0
    assert "그대로 저장" in capsys.readouterr().out
    _run("sync")
    assert all(not table["masked_columns"] for table in _status(capsys)["tables"])
    # 폴더만 다시 고르면 가리는 방법은 그대로 둔다.
    _run("set", str(folder))
    assert not read_settings().mask_personal
    _run("set", "--mask-pii")
    assert read_settings().mask_personal
    assert read_settings().folder == folder.resolve()
    _run("sync")
    assert all(table["masked_columns"] for table in _status(capsys)["tables"])


def test_another_folder_for_this_time_only(
    folder: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run("sync", "--folder", str(folder), "--json") == 0
    assert len(json.loads(capsys.readouterr().out)["tables"]) == 2
    assert read_settings().folder != folder
    assert _run("sync", "--folder", str(tmp_path / "없음")) == 1
    assert "폴더가 없습니다" in capsys.readouterr().err
    assert _run("rebuild", "--folder", str(folder)) == 0
    assert _run("retry", "--folder", str(folder)) == 0


def test_a_busy_or_missing_folder_is_reported(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _run("set", str(folder))
    _run("sync")
    with writer_lock(workspace_for(folder).lock_file):
        assert _run("sync") == 1
    assert "정리하고 있습니다" in capsys.readouterr().err
    folder.rename(folder.with_name("옮김"))
    assert _run("sync") == 1
    assert "열 수 없습니다" in capsys.readouterr().err
    assert _run("status") == 0


def test_an_unexpected_error_hides_its_text(
    folder: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: object) -> None:
        raise ValueError("비밀 값")

    monkeypatch.setattr(command, "open_folder", broken)
    assert _run("status") == 3
    err = capsys.readouterr().err
    assert "ValueError" in err
    assert "비밀 값" not in err
