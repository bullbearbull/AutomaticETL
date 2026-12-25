"""XLSX OOXML 리더(`autoetl.parser.xlsx.ooxml`) 오류·빈 입력·경계 값 엣지 테스트.

손상된 ZIP·거짓 크기 선언·빈 워크북·잘못된 셀 좌표·극단 직렬 날짜 등 작은 합성 입력으로
패키지 가드와 숫자/날짜 서식 분류의 드문 분기를 검증한다.
"""

from __future__ import annotations

import datetime
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest

from autoetl.parser.adapters import ParserInputError
from autoetl.parser.xlsx.ooxml import (
    XlsxCellStyle,
    XlsxPackage,
    XlsxStyleCatalog,
    _classify_format_code,
    _extract_si_text,
    _format_decimal_clean,
    _normalize_part_path,
    _parse_xml_bytes,
    _resolve_rel_target,
    _serial_to_datetime,
    col_letters_to_index,
    format_excel_number,
    parse_cell_range,
    parse_cell_ref,
)

_NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_NS_REL = "http://schemas.openxmlformats.org/package/2006/relationships"


def _write_zip(path: Path, parts: dict[str, str | bytes]) -> Path:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, payload in parts.items():
            zf.writestr(name, payload)
    return path


def _minimal_workbook_parts(
    *,
    workbook_xml: str | None = None,
    rels_xml: str | None = None,
    extra: dict[str, str | bytes] | None = None,
) -> dict[str, str | bytes]:
    wb = (
        workbook_xml
        if workbook_xml is not None
        else (
            f'<workbook xmlns="{_NS_MAIN}" xmlns:r="{_NS_R}">'
            '<sheets><sheet name="시트" sheetId="1" r:id="rId1"/></sheets></workbook>'
        )
    )
    rels = (
        rels_xml
        if rels_xml is not None
        else (
            f'<Relationships xmlns="{_NS_REL}">'
            f'<Relationship Id="rId1" Type="{_NS_R}/worksheet" Target="worksheets/sheet1.xml"/>'
            "</Relationships>"
        )
    )
    parts: dict[str, str | bytes] = {
        "xl/workbook.xml": wb,
        "xl/_rels/workbook.xml.rels": rels,
        "xl/worksheets/sheet1.xml": f'<worksheet xmlns="{_NS_MAIN}"><sheetData/></worksheet>',
    }
    if extra:
        parts.update(extra)
    return parts


# ---------------------------------------------------------------------------
# 경로 정규화·관계 해석·셀 좌표
# ---------------------------------------------------------------------------


def test_normalize_part_path_backslash_and_leading_slash() -> None:
    assert _normalize_part_path("\\xl\\workbook.xml") == "xl/workbook.xml"
    assert _normalize_part_path("/xl/workbook.xml") == "xl/workbook.xml"
    assert _normalize_part_path("") == ""


def test_resolve_rel_target_absolute_dotdot_and_backslash() -> None:
    assert _resolve_rel_target("xl/workbook.xml", "/xl/media/a.png") == "xl/media/a.png"
    assert _resolve_rel_target("xl/workbook.xml", "worksheets/sheet1.xml") == (
        "xl/worksheets/sheet1.xml"
    )
    assert _resolve_rel_target("xl/worksheets/sheet1.xml", "../media/a.png") == "xl/media/a.png"
    assert _resolve_rel_target("xl/workbook.xml", "..\\..\\media\\a.png") == "media/a.png"
    # 루트 밖 `..`는 무시되고, `.` 세그먼트는 제거된다
    assert _resolve_rel_target("a.xml", "../../x/./y.xml") == "x/y.xml"
    assert _resolve_rel_target("", "xl/./a.xml") == "xl/a.xml"


def test_parse_xml_bytes_invalid_returns_none() -> None:
    assert _parse_xml_bytes(b"<root>") is None
    assert _parse_xml_bytes(b"") is None
    elem = _parse_xml_bytes(b"<root/>")
    assert elem is not None
    assert elem.tag == "root"


def test_col_letters_to_index_boundaries() -> None:
    assert col_letters_to_index("A") == 0
    assert col_letters_to_index("Z") == 25
    assert col_letters_to_index("AA") == 26
    assert col_letters_to_index("XFD") == 16383
    assert col_letters_to_index("a") == 0
    assert col_letters_to_index("") == 0


