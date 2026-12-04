"""브라우저 안 체험판(frontend/demo.html)이 스캔 쪽 글자를 읽는 데 쓰는 파일을 모은다.

표준 라이브러리와 `pyyaml`(엔진 의존성)만 쓴다.

    uv run --frozen python tools/build_demo_ocr.py

- 실행기 `ort/`: npm `onnxruntime-web`. `ort.min.mjs`(JSEP 묶음)는 WebGPU와 CPU를 모두 돌리고,
  `ort.wasm.min.mjs`는 WebGPU가 없는 브라우저용 CPU 묶음이다. 새 WebGPU 묶음
  (`ort.webgpu.min.mjs`)은 `new Function`을 써서 체험판 보안 정책에 막히므로 싣지 않는다.
- PDF 그리기 `pdfjs/`: npm `pdfjs-dist`. 그림 풀기 wasm 3개와 한국어 CMap을 함께 싣는다.
- 모델 `models/`: PaddlePaddle PP-OCRv5 글자 위치 찾기 모델과 한국어 글자 읽기 모델(ONNX).
  글자 사전은 읽기 모델의 `inference.yml`에서 꺼내 `rec_korean_dict.json`으로 쓴다.

npm 묶음은 레지스트리의 무결성 값(sha512)과 꺼낸 파일마다 고정한 sha256으로, 모델은 Hugging Face
커밋과 sha256으로 고정한다. 하나라도 다르면 아무것도 쓰지 않고 멈춘다.

출력 폴더는 `frontend/demo-public/ocr`로 정해져 있다(먼저 비운다). `manifest.json`
(`{"files": {경로: 바이트 수, ...}}`)을 맨 마지막에 쓰므로, 이 파일이 있으면 다 모인 것이다.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import shutil
import sys
import tarfile
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import NamedTuple

import yaml

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT_DIR = ROOT / "frontend" / "demo-public" / "ocr"
MANIFEST_NAME = "manifest.json"
NOTICE_NAME = "NOTICE.md"
_DOWNLOAD_TIMEOUT_SECONDS = 120
_NPM_REGISTRY = "https://registry.npmjs.org"
_TAR_PREFIX = "package/"

Opener = Callable[[str], bytes]


class NpmPackage(NamedTuple):
    """npm 묶음 하나와 거기서 꺼낼 파일들(묶음 안 경로 → 출력 경로, sha256)."""

    name: str
    version: str
    license: str
    source: str
    integrity: str
    files: Mapping[str, tuple[str, str]]

    @property
    def tarball_url(self) -> str:
        return f"{_NPM_REGISTRY}/{self.name}/-/{self.name}-{self.version}.tgz"


class ModelFile(NamedTuple):
    """Hugging Face 저장소의 커밋에 고정한 모델 파일 하나."""

    repo: str
    commit: str
    path: str
    sha256: str

    @property
    def url(self) -> str:
        return f"https://huggingface.co/{self.repo}/resolve/{self.commit}/{self.path}"


# npm `onnxruntime-web`에는 LICENSE 파일이 없다(package.json에 MIT, 파일 머리에 저작권 줄만 있다).
# 그래서 onnxruntime 저장소의 MIT 허가문을 `ort/LICENSE`로 함께 싣는다.
ORT_LICENSE = """MIT License

Copyright (c) Microsoft Corporation

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""


class DemoOcrError(RuntimeError):
    """OCR 파일을 내려받거나 확인하지 못했다."""


def _cmaps(pins: Mapping[str, str]) -> dict[str, tuple[str, str]]:
    return {f"cmaps/{name}.bcmap": (f"pdfjs/cmaps/{name}.bcmap", sha) for name, sha in pins.items()}


