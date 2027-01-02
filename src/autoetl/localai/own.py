"""내려받은 모델을 이 프로그램이 직접 켜서 묻는다.

- 사용자가 받겠다고 한 것만 받는다. 받던 중에 꺼졌으면 다음에 켤 때 이어서 받는다.
- 물을 것이 있을 때만 켜고, 다 물으면 꺼서 메모리를 돌려준다.
- 이 컴퓨터의 주소에서, 켤 때마다 새로 만드는 열쇠를 가진 쪽에만 답하게 한다.
"""

from __future__ import annotations

import contextlib
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tarfile
import time
import zipfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath

from autoetl.folder.lock import writer_lock
from autoetl.localai import catalog, keeper
from autoetl.localai.catalog import Download, OwnModel
from autoetl.localai.fetch import fetch, fetched_bytes, part_of
from autoetl.localai.servers import LocalAiError, Server
from autoetl.user_dirs import data_dir

_PROGRAM_NAME = "llama-server.exe" if sys.platform == "win32" else "llama-server"
# 실행 파일을 푼 폴더와 받은 묶음의 이름.
_PROGRAM_NAMES = "llama-b*"
_CONTEXT_TOKENS = 4096
# 느린 디스크에서 5GB를 처음 읽을 때까지 기다린다.
_START_SECONDS = 180.0
_LOOK_EVERY_SECONDS = 0.2
_STOP_SECONDS = 10.0
# 받기를 막 그만두었으면 받던 쪽이 멈출 때까지 기다린다.
_REMOVE_WAIT_SECONDS = 5.0

_NOT_FOR_HERE = "이 컴퓨터에서 도는 실행 파일이 없어 내려받아 쓸 수 없습니다."
_NOT_HERE = "내려받은 AI의 파일이 없습니다. 다시 받거나 다른 모델을 골라 주세요."
_NOT_STARTED = "내려받은 AI를 켜지 못했습니다(종료 코드 {})."
_NO_DLL = (
    "내려받은 AI를 켜지 못했습니다. Microsoft Visual C++ 재배포 가능 패키지(x64)를 설치한 뒤 "
    "다시 해 주세요."
)
_TOO_SLOW = "내려받은 AI를 켜는 데 너무 오래 걸려 멈췄습니다."
_GETTING = "다른 창이나 프로그램이 이 컴퓨터의 AI를 받고 있습니다."
_ASKING = "다른 창이나 프로그램이 내려받은 AI에게 묻고 있습니다."
_IN_USE = "내려받은 AI를 쓰고 있어 지우지 못했습니다. 잠시 뒤 다시 해 주세요."


def _never() -> bool:
    return False


def ai_dir() -> Path:
    """모델과 실행 파일을 두는 자리."""
    override = os.environ.get("AUTOETL_AI_DIR")
    return Path(override).expanduser() if override else data_dir() / "autoetl" / "ai"


def _model_file(model: OwnModel) -> Path:
    return ai_dir() / "models" / model.download.file


def _program_dir(source: Download) -> Path:
    return ai_dir() / "programs" / source.file.removesuffix(".zip").removesuffix(".tar.gz")


def _wanted_file(model: OwnModel) -> Path:
    """받기로 했다는 표시. 모델마다 따로 두어, 하나를 다 받아도 그사이 고른 다른 것은 남는다."""
    return ai_dir() / f"{model.key}.wanted"


def _program_file() -> Path | None:
    """켤 수 있는 `llama-server`. 아직 없으면 ``None``이다."""
    source = catalog.program()
    found = _program_dir(source) / _PROGRAM_NAME if source else None
    return found if found is not None and found.is_file() else None


def is_here(model: OwnModel) -> bool:
    """켜는 데 필요한 것이 모두 있는가."""
    return _program_file() is not None and _model_file(model).is_file()


def is_wanted(model: OwnModel) -> bool:
    """받기로 했는데 아직 다 받지 못했는가."""
    return _wanted_file(model).is_file()


def want(model: OwnModel) -> None:
    """이 모델을 받기로 한다. 실제로 받는 것은 `get`이다."""
    if catalog.program() is None:
        raise LocalAiError(_NOT_FOR_HERE)
    if not is_here(model):
        _private_dir(ai_dir())
        _wanted_file(model).touch()


def _unwant(model: OwnModel) -> None:
    """받기로 했다는 표시를 지운다. 받은 데까지는 남는다."""
    _wanted_file(model).unlink(missing_ok=True)


def _private_dir(path: Path) -> Path:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def total_bytes(model: OwnModel) -> int:
    """모두 받으면 얼마인가."""
    source = catalog.program()
    return model.download.size_bytes + (source.size_bytes if source else 0)