@pytest.mark.parametrize(
    ("ref", "expected"),
    [
        ("B12", (11, 1)),
        ("$C$5", (4, 2)),
        (" A1 ", (0, 0)),
        ("XFD1048576", (1048575, 16383)),
    ],
)
def test_parse_cell_ref_valid(ref: str, expected: tuple[int, int]) -> None:
    assert parse_cell_ref(ref) == expected


@pytest.mark.parametrize("ref", ["", "1A", "A", "A0", "AAAAA1", "A1B", "-A1"])
def test_parse_cell_ref_invalid(ref: str) -> None:
    assert parse_cell_ref(ref) is None


def test_parse_cell_range_single_reversed_and_invalid() -> None:
    assert parse_cell_range("B2") == (1, 1, 1, 1)
    assert parse_cell_range("A1:C3") == (0, 0, 2, 2)
    assert parse_cell_range("C3:A1") == (0, 0, 2, 2)
    assert parse_cell_range("A1:B2:C3") is None
    assert parse_cell_range("A1:ZZ") is None
    assert parse_cell_range("foo") is None
    assert parse_cell_range("") is None


# ---------------------------------------------------------------------------
# 숫자 서식 분류·직렬 날짜·소수 정리
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("num_fmt_id", "fmt_code", "expected"),
    [
        (22, "", "datetime"),
        (14, "", "date"),
        (18, "", "time"),
        (9, "", "percent"),
        (3, "", "comma"),
        (0, "", "general"),
        (0, "General", "general"),
        (164, '"₩"#,##0', "comma"),
        (164, "[Red]0.0%", "percent"),
        (164, "yyyy-mm-dd hh:mm:ss", "datetime"),
        (164, "hh:mm", "time"),
        (164, 'yy"년" mm"월" dd"일" hh"시" mm"분"', "datetime"),
        (164, 'yyyy"년" mm"월" dd"일"', "date"),
        (164, "#,##0;[Red]-#,##0", "comma"),
        (164, "\\d", "general"),
        (164, "0.00E+00", "general"),
        (164, "mm:ss", "time"),
    ],
)
def test_classify_format_code(num_fmt_id: int, fmt_code: str, expected: str) -> None:
    assert _classify_format_code(num_fmt_id, fmt_code) == expected


def test_serial_to_datetime_boundaries_and_1900_bug() -> None:
    assert _serial_to_datetime(-1, date1904=False) is None
    assert _serial_to_datetime(2958467, date1904=False) is None
    assert _serial_to_datetime(0, date1904=False) == datetime.datetime(1899, 12, 31)
    assert _serial_to_datetime(1, date1904=False) == datetime.datetime(1900, 1, 1)
    # Excel의 가짜 1900-02-29(직렬 60)는 1900-02-28로 보정된다
    assert _serial_to_datetime(60, date1904=False) == datetime.datetime(1900, 2, 28)
    assert _serial_to_datetime(61, date1904=False) == datetime.datetime(1900, 3, 1)
    assert _serial_to_datetime(44927, date1904=False) == datetime.datetime(2023, 1, 1)
    assert _serial_to_datetime(44927.5, date1904=False) == datetime.datetime(2023, 1, 1, 12)
    # 초 반올림이 자정을 넘기면 다음 날로 이동한다
    assert _serial_to_datetime(0.999999, date1904=False) == datetime.datetime(1900, 1, 1)
    assert _serial_to_datetime(2958465, date1904=False) == datetime.datetime(9999, 12, 31)
    # 상한 직렬(2958466)은 1900 체계에서도 연도 오버플로로 None
    assert _serial_to_datetime(2958466, date1904=False) is None


def test_serial_to_datetime_1904_system_and_overflow() -> None:
    assert _serial_to_datetime(0, date1904=True) == datetime.datetime(1904, 1, 1)
    assert _serial_to_datetime(1.25, date1904=True) == datetime.datetime(1904, 1, 2, 6)
    # 1904 기준 상한 직렬은 연도 오버플로로 None
    assert _serial_to_datetime(2958466, date1904=True) is None


def test_format_decimal_clean_invalid_nonfinite_and_zero() -> None:
    assert _format_decimal_clean("abc", comma=False) == "abc"
    assert _format_decimal_clean("NaN", comma=False) == "NaN"
    assert _format_decimal_clean("Infinity", comma=False) == "Infinity"
    assert _format_decimal_clean("0", comma=False) == "0"
    assert _format_decimal_clean("0.0", comma=True) == "0"
    assert _format_decimal_clean("-0", comma=False) == "0"


