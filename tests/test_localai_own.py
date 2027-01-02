"""내려받은 AI를 받고, 켜고, 지우는 일(모두 지어낸 파일)."""

from __future__ import annotations

import platform
import shutil
import ssl
import subprocess
import sys
import time
import urllib.error
from collections import namedtuple
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from autoetl.folder.lock import writer_lock
from autoetl.localai import LocalAiError, catalog, fetch, keeper, own, servers
from autoetl.localai.catalog import Download
from autoetl.user_dirs import data_dir
from tests._fake_own_ai import FakeOwnAi, FileServer, fake_own_ai, file_server, hosted

_SHAPE = {"type": "object", "properties": {"answer": {"enum": ["계약서", "보고서"]}}}
_CONTENT = bytes(range(256)) * 40


def _go_on(*_sizes: int) -> bool:
    return True


@pytest.fixture
def files() -> Iterator[FileServer]:
    with file_server() as server:
        yield server


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeOwnAi]:
    with fake_own_ai(tmp_path / "ai", monkeypatch) as made:
        yield made


# 파일 하나 받기


def test_a_file_is_fetched_once(files: FileServer, tmp_path: Path) -> None:
    source, target = hosted(files, "a.gguf", _CONTENT), tmp_path / "a.gguf"
    told: list[int] = []

    def tell(done: int) -> bool:
        told.append(done)
        return True

    assert fetch.fetch(source, target, tell)
    assert target.read_bytes() == _CONTENT
    assert (told[0], told[-1]) == (0, len(_CONTENT))
    assert fetch.fetched_bytes(target) == len(_CONTENT)
    assert fetch.fetch(source, target, tell)
    assert files.asked == ["/a.gguf bytes=0-"]


def test_a_cut_download_goes_on_from_where_it_was(files: FileServer, tmp_path: Path) -> None:
    source, target = hosted(files, "a.gguf", _CONTENT), tmp_path / "a.gguf"
    files.most = 4000
    assert fetch.fetch(source, target, _go_on)
    assert target.read_bytes() == _CONTENT
    assert files.asked == [f"/a.gguf bytes={start}-" for start in (0, 4000, 8000)]


def test_a_server_that_cannot_go_on_starts_over(files: FileServer, tmp_path: Path) -> None:
    source, target = hosted(files, "a.gguf", _CONTENT), tmp_path / "a.gguf"
    files.resumes = False
    fetch.part_of(target).write_bytes(_CONTENT[:500])
    assert fetch.fetch(source, target, _go_on)
    assert target.read_bytes() == _CONTENT


def test_stopping_keeps_what_is_here(files: FileServer, tmp_path: Path) -> None:
    source, target = hosted(files, "a.gguf", _CONTENT), tmp_path / "a.gguf"
    files.most = 4000
    assert not fetch.fetch(source, target, lambda done: done < 4000)
    assert not target.exists()
    assert fetch.fetched_bytes(target) == 4000
    assert not fetch.fetch(source, target, lambda _done: False)


@pytest.mark.parametrize("sent", [_CONTENT[:-1] + b"?", _CONTENT + b"?"])
def test_another_file_than_the_known_one_is_thrown_away(
    files: FileServer, tmp_path: Path, sent: bytes
) -> None:
    source, target = hosted(files, "a.gguf", _CONTENT), tmp_path / "a.gguf"
    files.files["/a.gguf"] = sent
    with pytest.raises(LocalAiError, match="달라 지웠습니다"):
        fetch.fetch(source, target, _go_on)
    assert not target.exists()
    assert fetch.fetched_bytes(target) == 0