# 한글 글꼴을 넣지 않은 PDF를 그릴 때 pdf.js가 찾는 한국어 CMap.
_KOREAN_CMAPS = {
    "Adobe-Korea1-0": "dfb8c3874f0e5a8c3acf597d2c12d2b63e90bc5e4f0fce990ec4c56077d80b32",
    "Adobe-Korea1-1": "62f277b7b1c441c007797ae707d5c37258d029ce4661a2b911e2e1ee35e6adc1",
    "Adobe-Korea1-2": "1d77068af462f96d7ad28ad7e7d43eef6423c685b479d7dc25ff5df38db0380d",
    "Adobe-Korea1-UCS2": "857b723088be97255053562bfa41bd1075a7f7910d3bab59a0645c8bbc7060ff",
    "KSC-EUC-H": "6784e16dbc5861c036c23d3e55f0d4ba0975a3e464da0ee8e49bcfff0be070c4",
    "KSC-EUC-V": "fdb36bad85e9924823d49db374067988e024cf80fc894711f2c9178951cbbe95",
    "KSC-H": "c1f6d61f1d3304fd539a65ae72624fa567ecc3853bf52e283958a7a2515b3eee",
    "KSC-Johab-H": "939993d213f68db763bf156217c217ae23af082b91a0eacecf3d11eb4ff8ef8c",
    "KSC-Johab-V": "5d61967aac0e666def721e8b8d0fed8f95a879a14f2e76ce516c3d11c621e519",
    "KSC-V": "d7da5afd9f1fe74816d79c9325f0139a4efb6438664ebfdf9a7aa92f3034360f",
    "KSCms-UHC-H": "5b70d8f6a4fa9e2283dc649f0ff95d906d56efbee50a20e8d2faec3a8fed078e",
    "KSCms-UHC-HW-H": "a5e6ba22aceb02fdedee11bfb9ed138463d89e85b87810b9f075b469d936f8ec",
    "KSCms-UHC-HW-V": "890332a6a26880d463a12f2a6ff048bf9cf7e45077cfb1ca8815b89baa7bf411",
    "KSCms-UHC-V": "1631b531c9a40c8cbe24c2317dba107362e49fa6e18af620414d627c111d570c",
    "KSCpc-EUC-H": "709480682c55cedbb0124b9960d78e28febeee0df2e34607d61aac6601647ec7",
    "KSCpc-EUC-V": "031707887d6fc2378a36cdb6775334fd7a236c3f95048d8436abf43fe26fc49d",
    "UniKS-UCS2-H": "a1081396ab4adb6f4a5b6c15f896963c244c1c9bcb65ce5616d06096a1b9811c",
    "UniKS-UCS2-V": "6cab547431958fbdc1d401d06ebd4dd61a73f5509a10f974df32bcbca11a2e43",
    "UniKS-UTF16-H": "42d35b396286499dfae1737a07adb3a64500df37b426580bfb1d3ea872938519",
    "UniKS-UTF16-V": "5bdb7390c80dcc136cb47d41dc7460082560969c17322ee739fe3020fb642410",
    "UniKS-UTF32-H": "3a01ec51ed1b828101351e337ffb8250abe11880032e5210f881170fed2588de",
    "UniKS-UTF32-V": "dfda895eceaed081af030dbbb962b49629eea817fc3c02bae15db93d0c68acd7",
    "UniKS-UTF8-H": "3fac9c65145f72d7d42157a3b9c5ed6904632184e6a0888f2b828699afd2002f",
    "UniKS-UTF8-V": "9ecc6cf30dd354b9778ddba163b6cc7302b087ce9f39d1ba73472d2b75ed13ca",
}