def test_format_decimal_clean_float_residual_cleanup() -> None:
    assert _format_decimal_clean("0.30000000000000004", comma=False) == "0.3"
    assert _format_decimal_clean("1.0000000000000002", comma=False) == "1"
    # 15자리 이하 정밀도는 보존된다
    assert _format_decimal_clean("1.0000000005", comma=False) == "1.0000000005"
    # 소수점/지수 없는 16자리 정수는 정리 대상이 아니다
    assert _format_decimal_clean("1234567890123456", comma=False) == "1234567890123456"


def test_format_decimal_clean_large_and_small_exponents() -> None:
    assert _format_decimal_clean("1e25", comma=False) == "1e+25"
    assert _format_decimal_clean("1e6", comma=False) == "1e+6"
    assert _format_decimal_clean("12345678901234567890", comma=False) == "12345678901234567890"
    assert _format_decimal_clean("123456789012345678901", comma=False) == "123456789012345678901"
    assert _format_decimal_clean("1e-10", comma=False) == "1e-10"
    assert _format_decimal_clean("1.23e-12", comma=False) == "1.23e-12"
    # 지수 표기 없는 1e-7은 고정 소수로 펼쳐진다
    assert _format_decimal_clean("0.0000001", comma=False) == "0.0000001"
    # float64 오버플로 입력은 정리 없이 과학 표기로 유지된다
    assert _format_decimal_clean("1234567890123456e999", comma=False) == "1.234567890123456e+1014"


def test_format_decimal_clean_comma_grouping() -> None:
    assert _format_decimal_clean("1234567", comma=True) == "1,234,567"
    assert _format_decimal_clean("1234.5", comma=True) == "1,234.5"
    assert _format_decimal_clean("12345678901234567890", comma=True) == (
        "12,345,678,901,234,567,890"
    )


def test_format_excel_number_empty_and_non_numeric() -> None:
    assert format_excel_number("", None) == ""
    assert format_excel_number("   ", None) == ""
    assert format_excel_number("abc", None) == "abc"


def test_format_excel_number_date_time_variants() -> None:
    date_style = XlsxCellStyle(num_fmt_id=14)
    dt_style = XlsxCellStyle(num_fmt_id=22)
    time_style = XlsxCellStyle(num_fmt_id=18)
    assert format_excel_number("44927", date_style) == "2023-01-01"
    assert format_excel_number("44927.5", dt_style) == "2023-01-01 12:00:00"
    # 날짜 서식이라도 시각 성분이 있으면 날짜+시각으로 출력된다
    assert format_excel_number("44927.25", date_style) == "2023-01-01 06:00:00"
    assert format_excel_number("0.5", time_style) == "12:00:00"
    # 1 미만 직렬은 날짜 서식에서도 시각만 출력된다
    assert format_excel_number("0.25", date_style) == "06:00:00"
    assert format_excel_number("1", XlsxCellStyle(num_fmt_id=14), date1904=True) == "1904-01-02"


def test_format_excel_number_date_out_of_range_falls_back() -> None:
    date_style = XlsxCellStyle(num_fmt_id=14)
    assert format_excel_number("-5", date_style) == "-5"
    assert format_excel_number("3000000", date_style) == "3000000"
    assert format_excel_number("nan", date_style) == "nan"


def test_format_excel_number_percent_and_comma_styles() -> None:
    pct_style = XlsxCellStyle(num_fmt_id=10)
    comma_style = XlsxCellStyle(num_fmt_id=4)
    assert format_excel_number("0.155", pct_style) == "15.5%"
    assert format_excel_number("1", pct_style) == "100%"
    assert format_excel_number("1234567.89", comma_style) == "1,234,567.89"
    assert format_excel_number("42", None) == "42"


# ---------------------------------------------------------------------------
# 공유 문자열 텍스트 추출
# ---------------------------------------------------------------------------


