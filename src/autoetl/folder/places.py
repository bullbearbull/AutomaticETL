"""자료 폴더와, 거기서 만든 DB·색인을 두는 자리.

DB와 색인은 자료 폴더 안에 두지 않는다. 폴더를 지우거나 옮겨도 남고, 만든 파일을 다시
자료로 읽는 일도 없다. 자리는 마스킹 키와 같은 사용자 설정 폴더 아래 `autoetl/folders/`이고
`AUTOETL_FOLDERS_DIR` 환경 변수로 바꿀 수 있다.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from autoetl.core.errors import InputError
from autoetl.folder.lock import writer_lock
from autoetl.user_dirs import config_dir

_SETTINGS_FILE = "settings.json"
_SETTINGS_WAIT_SECONDS = 5.0
OWN_AI = "own"


@dataclass(frozen=True)
class AiChoice:
    """사용자가 쓰기로 한 이 컴퓨터의 AI. 서버의 주소와 모델 이름이다.

    이 프로그램이 내려받아 직접 켜는 모델이면 주소 자리에 ``OWN_AI``를 적는다.
    """

    url: str
    model: str

    @property
    def is_own(self) -> bool:
        """내려받아 직접 켜는 모델인가."""
        return self.url == OWN_AI


@dataclass(frozen=True)
class FolderSettings:
    """사용자가 고른 자료 폴더와 저장 방법."""

    folder: Path
    mask_personal: bool = True
    # 없으면 AI를 쓰지 않는다.
    ai: AiChoice | None = None
    # AI를 쓸지 정한 적이 있는가. 정했으면 화면이 다시 권하지 않는다.
    ai_decided: bool = False


@dataclass(frozen=True)
class Workspace:
    """자료 폴더 하나와 거기서 만든 파일의 자리."""

    folder: Path
    store: Path

    @property
    def data_db(self) -> Path:
        """표를 넣는 SQLite DB."""
        return self.store / "data.sqlite"

    @property
    def documents_db(self) -> Path:
        """문서를 넣는 검색용 색인."""
        return self.store / "documents.sqlite"

    @property
    def state_db(self) -> Path:
        """어느 파일을 언제 넣었는지와 사용자의 답."""
        return self.store / "state.sqlite"

    @property
    def lock_file(self) -> Path:
        """쓰는 프로그램을 하나로 묶는 잠금 파일."""
        return self.store / "writer.lock"

    @property
    def ai_lock_file(self) -> Path:
        """이 폴더의 자료를 AI에게 묻는 프로그램을 하나로 묶는 잠금 파일."""
        return self.store / "ai.lock"


def stores_dir() -> Path:
    """폴더마다의 DB와 색인을 모아 두는 자리."""
    override = os.environ.get("AUTOETL_FOLDERS_DIR")
    return Path(override).expanduser() if override else config_dir() / "autoetl" / "folders"


def default_folder() -> Path:
    """폴더를 고르지 않았을 때 쓰는 자료 폴더."""
    return Path.home() / "Automatics" / "자료"


def private_dir(path: Path) -> Path:
    """이 사용자만 볼 수 있는 폴더를 만들고 돌려준다."""
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name == "posix":
        with contextlib.suppress(OSError):
            path.chmod(0o700)
    return path


def workspace_for(folder: Path) -> Workspace:
    """그 폴더의 DB와 색인 자리. 같은 폴더면 언제나 같은 자리다."""
    resolved = folder.expanduser().resolve()
    digest = hashlib.sha256(str(resolved).encode("utf-8", "surrogatepass")).hexdigest()[:16]
    return Workspace(folder=resolved, store=stores_dir() / digest)


def check_folder(folder: Path) -> Path:
    """자료 폴더로 쓸 수 있는 폴더인지 보고, 풀어 쓴 경로를 돌려준다."""
    resolved = folder.expanduser().resolve()
    if not resolved.is_dir():
        raise InputError(f"폴더가 없습니다: {folder}")
    if resolved == Path(resolved.anchor) or resolved == Path.home().resolve():
        raise InputError(
            "디스크 전체나 홈 폴더는 자료 폴더로 쓸 수 없습니다. 그 안의 폴더를 골라 주세요."
        )
    stores = stores_dir().resolve()
    if resolved == stores or resolved in stores.parents or stores in resolved.parents:
        raise InputError(
            "만든 DB를 두는 자리가 들어 있는 폴더는 쓸 수 없습니다. 다른 폴더를 골라 주세요."
        )
    return resolved


def read_settings() -> FolderSettings:
    """고른 폴더를 읽는다. 고른 적이 없거나 읽을 수 없으면 기본값이다."""
    try:
        raw = json.loads((stores_dir() / _SETTINGS_FILE).read_text(encoding="utf-8"))
        folder = raw["folder"]
        mask = raw.get("mask_personal", True)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return FolderSettings(default_folder())
    if not isinstance(folder, str) or not folder:
        return FolderSettings(default_folder())
    # 모르는 값이면 가리는 쪽으로 읽는다.
    return FolderSettings(
        Path(folder),
        mask_personal=mask is not False,
        ai=_read_choice(raw.get("ai")),
        ai_decided="ai" in raw,
    )


def _read_choice(raw: object) -> AiChoice | None:
    url, model = (raw.get("url"), raw.get("model")) if isinstance(raw, dict) else (None, None)
    if not (isinstance(url, str) and isinstance(model, str) and url and model):
        return None
    return AiChoice(url, model)


def _write_settings(target: Path, settings: FolderSettings) -> None:
    document: dict[str, object] = {
        "folder": str(settings.folder),
        "mask_personal": settings.mask_personal,
    }
    if settings.ai_decided:
        document["ai"] = None if settings.ai is None else asdict(settings.ai)
    staging = target.with_name(f".{_SETTINGS_FILE}.new")
    staging.write_text(json.dumps(document, ensure_ascii=False) + "\n", encoding="utf-8")
    staging.replace(target)


def _change(how: Callable[[FolderSettings], FolderSettings]) -> FolderSettings:
    """설정을 고쳐 적는다.

    화면과 명령이 함께 바꿔도 서로가 바꾼 것을 되돌리지 않게, 읽고 적는 동안 잠근다.
    """
    target = private_dir(stores_dir()) / _SETTINGS_FILE
    lock_file = target.with_name(f"{_SETTINGS_FILE}.lock")
    with writer_lock(lock_file, wait_seconds=_SETTINGS_WAIT_SECONDS) as locked:
        if not locked:
            raise InputError("다른 프로그램이 설정을 바꾸고 있습니다. 잠시 뒤 다시 해 주세요.")
        changed = how(read_settings())
        _write_settings(target, changed)
    return changed


def change_settings(
    *, folder: Path | None = None, mask_personal: bool | None = None
) -> FolderSettings:
    """준 것만 바꾸어 적어 둔다. 다음에 켤 때도 그 폴더를 살핀다."""
    return _change(
        lambda now: replace(
            now,
            folder=now.folder if folder is None else folder,
            mask_personal=now.mask_personal if mask_personal is None else mask_personal,
        )
    )


def choose_ai(choice: AiChoice | None) -> FolderSettings:
    """쓸 AI를 바꾸거나(``None``이면) 끈다. 붙여 둔 이름표는 그대로 둔다."""
    return _change(lambda now: replace(now, ai=choice, ai_decided=True))


def open_folder(folder: Path | None = None) -> tuple[Workspace, FolderSettings]:
    """쓸 폴더를 정하고 자리를 만든다. 고르지 않았으면 기본 폴더를 새로 만든다."""
    settings = read_settings()
    if folder is not None:
        settings = replace(settings, folder=folder)
    elif settings.folder == default_folder():
        settings.folder.mkdir(parents=True, exist_ok=True)
    workspace = workspace_for(settings.folder)
    # 골라 둔 폴더가 지금 없을 수 있다(뽑아 둔 외장 디스크). 그때도 앞서 넣은 것은 보여 준다.
    if folder is not None or workspace.folder.is_dir():
        check_folder(workspace.folder)
    private_dir(workspace.store)
    return workspace, settings


__all__ = [
    "OWN_AI",
    "AiChoice",
    "FolderSettings",
    "Workspace",
    "change_settings",
    "check_folder",
    "choose_ai",
    "default_folder",
    "open_folder",
    "private_dir",
    "read_settings",
    "stores_dir",
    "workspace_for",
]