NPM_PACKAGES: tuple[NpmPackage, ...] = (
    NpmPackage(
        name="onnxruntime-web",
        version="1.31.1",
        license="MIT",
        source="https://github.com/microsoft/onnxruntime",
        integrity="sha512-5GeH+bWQ+HxM10z7erGlsWqryrwMbSvm/1tkIsKTT48g0fI19VXVVC435t4t7VsPdSQeS7NmuZPXrQ73k82URw==",
        files={
            "dist/ort.min.mjs": (
                "ort/ort.min.mjs",
                "52a134dde25935f0b3d31aae963f5b858583cd356c5ba05a0c50cc62eb786d72",
            ),
            "dist/ort-wasm-simd-threaded.jsep.mjs": (
                "ort/ort-wasm-simd-threaded.jsep.mjs",
                "7838b4b2e77d6f1a739cd0de800e7f18a089328b365e6af4d416a88a94fd7fd3",
            ),
            "dist/ort-wasm-simd-threaded.jsep.wasm": (
                "ort/ort-wasm-simd-threaded.jsep.wasm",
                "5ab8361783822d02a57d1e97cf2514bceb451a628f2b29ae0d7b6e618201ff8f",
            ),
            "dist/ort.wasm.min.mjs": (
                "ort/ort.wasm.min.mjs",
                "c21d9c326d453a4a61398270c804d5979e118540597cb0c07f7b3d64e6098234",
            ),
            "dist/ort-wasm-simd-threaded.mjs": (
                "ort/ort-wasm-simd-threaded.mjs",
                "30ed0b5cd1182ede931fea448afb567d4dc705ec957af09f108a2be5f770dac3",
            ),
            "dist/ort-wasm-simd-threaded.wasm": (
                "ort/ort-wasm-simd-threaded.wasm",
                "4b884c203b0fa48d057be3332c65513ff85aa3c5bddd6946acc0fab7ecda001d",
            ),
        },
    ),
    NpmPackage(
        name="pdfjs-dist",
        version="6.5.438",
        license="Apache-2.0",
        source="https://github.com/mozilla/pdf.js",
        integrity="sha512-vg8Pw1x+AFKy4AMDvhuWl5cOYV8d698UoEANoFFhc79hqXDnZQqnOXoxw3HG907WHOg1JYOvLhP756boddFxpA==",
        files={
            "build/pdf.min.mjs": (
                "pdfjs/pdf.min.mjs",
                "3a88402882cfa3e7e72c2c9b5149f52f0f88baf1c5b62aa11a41abdbc2072440",
            ),
            "build/pdf.worker.min.mjs": (
                "pdfjs/pdf.worker.min.mjs",
                "1e64c8240e54735ec5913b37acd5134747799cb8c6bb3777c70adbc01232d2aa",
            ),
            "wasm/jbig2.wasm": (
                "pdfjs/wasm/jbig2.wasm",
                "466f45c2a61a698152fb5400c27e56ff2ceb73dcb71fde3fc366a502308eaab0",
            ),
            "wasm/openjpeg.wasm": (
                "pdfjs/wasm/openjpeg.wasm",
                "7ea4b2b04613370ad4e9c1162da750cc88b4b176eac0d0c164b3caff23fc0a46",
            ),
            "wasm/qcms_bg.wasm": (
                "pdfjs/wasm/qcms_bg.wasm",
                "663d86126d5f5fcb1c61490f94353e2a8375660b8c5498ab3ebab5a34b08800e",
            ),
            "LICENSE": (
                "pdfjs/LICENSE",
                "0d542e0c8804e39aa7f37eb00da5a762149dc682d7829451287e11b938e94594",
            ),
            **_cmaps(_KOREAN_CMAPS),
        },
    ),
)

