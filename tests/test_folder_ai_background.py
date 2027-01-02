"""화면이 켜져 있는 동안 이 컴퓨터의 AI에게 뒤에서 묻는 일과, 화면이 보내는 요청(모두 지어낸 값)."""

from __future__ import annotations

import http.client
import json
import threading
import time
from collections.abc import Callable, Iterator
from functools import partial
from pathlib import Path
from typing import Any

import pytest

from autoetl.core.errors import InputError
from autoetl.folder import ai_background, ai_choice, sync, watch
from autoetl.folder.lock import writer_lock
from autoetl.folder.places import (
    AiChoice,
    change_settings,
    choose_ai,
    default_folder,
    read_settings,
    workspace_for,
)
from autoetl.folder.watch import FolderWatcher
from autoetl.localai import LocalAiError, catalog, fetch, own, servers
from autoetl.ui import create_ui_server
from autoetl.ui.server import LocalParserUiServer
from tests._fake_ai import FakeServer, ollama, serving
from tests._fake_own_ai import FakeOwnAi, fake_own_ai
from tests._folder_helpers import write_docx

_WAIT_SECONDS = 60
_GIB = 1024**3


def _answering(_system: str, _question: str, shape: dict[str, Any]) -> object:
    fields = shape["properties"]
    if "answer" not in fields:
        return dict.fromkeys(fields, "강사 이름")
    choices = fields["answer"]["enum"]
    return {"answer": "계약서" if "계약서" in choices else min(choices)}


@pytest.fixture
def fake() -> Iterator[FakeServer]:
    models: dict[str, dict[str, Any]] = {
        "gemma4__e2b": {
            "details": {"family": "gemma4"},
            "size": 4_300_000_000,
            "capabilities": ["completion"],
        },
        "gemma4__e4b": {"details": {"family": "gemma4"}, "size": 6_100_000_000},
        "small__latest": {"details": {"family": "other"}, "size": 1_000_000_000},
        "embed__latest": {
            "details": {"family": "nomic-bert"},
            "size": 300_000_000,
            "capabilities": ["embedding"],
        },
        "far__cloud": {"size": 1},
    }
    with serving(ollama(_answering, **models)) as server:
        yield server


@pytest.fixture(autouse=True)
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake: FakeServer) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setenv("AUTOETL_FOLDERS_DIR", str(tmp_path / "stores"))
    monkeypatch.setenv("AUTOETL_AI_DIR", str(tmp_path / "ai"))
    monkeypatch.setattr(servers, "OLLAMA_URL", fake.url)
    monkeypatch.setattr(servers, "LLAMA_SERVER_URLS", ("http://127.0.0.1:9",))
    monkeypatch.setattr(watch, "FolderSync", partial(sync.FolderSync, settle_seconds=0.0))
    folder = default_folder()
    folder.mkdir(parents=True)
    write_docx(folder / "가.docx", "가나상사와 2031-03-05에 맺음")
    write_docx(folder / "나.docx", "지어낸 글")
    return folder


@pytest.fixture
def own_ai(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeOwnAi]:
    with fake_own_ai(tmp_path / "ai", monkeypatch) as made:
        yield made


@pytest.fixture
def watcher() -> Iterator[FolderWatcher]:
    watcher = FolderWatcher(every_seconds=0.02)
    yield watcher
    watcher.close()


def _until(reached: Callable[[], bool]) -> None:
    deadline = time.monotonic() + _WAIT_SECONDS
    while not reached():
        assert time.monotonic() < deadline
        time.sleep(0.01)


def _ai(watcher: FolderWatcher) -> dict[str, Any]:
    found: dict[str, Any] = watcher.view()["ai"]
    return found


def _documents(watcher: FolderWatcher) -> dict[str, Any]:
    report = watcher.view()["report"]
    return {one["path"]: one for one in report["documents"]} if report else {}


def _questions(watcher: FolderWatcher, kind: str) -> list[dict[str, Any]]:
    return [one for one in watcher.view()["report"]["questions"] if one["kind"] == kind]


def _chats(fake: FakeServer) -> int:
    return sum(path == "/api/chat" for path, _ in fake.asked)


