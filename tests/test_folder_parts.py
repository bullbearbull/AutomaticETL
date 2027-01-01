"""자료 폴더의 자리, 훑기, 표 이름, 표로 보기 어려운 시트."""

from __future__ import annotations

import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from autoetl.core.errors import InputError
from autoetl.core.multi_context import SheetTable
from autoetl.folder import places
from autoetl.folder.lock import writer_lock
from autoetl.folder.scan import scan_folder
from autoetl.folder.table_names import FileTableNaming, base_name, common_name, is_form_sheet


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setenv("AUTOETL_FOLDERS_DIR", str(tmp_path / "stores"))
    return home


def test_the_first_start_makes_the_default_folder(home: Path) -> None:
    workspace, settings = places.open_folder()
    assert workspace.folder == (home / "Automatics" / "자료").resolve()
    assert workspace.folder.is_dir()
    assert settings.mask_personal
    assert workspace.store.is_dir()
    assert workspace.folder not in workspace.store.parents


def test_a_chosen_folder_is_remembered(home: Path) -> None:
    chosen = home / "업무"
    chosen.mkdir()
    places.change_settings(folder=chosen, mask_personal=False)
    workspace, settings = places.open_folder()
    assert workspace.folder == chosen.resolve()
    assert settings == places.FolderSettings(chosen, mask_personal=False)
    assert not (home / "Automatics").exists()
    assert workspace.store == places.workspace_for(chosen / ".." / "업무").store

    # 골라 둔 폴더가 지금 없어도 앞서 넣은 것은 볼 수 있다. 새로 고를 때는 있어야 한다.
    chosen.rmdir()
    assert places.open_folder()[0].store == workspace.store
    with pytest.raises(InputError, match="폴더가 없습니다"):
        places.open_folder(chosen)