_DET_REPO = "PaddlePaddle/PP-OCRv5_mobile_det_onnx"
_REC_REPO = "PaddlePaddle/korean_PP-OCRv5_mobile_rec_onnx"
_DET_COMMIT = "e6f4fa85f00e168c862bc462aebca69eef9b3d3d"
_REC_COMMIT = "5c6f574b8e2230adf4287b33e736d71b9fabd28e"
DET_MODEL = ModelFile(
    _DET_REPO,
    _DET_COMMIT,
    "inference.onnx",
    "a431985659dc921974177a95adcfbb90fd9e51989a5e04d70d0b75f597b6e61d",
)
REC_MODEL = ModelFile(
    _REC_REPO,
    _REC_COMMIT,
    "inference.onnx",
    "92f0b7785e64fc9090106a241cf4c1eb97472824558272751b88a2a4476d3a08",
)
REC_CONFIG = ModelFile(
    _REC_REPO,
    _REC_COMMIT,
    "inference.yml",
    "f757fa1c40e99edcf27e9cce879b93eb2a51fa46f5ef39095689b8c37dd75998",
)
# 한국어 읽기 모델의 글자 사전 크기(inference.yml의 목록 길이).
REC_DICT_SIZE = 11945


def _download(url: str) -> bytes:
    if not url.startswith("https://"):
        raise DemoOcrError(f"https 주소만 내려받는다: {url}")
    with urllib.request.urlopen(url, timeout=_DOWNLOAD_TIMEOUT_SECONDS) as response:
        data: bytes = response.read()
    return data


def _require_sha256(label: str, data: bytes, expected: str) -> bytes:
    actual = hashlib.sha256(data).hexdigest()
    if actual != expected:
        raise DemoOcrError(f"{label}: sha256이 고정값과 다르다 (받은 값 {actual}, 기대 {expected})")
    return data


def require_integrity(label: str, data: bytes, integrity: str) -> bytes:
    """npm 무결성 값(`sha512-<base64>`)과 `data`가 맞는지 확인한다."""
    algorithm, _, expected = integrity.partition("-")
    if algorithm != "sha512" or not expected:
        raise DemoOcrError(f"{label}: sha512 무결성 값만 받는다: {integrity!r}")
    actual = base64.b64encode(hashlib.sha512(data).digest()).decode("ascii")
    if actual != expected:
        raise DemoOcrError(f"{label}: npm 무결성 값과 다르다 (받은 값 sha512-{actual})")
    return data


def read_tarball(data: bytes, wanted: Sequence[str]) -> dict[str, bytes]:
    """npm 묶음(.tgz)에서 `package/` 아래 `wanted` 경로의 일반 파일만 꺼낸다."""
    found: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        for member in archive.getmembers():
            path = member.name.removeprefix(_TAR_PREFIX)
            if member.isfile() and member.name.startswith(_TAR_PREFIX) and path in wanted:
                handle = archive.extractfile(member)
                if handle is not None:
                    found[path] = handle.read()
    missing = [path for path in wanted if path not in found]
    if missing:
        raise DemoOcrError(f"npm 묶음에 없는 파일이다: {', '.join(missing)}")
    return found


def character_dict(config_text: str) -> list[str]:
    """읽기 모델 `inference.yml`의 `PostProcess.character_dict` 글자 목록을 꺼낸다."""
    config = yaml.safe_load(config_text)
    post = config.get("PostProcess") if isinstance(config, dict) else None
    chars = post.get("character_dict") if isinstance(post, dict) else None
    if not isinstance(chars, list) or not all(isinstance(c, str) for c in chars):
        raise DemoOcrError("inference.yml에 글자 목록(PostProcess.character_dict)이 없다")
    if len(chars) != REC_DICT_SIZE:
        raise DemoOcrError(f"글자 사전이 {len(chars)}자다 (기대 {REC_DICT_SIZE}자)")
    return chars


def _npm_files(package: NpmPackage, opener: Opener) -> dict[str, bytes]:
    label = f"{package.name}@{package.version}"
    tarball = require_integrity(label, opener(package.tarball_url), package.integrity)
    contents = read_tarball(tarball, list(package.files))
    return {
        target: _require_sha256(f"{label} {path}", contents[path], sha)
        for path, (target, sha) in package.files.items()
    }


