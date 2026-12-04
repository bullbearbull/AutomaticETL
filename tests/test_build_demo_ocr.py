"""tools/build_demo_ocr.py 단위 테스트(내려받기는 가짜로 바꿔 돌린다)."""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import io
import json
import re
import sys
import tarfile
from collections.abc import Mapping
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "build_demo_ocr",
    Path(__file__).resolve().parents[1] / "tools" / "build_demo_ocr.py",
)
assert _SPEC is not None
assert _SPEC.loader is not None
build_demo_ocr = importlib.util.module_from_spec(_SPEC)
sys.modules["build_demo_ocr"] = build_demo_ocr
_SPEC.loader.exec_module(build_demo_ocr)

_SHA256 = re.compile(r"[0-9a-f]{64}")
_MODEL_URL = re.compile(r"https://huggingface\.co/[\w.-]+/[\w.-]+/resolve/[0-9a-f]{40}/.+")
_CONFIG = "\n".join(
    [
        "Global:",
        "  model_name: korean_PP-OCRv5_mobile_rec",
        "PostProcess:",
        "  name: CTCLabelDecode",
        "  character_dict:",
        "  - 가",
        "  - '#'",
        "  - ''''",
        "  - '0'",
        "  - ' '",
        "",
    ]
)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _integrity(data: bytes) -> str:
    return "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode("ascii")


def _tarball(files: Mapping[str, bytes], *, extra: Mapping[str, bytes] | None = None) -> bytes:
    """`package/` 아래 `files`와, 그 밖의 경로 `extra`를 담은 .tgz."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as archive:
        entries = {f"package/{path}": data for path, data in files.items()}
        entries.update(extra or {})
        for name, data in entries.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        link = tarfile.TarInfo("package/link.mjs")
        link.type = tarfile.SYMTYPE
        link.linkname = "/etc/passwd"
        archive.addfile(link)
    return buf.getvalue()


class _Site:
    """가짜 npm·Hugging Face: 주소 → 내용. 받은 주소를 기록한다."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.asked: list[str] = []
        runtime = {"dist/a.mjs": b"runtime module", "dist/a.wasm": b"\0asm runtime"}
        tarball = _tarball(runtime, extra={"other/dist/a.mjs": b"not from package/"})
        package = build_demo_ocr.NpmPackage(
            name="fake-runtime",
            version="1.0.0",
            license="MIT",
            source="https://example.invalid/fake-runtime",
            integrity=_integrity(tarball),
            files={path: (f"ort/{path[5:]}", _sha256(data)) for path, data in runtime.items()},
        )
        det, rec, config = b"det model", b"rec model", _CONFIG.encode("utf-8")
        models = {
            "DET_MODEL": build_demo_ocr.ModelFile("o/det", "c1", "inference.onnx", _sha256(det)),
            "REC_MODEL": build_demo_ocr.ModelFile("o/rec", "c2", "inference.onnx", _sha256(rec)),
            "REC_CONFIG": build_demo_ocr.ModelFile("o/rec", "c2", "inference.yml", _sha256(config)),
        }
        self.content = {
            package.tarball_url: tarball,
            models["DET_MODEL"].url: det,
            models["REC_MODEL"].url: rec,
            models["REC_CONFIG"].url: config,
        }
        monkeypatch.setattr(build_demo_ocr, "NPM_PACKAGES", (package,))
        for name, model in models.items():
            monkeypatch.setattr(build_demo_ocr, name, model)
        monkeypatch.setattr(build_demo_ocr, "REC_DICT_SIZE", 5)

    def open(self, url: str) -> bytes:
        self.asked.append(url)
        return self.content[url]


def test_require_integrity_checks_the_npm_sha512_value() -> None:
    data = b"tarball bytes"
    expected = _integrity(data)
    assert build_demo_ocr.require_integrity("pkg", data, expected) == data
    with pytest.raises(build_demo_ocr.DemoOcrError, match="npm 무결성 값과 다르다"):
        build_demo_ocr.require_integrity("pkg", b"changed", expected)
    with pytest.raises(build_demo_ocr.DemoOcrError, match="sha512"):
        build_demo_ocr.require_integrity("pkg", data, "sha1-abc")


def test_read_tarball_takes_only_regular_files_under_package() -> None:
    tarball = _tarball({"dist/a.mjs": b"a"}, extra={"evil/dist/a.mjs": b"x"})
    assert build_demo_ocr.read_tarball(tarball, ["dist/a.mjs"]) == {"dist/a.mjs": b"a"}
    with pytest.raises(build_demo_ocr.DemoOcrError, match=r"link\.mjs"):
        build_demo_ocr.read_tarball(tarball, ["dist/a.mjs", "link.mjs"])