def test_labels_are_put_on_in_the_background(
    watcher: FolderWatcher, folder: Path, fake: FakeServer
) -> None:
    watcher.start()
    _until(lambda: len(_documents(watcher)) == 2)
    assert _ai(watcher) == {
        "state": "off",
        "model": "",
        "decided": False,
        "asking": None,
        "getting": None,
        "spare_bytes": 0,
        "notice": "",
    }
    assert not fake.asked

    watcher.use_ai(fake.url, "gemma4:e2b")
    contract = {"value": "계약서", "made_by": "ai"}
    _until(lambda: all(one["type"] == contract for one in _documents(watcher).values()))
    assert _ai(watcher)["model"] == "gemma4:e2b"
    assert _ai(watcher)["decided"] is True

    # 나중에 넣은 것도 저절로 묻는다. 이름을 읽어 가린 열은 표를 다시 읽어 가린다.
    write_docx(folder / "다.docx", "지어낸 다른 글")
    rows = "".join(f"{n},가나다{n}\n" for n in range(1, 7))
    (folder / "class.csv").write_text(f"번호,tch\n{rows}", encoding="utf-8")
    _until(lambda: (_documents(watcher).get("다.docx") or {}).get("type") == contract)

    def hidden() -> bool:
        (table,) = watcher.view()["report"]["tables"] or ({"masked_columns": ()},)
        return list(table["masked_columns"]) == ["tch"]

    _until(hidden)
    _until(lambda: _ai(watcher)["state"] == "ready")
    (table,) = watcher.view()["report"]["tables"]
    assert table["columns"][0]["hidden_by"] == "ai"

    watcher.correct_table(str(folder), "class", column="tch", name="강사", hide=False)
    _until(lambda: not watcher.view()["report"]["tables"][0]["masked_columns"])
    (column,) = watcher.view()["report"]["tables"][0]["columns"]
    assert column["label"] == {"value": "강사", "made_by": "user"}


def test_a_small_model_asks_the_user_all_at_once(
    watcher: FolderWatcher, folder: Path, fake: FakeServer
) -> None:
    watcher.look_once()
    watcher.use_ai(fake.url, "small:latest")
    watcher._ai.work_once()
    asked = _questions(watcher, "type")
    assert [(one["about"], one["suggested"], one["suggested_by"]) for one in asked] == [
        ("가.docx", "contract", "ai"),
        ("나.docx", "contract", "ai"),
    ]
    (day,) = _questions(watcher, "date")
    assert (day["about"], day["suggested"]) == ("가.docx", "2031-03-05")
    first, second = asked
    answers = {first["id"]: "contract", second["id"]: "report", day["id"]: "none"}
    # 그사이 다른 창에서 답한 것은 건너뛴다.
    watcher.answer_labels(str(folder), {**answers, "type-없음": "report"})
    assert _questions(watcher, "type") == _questions(watcher, "date") == []
    found = _documents(watcher)
    assert found["가.docx"]["type"] == {"value": "계약서", "made_by": "user"}
    assert found["가.docx"]["date"] is None
    assert found["나.docx"]["type"] == {"value": "보고서", "made_by": "user"}
    watcher.correct_document(str(folder), "가.docx", kind="quote", date="2031-04-01")
    assert _documents(watcher)["가.docx"]["type"]["value"] == "견적서"
    assert _documents(watcher)["가.docx"]["date"]["value"] == "2031-04-01"
    with pytest.raises(InputError, match="자료 폴더가 바뀌어서"):
        watcher.correct_document("/다른 폴더", "가.docx", kind="quote")