def _notice() -> str:
    lines = [
        "# Third-party files in this folder",
        "",
        "The demo reads text on scanned pages in the browser with these files, unmodified.",
        "",
    ]
    for package in NPM_PACKAGES:
        folder = next(iter(package.files.values()))[0].split("/", 1)[0]
        lines += [
            f"- `{folder}/`: npm `{package.name}` {package.version}, {package.license}"
            f" (license text in `{folder}/LICENSE`). Source: {package.source}",
        ]
    lines += [
        "- `models/det.onnx`: PaddlePaddle PP-OCRv5 text detection model, Apache-2.0"
        " (license text in `pdfjs/LICENSE`, the same license).",
        f"  https://huggingface.co/{DET_MODEL.repo} (commit {DET_MODEL.commit})",
        "- `models/rec_korean.onnx`, `models/rec_korean_dict.json` (the character list of the"
        " model's `inference.yml`): PaddlePaddle PP-OCRv5 Korean text recognition model,"
        " Apache-2.0.",
        f"  https://huggingface.co/{REC_MODEL.repo} (commit {REC_MODEL.commit})",
        "",
    ]
    return "\n".join(lines)


def gather(opener: Opener = _download) -> dict[str, bytes]:
    """모든 파일을 내려받아 확인한 뒤 출력 경로 → 내용으로 돌려준다. 쓰지는 않는다."""
    files: dict[str, bytes] = {}
    for package in NPM_PACKAGES:
        files.update(_npm_files(package, opener))
    files["models/det.onnx"] = _require_sha256("det.onnx", opener(DET_MODEL.url), DET_MODEL.sha256)
    files["models/rec_korean.onnx"] = _require_sha256(
        "rec_korean.onnx", opener(REC_MODEL.url), REC_MODEL.sha256
    )
    config = _require_sha256("inference.yml", opener(REC_CONFIG.url), REC_CONFIG.sha256)
    chars = character_dict(config.decode("utf-8"))
    files["models/rec_korean_dict.json"] = json.dumps(chars, ensure_ascii=False).encode("utf-8")
    files["ort/LICENSE"] = ORT_LICENSE.encode("utf-8")
    files[NOTICE_NAME] = _notice().encode("utf-8")
    return files


def collect(out_dir: Path, *, opener: Opener = _download) -> dict[str, int]:
    """출력 폴더를 비우고 파일들과 `manifest.json`을 쓴다. 경로 → 바이트 수를 돌려준다.

    모두 내려받아 확인한 뒤에 폴더를 비우므로, 도중에 멈추면 이전 결과가 그대로 남는다.
    `manifest.json`은 맨 마지막에 쓴다.
    """
    files = gather(opener)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    for path, data in files.items():
        target = out_dir / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    sizes = {path: len(data) for path, data in sorted(files.items())}
    (out_dir / MANIFEST_NAME).write_text(
        json.dumps({"files": sizes}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return sizes


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "체험판의 스캔 글자 읽기(OCR) 파일을 모은다. "
            f"출력 폴더({DEFAULT_OUT_DIR.relative_to(ROOT).as_posix()})를 먼저 비운다."
        )
    )
    return parser.parse_args(argv)


def main(
    argv: Sequence[str] | None = None,
    *,
    out_dir: Path = DEFAULT_OUT_DIR,
    opener: Opener = _download,
) -> int:
    """OCR 파일을 모으고 결과를 출력한다. 0이 성공이다.

    명령줄은 인자를 받지 않는다(`--help`만). 키워드 인자는 테스트용이다.
    """
    _parse_args(argv)
    try:
        sizes = collect(out_dir, opener=opener)
    except (OSError, ValueError, yaml.YAMLError, tarfile.TarError, DemoOcrError) as exc:
        print(f"체험판 OCR 파일을 모으지 못했다: {exc}", file=sys.stderr)
        return 1
    total = sum(sizes.values()) / 1_000_000
    print(f"{out_dir}에 OCR 파일 {len(sizes)}개({total:.1f}MB)와 {MANIFEST_NAME}을 썼다.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