def bytes_left(model: OwnModel) -> int:
    """쓰려면 얼마나 더 받아야 하는가."""
    source = catalog.program()
    left = model.download.size_bytes - fetched_bytes(_model_file(model))
    if source is not None and _program_file() is None:
        left += source.size_bytes
    return max(left, 0)


# 받기


@contextmanager
def _changing_files(wait_seconds: float = 0.0) -> Iterator[None]:
    """파일을 받거나 지우는 프로그램을 하나로 묶는다."""
    lock_file = _private_dir(ai_dir()) / "files.lock"
    with writer_lock(lock_file, wait_seconds=wait_seconds) as mine:
        if not mine:
            raise LocalAiError(_GETTING)
        yield


def _get_program(source: Download, telling: Callable[[int], bool]) -> bool:
    if _program_file() is not None:
        return True
    archive = _private_dir(ai_dir() / "programs") / source.file
    if not fetch(source, archive, telling):
        return False
    _unpack(archive, _program_dir(source))
    archive.unlink()
    return True


def get(model: OwnModel, telling: Callable[[int, int], bool]) -> bool:
    """받기로 한 것을 모두 받는다. 이미 있는 것은 받지 않는다.

    받은 크기와 받을 크기를 ``telling``에 알리고, 거짓을 돌려받으면 멈춘다. 다 받았는지를
    돌려준다.
    """
    source = catalog.program()
    if source is None:
        raise LocalAiError(_NOT_FOR_HERE)
    total = total_bytes(model)
    try:
        with _changing_files():
            _private_dir(ai_dir() / "models")
            is_done = _get_program(source, lambda done: telling(done, total)) and fetch(
                model.download,
                _model_file(model),
                lambda done: telling(source.size_bytes + done, total),
            )
    except OSError as exc:
        raise LocalAiError(f"내려받은 것을 저장하지 못했습니다({type(exc).__name__}).") from exc
    if is_done:
        _unwant(model)
    return is_done


def _is_needed(name: str) -> bool:
    """묶음에 든 것 가운데 `llama-server`를 켜는 데 쓰는 파일인가."""
    is_library = name.endswith((".so", ".dylib", ".dll")) or ".so." in name
    return is_library or name == _PROGRAM_NAME or name.startswith("LICENSE")


def _unpack_tar(archive: Path, folder: Path) -> None:
    with tarfile.open(archive) as bundle:
        for member in bundle:
            name = PurePosixPath(member.name).name
            if not _is_needed(name):
                continue
            if member.issym():
                # 같은 폴더의 다른 이름이다.
                (folder / name).symlink_to(PurePosixPath(member.linkname).name)
            elif (content := bundle.extractfile(member)) is not None:
                with content, (folder / name).open("wb") as file:
                    shutil.copyfileobj(content, file)


def _unpack_zip(archive: Path, folder: Path) -> None:
    with zipfile.ZipFile(archive) as bundle:
        for member in bundle.infolist():
            name = PurePosixPath(member.filename).name
            if _is_needed(name):
                with bundle.open(member) as content, (folder / name).open("wb") as file:
                    shutil.copyfileobj(content, file)


def _unpack(archive: Path, target: Path) -> None:
    """필요한 파일만 꺼낸다. 다 꺼낸 뒤에 제자리로 옮겨, 꺼내다 만 것을 켜지 않는다."""
    fresh = target.with_name(f"{target.name}.new")
    shutil.rmtree(fresh, ignore_errors=True)
    _private_dir(fresh)
    if archive.suffix == ".zip":
        _unpack_zip(archive, fresh)
    else:
        _unpack_tar(archive, fresh)
    (fresh / _PROGRAM_NAME).chmod(0o700)
    # 앞선 판의 실행 파일은 지운다.
    for old in target.parent.glob(_PROGRAM_NAMES):
        if old.is_dir() and old != fresh:
            shutil.rmtree(old, ignore_errors=True)
    fresh.replace(target)


# 지우기


def _program_files() -> Iterator[Path]:
    """실행 파일과 함께 꺼낸 것, 받다 만 묶음. 살피는 사이에 옮겨진 폴더는 건너뛴다."""
    for found in (ai_dir() / "programs").glob(_PROGRAM_NAMES):
        yield found
        with contextlib.suppress(OSError):
            yield from list(found.iterdir())


def _spare(in_use: OwnModel | None) -> list[Path]:
    """받아 둔 것 가운데 쓰지 않는 파일. 이 프로그램이 받은 것이 아니면 세지도 지우지도 않는다."""
    models = [_model_file(model) for model in catalog.OWN_MODELS if model != in_use]
    found = [*models, *map(part_of, models)]
    if in_use is None:
        found += _program_files()
    return [one for one in found if one.is_file()]


def _size_of(file: Path) -> int:
    try:
        return file.lstat().st_size
    except FileNotFoundError:
        # 받는 일이 막 제자리로 옮겼다.
        return 0