def test_settings_changed_at_the_same_time_are_all_kept(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = places.read_settings

    def slow() -> places.FolderSettings:
        found = real()
        time.sleep(0.05)
        return found

    monkeypatch.setattr(places, "read_settings", slow)
    with ThreadPoolExecutor() as pool:
        for done in (
            pool.submit(places.change_settings, folder=home / "업무"),
            pool.submit(places.change_settings, mask_personal=False),
        ):
            done.result()
    assert real() == places.FolderSettings(home / "업무", mask_personal=False)


def test_settings_another_program_is_changing_are_left_alone(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(places, "_SETTINGS_WAIT_SECONDS", 0.0)
    lock_file = places.private_dir(places.stores_dir()) / "settings.json.lock"
    with writer_lock(lock_file), pytest.raises(InputError, match="다른 프로그램이 설정을"):
        places.change_settings(mask_personal=False)
    assert places.read_settings().mask_personal


@pytest.mark.parametrize("text", ["", "[]", "{}", '{"folder": 3}', '{"folder": ""}', "깨짐"])
def test_unreadable_settings_fall_back_to_the_default(home: Path, text: str) -> None:
    places.private_dir(places.stores_dir())
    (places.stores_dir() / "settings.json").write_text(text, encoding="utf-8")
    assert places.read_settings() == places.FolderSettings(places.default_folder())


def test_an_unknown_masking_choice_masks(home: Path) -> None:
    places.private_dir(places.stores_dir())
    text = '{"folder": "/자료", "mask_personal": "아니오"}'
    (places.stores_dir() / "settings.json").write_text(text, encoding="utf-8")
    assert places.read_settings().mask_personal


def test_folders_that_hold_the_database_are_refused(home: Path) -> None:
    inside = places.private_dir(places.stores_dir() / "안쪽")
    refused = [home, Path(home.anchor), places.stores_dir(), places.stores_dir().parent, inside]
    for folder in refused:
        with pytest.raises(InputError):
            places.check_folder(folder)


@pytest.mark.skipif(os.name != "posix", reason="POSIX 권한")
def test_the_store_is_private(home: Path) -> None:
    workspace, _ = places.open_folder()
    assert workspace.store.stat().st_mode & 0o777 == 0o700


def test_scanning_sorts_files_and_passes_over_leftovers(tmp_path: Path) -> None:
    for name in (
        "표.CSV",
        "아래/또 아래/글.pdf",
        "사진.jpg",
        "옛.xls",
        "모름.xyz",
        "~$표.xlsx",
        ".숨김.csv",
        ".git/설정.csv",
        "받는 중.csv.crdownload",
        "Thumbs.db",
    ):
        file = tmp_path / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("x", encoding="utf-8")
    view = scan_folder(tmp_path)
    assert {path: seen.kind for path, seen in view.files.items()} == {
        "모름.xyz": "unsupported",
        "사진.jpg": "unsupported",
        "아래/또 아래/글.pdf": "document",
        "옛.xls": "unsupported",
        "표.CSV": "table",
    }
    assert ".xlsx" in view.files["옛.xls"].reason
    assert list(view.files) == sorted(view.files)


@pytest.mark.skipif(os.name != "posix", reason="POSIX 링크와 권한")
def test_links_are_not_followed(tmp_path: Path) -> None:
    outside = tmp_path / "밖"
    outside.mkdir()
    (outside / "남의 것.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    folder = tmp_path / "자료"
    folder.mkdir()
    (folder / "폴더 링크").symlink_to(outside, target_is_directory=True)
    (folder / "파일 링크.csv").symlink_to(outside / "남의 것.csv")
    os.mkfifo(folder / "통로.csv")
    view = scan_folder(folder)
    assert {path: seen.kind for path, seen in view.files.items()} == {
        "폴더 링크": "unsupported",
        "파일 링크.csv": "unsupported",
    }


def test_a_closed_folder_may_still_hold_its_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "잠김").mkdir()
    real = os.scandir

    def closed(path: Path) -> object:
        if Path(path).name == "잠김":
            raise PermissionError(13, "거절")
        return real(path)

    monkeypatch.setattr(os, "scandir", closed)
    view = scan_folder(tmp_path)
    assert view.unreadable == ["잠김"]
    assert view.may_hold("잠김/매출.csv")
    assert not view.may_hold("잠김2/매출.csv")
    monkeypatch.setattr(os, "scandir", real)
    with pytest.raises(OSError):
        scan_folder(tmp_path / "없음")


def _sheet(titles: list[str], rows: list[list[str]], *, merged: bool = False) -> SheetTable:
    return SheetTable(0, [[title] if title else [] for title in titles], rows, merged)


def test_names_come_from_the_path_and_the_sheet() -> None:
    assert base_name("영업/2031/고객.csv") == "영업_2031_고객"
    naming = FileTableNaming("창고.xlsx", known={}, taken={"창고_재고"})
    table = _sheet(["품번", "수량"], [["a", "1"]] * 4)
    assert naming.sheet_tables("Sheet1", [table], has_text=False) == ["창고"]
    assert naming.sheet_tables("창고", [table], has_text=False) == ["창고_2"]
    assert naming.sheet_tables("재고", [table] * 2, has_text=False) == [
        "창고_재고_2",
        "창고_재고_2_2",
    ]
    known = {part: name for name, part in naming.parts.items()}
    again = FileTableNaming("창고.xlsx", known=known, taken=set())
    assert again.sheet_tables("재고", [table], has_text=False) == ["창고_재고_2"]


def test_every_table_of_a_workbook_has_its_own_part() -> None:
    table = _sheet(["품번", "수량"], [["a", "1"]] * 4)
    naming = FileTableNaming("창고.xlsx", known={}, taken=set())
    for sheet, count in {"재고": 2, "재고#2": 1, "재고[2]": 1}.items():
        naming.sheet_tables(sheet, [table] * count, has_text=False)
    assert list(naming.parts.values()) == ["재고", "재고[2]", "재고#2", "재고[2]+"]
    known = {part: name for name, part in naming.parts.items()}
    assert len(set(known.values())) == 4


@pytest.mark.parametrize(
    ("files", "shared"),
    [
        (["매출_1월", "매출_2월"], "매출"),
        (["2031년 3분기 지점별 매출", "2031년 4분기 지점별 매출(최종)"], "지점별_매출"),
        (["매출1", "비용2"], ""),
        (["2031-01", "2031-02"], ""),
        ([], ""),
    ],
)
def test_the_word_that_files_share(files: list[str], shared: str) -> None:
    assert common_name(files) == shared


def test_sheets_that_do_not_look_like_tables() -> None:
    rows = [["1", "가"], ["2", "나"], ["3", "다"]]
    table = _sheet(["번호", "이름표"], rows)
    assert not is_form_sheet([table], has_text=True)
    assert not is_form_sheet([], has_text=True)
    # 두 줄짜리 표도 표 밖에 글이 없으면 표다.
    assert not is_form_sheet([_sheet(["번호", "이름표"], rows[:2])], has_text=False)
    forms = [
        _sheet(["번호", "이름표"], rows[:2], merged=True),
        _sheet(["금액", "금액"], rows),
        _sheet(["", "", "합계"], [["a", "b", "1"]] * 5),
        _sheet(["가", "나", "다", "라"], [["1", "", "", ""]] * 5),
    ]
    for form in forms:
        assert is_form_sheet([table, form], has_text=False)
