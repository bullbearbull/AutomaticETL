"""이 컴퓨터에 켜져 있는 AI 서버 찾기와 묻기(모두 지어낸 서버)."""

from __future__ import annotations

from typing import Any

import pytest

from autoetl.localai import CloudModelError, LocalAiError, Model, connect, running_servers, servers
from autoetl.localai.cloud import has_cloud_name, runs_elsewhere
from tests._fake_ai import llama_server, ollama, serving

_SHAPE = {"type": "object", "properties": {"answer": {"type": "string"}}}


def _ask(url: str, model: str) -> dict[str, Any]:
    return connect(url).ask(model, system="고르세요.", question="무엇인가요?", shape=_SHAPE)


@pytest.mark.parametrize(
    ("model", "is_cloud"),
    [
        ("big:cloud", True),
        ("big:120b-cloud", True),
        ("Big:CLOUD ", True),
        ("gemma4:e2b", False),
        ("my-cloud", False),
        ("cloudy:7b", False),
        ("team/cloud-reader:7b", False),
    ],
)
def test_cloud_models_are_known_by_name(model: str, is_cloud: bool) -> None:
    assert has_cloud_name(model) is is_cloud


def test_renamed_cloud_models_are_known_by_where_they_run() -> None:
    assert runs_elsewhere("copy:7b", {"remote_host": "https://example.com"})
    assert runs_elsewhere("copy:7b", {"remote_model": "big"})
    assert not runs_elsewhere("copy:7b", {"remote_host": "", "details": {}})


@pytest.mark.parametrize(
    "url",
    [
        "http://192.168.0.5:11434",
        "http://example.com:11434",
        "http://localhost:11434",
        "https://127.0.0.1:11434",
        "127.0.0.1:11434",
        "file:///tmp/a",
    ],
)
def test_only_this_computer_is_asked(url: str) -> None:
    with pytest.raises(LocalAiError, match=r"127\.0\.0\.1"):
        connect(url)


def test_ollama_answers_in_the_given_shape() -> None:
    def answering(system: str, question: str, shape: dict[str, Any]) -> object:
        assert (system, question, shape) == ("고르세요.", "무엇인가요?", _SHAPE)
        return {"answer": "계약서"}

    about = {"details": {"family": "gemma4"}, "size": 7}
    with serving(ollama(answering, small=about, far__cloud={}, copy={"remote_host": "x"})) as fake:
        server = connect(f"{fake.url}/v1/")
        assert (server.kind, server.title, server.url) == ("ollama", "Ollama", fake.url)
        assert server.models() == [
            Model("small", family="gemma4", size_bytes=7),
            Model("far:cloud", is_cloud=True),
            Model("copy", is_cloud=True),
        ]
        assert _ask(fake.url, "small") == {"answer": "계약서"}
        path, sent = fake.asked[-1]
        assert path == "/api/chat"
        assert (sent["stream"], sent["think"], sent["options"]["temperature"]) == (False, False, 0)


def test_cloud_models_are_never_asked() -> None:
    with serving(ollama(copy={"remote_host": "x"})) as fake:
        for model in ("far:cloud", "copy"):
            with pytest.raises(CloudModelError, match="인터넷의 서버"):
                _ask(fake.url, model)
        assert "/api/chat" not in {path for path, _ in fake.asked}


def test_llama_server_answers_in_the_given_shape() -> None:
    with serving(llama_server({"answer": "보고서"})) as fake:
        server = connect(fake.url)
        assert server.models() == [Model("my-model", family="gemma4", size_bytes=30)]
        assert _ask(fake.url, "my-model") == {"answer": "보고서"}
        sent = fake.asked[-1][1]
        assert sent["response_format"]["json_schema"]["schema"] == _SHAPE


@pytest.mark.parametrize(
    "said",
    [
        {},
        {"message": "글"},
        {"message": {"content": None}},
        {"message": {"content": "JSON이 아님"}},
        {"message": {"content": "[1]"}},
        [1],
    ],
)
def test_an_answer_out_of_shape_is_no_answer(said: object) -> None:
    with serving({**ollama(small={}), "/api/chat": said}) as fake:
        assert _ask(fake.url, "small") == {}


def test_what_went_wrong_is_told_without_what_was_asked() -> None:
    with serving({**ollama(small={}), "/api/chat": (500, {"error": "무엇인가요?"})}) as fake:
        with pytest.raises(LocalAiError, match="HTTP 500") as caught:
            _ask(fake.url, "small")
        assert "무엇인가요" not in str(caught.value)
        with pytest.raises(LocalAiError, match="모델이 없습니다"):
            _ask(fake.url, "missing")
        fake.answers["/api/chat"] = b"not json"
        with pytest.raises(LocalAiError, match="연결할 수 없습니다"):
            _ask(fake.url, "small")
        server = connect(fake.url)
    with pytest.raises(LocalAiError, match="연결할 수 없습니다"):
        server.check_model("small")


def test_a_slow_or_too_long_answer_is_dropped(monkeypatch: pytest.MonkeyPatch) -> None:
    with serving(ollama(small={})) as fake:
        server = connect(fake.url)
        monkeypatch.setattr(servers, "_MOST_BYTES", 5)
        with pytest.raises(LocalAiError, match="연결할 수 없습니다"):
            server.ask("small", system="", question="", shape=_SHAPE)

        def slow(*_args: object, **_kwargs: object) -> object:
            raise TimeoutError

        monkeypatch.setattr(servers, "_call", slow)
        with pytest.raises(LocalAiError, match="오래 걸려"):
            server.check_model("small")


def test_a_question_is_not_passed_on_to_another_address() -> None:
    with (
        serving({"/api/version": {"version": "1"}}) as other,
        serving({"/api/version": (302, f"{other.url}/api/version".encode())}) as fake,
    ):
        with pytest.raises(LocalAiError, match="찾지 못했습니다"):
            connect(fake.url)
        assert other.asked == []


def test_running_servers_are_found(monkeypatch: pytest.MonkeyPatch) -> None:
    with (
        serving(ollama()) as first,
        serving(llama_server({})) as second,
        serving({"/v1/models": {"data": []}}) as unknown,
    ):
        monkeypatch.setattr(servers, "OLLAMA_URL", first.url)
        monkeypatch.setattr(servers, "LLAMA_SERVER_URLS", (unknown.url,))
        assert [one.kind for one in running_servers()] == ["ollama"]
        found = running_servers(also=second.url)
        assert [one.kind for one in found] == ["llama-server", "ollama"]


def test_the_system_proxy_is_not_used(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")
    with serving(ollama()) as fake:
        assert connect(fake.url).kind == "ollama"


def test_an_error_page_is_read_as_no_server() -> None:
    with serving({"/api/version": (500, b"")}) as fake, pytest.raises(LocalAiError):
        connect(fake.url)