def spare_bytes(in_use: OwnModel | None = None) -> int:
    """쓰지 않는 파일의 크기. 받다 만 것도 센다. ``in_use``는 지금 쓰는 모델이다."""
    return sum(map(_size_of, _spare(in_use)))


def remove(in_use: OwnModel | None = None) -> None:
    """쓰지 않는 파일을 지운다. 쓰는 모델이 없으면 실행 파일까지 모두 지운다."""
    with _changing_files(_REMOVE_WAIT_SECONDS):
        try:
            for model in catalog.OWN_MODELS:
                if model != in_use:
                    _unwant(model)
            for file in _spare(in_use):
                file.unlink(missing_ok=True)
        except OSError as exc:
            raise LocalAiError(_IN_USE) from exc
        if in_use is not None:
            return
        for folder in (ai_dir() / "programs").glob(_PROGRAM_NAMES):
            shutil.rmtree(folder, ignore_errors=True)


# 켜기


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
    return port


def _threads() -> int:
    """다른 일이 멈칫하지 않게 하나는 남긴다."""
    return max(1, min(8, (os.cpu_count() or 2) - 1))


def _command(server: Path, model: OwnModel, port: int) -> list[str]:
    return [
        str(server),
        *("--model", str(_model_file(model))),
        *("--alias", model.title),
        *("--host", "127.0.0.1"),
        *("--port", str(port)),
        *("--ctx-size", str(_CONTEXT_TOKENS)),
        *("--parallel", "1"),
        *("--threads", str(_threads())),
        *("--prio", "-1"),
        # 물었던 것을 메모리에 모아 두지 않는다.
        *("--cache-ram", "0"),
        *("--reasoning", "off"),
        "--offline",
        "--no-ui",
        "--no-slots",
        "--log-disable",
    ]


def _environment(key: str) -> dict[str, str]:
    """사용자가 다른 일에 쓰려고 정한 llama.cpp 설정은 물려주지 않는다."""
    kept = {name: value for name, value in os.environ.items() if not name.startswith("LLAMA_")}
    return {**kept, "LLAMA_API_KEY": key}


def _wait_until_ready(
    process: subprocess.Popen[bytes], server: Server, stopping: Callable[[], bool]
) -> None:
    deadline = time.monotonic() + _START_SECONDS
    while not stopping():
        code = process.poll()
        if code is not None:
            raise LocalAiError(_NO_DLL if code == keeper.NO_DLL else _NOT_STARTED.format(code))
        if server.is_ready():
            return
        if time.monotonic() > deadline:
            raise LocalAiError(_TOO_SLOW)
        time.sleep(_LOOK_EVERY_SECONDS)


def _tell(process: subprocess.Popen[bytes], command: list[str]) -> None:
    """무엇을 켤지 알린다. 벌써 꺼졌으면 켜지기를 기다리는 쪽이 그 까닭을 말한다."""
    if process.stdin is not None:
        with contextlib.suppress(OSError):
            process.stdin.write(keeper.order(command))
            process.stdin.flush()


def _stop(process: subprocess.Popen[bytes]) -> None:
    """표준 입력을 닫으면 지키던 쪽이 모델을 끄고 끝난다."""
    if process.stdin is not None:
        with contextlib.suppress(OSError):
            process.stdin.close()
    try:
        process.wait(_STOP_SECONDS)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


@contextmanager
def _one_at_a_time() -> Iterator[None]:
    """모델을 메모리에 둘씩 올리지 않는다. 다른 프로그램이 켜 두었으면 켜기 전에 그만둔다."""
    with writer_lock(_private_dir(ai_dir()) / "running.lock") as mine:
        if not mine:
            raise LocalAiError(_ASKING)
        yield


@contextmanager
def _started(program_file: Path, model: OwnModel, stopping: Callable[[], bool]) -> Iterator[Server]:
    port, key = _free_port(), secrets.token_urlsafe(32)
    process = subprocess.Popen(
        [sys.executable, "-I", str(Path(keeper.__file__))],
        env=_environment(key),
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        _tell(process, _command(program_file, model, port))
        server = Server("own", f"http://127.0.0.1:{port}", key)
        _wait_until_ready(process, server, stopping)
        yield server
    finally:
        _stop(process)


@contextmanager
def running(model: OwnModel, stopping: Callable[[], bool] = _never) -> Iterator[Server]:
    """내려받은 모델을 켜 두는 동안의 서버. ``stopping``이 참이 되면 다 켜지기를 기다리지 않는다."""
    found = _program_file()
    if found is None or not is_here(model):
        raise LocalAiError(_NOT_HERE)
    with _one_at_a_time(), _started(found, model, stopping) as server:
        yield server


__all__ = [
    "ai_dir",
    "bytes_left",
    "get",
    "is_here",
    "is_wanted",
    "remove",
    "running",
    "spare_bytes",
    "total_bytes",
    "want",
]
