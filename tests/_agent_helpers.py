"""에이전트 연결 테스트가 함께 쓰는 자료 폴더(모두 지어낸 값)."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest

from autoetl.agents import tools
from autoetl.agents.permissions import let_read_documents
from autoetl.agents.tools import AgentTools
from autoetl.folder.places import FolderSettings, Workspace, private_dir
from tests._folder_helpers import STOCK, Desk, write_docx, write_xlsx

MEMBERS = "회원번호,이름,전화번호,주민등록번호,이메일,메모"
CONTACTS = [
    ["담당", "휴대폰", "금액"],
    *([f"담당{n}", f"010-2222-{n:04}", f"{n * 1000:,}"] for n in range(1, 31)),
]


class AgentDesk(Desk):
    """자료 폴더 하나와 그것을 읽는 에이전트."""

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.workspace = Workspace(self.folder, private_dir(root / "store"))
        self.tools = AgentTools("codex")

    def put_members(self, count: int = 12) -> None:
        rows = [
            f"M{n:03},가나{'다라마바사아자차카타'[n % 10]},010-1234-{n:04},"
            f"{80 + n % 9}0101-1{n:06},user{n}@example.com,"
            f"{'다시 걸 번호 010-5678-9012' if n == 3 else '메모 없음'}"
            for n in range(1, count + 1)
        ]
        self.put("회원.csv", "\n".join([MEMBERS, *rows]) + "\n")

    def put_papers(self) -> None:
        """워드 문서 하나와 엑셀 하나."""
        write_docx(
            self.folder / "계약서.docx",
            "계약서 담당자는 홍길동이고 전화는 010-9876-5432, 메일은 hong@example.com이다. "
            "계약 금액은 삼백만 원이다.",
            table=CONTACTS,
        )
        write_xlsx(self.folder / "재고.xlsx", 재고=STOCK)

    def call(self, name: str, **arguments: Any) -> dict[str, Any]:
        said = self.tools.call(name, arguments, threading.Event())
        found = json.loads(said)
        assert isinstance(found, dict)
        return found

    def allow_documents(self) -> None:
        let_read_documents("codex", True)


def make_desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AgentDesk:
    """지금 고른 자료 폴더가 ``tmp_path`` 아래에 있는 컴퓨터."""
    monkeypatch.setenv("AUTOETL_FOLDERS_DIR", str(tmp_path / "stores"))
    monkeypatch.chdir(tmp_path)
    desk = AgentDesk(tmp_path)
    monkeypatch.setattr(tools, "read_settings", lambda: FolderSettings(desk.folder))
    monkeypatch.setattr(tools, "workspace_for", lambda _folder: desk.workspace)
    return desk
