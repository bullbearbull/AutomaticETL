"""A password in the DB address must not reach results or messages."""

from __future__ import annotations

from pathlib import Path

import pytest

from autoetl.cli import main as cli_main
from autoetl.contracts import OrphanPolicy, SchemaOverrideSpec
from autoetl.core import db_loader
from autoetl.core.db_loader import db_address_for_display, inspect_db_catalog, load_tables

_ADDRESS = "postgresql://loader:{}@db.example.invalid:5432/shop"
_MADE_UP = "made-up-value"


@pytest.mark.parametrize(
    ("address", "password"),
    [
        (_ADDRESS, _MADE_UP),
        ("POSTGRES://u:{}@h/db", _MADE_UP),
        ("postgresql://:{}@h/db", _MADE_UP),
        ("postgresql://u:{}@h1:5432,h2:5433/db", _MADE_UP),
        ("postgresql://u:{}@h/db?application_name=me@corp", _MADE_UP),
        ("postgresql://u:{}@h/db", "with@at"),
        ("postgresql://u:{}@h/db", "with?mark"),
        ("postgresql://u:{}@h/db", "with/slash"),
        ("postgresql://h/db?user=u&password={}&sslmode=require", _MADE_UP),
        ("postgresql://h/db?sslpassword={}&user=u", _MADE_UP),
        ("host=h dbname=db user=u password={}", _MADE_UP),
        ("password={} host=h", _MADE_UP),
        ("host=h password = {} dbname=db", _MADE_UP),
        ("host=h sslpassword={} dbname=db", _MADE_UP),
        ("host=h password={} dbname=db", "'two words'"),
        ("host=h password={} dbname=db", r"'it\'s two'"),
        ("host=h password={} dbname=db", r"two\ words"),
        ("host=h password={}", "'not closed"),
    ],
)
def test_password_is_replaced_in_every_form_of_address(address: str, password: str) -> None:
    assert db_address_for_display(address.format(password)) == address.format("***")


@pytest.mark.parametrize(
    "target",
    [
        ":memory:",
        "shop.sqlite",
        "C:/자료/매출.duckdb",
        r"C:\자료\매출.duckdb",
        "매출=2031.sqlite",
        "/data/password=abc/x.sqlite",
        "postgresql://user@host/db",
        "postgresql://host:5432/db?application_name=me@corp",
        "postgresql://[::1]:5432/db",
        "postgresql:///db",
        "host=localhost dbname=shop",
    ],
)
def test_file_paths_and_addresses_without_a_password_stay_the_same(target: str) -> None:
    assert db_address_for_display(target) == target


def test_results_show_the_address_without_its_password(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    address = _ADDRESS.format(_MADE_UP)

    class _LocalFileAdapter(db_loader._DbAdapter):
        """Open a local file for the made-up address so that no server is needed."""

        def __init__(self, target: str | Path, engine: str, *, read_only: bool = False) -> None:
            assert str(target) == address
            super().__init__(tmp_path / "shop.sqlite", engine, read_only=read_only)

    monkeypatch.setattr(db_loader, "_DbAdapter", _LocalFileAdapter)
    # The local file stands in for the server, so the address may go with the default engine here.
    monkeypatch.setattr(db_loader, "_reject_postgres_address", lambda target, engine: None)
    source = tmp_path / "지점.csv"
    reject_all = SchemaOverrideSpec(orphan_policy=OrphanPolicy.REJECT_ALL)

    source.write_text("지점번호,지점명\n1,가온점\n2,나래점\n", encoding="utf-8")
    _, saved = load_tables([source], db_path=address)
    source.write_text("지점번호,지점명\n3,\n4,다솜점\n", encoding="utf-8")
    _, rejected = load_tables([source], db_path=address, overrides=reject_all)
    catalog = inspect_db_catalog(address)

    assert (saved.status, rejected.status) == ("succeeded", "failed")
    shown = _ADDRESS.format("***")
    assert saved.db_target == shown
    assert rejected.db_target == shown
    assert catalog["db_target"] == shown
    assert _MADE_UP not in f"{saved}{rejected}{catalog}"


def test_catalog_command_hides_the_password_when_the_engine_is_not_given(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli_main(["catalog", _ADDRESS.format(_MADE_UP)]) == 2

    message = capsys.readouterr().err
    assert _ADDRESS.format("***") in message
    assert _MADE_UP not in message