def test_the_screen_does_not_wait_for_the_ai(
    watcher: FolderWatcher, folder: Path, fake: FakeServer
) -> None:
    thinking, go_on = threading.Event(), threading.Event()
    answer = fake.answers["/api/chat"]

    def slow(payload: dict[str, Any]) -> object:
        thinking.set()
        assert go_on.wait(_WAIT_SECONDS)
        return answer(payload)

    fake.answers["/api/chat"] = slow
    watcher.start()
    watcher.use_ai(fake.url, "gemma4:e2b")
    assert thinking.wait(_WAIT_SECONDS)
    _until(lambda: _ai(watcher)["state"] == "asking")
    asking = _ai(watcher)["asking"]
    assert (asking["about"], asking["number"]) == ("가.docx", 1)

    # 답을 기다리는 동안에도 새 파일을 넣고, 사용자의 답을 받는다.
    write_docx(folder / "다.docx", "견적서")
    _until(lambda: "다.docx" in _documents(watcher))
    watcher.correct_document(str(folder), "가.docx", kind="report", date="none")
    watcher.drop_ai()
    assert _ai(watcher)["state"] == "off"
    asked = _chats(fake)
    go_on.set()
    _until(lambda: watcher._ai._asking is None)
    # 묻던 것 하나만 마친다. 그 답보다 사용자의 답이 먼저다.
    assert _chats(fake) <= asked + 1
    assert _documents(watcher)["가.docx"]["type"] == {"value": "보고서", "made_by": "user"}
    assert _documents(watcher)["나.docx"]["type"] is None


def test_the_ai_is_left_alone_when_nothing_is_due(watcher: FolderWatcher, fake: FakeServer) -> None:
    choose_ai(AiChoice(fake.url, "small:latest"))
    watcher._ai.work_once()
    watcher.look_once()
    assert not fake.asked
    watcher._ai.work_once()
    assert _chats(fake) > 0
    fake.asked.clear()
    # 작은 모델에는 묻지 않을 열이 있어도, 물을 것이 없으면 서버를 부르지 않는다.
    (default_folder() / "class.csv").write_text("no,tch\n1,가\n2,나\n", encoding="utf-8")
    watcher.look_once()
    watcher.look_once()
    watcher._ai.work_once()
    assert not fake.asked
    assert _ai(watcher)["state"] == "ready"