def test_extract_si_text_plain_rich_and_ruby() -> None:
    si = ET.fromstring(
        f'<si xmlns="{_NS_MAIN}"><t>본문</t><r><rPr/><t>강조</t></r>'
        '<rPh sb="0" eb="2"><t>루비</t></rPh><x>무시</x></si>'
    )
    assert _extract_si_text(si) == "본문강조"
    empty = ET.fromstring(f'<si xmlns="{_NS_MAIN}"><t/><r/></si>')
    assert _extract_si_text(empty) == ""


# ---------------------------------------------------------------------------
# XlsxPackage 가드
# ---------------------------------------------------------------------------


def test_package_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(ParserInputError, match="존재하지 않는다"):
        XlsxPackage(tmp_path / "missing.xlsx")


def test_package_ole2_encrypted_raises(tmp_path: Path) -> None:
    p = tmp_path / "enc.xlsx"
    p.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64)
    with pytest.raises(ParserInputError, match="암호화"):
        XlsxPackage(p)


def test_package_not_zip_raises(tmp_path: Path) -> None:
    p = tmp_path / "plain.xlsx"
    p.write_bytes(b"NOT-A-ZIP-FILE" * 8)
    with pytest.raises(ParserInputError, match="ZIP"):
        XlsxPackage(p)


def test_package_bad_central_directory_raises(tmp_path: Path) -> None:
    """EOCD는 정상이지만 중앙 디렉터리 시그니처가 손상된 ZIP은 차단된다."""
    p = _write_zip(tmp_path / "badcd.xlsx", {"xl/workbook.xml": "<workbook/>"})
    data = bytearray(p.read_bytes())
    cd_off = data.find(b"PK\x01\x02")
    assert cd_off >= 0
    data[cd_off : cd_off + 4] = b"XXXX"
    p.write_bytes(bytes(data))
    assert zipfile.is_zipfile(p)
    with pytest.raises(ParserInputError, match="손상된"):
        XlsxPackage(p)


def test_package_context_manager_and_hash(tmp_path: Path) -> None:
    p = _write_zip(tmp_path / "ctx.xlsx", _minimal_workbook_parts())
    raw = p.read_bytes()
    with XlsxPackage(p) as pkg:
        assert pkg.file_size == len(raw)
        assert len(pkg.sha256) == 64
        assert pkg.has_part("xl/workbook.xml")
    with pytest.raises(ValueError):
        pkg.read_bytes("xl/workbook.xml")


def test_read_bytes_missing_and_size_cap(tmp_path: Path) -> None:
    p = _write_zip(tmp_path / "caps.xlsx", {"big.bin": b"x" * 100})
    with XlsxPackage(p) as pkg:
        assert pkg.read_bytes("no/such.bin") is None
        assert pkg.read_bytes("big.bin") == b"x" * 100
        with pytest.raises(ParserInputError, match="허용 상한"):
            pkg.read_bytes("big.bin", max_bytes=50)
        # 경로 정규화(역슬래시·선행 슬래시·대소문자) 후에도 동일 파트를 읽는다
        assert pkg.read_bytes("\\BIG.BIN") == b"x" * 100


def test_read_xml_cache_and_invalid(tmp_path: Path) -> None:
    p = _write_zip(
        tmp_path / "xml.xlsx",
        {"good.xml": "<root><a/></root>", "bad.xml": "<root>", "empty.xml": ""},
    )
    with XlsxPackage(p) as pkg:
        first = pkg.read_xml("good.xml")
        assert first is not None
        assert pkg.read_xml("/GOOD.XML") is first
        assert pkg.read_xml("bad.xml") is None
        assert pkg.read_xml("bad.xml") is None  # 손상 XML도 캐시된다
        assert pkg.read_xml("empty.xml") is None
        assert pkg.read_xml("absent.xml") is None


def test_read_rels_resolution_skips_and_external(tmp_path: Path) -> None:
    rels_xml = (
        f'<Relationships xmlns="{_NS_REL}">'
        f'<Relationship Id="rId1" Type="{_NS_R}/worksheet" Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="" Target="skip.xml"/>'
        '<Relationship Id="rIdNoTarget" Target=""/>'
        '<Relationship Id="rIdExt" Type="http://x" Target="https://example.kr/a" '
        'TargetMode="External"/>'
        "<NotRelationship/>"
        "</Relationships>"
    )
    p = _write_zip(
        tmp_path / "rels.xlsx",
        {"xl/_rels/workbook.xml.rels": rels_xml, "_rels/rootpart.rels": rels_xml},
    )
    with XlsxPackage(p) as pkg:
        rels = pkg.read_rels("xl/workbook.xml")
        assert set(rels) == {"rId1", "rIdExt"}
        assert rels["rId1"].target == "xl/worksheets/sheet1.xml"
        assert rels["rId1"].is_external is False
        assert rels["rIdExt"].target == "https://example.kr/a"
        assert rels["rIdExt"].is_external is True
        assert pkg.read_rels("xl/workbook.xml") is rels
        # 소유자가 루트 파트면 `_rels/<name>.rels`를 읽는다
        root_rels = pkg.read_rels("rootpart")
        assert "rId1" in root_rels
        assert pkg.read_rels("absent.xml") == {}


