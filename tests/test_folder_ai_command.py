"""`autoetl folder`의 AI 명령과 이름표를 고치는 명령(모두 지어낸 값)."""

from __future__ import annotations

import json
import os
import sys
import types
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from autoetl import cli
from autoetl.folder import ai_choice, command, sync
from autoetl.folder.lock import writer_lock
from autoetl.folder.places import AiChoice, read_settings, workspace_for
from autoetl.localai import catalog, servers
from tests._fake_ai import FakeServer, llama_server, ollama, serving
from tests._fake_own_ai import fake_own_ai
from tests._folder_helpers import write_docx

_GIB = 1024**3


def _answering(_system: str, _question: str, shape: dict[str, Any]) -> object:
    fields = shape["properties"]
    if "answer" not in fields:
        return {key: "강사 이름" if key == "tch" else "수업 정보" for key in fields}
    choices = fields["answer"]["enum"]
    return {"answer": "계약서" if "계약서" in choices else min(choices)}


@pytest.fixture
def fake() -> Iterator[FakeServer]:
    models: dict[str, dict[str, Any]] = {
        "gemma4__e2b": {"details": {"family": "gemma4"}, "size": 3_300_000_000},
        "small__latest": {"details": {"family": "other"}},
        "far__cloud": {"size": 1},
        "copy": {"remote_host": "x"},
        "embed": {"capabilities": ["embedding"]},
    }
    with serving(ollama(_answering, **models)) as server:
        yield server


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake: FakeServer) -> Path:
    monkeypatch.setenv("AUTOETL_FOLDERS_DIR", str(tmp_path / "stores"))
    monkeypatch.setenv("AUTOETL_AI_DIR", str(tmp_path / "ai"))
    monkeypatch.setattr(servers, "OLLAMA_URL", fake.url)
    monkeypatch.setattr(servers, "LLAMA_SERVER_URLS", ("http://127.0.0.1:9",))
    real = sync.FolderSync

    def quick(workspace: object, *, mask_personal: bool) -> object:
        return real(workspace, mask_personal=mask_personal, settle_seconds=0.0)  # type: ignore[arg-type]

    monkeypatch.setattr(command, "FolderSync", quick)
    folder = tmp_path / "자료"
    folder.mkdir()
    rows = "".join(f"{n},가나다{n}\n" for n in range(1, 7))
    (folder / "class.csv").write_text(f"번호,tch\n{rows}", encoding="utf-8")
    write_docx(folder / "글.docx", "가나상사와 2031-03-05에 맺음")
    write_docx(folder / "견적.docx", "견적서")
    assert cli.main(["folder", "set", str(folder)]) == 0
    return folder


def _run(*args: str) -> int:
    return cli.main(["folder", *args])


