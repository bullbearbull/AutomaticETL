"""`name_style`(original/english) 옵션의 Python·CLI·웹 API 배선 회귀 테스트."""

from __future__ import annotations

import base64
import json
import sqlite3
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from autoetl.cli import main
from autoetl.contracts import ColumnOverride, MaskingPolicy, NameStyle, SchemaOverrideSpec
from autoetl.core.db_loader import inspect_db_catalog, load_tables
from autoetl.core.multi_analyze import analyze_tables
from autoetl.core.multi_context import NamedTableInput
from autoetl.core.naming_english import english_ident
from autoetl.parser.ui import create_ui_server

_KOREAN_CSV = (
    "고객번호,고객명,이메일\n1001,홍길동,hong@example.test\n1002,김철수,kim@example.test\n"
)


def _write_csv(tmp_path: Path) -> Path:
    path = tmp_path / "고객목록.csv"
    path.write_text(_KOREAN_CSV, encoding="utf-8")
    return path


def _target_columns(bundle: Any) -> set[str]:
    return {m.target_column for tp in bundle.load_plan.table_plans for m in tp.column_mappings}


def test_analyze_english_and_default_original(tmp_path: Path) -> None:
    source = _write_csv(tmp_path)

    english = analyze_tables([source], name_style="english")
    plan = english.load_plan.table_plans[0]
    assert plan.target_table == "customer_list"
    assert {"customer_no", "customer_name", "email"} <= _target_columns(english)

    original = analyze_tables([source])
    assert original.load_plan.table_plans[0].target_table == "고객목록"
    assert {"고객번호", "고객명", "이메일"} <= _target_columns(original)


@pytest.mark.parametrize("name_style", ["english", "original"])
def test_load_tables_sqlite_name_style(tmp_path: Path, name_style: str) -> None:
    source = _write_csv(tmp_path)
    database = tmp_path / f"{name_style}.sqlite"

    _, result = load_tables([source], db_path=database, engine="sqlite", name_style=name_style)

    assert result.status == "succeeded"
    catalog = inspect_db_catalog(database, engine="sqlite")
    tables = {tbl["table"] for tbl in catalog["business_tables"]}
    expected = "customer_list" if name_style == NameStyle.ENGLISH.value else "고객목록"
    assert expected in tables


def test_english_collision_uses_ascii_lower() -> None:
    used: set[str] = set()
    assert english_ident("Email", kind="column", used=used) == "email"
    assert english_ident("email", kind="column", used=used) == "email_2"


def test_user_override_name_is_verbatim_under_english() -> None:
    source = NamedTableInput(
        name="회원목록",
        headers=("회원번호", "이름"),
        rows=(("1", "가온"), ("2", "나래")),
    )
    overrides = SchemaOverrideSpec(
        columns=[ColumnOverride(table="회원목록", source_column="이름", target_column="CustomName")]
    )

    bundle = analyze_tables(extra_tables=[source], overrides=overrides, name_style="english")

    assert "CustomName" in _target_columns(bundle)
    assert '"CustomName"' in bundle.load_plan.ddl_sql


def test_legacy_override_alias_still_works_under_english(tmp_path: Path) -> None:
    source = tmp_path / "고객목록.csv"
    source.write_text(
        "고객번호,고객 Email\n1001,a@example.test\n1002,b@example.test\n",
        encoding="utf-8",
    )
    overrides = SchemaOverrideSpec(
        columns=[ColumnOverride(table="table_1", source_column="email", masking=MaskingPolicy.HASH)]
    )

    bundle = analyze_tables([source], overrides=overrides, name_style="english")

    plan = bundle.load_plan.table_plans[0]
    assert plan.target_table == "customer_list"
    assert plan.column_masking["고객 Email"] is MaskingPolicy.HASH


def test_cli_accepts_name_style_and_rejects_invalid(tmp_path: Path) -> None:
    source = _write_csv(tmp_path)
    out_dir = tmp_path / "english_out"

    assert main(["analyze", str(source), "--name-style", "english", "--out", str(out_dir)]) == 0
    assert "customer_list" in (out_dir / "ddl.sql").read_text(encoding="utf-8")

    database = tmp_path / "cli.sqlite"
    assert main(["load", str(source), "--db", str(database), "--name-style", "english"]) == 0
    with sqlite3.connect(str(database)) as con:
        names = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "customer_list" in names

    with pytest.raises(SystemExit) as exc_info:
        main(["analyze", str(source), "--name-style", "klingon"])
    assert exc_info.value.code == 2


def _post(url: str, payload: dict[str, object]) -> tuple[int, dict[str, Any]]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with opener.open(req) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _upload(source: Path) -> list[dict[str, str]]:
    return [
        {
            "filename": source.name,
            "content_base64": base64.b64encode(source.read_bytes()).decode("ascii"),
        }
    ]


def test_server_accepts_name_style_and_rejects_invalid(tmp_path: Path) -> None:
    source = _write_csv(tmp_path)
    with create_ui_server(host="127.0.0.1", port=0) as srv:
        status, body = _post(
            f"{srv.url}/api/analyze-tables",
            {"files": _upload(source), "options": {"name_style": "english"}},
        )
        assert status == 200
        assert body["tables"][0]["source"]["table_name"] == "customer_list"

        status, body = _post(
            f"{srv.url}/api/analyze-tables",
            {"files": _upload(source), "options": {"name_style": "klingon"}},
        )
        assert status == 400
        assert "name_style" in body["error"]

        _, analyzed = _post(
            f"{srv.url}/api/analyze-tables",
            {"files": _upload(source), "options": {}},
        )
        session_id = analyzed["session_id"]

        status, loaded = _post(
            f"{srv.url}/api/etl/load-db",
            {"session_id": session_id, "db_engine": "sqlite", "options": {"name_style": "english"}},
        )
        assert status == 200
        assert loaded["catalog"]["business_tables"][0]["table"] == "customer_list"

        status, body = _post(
            f"{srv.url}/api/etl/load-db",
            {"session_id": session_id, "db_engine": "sqlite", "options": {"name_style": "bad"}},
        )
        assert status == 400
        assert "name_style" in body["error"]