# ---------------------------------------------------------------------------
# 워크북 시트 목록
# ---------------------------------------------------------------------------


def test_list_sheets_missing_workbook_raises(tmp_path: Path) -> None:
    p = _write_zip(tmp_path / "nowb.xlsx", {"xl/worksheets/sheet1.xml": "<worksheet/>"})
    with XlsxPackage(p) as pkg, pytest.raises(ParserInputError, match=r"workbook\.xml"):
        pkg.list_sheets()


def test_list_sheets_no_readable_sheets_raises(tmp_path: Path) -> None:
    wb = (
        f'<workbook xmlns="{_NS_MAIN}" xmlns:r="{_NS_R}">'
        '<sheets><sheet name="없음" r:id="rIdMissing"/></sheets></workbook>'
    )
    p = _write_zip(tmp_path / "nosheets.xlsx", _minimal_workbook_parts(workbook_xml=wb))
    with XlsxPackage(p) as pkg, pytest.raises(ParserInputError, match="워크시트가 없다"):
        pkg.list_sheets()


def test_list_sheets_states_defaults_and_date1904(tmp_path: Path) -> None:
    wb = (
        f'<workbook xmlns="{_NS_MAIN}" xmlns:r="{_NS_R}">'
        '<workbookPr date1904="true"/>'
        "<sheets>"
        '<sheet name="" sheetId="7" state="hidden" r:id="rId1"/>'
        '<sheet name="매우숨김" state="veryHidden" r:id="rId1"/>'
        '<sheet name="대상없음" r:id="rIdGone"/>'
        '<sheet name="관계없음"/>'
        "</sheets></workbook>"
    )
    rels = (
        f'<Relationships xmlns="{_NS_REL}">'
        f'<Relationship Id="rId1" Type="{_NS_R}/worksheet" Target="worksheets/sheet1.xml"/>'
        f'<Relationship Id="rIdGone" Type="{_NS_R}/worksheet" Target="worksheets/gone.xml"/>'
        "</Relationships>"
    )
    p = _write_zip(
        tmp_path / "states.xlsx", _minimal_workbook_parts(workbook_xml=wb, rels_xml=rels)
    )
    with XlsxPackage(p) as pkg:
        sheets = pkg.list_sheets()
        assert len(sheets) == 1
        assert sheets[0].name == "Sheet1"  # 빈 이름 기본값
        assert sheets[0].state == "hidden"
        assert sheets[0].sheet_id == "7"
        assert sheets[0].sheet_index == 1
        assert pkg._date1904 is True


def test_list_sheets_empty_state_and_missing_sheet_id(tmp_path: Path) -> None:
    wb = (
        f'<workbook xmlns="{_NS_MAIN}" xmlns:r="{_NS_R}">'
        '<workbookPr date1904="0"/>'
        '<sheets><sheet name="기본" state="" r:id="rId1"/></sheets></workbook>'
    )
    p = _write_zip(tmp_path / "defaults.xlsx", _minimal_workbook_parts(workbook_xml=wb))
    with XlsxPackage(p) as pkg:
        sheets = pkg.list_sheets()
        assert sheets[0].state == "visible"
        assert sheets[0].sheet_id == "1"
        assert pkg._date1904 is False


# ---------------------------------------------------------------------------
# 공유 문자열·스타일·코어 메타데이터
# ---------------------------------------------------------------------------