def _status(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    capsys.readouterr()
    assert _run("status", "--json") == 0
    found: dict[str, Any] = json.loads(capsys.readouterr().out)
    return found


@pytest.mark.usefixtures("folder")
def test_choosing_an_ai(fake: FakeServer, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run("ai") == 0
    out = capsys.readouterr().out
    for text in (
        "쓰는 AI: 없음",
        f"Ollama ({fake.url})",
        "gemma4:e2b: 문서와 표의 이름표, 3.3GB",
        "small:latest: 문서의 종류와 날짜 추천만",
        "far:cloud: 인터넷의 서버에서 도는 모델이라 쓸 수 없음",
        "embed: 물음에 답하는 모델이 아니라 쓸 수 없음",
        "ollama pull",
    ):
        assert text in out
    # 태그를 빼고 적어도 찾는다.
    assert _run("ai", "--use", "small") == 0
    assert read_settings().ai == AiChoice(fake.url, "small:latest")
    assert _run("ai", "--use", "gemma4:e2b", "--url", f"{fake.url}/v1") == 0
    assert read_settings().ai == AiChoice(fake.url, "gemma4:e2b")
    capsys.readouterr()
    assert _run("ai") == 0
    assert f"쓰는 AI: gemma4:e2b ({fake.url})" in capsys.readouterr().out
    assert _run("ai", "--off") == 0
    assert read_settings().ai is None


@pytest.mark.parametrize(
    ("args", "said"),
    [
        (("--use", "없음"), "있는 모델: gemma4:e2b, small:latest"),
        (("--use", "far:cloud"), "인터넷의 서버"),
        (("--use", "copy"), "인터넷의 서버"),
        (("--use", "small", "--url", "http://10.0.0.5:11434"), "이 컴퓨터에 켜진 AI만"),
        (("--use", "small", "--url", "http://127.0.0.1:9"), "찾지 못했습니다"),
    ],
)
@pytest.mark.usefixtures("folder")
def test_a_model_that_cannot_be_used_is_refused(
    capsys: pytest.CaptureFixture[str], args: tuple[str, ...], said: str
) -> None:
    assert _run("ai", *args) == 1
    assert said in capsys.readouterr().err
    assert read_settings().ai is None


@pytest.mark.usefixtures("folder")
def test_without_a_server_everything_else_still_works(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(servers, "OLLAMA_URL", "http://127.0.0.1:9")
    assert _run("ai") == 0
    assert "켜져 있는 Ollama나 llama-server가 없습니다" in capsys.readouterr().out
    assert _run("ai", "--use", "small") == 1
    assert "먼저 켜거나" in capsys.readouterr().err
    assert _run("label") == 1
    assert "고르지 않았습니다" in capsys.readouterr().err
    assert _run("sync") == 0
    assert "견적.docx: [견적서]" in capsys.readouterr().out


def test_labelling_with_the_chosen_ai(
    folder: Path, fake: FakeServer, capsys: pytest.CaptureFixture[str]
) -> None:
    _run("ai", "--use", "gemma4:e2b")
    capsys.readouterr()
    assert _run("label") == 0
    out, err = capsys.readouterr()
    assert "AI에게 묻는 중 1/" in err
    for text in (
        "글.docx: [계약서(AI가 붙임), 2031-03-05(AI가 붙임)]",
        "class [수업 정보(AI가 붙임)]: 6행 [가린 컬럼: tch]",
        "읽을 이름: tch=강사 이름(AI가 붙임)",
        "AI가 이름을 읽어 더 가린 컬럼: tch",
    ):
        assert text in out
    with writer_lock(workspace_for(folder).ai_lock_file):
        assert _run("label") == 1
    assert "이미 AI에게 묻고" in capsys.readouterr().err
    write_docx(folder / "새 글.docx", "다른 글")
    fake.answers["/api/chat"] = (500, {})
    assert _run("label") == 1
    assert "HTTP 500" in capsys.readouterr().err


@pytest.mark.usefixtures("folder")
def test_accepting_what_a_small_model_suggests(capsys: pytest.CaptureFixture[str]) -> None:
    _run("ai", "--use", "small")
    capsys.readouterr()
    assert _run("label") == 0
    out = capsys.readouterr().out
    assert "어떤 문서인가요? (글.docx) AI 추천: 계약서" in out
    assert "문서의 날짜가 2031-03-05인가요? (글.docx)" in out
    assert "autoetl folder accept" in out
    assert _run("accept") == 0
    out = capsys.readouterr().out
    assert "글.docx: [계약서(직접 정함), 2031-03-05(직접 정함)]" in out
    assert "확인할 것" not in out


@pytest.mark.usefixtures("folder")
def test_fixing_labels(capsys: pytest.CaptureFixture[str]) -> None:
    _run("sync")
    assert _run("fix", "글.docx", "--type", "공문", "--date", "2031-03-06") == 0
    assert _run("fix", "class", "--name", "수업") == 0
    assert _run("fix", "class", "--column", "tch", "--name", "강사", "--mask") == 0
    out = capsys.readouterr().out
    for text in (
        "글.docx: [공문(직접 정함), 2031-03-06(직접 정함)]",
        "class [수업(직접 정함)]: 6행 [가린 컬럼: tch]",
        "직접 정해 더 가린 컬럼: tch",
    ):
        assert text in out
    assert _run("fix", "class", "--column", "tch", "--no-mask") == 0
    assert _status(capsys)["tables"][0]["masked_columns"] == []
    for wrong in (("글.docx",), ("class", "--name", "수업", "--type", "공문"), ("class", "--mask")):
        assert _run("fix", *wrong) == 1
    assert "--column으로 골라" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("gib", "title"),
    [(32, "E4B"), (15.6, "E4B"), (12, "E2B"), (7.7, "E2B"), (4, "Qwen"), (0, "Qwen")],
)
def test_a_model_is_recommended_by_memory(gib: float, title: str) -> None:
    assert title in ai_choice.advised(int(gib * _GIB)).title


def test_memory_is_read_from_the_system(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    sizes = {"SC_PHYS_PAGES": 4, "SC_PAGE_SIZE": 1024}
    monkeypatch.setattr(os, "sysconf", sizes.__getitem__, raising=False)
    assert ai_choice.memory_bytes() == 4096

    def unknown(_name: str) -> int:
        raise ValueError

    monkeypatch.setattr(os, "sysconf", unknown, raising=False)
    assert ai_choice.memory_bytes() == 0


def test_memory_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    import ctypes

    def fill(pointer: Any) -> int:
        pointer._obj.total = 8 * _GIB
        return 1

    kernel = types.SimpleNamespace(GlobalMemoryStatusEx=fill)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "windll", types.SimpleNamespace(kernel32=kernel), raising=False)
    assert ai_choice.memory_bytes() == 8 * _GIB
    kernel.GlobalMemoryStatusEx = lambda _pointer: 0
    assert ai_choice.memory_bytes() == 0


def test_llama_server_can_be_used(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with serving(llama_server({"answer": "보고서"})) as server:
        assert _run("ai", "--use", "my-model", "--url", server.url) == 0
        assert _run("label") == 0
    assert "글.docx: [보고서(AI가 붙임)" in capsys.readouterr().out
    assert folder.exists()


def test_a_damaged_choice_is_read_as_none(folder: Path, tmp_path: Path) -> None:
    _run("ai", "--use", "small")
    settings = next((tmp_path / "stores").glob("settings.json"))
    saved = json.loads(settings.read_text(encoding="utf-8"))
    for broken in ({"url": 3, "model": "m"}, "small", {"url": "", "model": ""}):
        settings.write_text(json.dumps({**saved, "ai": broken}), encoding="utf-8")
        assert read_settings().ai is None
        assert read_settings().folder == folder.resolve()


def test_an_ai_can_be_downloaded_used_and_removed(
    folder: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(ai_choice, "memory_bytes", lambda: 8 * _GIB)
    monkeypatch.setattr(command, "memory_bytes", lambda: 8 * _GIB)
    with fake_own_ai(tmp_path / "ai", monkeypatch):
        assert _run("ai") == 0
        said = capsys.readouterr().out
        assert "Gemma 4 E2B (메모리에 맞음): 문서와 표의 이름표, 0.0GB" in said
        assert _run("ai", "--get", "없는 모델") == 1
        assert "내려받을 수 있는 모델이 아닙니다" in capsys.readouterr().err
        assert _run("ai", "--get") == 0
        said, told = capsys.readouterr()
        assert "쓰는 AI: Gemma 4 E2B (내려받은 AI)" in said
        assert "Gemma 4 E2B 받는 중 100%" in told
        assert _run("ai") == 0
        said = capsys.readouterr().out
        assert "쓰는 AI: Gemma 4 E2B (내려받은 AI)" in said
        assert "이름표, 받아 둠" in said
        assert _run("label") == 0
        assert "글.docx: [계약서(AI가 붙임)" in capsys.readouterr().out
        assert _run("ai", "--remove") == 0
        assert "지웠습니다" in capsys.readouterr().out
        assert read_settings().ai is None
        assert not list((tmp_path / "ai" / "models").iterdir())
        monkeypatch.setattr(catalog, "program", lambda: None)
        assert _run("ai") == 0
        assert "내려받아 쓸 수 있는 AI" not in capsys.readouterr().out
        assert _run("ai", "--get") == 1
    assert folder.exists()