def test_character_dict_keeps_quoted_items_as_text(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(build_demo_ocr, "REC_DICT_SIZE", 5)
    assert build_demo_ocr.character_dict(_CONFIG) == ["가", "#", "'", "0", " "]


@pytest.mark.parametrize(
    ("config", "message"),
    [
        ("Global: {}\n", "글자 목록"),
        ("- 1\n", "글자 목록"),
        ("PostProcess: 3\n", "글자 목록"),
        ("PostProcess:\n  character_dict:\n  - 가\n  - 0\n", "글자 목록"),
        ("PostProcess:\n  character_dict:\n  - 가\n", "1자다"),
    ],
)
def test_character_dict_refuses_other_shapes(
    monkeypatch: pytest.MonkeyPatch, config: str, message: str
) -> None:
    monkeypatch.setattr(build_demo_ocr, "REC_DICT_SIZE", 2)
    with pytest.raises(build_demo_ocr.DemoOcrError, match=message):
        build_demo_ocr.character_dict(config)


def test_collect_writes_files_licenses_and_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _Site(monkeypatch)
    out = tmp_path / "ocr"
    out.mkdir()
    (out / "stale.txt").write_text("old run", encoding="utf-8")

    sizes = build_demo_ocr.collect(out, opener=site.open)

    assert sorted(sizes) == [
        "NOTICE.md",
        "models/det.onnx",
        "models/rec_korean.onnx",
        "models/rec_korean_dict.json",
        "ort/LICENSE",
        "ort/a.mjs",
        "ort/a.wasm",
    ]
    assert not (out / "stale.txt").exists()
    assert (out / "ort/a.mjs").read_bytes() == b"runtime module"
    assert (out / "models/det.onnx").read_bytes() == b"det model"
    words = json.loads((out / "models/rec_korean_dict.json").read_text(encoding="utf-8"))
    assert words == ["가", "#", "'", "0", " "]
    assert (out / "ort/LICENSE").read_text(encoding="utf-8").startswith("MIT License")
    notice = (out / "NOTICE.md").read_text(encoding="utf-8")
    assert "npm `fake-runtime` 1.0.0, MIT" in notice
    assert "https://huggingface.co/o/rec (commit c2)" in notice
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert manifest == {"files": sizes}
    assert manifest["files"]["ort/a.wasm"] == len(b"\0asm runtime")


@pytest.mark.parametrize("tampered", ["tarball", "model", "config"])
def test_collect_writes_nothing_when_a_download_differs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tampered: str
) -> None:
    site = _Site(monkeypatch)
    url = {
        "tarball": build_demo_ocr.NPM_PACKAGES[0].tarball_url,
        "model": build_demo_ocr.REC_MODEL.url,
        "config": build_demo_ocr.REC_CONFIG.url,
    }[tampered]
    site.content[url] += b" changed"
    out = tmp_path / "ocr"
    out.mkdir()
    (out / "manifest.json").write_text('{"files": {}}', encoding="utf-8")

    with pytest.raises(build_demo_ocr.DemoOcrError):
        build_demo_ocr.collect(out, opener=site.open)
    assert [p.name for p in out.iterdir()] == ["manifest.json"]


def test_collect_refuses_a_file_that_differs_inside_a_good_tarball(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = _Site(monkeypatch)
    package = build_demo_ocr.NPM_PACKAGES[0]
    pins = dict(package.files)
    pins["dist/a.mjs"] = ("ort/a.mjs", "0" * 64)
    monkeypatch.setattr(build_demo_ocr, "NPM_PACKAGES", (package._replace(files=pins),))
    with pytest.raises(build_demo_ocr.DemoOcrError, match=r"dist/a\.mjs: sha256"):
        build_demo_ocr.collect(tmp_path / "ocr", opener=site.open)


def test_download_refuses_plain_http() -> None:
    with pytest.raises(build_demo_ocr.DemoOcrError, match="https"):
        build_demo_ocr._download("http://example.invalid/model.onnx")


def test_main_reports_success_and_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    site = _Site(monkeypatch)
    assert build_demo_ocr.main([], out_dir=tmp_path / "ok", opener=site.open) == 0
    assert "OCR 파일 7개" in capsys.readouterr().out

    def offline(url: str) -> bytes:
        raise OSError(f"no network for {url}")

    assert build_demo_ocr.main([], out_dir=tmp_path / "fail", opener=offline) == 1
    err = capsys.readouterr().err
    assert err.startswith("체험판 OCR 파일을 모으지 못했다: no network")
    assert "Traceback" not in err
    with pytest.raises(SystemExit):
        build_demo_ocr.main(["--out", str(tmp_path)])


def test_pinned_values_are_well_formed() -> None:
    targets: list[str] = []
    for package in build_demo_ocr.NPM_PACKAGES:
        assert package.integrity.startswith("sha512-")
        assert package.tarball_url.startswith("https://registry.npmjs.org/")
        for target, sha in package.files.values():
            assert _SHA256.fullmatch(sha), target
            targets.append(target)
    models = (build_demo_ocr.DET_MODEL, build_demo_ocr.REC_MODEL, build_demo_ocr.REC_CONFIG)
    for model in models:
        assert _SHA256.fullmatch(model.sha256)
        assert _MODEL_URL.fullmatch(model.url)
    assert len(targets) == len(set(targets))
    assert {target.split("/", 1)[0] for target in targets} == {"ort", "pdfjs"}
    assert len([t for t in targets if t.startswith("pdfjs/cmaps/")]) == 24