def test_read_shared_strings_missing_invalid_and_cache(tmp_path: Path) -> None:
    p = _write_zip(tmp_path / "sst.xlsx", {"xl/sharedStrings.xml": "<sst><broken>"})
    with XlsxPackage(p) as pkg:
        assert pkg.read_shared_strings() == []
        assert pkg.read_shared_strings() == []
    p2 = _write_zip(tmp_path / "nosst.xlsx", _minimal_workbook_parts())
    with XlsxPackage(p2) as pkg2:
        assert pkg2.read_shared_strings() == []
    sst = (
        f'<sst xmlns="{_NS_MAIN}"><si><t>가</t></si>'
        "<si><r><t>나</t></r><r><t>다</t></r></si><notSi><t>무시</t></notSi></sst>"
    )
    p3 = _write_zip(
        tmp_path / "sst_ok.xlsx", _minimal_workbook_parts(extra={"xl/sharedStrings.xml": sst})
    )
    with XlsxPackage(p3) as pkg3:
        first = pkg3.read_shared_strings()
        assert first == ["가", "나다"]
        assert pkg3.read_shared_strings() is first


def test_read_styles_missing_returns_empty_catalog(tmp_path: Path) -> None:
    p = _write_zip(tmp_path / "nostyles.xlsx", _minimal_workbook_parts())
    with XlsxPackage(p) as pkg:
        catalog = pkg.read_styles()
        assert catalog.cell_xfs == []
        assert catalog.date1904 is False
        assert pkg.read_styles() is catalog


def test_read_styles_full_catalog_and_out_of_range_ids(tmp_path: Path) -> None:
    styles = (
        f'<styleSheet xmlns="{_NS_MAIN}">'
        '<numFmts><numFmt numFmtId="164" formatCode="yyyy-mm-dd"/>'
        '<numFmt numFmtId="abc" formatCode="무시"/><notNumFmt/></numFmts>'
        "<fonts>"
        '<font><b val="0"/><sz val="11"/></font>'
        '<font><b val="false"/><sz val="bad"/></font>'
        "<font><b/></font>"
        "<notFont/>"
        "</fonts>"
        "<borders>"
        '<border><left style="none"/><right style=""/></border>'
        '<border><top style="thin"/></border>'
        "<notBorder/>"
        "</borders>"
        '<cellXfs><xf numFmtId="164" fontId="2" borderId="1"/>'
        '<xf numFmtId="" fontId="99" borderId="99"/>'
        "<notXf/>"
        '<xf numFmtId="0" fontId="-1" borderId="-1"/></cellXfs>'
        "</styleSheet>"
    )
    p = _write_zip(
        tmp_path / "styles.xlsx", _minimal_workbook_parts(extra={"xl/styles.xml": styles})
    )
    with XlsxPackage(p) as pkg:
        catalog = pkg.read_styles()
        assert len(catalog.cell_xfs) == 3
        xf0 = catalog.cell_xfs[0]
        assert xf0.num_fmt_id == 164
        assert xf0.fmt_code == "yyyy-mm-dd"
        assert xf0.is_bold is True
        assert xf0.font_size_pt is None
        assert xf0.has_border is True
        xf1 = catalog.cell_xfs[1]
        assert xf1.num_fmt_id == 0
        assert xf1.is_bold is False
        assert xf1.has_border is False
        xf2 = catalog.cell_xfs[2]
        assert xf2.is_bold is False
        assert catalog.get_style(0) is xf0
        assert catalog.get_style(None) is None
        assert catalog.get_style(-1) is None
        assert catalog.get_style(3) is None


def test_read_styles_font_bold_default_and_size(tmp_path: Path) -> None:
    styles = (
        f'<styleSheet xmlns="{_NS_MAIN}">'
        '<fonts><font><sz val="12.5"/></font></fonts>'
        '<borders><border><bottom style="thin"/></border></borders>'
        '<cellXfs><xf numFmtId="0" fontId="0" borderId="0"/></cellXfs>'
        "</styleSheet>"
    )
    p = _write_zip(tmp_path / "font.xlsx", _minimal_workbook_parts(extra={"xl/styles.xml": styles}))
    with XlsxPackage(p) as pkg:
        xf = pkg.read_styles().cell_xfs[0]
        assert xf.is_bold is False
        assert xf.font_size_pt == 12.5
        assert xf.has_border is True


def test_style_catalog_get_style_empty() -> None:
    catalog = XlsxStyleCatalog()
    assert catalog.get_style(0) is None