def test_an_ai_that_went_away_is_asked_again_later(
    watcher: FolderWatcher, fake: FakeServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    watcher.look_once()
    ai = watcher._ai
    choose_ai(AiChoice("http://127.0.0.1:9", "gemma4:e2b"))
    rests = []
    for _ in range(8):
        ai.work_once()
        rests.append(ai._rest_seconds())
    assert rests == [30.0, 60.0, 120.0, 240.0, 480.0, 960.0, 1800.0, 1800.0]
    view = _ai(watcher)
    assert view["state"] == "stopped"
    assert "찾지 못했습니다" in view["notice"]
    watcher.ask_again()
    assert _ai(watcher)["notice"] == ""

    choose_ai(AiChoice(fake.url, "gemma4:e2b"))
    with writer_lock(workspace_for(default_folder()).ai_lock_file):
        ai.work_once()
    assert "다른 창" in _ai(watcher)["notice"]

    def broken(*_: object) -> None:
        raise RuntimeError("비밀")

    with monkeypatch.context() as patched:
        patched.setattr(ai_background, "labeler_for", broken)
        ai.work_once()
    assert _ai(watcher)["notice"] == "AI에게 묻는 중에 문제가 생겼습니다(RuntimeError)."
    ai.work_once()
    assert _ai(watcher)["state"] == "ready"
    assert ai._rest_seconds() == 60.0


def test_masking_is_part_of_what_is_asked(watcher: FolderWatcher, fake: FakeServer) -> None:
    choose_ai(AiChoice(fake.url, "gemma4:e2b"))
    watcher.look_once()
    before = watcher._ai._now()
    change_settings(mask_personal=False)
    watcher.look_once()
    after = watcher._ai._now()
    assert before is not None
    assert after is not None
    assert (before.mask_personal, after.mask_personal) == (True, False)


@pytest.mark.parametrize(
    ("gib", "suggested"),
    [(4, "small:latest"), (8, "gemma4:e2b"), (16, "gemma4:e4b"), (64, "gemma4:e4b")],
)
def test_a_model_that_fits_the_memory_is_suggested(
    fake: FakeServer, monkeypatch: pytest.MonkeyPatch, gib: int, suggested: str
) -> None:
    monkeypatch.setattr(ai_choice, "memory_bytes", lambda: gib * _GIB)
    found = ai_choice.offer()
    assert found.suggested == AiChoice(fake.url, suggested)
    (server,) = found.servers
    assert (server.title, server.cloud_models) == ("Ollama", 1)
    assert [(one.name, one.is_full) for one in server.models] == [
        ("gemma4:e2b", True),
        ("gemma4:e4b", True),
        ("small:latest", False),
    ]


def test_an_older_ollama_tells_only_when_asked_about_a_model(fake: FakeServer) -> None:
    """목록에 `capabilities`를 적지 않는 Ollama에서도 글을 숫자로 바꾸기만 하는 모델은 뺀다."""
    for row in fake.answers["/api/tags"]["models"]:
        row.pop("capabilities", None)
    (server,) = ai_choice.offer().servers
    assert [one.name for one in server.models] == ["gemma4:e2b", "gemma4:e4b", "small:latest"]
    # 클라우드 모델은 이름만 보고 빼므로 더 묻지 않는다.
    looked = [asked["model"] for path, asked in fake.asked if path == "/api/show"]
    assert looked == ["gemma4:e2b", "gemma4:e4b", "small:latest", "embed:latest"]


def test_the_smallest_is_suggested_when_all_are_too_big(
    fake: FakeServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ai_choice, "memory_bytes", lambda: 4 * _GIB)
    fake.answers["/api/tags"]["models"].pop(2)
    found = ai_choice.offer(fake.url)
    assert found.suggested == AiChoice(fake.url, "gemma4:e2b")
    fake.answers["/api/tags"] = {"models": []}
    assert ai_choice.offer().suggested is None


def test_a_model_that_cannot_answer_is_refused(fake: FakeServer) -> None:
    with pytest.raises(LocalAiError, match="물음에 답하는 모델이 아닙니다"):
        ai_choice.choice_for("embed", fake.url)


# 화면이 쓰는 주소


@pytest.fixture
def ui() -> Iterator[LocalParserUiServer]:
    with create_ui_server(host="127.0.0.1", port=0) as srv:
        srv.watch_folder()
        yield srv


def _ask(srv: LocalParserUiServer, action: str, body: object = None) -> tuple[int, dict[str, Any]]:
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=_WAIT_SECONDS)
    headers = {"X-AutoETL-Token": srv.access_token, "Content-Type": "application/json"}
    method = "GET" if body is None else "POST"
    path = f"/api/folder/{action}".rstrip("/")
    try:
        conn.request(method, path, None if body is None else json.dumps(body), headers)
        response = conn.getresponse()
        answer: dict[str, Any] = json.loads(response.read())
        return response.status, answer
    finally:
        conn.close()


def test_the_screen_chooses_an_ai_and_corrects_labels(
    ui: LocalParserUiServer, fake: FakeServer
) -> None:
    status, offered = _ask(ui, "offer-ai", {})
    assert status == 200
    assert offered["servers"][0]["url"] == fake.url
    assert offered["advice"]["title"]
    status, view = _ask(ui, "use-ai", {"url": fake.url, "model": "small:latest"})
    assert (status, view["ai"]["model"]) == (200, "small:latest")
    assert {"value": "contract", "label": "계약서"} in view["document_types"]
    place = {"folder": view["folder"]}

    def asked() -> list[dict[str, Any]]:
        report = _ask(ui, "")[1]["report"] or {"questions": []}
        found: list[dict[str, Any]] = report["questions"]
        return found

    _until(lambda: len(asked()) == 3)
    answers = {one["id"]: one["suggested"] for one in asked()}
    status, view = _ask(ui, "answer-labels", {**place, "answers": answers})
    assert (status, view["report"]["questions"]) == (200, [])
    status, view = _ask(
        ui, "correct-document", {**place, "path": "가.docx", "type": "report", "date": "none"}
    )
    (first, _) = view["report"]["documents"]
    assert first["type"] == {"value": "보고서", "made_by": "user"}
    assert first["date"] is None
    (default_folder() / "매출.csv").write_text("번호,nm\n1,가\n2,나\n", encoding="utf-8")
    _until(lambda: bool(_ask(ui, "")[1]["report"]["tables"]))
    status, view = _ask(ui, "correct-table", {**place, "table": "매출", "name": "올해 매출"})
    assert view["report"]["tables"][0]["label"] == {"value": "올해 매출", "made_by": "user"}
    assert _ask(ui, "ask-ai-again", {})[0] == 200
    assert _ask(ui, "drop-ai", {})[1]["ai"]["state"] == "off"
    assert read_settings().ai_decided


