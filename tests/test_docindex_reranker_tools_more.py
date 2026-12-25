"""tokenizers 1.x 환경의 ONNX 리랭커 초기화 회귀 테스트.

tokenizers 1.x는 설정 객체를 `compile()`한 결과로만 인코딩하므로,
실제 패키지 없이 가짜 모듈을 주입해 초기화 경로만 검증한다.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from autoetl.docindex.reranker import OnnxCrossEncoderReranker


class _Encoded:
    def __init__(self, ids: list[int], mask: list[int], types: list[int]) -> None:
        self.ids = ids
        self.attention_mask = mask
        self.type_ids = types


class _Truncation1x:
    def __init__(self, max_length: int) -> None:
        self.max_length = max_length


class _Padding1x:
    def __init__(self, *, pad_id: int = 0, pad_token: str = "[PAD]") -> None:
        self.pad_id = pad_id
        self.pad_token = pad_token


class _CompiledTokenizer1x:
    """compile() 결과처럼 token_to_id와 encode_batch만 제공한다."""

    def __init__(self, vocab: dict[str, int]) -> None:
        self._vocab = vocab

    def token_to_id(self, token: str) -> int | None:
        return self._vocab.get(token)

    def encode_batch(self, pairs: list[tuple[str, str]]) -> list[_Encoded]:
        encoded: list[_Encoded] = []
        for _q, p in pairs:
            encoded.append(_Encoded([101, 1 if "TARGET" in p else 0, 102], [1, 1, 1], [0, 1, 1]))
        return encoded


class _Tokenizer1x:
    """tokenizers 1.x처럼 설정 후 compile()해야 하는 가짜 토크나이저."""

    def __init__(self, vocab: dict[str, int]) -> None:
        self._vocab = vocab
        self.loaded_from: str | None = None
        self.truncation: _Truncation1x | None = None
        self.padding: _Padding1x | None = None
        self.compile_calls = 0

    def compile(self) -> _CompiledTokenizer1x:
        self.compile_calls += 1
        return _CompiledTokenizer1x(self._vocab)


class _InputMeta:
    def __init__(self, name: str) -> None:
        self.name = name


def _module(name: str, **attrs: Any) -> ModuleType:
    mod = ModuleType(name)
    for key, value in attrs.items():
        setattr(mod, key, value)
    return mod


def _fake_numpy_module() -> ModuleType:
    def asarray(data: Any, dtype: Any = None) -> Any:
        del dtype
        return data

    return _module("numpy", int64="int64", asarray=asarray)


def _fake_ort_module(record: list[str]) -> ModuleType:
    class _SessionOptions:
        def __init__(self) -> None:
            self.graph_optimization_level = 0

    class _GraphOpt:
        ORT_ENABLE_ALL = 99

    class _InferenceSession:
        def __init__(self, path: str, *, sess_options: Any, providers: list[str]) -> None:
            del sess_options, providers
            record.append(path)

        def get_inputs(self) -> list[_InputMeta]:
            return [_InputMeta("input_ids")]

        def run(self, _outputs: Any, feed: dict[str, Any]) -> list[list[list[float]]]:
            return [[[1.0] for _row in feed["input_ids"]]]

    return _module(
        "onnxruntime",
        SessionOptions=_SessionOptions,
        GraphOptimizationLevel=_GraphOpt,
        InferenceSession=_InferenceSession,
    )


def _fake_tokenizers_1x_module(tok: _Tokenizer1x) -> ModuleType:
    class _Factory:
        @staticmethod
        def from_file(path: str) -> _Tokenizer1x:
            tok.loaded_from = path
            return tok

    return _module(
        "tokenizers",
        Tokenizer=_Factory,
        Truncation=_Truncation1x,
        Padding=_Padding1x,
    )


@pytest.mark.parametrize(
    ("vocab", "expected_padding"),
    [({"<pad>": 3}, (3, "<pad>")), ({"[UNK]": 2}, (0, "<pad>"))],
)
def test_ensure_ready_supports_tokenizers_1x_compile(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    vocab: dict[str, int],
    expected_padding: tuple[int, str],
) -> None:
    model = tmp_path / "m.onnx"
    model.write_bytes(b"stub")
    tok_file = tmp_path / "tokenizer.json"
    tok_file.write_text("{}", encoding="utf-8")
    record: list[str] = []
    tok = _Tokenizer1x(vocab)
    monkeypatch.setitem(sys.modules, "numpy", _fake_numpy_module())
    monkeypatch.setitem(sys.modules, "onnxruntime", _fake_ort_module(record))
    monkeypatch.setitem(sys.modules, "tokenizers", _fake_tokenizers_1x_module(tok))

    rr = OnnxCrossEncoderReranker(model, max_length=128)
    scores = rr.score_pairs("질의", ["TARGET 후보"])

    # 가짜 numpy가 sys.modules에 있는 동안 pytest.approx는 numpy를 탐색하므로
    # 결정론적 반올림 값과 정확히 비교한다.
    assert scores == [round(1.0 / (1.0 + math.exp(-1.0)), 6)]
    assert record == [str(model)]
    assert tok.loaded_from == str(tok_file)
    assert tok.truncation is not None
    assert tok.truncation.max_length == 128
    assert tok.padding is not None
    actual_padding = (tok.padding.pad_id, tok.padding.pad_token)
    assert actual_padding == expected_padding
    assert tok.compile_calls == 2