def test_read_core_metadata_missing_and_fallbacks(tmp_path: Path) -> None:
    p = _write_zip(tmp_path / "nocore.xlsx", _minimal_workbook_parts())
    with XlsxPackage(p) as pkg:
        meta = pkg.read_core_metadata()
        assert meta.title is None
        assert meta.author is None
        assert meta.creator is None

    ns_cp = "http://schemas.openxmlformats.org/package/2006/metadata/core-properties"
    core = (
        f'<cp:coreProperties xmlns:cp="{ns_cp}" xmlns:dc="http://purl.org/dc/elements/1.1/">'
        "<dc:title>  </dc:title><dc:creator></dc:creator>"
        "<cp:lastModifiedBy>최종작성자</cp:lastModifiedBy>"
        "</cp:coreProperties>"
    )
    app = (
        '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/'
        'extended-properties"><Application>합성 생성기</Application></Properties>'
    )
    p2 = _write_zip(
        tmp_path / "core.xlsx",
        _minimal_workbook_parts(extra={"docProps/core.xml": core, "docProps/app.xml": app}),
    )
    with XlsxPackage(p2) as pkg2:
        meta2 = pkg2.read_core_metadata()
        assert meta2.title is None  # 공백 제목은 무시된다
        assert meta2.author == "최종작성자"
        assert meta2.creator == "합성 생성기"

    app_empty = (
        '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/'
        'extended-properties"><Application>  </Application></Properties>'
    )
    p3 = _write_zip(
        tmp_path / "app_empty.xlsx",
        _minimal_workbook_parts(extra={"docProps/app.xml": app_empty}),
    )
    with XlsxPackage(p3) as pkg3:
        assert pkg3.read_core_metadata().creator is None


def test_open_stream_delegates_with_extended_cap(tmp_path: Path) -> None:
    p = _write_zip(tmp_path / "stream.xlsx", {"xl/sharedStrings.xml": "<sst/>"})
    with XlsxPackage(p) as pkg:
        assert pkg.open_stream("xl/sharedStrings.xml") == b"<sst/>"
        with pytest.raises(ParserInputError, match="허용 상한"):
            pkg.open_stream("xl/sharedStrings.xml", max_bytes=2)


@pytest.mark.parametrize(
    ("num_fmt_id", "fmt_code", "expected"),
    [
        (46, "", "duration"),
        (164, "[h]:mm", "duration"),
        (164, "[h]:mm:ss", "duration"),
        (164, "m/d", "date"),
        (164, 'm"월" d"일"', "date"),
        (164, "mmm-d", "date"),
        (164, "mm:ss", "time"),
        (164, '0"일"', "general"),
        (164, '#,##0"원"', "comma"),
    ],
)
def test_classify_duration_and_month_day_formats(
    num_fmt_id: int, fmt_code: str, expected: str
) -> None:
    assert _classify_format_code(num_fmt_id, fmt_code) == expected


def test_format_excel_number_durations_and_month_day_dates() -> None:
    assert format_excel_number("1.5", XlsxCellStyle(num_fmt_id=164, fmt_code="[h]:mm")) == "36:00"
    assert (
        format_excel_number("1.5", XlsxCellStyle(num_fmt_id=164, fmt_code="[h]:mm:ss"))
        == "36:00:00"
    )
    assert format_excel_number("1.5", XlsxCellStyle(num_fmt_id=46)) == "36:00:00"
    assert (
        format_excel_number("45000", XlsxCellStyle(num_fmt_id=164, fmt_code="m/d")) == "2023-03-15"
    )
    assert (
        format_excel_number("45000", XlsxCellStyle(num_fmt_id=164, fmt_code='m"월" d"일"'))
        == "2023-03-15"
    )
    assert (
        format_excel_number("45000", XlsxCellStyle(num_fmt_id=164, fmt_code="mmm-d"))
        == "2023-03-15"
    )
    assert format_excel_number("42", XlsxCellStyle(num_fmt_id=164, fmt_code='0"일"')) == "42"
    assert (
        format_excel_number("1234", XlsxCellStyle(num_fmt_id=164, fmt_code='#,##0"원"')) == "1,234"
    )
    assert format_excel_number("0.5", XlsxCellStyle(num_fmt_id=164, fmt_code="mm:ss")) == "12:00:00"
    assert format_excel_number("-1.5", XlsxCellStyle(num_fmt_id=164, fmt_code="[h]:mm")) == "-1.5"