def test_why_a_download_failed_is_said(
    files: FileServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, target = hosted(files, "a.gguf", _CONTENT), tmp_path / "a.gguf"
    files.most = 0
    with pytest.raises(LocalAiError, match="이어서 받습니다"):
        fetch.fetch(source, target, _go_on)
    with pytest.raises(LocalAiError, match="HTTP 404"):
        fetch.fetch(Download(f"{files.url}/none", 5, ""), target, _go_on)
    with pytest.raises(LocalAiError, match="연결이 끊겼습니다"):
        fetch.fetch(Download("http://127.0.0.1:9/a", 5, ""), target, _go_on)
    untrusted = ssl.SSLCertVerificationError("x")
    assert "인증서" in fetch._refused(urllib.error.URLError(untrusted))
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda _folder: usage(9, 9, 10**9))
    with pytest.raises(LocalAiError, match=r"1\.2GB를 비운"):
        fetch.fetch(source, target, _go_on)


def test_the_certificates_of_a_mac_are_used_too(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    bundle = ssl.get_default_verify_paths().cafile
    if bundle is None:
        pytest.skip("인증서 묶음이 없는 컴퓨터")
    monkeypatch.setattr(fetch, "_MAC_CERTIFICATES", Path(bundle))
    assert fetch._certificates().cert_store_stats()["x509_ca"] > 0


# 받을 수 있는 것


@pytest.mark.parametrize(
    ("system", "machine", "file"),
    [
        ("darwin", "arm64", "macos-arm64.tar.gz"),
        ("darwin", "x86_64", None),
        ("linux", "x86_64", "ubuntu-x64.tar.gz"),
        ("linux", "aarch64", "ubuntu-arm64.tar.gz"),
        ("win32", "AMD64", "win-cpu-x64.zip"),
        ("win32", "ARM64", "win-cpu-arm64.zip"),
    ],
)
def test_each_computer_gets_its_own_program(
    monkeypatch: pytest.MonkeyPatch, system: str, machine: str, file: str | None
) -> None:
    monkeypatch.setattr(sys, "platform", system)
    monkeypatch.setattr(platform, "machine", lambda: machine)
    found = catalog.program()
    assert (found and found.url.partition("-bin-")[2]) == file


def test_downloads_are_pinned() -> None:
    every = [*catalog._PROGRAMS.values(), *(one.download for one in catalog.OWN_MODELS)]
    for one in every:
        assert one.url.startswith("https://")
        assert len(one.sha256) == 64
        assert one.size_bytes > 10_000_000
    assert len({one.file for one in every}) == len(every)
    assert catalog.find_model(" E2B ") is catalog.find_model("gemma 4 e2b")
    assert catalog.find_model("e2") is None


def test_large_files_stay_on_this_computer(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("AUTOETL_AI_DIR", raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setattr(sys, "platform", "win32")
    assert own.ai_dir() == tmp_path / "local" / "autoetl" / "ai"
    monkeypatch.delenv("LOCALAPPDATA")
    assert data_dir() == tmp_path / "AppData" / "Local"
    monkeypatch.setattr(sys, "platform", "darwin")
    assert data_dir() == tmp_path / "Library" / "Application Support"
    monkeypatch.setattr(sys, "platform", "linux")
    assert data_dir() == tmp_path / "data"
    monkeypatch.delenv("XDG_DATA_HOME")
    assert data_dir() == tmp_path / ".local" / "share"


# 모델과 실행 파일 받기


def test_a_wanted_ai_is_fetched_with_its_program(fake: FakeOwnAi) -> None:
    model = fake.full
    total = own.total_bytes(model)
    assert total == model.download.size_bytes + fake.program.size_bytes
    assert own.bytes_left(model) == total
    assert own.spare_bytes() == 0
    assert not own.is_wanted(model)
    own.want(model)
    assert own.is_wanted(model)
    assert not own.is_wanted(fake.small)
    old = fake.folder / "programs" / "llama-b1-bin-here"
    old.mkdir(parents=True)
    (old / "llama-server").write_bytes(b"old")

    told: list[tuple[int, int]] = []

    def tell(done: int, of: int) -> bool:
        told.append((done, of))
        return True

    assert own.get(model, tell)
    assert told[-1] == (total, total)
    assert [done for done, _ in told] == sorted(done for done, _ in told)
    assert own.is_here(model)
    assert not own.is_wanted(model)
    assert own.bytes_left(model) == 0
    assert own.bytes_left(fake.small) == fake.small.download.size_bytes
    programs = list((fake.folder / "programs").iterdir())
    assert [one.name for one in programs] == ["llama-b2-bin-here"]
    kept = {one.name for one in programs[0].iterdir()}
    libraries = {"libggml.so.1.3"} | (set() if sys.platform == "win32" else {"libggml.so"})
    assert kept == {own._PROGRAM_NAME, "LICENSE"} | libraries

    # 받아 둔 것을 다시 고르면 받지 않는다.
    own.want(model)
    assert not own.is_wanted(model)
    asked = len(fake.files.asked)
    assert own.get(model, tell)
    assert len(fake.files.asked) == asked


def test_another_ai_chosen_while_one_arrives_is_still_wanted(fake: FakeOwnAi) -> None:
    own.want(fake.full)

    def tell(done: int, total: int) -> bool:
        if done == total:
            own.want(fake.small)
        return True

    assert own.get(fake.full, tell)
    assert own.is_wanted(fake.small)
    assert not own.is_wanted(fake.full)
    own.remove(fake.small)
    assert own.is_wanted(fake.small)


def test_a_stopped_download_is_kept_and_can_be_removed(fake: FakeOwnAi) -> None:
    fake.files.most = 1000
    own.want(fake.full)
    assert not own.get(fake.full, lambda done, _total: done < 1000)
    assert own.is_wanted(fake.full)
    assert own.spare_bytes() == 1000
    assert own.spare_bytes(fake.full) == 0
    # 한 번에 다 오면 멈출 틈이 없으므로, 모델은 앞부분만 보낸다.
    fake.files.most = 500
    assert not own.get(fake.full, lambda done, _total: done <= fake.program.size_bytes)
    mine = fake.folder / "models" / "mine.gguf"
    mine.write_bytes(b"x")
    assert own.spare_bytes() > 1
    own.remove()
    assert own.spare_bytes() == 0
    assert not own.is_wanted(fake.full)
    assert mine.exists()


def test_files_that_move_while_being_counted_are_skipped(
    fake: FakeOwnAi, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = fake.folder / "programs" / "llama-b1.new"
    folder.mkdir(parents=True)
    (folder / "프로그램").write_bytes(b"1234")
    assert own.spare_bytes() == 4

    # 받는 일이 다 꺼낸 폴더를 제자리로 옮기는 순간.
    listed = own._spare(None)
    folder.replace(folder.with_suffix(""))
    monkeypatch.setattr(own, "_spare", lambda _in_use: listed)
    assert own.spare_bytes() == 0


def test_what_is_in_use_is_not_removed(fake: FakeOwnAi) -> None:
    for model in (fake.full, fake.small):
        own.get(model, _go_on)
    assert own.spare_bytes(fake.small) == fake.full.download.size_bytes
    own.remove(fake.small)
    assert own.is_here(fake.small)
    assert not own.is_here(fake.full)
    assert own.spare_bytes(fake.small) == 0


def test_one_program_at_a_time_changes_the_files(
    fake: FakeOwnAi, monkeypatch: pytest.MonkeyPatch
) -> None:
    own.want(fake.full)
    monkeypatch.setattr(own, "_REMOVE_WAIT_SECONDS", 0.0)
    with writer_lock(fake.folder / "files.lock") as mine:
        assert mine
        with pytest.raises(LocalAiError, match="다른 창"):
            own.get(fake.full, _go_on)
        with pytest.raises(LocalAiError, match="다른 창"):
            own.remove()

    def refused(*_given: object, **_named: object) -> None:
        raise PermissionError

    own.get(fake.full, _go_on)
    with monkeypatch.context() as patched:
        patched.setattr(Path, "unlink", refused)
        with pytest.raises(LocalAiError, match="지우지 못했습니다"):
            own.remove()
    with monkeypatch.context() as patched:
        patched.setattr(own, "fetch", refused)
        with pytest.raises(LocalAiError, match="PermissionError"):
            own.get(fake.small, _go_on)


def test_a_computer_without_a_program_cannot_get_an_ai(
    fake: FakeOwnAi, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(catalog, "program", lambda: None)
    with pytest.raises(LocalAiError, match="이 컴퓨터에서 도는"):
        own.want(fake.full)
    with pytest.raises(LocalAiError, match="이 컴퓨터에서 도는"):
        own.get(fake.full, _go_on)
    assert not own.is_here(fake.full)


# 켜기


def _got(fake: FakeOwnAi) -> None:
    assert own.get(fake.full, _go_on)


def test_the_ai_runs_only_while_it_is_needed(
    fake: FakeOwnAi, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(LocalAiError, match="파일이 없습니다"), own.running(fake.full):
        pass
    _got(fake)
    monkeypatch.setenv("LLAMA_ARG_HOST", "0.0.0.0")
    with own.running(fake.full) as server:
        assert server.key not in repr(server)
        said = server.ask("모델", system="일", question="물음", shape=_SHAPE)
        assert said == {"answer": "계약서"}
        props: dict[str, Any] = servers._looked_up(f"{server.url}/props", key=server.key)
        assert "LLAMA_ARG_HOST" not in props["env"]
        # 열쇠가 없으면 답하지 않는다.
        assert servers._looked_up(f"{server.url}/props") == {}
    assert not server.is_ready()
    with pytest.raises(LocalAiError, match="답하다가 꺼졌습니다"):
        server.ask("모델", system="일", question="물음", shape=_SHAPE)


def test_only_one_model_is_loaded_at_a_time(
    fake: FakeOwnAi, monkeypatch: pytest.MonkeyPatch
) -> None:
    _got(fake)
    with own.running(fake.full) as server:
        with monkeypatch.context() as patched:
            patched.setattr(subprocess, "Popen", lambda *_given, **_named: pytest.fail("켰음"))
            with pytest.raises(LocalAiError, match="묻고 있습니다"), own.running(fake.full):
                pass
        assert server.is_ready()
    with own.running(fake.full) as server:
        assert server.is_ready()


@pytest.mark.parametrize(
    ("orders", "why"), [("exit 3", "종료 코드 3"), (f"exit {keeper.NO_DLL}", "Visual C")]
)
def test_why_the_ai_did_not_start_is_said(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, orders: str, why: str
) -> None:
    with fake_own_ai(tmp_path, monkeypatch, orders=orders) as fake:
        _got(fake)
        with pytest.raises(LocalAiError, match=why), own.running(fake.full):
            pass


def test_an_ai_that_never_gets_ready_is_not_waited_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with fake_own_ai(tmp_path, monkeypatch, orders="loading") as fake:
        _got(fake)
        with own.running(fake.full, lambda: True) as server:
            assert not server.is_ready()
        monkeypatch.setattr(own, "_START_SECONDS", 0.0)
        with pytest.raises(LocalAiError, match="너무 오래"), own.running(fake.full):
            pass


def test_the_ai_ends_with_the_program_that_started_it() -> None:
    sleeping = [sys.executable, "-c", "import time; time.sleep(60)"]
    kept = subprocess.Popen(
        [sys.executable, "-I", str(Path(keeper.__file__))], stdin=subprocess.PIPE
    )
    own._tell(kept, sleeping)
    time.sleep(0.3)
    assert kept.poll() is None
    assert kept.stdin is not None
    kept.stdin.close()
    assert kept.wait(20) != 0


def test_a_keeper_that_hangs_is_ended_too(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(own, "_STOP_SECONDS", 0.1)
    hung = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"], stdin=subprocess.PIPE
    )
    own._stop(hung)
    assert hung.poll() is not None