def test_an_ai_can_be_downloaded_and_removed_from_the_screen(
    ui: LocalParserUiServer, own_ai: FakeOwnAi
) -> None:
    offered = _ask(ui, "offer-ai", {})[1]["downloads"]
    assert [one["name"] for one in offered] == [own_ai.full.title, own_ai.small.title]
    status, view = _ask(ui, "get-ai", {"model": own_ai.small.title})
    assert (status, view["ai"]["state"]) == (200, "getting")
    assert _ask(ui, "drop-ai", {})[0] == 200
    assert _ask(ui, "remove-ai-files", {})[1]["ai"]["spare_bytes"] == 0


def test_a_request_about_the_ai_that_cannot_be_done_says_why(ui: LocalParserUiServer) -> None:
    _until(lambda: _ask(ui, "")[1]["state"] == "ready")
    place = {"folder": _ask(ui, "")[1]["folder"]}
    for action, body, why in (
        ("offer-ai", {"url": "http://10.0.0.5:11434"}, "이 컴퓨터에 켜진 AI만"),
        ("offer-ai", {"url": "http://127.0.0.1:9"}, "찾지 못했습니다"),
        ("use-ai", {"url": "", "model": "far:cloud"}, "인터넷의 서버"),
        ("use-ai", {"url": ""}, "`model`는 문자열이어야"),
        ("answer-labels", {**place, "answers": ["가"]}, "번호마다의 답"),
        ("answer-labels", {**place, "answers": {"가": 1}}, "번호마다의 답"),
        ("correct-document", {**place, "path": "없음.docx", "type": "report"}, "그런 파일이 없"),
        ("correct-table", {**place, "table": "없음", "name": "가"}, "그런 표가 없습니다"),
        ("correct-table", {**place, "table": "가", "hide": "yes"}, "참이나 거짓"),
    ):
        status, answer = _ask(ui, action, body)
        assert (status, why in answer["error"]) == (422, True), answer
    assert not read_settings().ai_decided


# 내려받아 쓰는 AI


def test_an_ai_is_downloaded_and_then_labels(
    watcher: FolderWatcher, folder: Path, own_ai: FakeOwnAi
) -> None:
    offered = {one.name: one for one in watcher.offer_ai().downloads}
    assert offered[own_ai.full.title].is_full
    assert not offered[own_ai.small.title].is_full
    size = offered[own_ai.full.title].left_bytes
    assert size == own.total_bytes(own_ai.full)
    watcher.get_ai(own_ai.full.title)
    assert _ai(watcher) == {
        "state": "getting",
        "model": own_ai.full.title,
        "decided": True,
        "asking": None,
        "getting": {"done_bytes": 0, "total_bytes": size},
        "spare_bytes": 0,
        "notice": "",
    }
    watcher.start()
    _until(lambda: _labeled(watcher, "나.docx"))
    _until(lambda: _ai(watcher)["state"] == "ready")
    assert _documents(watcher)["나.docx"]["type"] == {"value": "계약서", "made_by": "ai"}
    assert _ai(watcher)["spare_bytes"] == 0
    left = {one.name: one.left_bytes for one in watcher.offer_ai().downloads}
    assert left[own_ai.full.title] == 0

    # 새 파일이 들어오면 다시 켜서 묻는다. 다시 받지는 않는다.
    asked = len(own_ai.files.asked)
    write_docx(folder / "다.docx", "또 지어낸 글")
    _until(lambda: _labeled(watcher, "다.docx"))
    assert len(own_ai.files.asked) == asked

    watcher.drop_ai()
    assert _ai(watcher)["spare_bytes"] > 0
    watcher.remove_ai_files()
    assert _ai(watcher)["spare_bytes"] == 0


