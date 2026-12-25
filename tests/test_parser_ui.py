"""무의존성 로컬 웹 UI(`autoetl ui`) 및 환경 진단(`autoetl doctor`) E2E 테스트."""

from __future__ import annotations

import base64
import io
import json
import urllib.error
import urllib.request
import zipfile

import pytest

from autoetl.cli import main
from autoetl.doctor import DoctorCheck, DoctorReport, collect_doctor_report, render_doctor_markdown
from autoetl.parser import ParserInputError
from autoetl.parser.ui import create_ui_server


def _make_mini_docx_bytes(text: str = "웹 UI 파싱 테스트 문장입니다.") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body>"
            "</w:document>",
        )
    return buf.getvalue()


def test_doctor_report_and_cli(capsys: pytest.CaptureFixture[str]) -> None:
    """`collect_doctor_report`와 `autoetl doctor [--json]` CLI 출력을 검증한다."""
    report = collect_doctor_report()
    assert len(report.supported_extensions) >= 8
    assert ".xlsx" in report.supported_extensions
    assert ".hwp" in report.supported_extensions
    rhwp_chk = next(c for c in report.checks if "rhwp" in c.name)
    assert rhwp_chk.available is True
    assert "rhwp-python" in rhwp_chk.detail
    md = render_doctor_markdown(report)
    assert "Auto ETL / Auto Parser" in md
    assert "rhwp" in md

    assert main(["doctor"]) == 0
    out_md = capsys.readouterr().out
    assert "OOXML" in out_md

    assert main(["doctor", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert ".pdf" in data["supported_extensions"]
    assert len(data["checks"]) >= 5


def test_doctor_markdown_marks_missing_core_parser() -> None:
    report = DoctorReport(
        version="test",
        python_version="3.10",
        platform="test",
        checks=[
            DoctorCheck(
                name="PDF parser",
                category="core_parser",
                available=False,
                detail="missing",
            ),
            DoctorCheck(
                name="Optional renderer",
                category="optional_renderer",
                available=False,
                detail="missing",
            ),
            DoctorCheck(
                name="Ready parser",
                category="core_parser",
                available=True,
                detail="ready",
            ),
        ],
    )
    before = report.model_dump(mode="json")

    md = render_doctor_markdown(report)

    assert "| PDF parser | MISSING | missing |" in md
    assert "| Optional renderer | OPTIONAL | missing |" in md
    assert "| Ready parser | OK | ready |" in md
    assert report.model_dump(mode="json") == before


def test_doctor_distinguishes_rhwp_load_vs_version_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`doctor`가 `rhwp` 로드 실패와 버전 조회 실패의 가용성 상태를 구분한다."""
    import types

    def fail_load() -> object:
        raise ImportError("undefined symbol: FT_Palette_Data_Get")

    monkeypatch.setattr("autoetl.doctor.load_rhwp", fail_load)
    rep_fail = collect_doctor_report()
    chk_fail = next(c for c in rep_fail.checks if "rhwp" in c.name)
    assert chk_fail.available is False
    assert "로드 실패" in chk_fail.detail
    assert "libfreetype6" in chk_fail.install_hint

    broken_ver_mod = types.SimpleNamespace(
        version=lambda: (_ for _ in ()).throw(RuntimeError("boom")),
        rhwp_core_version=lambda: "0.7.17",
    )
    monkeypatch.setattr("autoetl.doctor.load_rhwp", lambda: broken_ver_mod)
    rep_ok = collect_doctor_report()
    chk_ok = next(c for c in rep_ok.checks if "rhwp" in c.name)
    assert chk_ok.available is True
    assert "버전 조회 실패" in chk_ok.detail


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.0.10"])
def test_ui_server_rejects_non_loopback_host(host: str) -> None:
    """로컬 웹 UI는 `0.0.0.0`·사설 IP 같은 비루프백 바인딩을 `ParserInputError`로 차단한다."""
    with pytest.raises(ParserInputError, match="루프백"):
        create_ui_server(host=host, port=0)


def test_ui_server_cli_rejects_non_loopback_and_safe_close() -> None:
    """CLI도 비루프백 요청 시 종료 코드 1을 반환하고, 미기동 서버 close()도 안전하게 종료한다."""
    # CLI도 비루프백 요청 시 종료 코드 1 반환
    assert main(["ui", "--host", "0.0.0.0", "--no-browser"]) == 1

    # serve_forever() 미호출 상태에서 close() 호출 시 교착 없이 종료되어야 한다
    idle_srv = create_ui_server(host="127.0.0.1", port=0)
    idle_srv.close()


def test_ui_server_end_to_end_parse_and_zip_download() -> None:
    """실제 로컬 HTTP 서버에서 HTML·`/api/doctor`·`/api/parse`·`/api/download` 왕복을 검증한다."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    with create_ui_server(host="127.0.0.1", port=0) as srv:
        # 1. GET / (새 화면), GET /classic (예전 화면)
        with opener.open(
            urllib.request.Request(f"{srv.url}/", headers={"X-AutoETL-Token": srv.access_token})
        ) as resp:
            assert resp.status == 200
            html = resp.read().decode("utf-8")
            assert "<title>AutoETL</title>" in html
            assert 'src="/next/assets/index.js"' in html
        with opener.open(
            urllib.request.Request(
                f"{srv.url}/classic", headers={"X-AutoETL-Token": srv.access_token}
            )
        ) as resp:
            assert resp.status == 200
            html = resp.read().decode("utf-8")
            assert "AutoETL" in html
            assert "문서 글·표 추출" in html

        # 2. GET /api/doctor
        with opener.open(
            urllib.request.Request(
                f"{srv.url}/api/doctor", headers={"X-AutoETL-Token": srv.access_token}
            )
        ) as resp:
            assert resp.status == 200
            doc_json = json.loads(resp.read().decode("utf-8"))
            assert ".xlsx" in doc_json["supported_extensions"]

        # 3. POST /api/parse (chunk_overlap=0 포함)
        docx_bytes = _make_mini_docx_bytes("로컬 웹 UI E2E 검증 본문")
        req_payload = json.dumps(
            {
                "filename": "demo.docx",
                "content_base64": base64.b64encode(docx_bytes).decode("ascii"),
                "options": {
                    "include_comments": True,
                    "include_chunks": True,
                    "chunk_max_chars": 800,
                    "chunk_overlap": 0,
                },
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            f"{srv.url}/api/parse",
            data=req_payload,
            headers={"Content-Type": "application/json", "X-AutoETL-Token": srv.access_token},
            method="POST",
        )
        with opener.open(req) as resp:
            assert resp.status == 200
            parsed = json.loads(resp.read().decode("utf-8"))
            assert parsed["document"]["format"] == "docx"
            assert "로컬 웹 UI E2E 검증 본문" in parsed["markdown"]
            assert len(parsed["chunks"]) >= 1
            bundle_id = parsed["bundle_id"]
            assert bundle_id

        # 4. GET /api/download/<bundle_id>
        with opener.open(
            urllib.request.Request(
                f"{srv.url}/api/download/{bundle_id}",
                headers={"X-AutoETL-Token": srv.access_token},
            )
        ) as resp:
            assert resp.status == 200
            zbytes = resp.read()
        with zipfile.ZipFile(io.BytesIO(zbytes), "r") as zf:
            names = set(zf.namelist())
            assert {"parsed.json", "document.md", "chunks.jsonl", "routing_report.md"} <= names

        # 5. 미지원 확장자 400 가드
        bad_req = urllib.request.Request(
            f"{srv.url}/api/parse",
            data=json.dumps({"filename": "evil.exe", "content_base64": "AAAA"}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-AutoETL-Token": srv.access_token},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            opener.open(bad_req)
        assert exc_info.value.code == 400


def test_ui_server_korean_nfd_filename_normalized_and_rfc5987_download() -> None:
    """macOS NFD 한글 파일명 NFC 정규화와 RFC 5987 UTF-8 ZIP 다운로드 헤더를 검증한다."""
    import unicodedata
    from urllib.parse import unquote

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    nfc_name = "(보도자료) 2026년 제2차 보조금관리위원회 개최.docx"
    nfd_name = unicodedata.normalize("NFD", nfc_name)
    assert nfd_name != nfc_name

    with create_ui_server(host="127.0.0.1", port=0) as srv:
        docx_bytes = _make_mini_docx_bytes("한글 파일명 테스트 본문")
        req_payload = json.dumps(
            {
                "filename": nfd_name,
                "content_base64": base64.b64encode(docx_bytes).decode("ascii"),
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            f"{srv.url}/api/parse",
            data=req_payload,
            headers={"Content-Type": "application/json", "X-AutoETL-Token": srv.access_token},
            method="POST",
        )
        with opener.open(req) as resp:
            assert resp.status == 200
            parsed = json.loads(resp.read().decode("utf-8"))
            assert parsed["document"]["source_path"] == nfc_name
            assert unicodedata.is_normalized("NFC", parsed["document"]["source_path"])
            assert f"# {nfc_name}" in parsed["markdown"]
            bundle_id = parsed["bundle_id"]

        with opener.open(
            urllib.request.Request(
                f"{srv.url}/api/download/{bundle_id}",
                headers={"X-AutoETL-Token": srv.access_token},
            )
        ) as resp:
            assert resp.status == 200
            cd = resp.headers.get("Content-Disposition", "")
            assert "filename*=UTF-8''" in cd
            utf8_part = cd.split("filename*=UTF-8''", 1)[1].split(";", 1)[0]
            expected_zip = "(보도자료) 2026년 제2차 보조금관리위원회 개최_autoetl_bundle.zip"
            assert unquote(utf8_part) == expected_zip
            assert "___________" not in cd