def _labeled(watcher: FolderWatcher, path: str) -> bool:
    return bool(_documents(watcher).get(path, {}).get("type"))


def test_a_download_that_fails_goes_on_later(watcher: FolderWatcher, own_ai: FakeOwnAi) -> None:
    ai = watcher._ai
    own_ai.files.most = 0
    watcher.get_ai("0.8b")
    ai.work_once()
    assert _ai(watcher)["state"] == "stopped"
    assert "이어서" in _ai(watcher)["notice"]
    assert ai._rest_seconds() == 30.0
    own_ai.files.most = None
    seen: list[dict[str, Any]] = []
    get = own.get

    def watched(model: Any, telling: Any) -> bool:
        def tell(done: int, total: int) -> bool:
            going_on: bool = telling(done, total)
            seen.append(_ai(watcher))
            return going_on

        return get(model, tell)

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(own, "get", watched)
        ai.work_once()
    # 앞서 실패한 까닭보다 지금 얼마나 받았는지를 보인다.
    assert {one["state"] for one in seen} == {"getting"}
    assert seen[-1]["getting"]["done_bytes"] == seen[-1]["getting"]["total_bytes"]
    assert _ai(watcher)["state"] == "ready"


def test_a_download_stops_when_it_is_not_wanted_any_more(
    watcher: FolderWatcher, own_ai: FakeOwnAi, monkeypatch: pytest.MonkeyPatch
) -> None:
    watcher.get_ai(own_ai.full.title)
    get = own.get

    def dropped(model: Any, telling: Any) -> bool:
        watcher.drop_ai()
        return get(model, telling)

    monkeypatch.setattr(own, "get", dropped)
    watcher._ai.work_once()
    assert not own.is_here(own_ai.full)
    assert _ai(watcher)["state"] == "off"


def test_another_ai_chosen_while_one_is_checked_is_downloaded_too(
    watcher: FolderWatcher, own_ai: FakeOwnAi, monkeypatch: pytest.MonkeyPatch
) -> None:
    watcher.look_once()
    watcher.get_ai(own_ai.full.title)
    check = fetch._sha256
    seen: list[dict[str, Any]] = []

    def checked(path: Path) -> str:
        if path.name.startswith(own_ai.full.download.file) and not seen:
            watcher.get_ai(own_ai.small.title)
            seen.append(_ai(watcher))
        return check(path)

    monkeypatch.setattr(fetch, "_sha256", checked)
    watcher._ai.work_once()
    # 앞서 고른 것의 크기를 새로 고른 것처럼 보이지 않는다.
    assert seen[0]["model"] == own_ai.small.title
    assert seen[0]["getting"] == {
        "done_bytes": own_ai.program.size_bytes,
        "total_bytes": own.total_bytes(own_ai.small),
    }
    assert own.is_here(own_ai.full)
    assert own.is_here(own_ai.small)
    assert _ai(watcher)["state"] == "ready"


def test_files_that_were_removed_are_not_downloaded_by_themselves(
    watcher: FolderWatcher, own_ai: FakeOwnAi
) -> None:
    watcher.get_ai("e2b")
    watcher._ai.work_once()
    own.remove()
    asked = len(own_ai.files.asked)
    watcher.look_once()
    watcher._ai.work_once()
    assert "파일이 없습니다" in _ai(watcher)["notice"]
    assert len(own_ai.files.asked) == asked


def test_only_known_models_are_downloaded(
    watcher: FolderWatcher, own_ai: FakeOwnAi, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(LocalAiError, match=own_ai.full.title):
        watcher.get_ai("http://example.com/a.gguf")
    assert not read_settings().ai_decided
    # 앞선 판에서 고른 모델이 목록에서 빠졌어도 화면은 나온다.
    choose_ai(AiChoice("own", "없어진 모델"))
    watcher._ai.work_once()
    assert _ai(watcher)["state"] == "stopped"
    monkeypatch.setattr(catalog, "program", lambda: None)
    assert watcher.offer_ai().downloads == ()
