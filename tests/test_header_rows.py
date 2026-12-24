"""A first data row is never taken for column titles, and real titles still are."""

from __future__ import annotations

import csv
import io
import zipfile
from collections.abc import Iterator, Sequence
from datetime import date, timedelta
from pathlib import Path
from xml.sax.saxutils import escape

import pytest

from autoetl.contracts import DbLoadResult
from autoetl.core.multi_analyze import analyze_tables
from autoetl.core.stages.s00_ingest import SourceSpec, probe_source
from tests._append_db import ENGINES, AppendDb, open_append_db

_NAMES = ("이서준", "박하린", "최도별", "정하늘", "강라온", "윤새봄", "임가람", "한누리")
_PEOPLE = ("Ana Lopez", "Wei Chen", "Ivy Stone", "Noah Reed", "Omar Haddad")
_TEAMS = ("영업", "총무", "개발")
_BRANCHES = ("강남점", "서초점", "송파점", "마포점")
_COUNT = 24
_NAME = _NAMES[0]
_PHONE = "010-5500-7000"


def _value(kind: str, number: int) -> str:
    """`number`번째 자료 행의 칸. `kind`는 열의 종류 한 글자."""
    return {
        "이": _NAMES[number % len(_NAMES)],
        "e": _PEOPLE[number % len(_PEOPLE)],
        "전": f"010-{5500 + number}-{7000 + number}",
        "폰": f"010{5500 + number}{7000 + number}",
        "섞": "없음" if number % 4 == 1 else f"010-{5500 + number}-{7000 + number}",
        "@": f"{_PEOPLE[number % len(_PEOPLE)].split()[0].lower()}@example.com",
        "부": _TEAMS[number % len(_TEAMS)],
        "점": _BRANCHES[number % len(_BRANCHES)],
        "차": "2차" if number % 4 == 1 else "완료",
        "코": f"A-{1000 + number}",
        "일": str(date(2026, 1, 1) + timedelta(days=number)),
        "수": str(1000 + number * 7),
        "소": f"{number / 4:.2f}",
        "큰": str(12_345_678 + number),
        "빈": "",
    }[kind]


def _rows(kinds: str, *, count: int = _COUNT) -> list[list[str]]:
    return [[_value(kind, number) for kind in kinds] for number in range(count)]


def _write(folder: Path, rows: Sequence[Sequence[str]], *, name: str = "명단") -> Path:
    text = io.StringIO()
    csv.writer(text, lineterminator="\n").writerows(rows)
    path = folder / f"{name}.csv"
    path.write_text(text.getvalue(), encoding="utf-8")
    return path


def _column_names(titles: str) -> list[str]:
    return [title or f"col_{index}" for index, title in enumerate(titles.split(","), start=1)]


def _probe(
    folder: Path, kinds: str, titles: Sequence[str], *first: str, count: int = _COUNT
) -> SourceSpec:
    """쉼표로 이은 제목 줄들 아래에 자료를 적은 파일. `first`가 있으면 첫 자료 행으로 쓴다."""
    rows = _rows(kinds, count=count)
    if first:
        rows[0] = list(first)
    return probe_source(_write(folder, [*(line.split(",") for line in titles), *rows]))


@pytest.mark.parametrize(
    ("kinds", "titles", "first"),
    [
        pytest.param("이일수", "고객명,납기일,단가", "이서준,미정,협의", id="undecided"),
        pytest.param("이일수", "고객명,납기일,단가", "이서준,(미 정),추후 협의", id="spaced"),
        pytest.param("이일수", "고객명,납기일,단가", "이서준,입고 후,본사 결재", id="words"),
        pytest.param(
            "이일수", "고객명,납기일,단가", "이서준,다음 영업일,시장 가격", id="one-title"
        ),
        pytest.param("이일일일", "고객명,1차,2차,3차", "이서준,취소,취소,취소", id="same-word"),
        pytest.param(
            "이전일수", "고객명,연락처,납기일,단가", f"이서준,{_PHONE},입고 후,별도", id="phone"
        ),
        pytest.param(
            "이@일수", "고객,이메일,가입일,점수", "이서준,a@example.com,전,없는", id="email"
        ),
        pytest.param(
            "이부일수", "이름,부서,입사일,연봉", "이서준,영업,입사 전,협상 중", id="category"
        ),
        pytest.param("코이일수", "번호,고객명,납기일,단가", "A-1000,,입고 후,본사 결재", id="code"),
        pytest.param(
            "e부일수", "Name,Team,Start,Pay", "Ana Lopez,영,no date,call for price", id="no"
        ),
        pytest.param("e일수수", "Name,Start,Pay,Rank", "Ana Lopez,later,No,No", id="english-no"),
        pytest.param("일수수", "측정일,온도,습도", "점검중,점검 전,꺼짐", id="numbers-only"),
        pytest.param("이일수수", "이름,입사일,연봉,", "이서준,입사 전,협상 중,보류", id="untitled"),
        pytest.param(
            "이일수수", "이름,입사일,연봉,수당", "이서준,입사 전,협상 중,300", id="number"
        ),
        pytest.param("이수수", "고객명,이용,연장", "오나래,24시간,48시간", id="hours"),
        pytest.param(
            "이일일일일",
            "고객명,방문일,,결제일,",
            "오나래,(미 정),[협 의],(모 름),(별 도)",
            id="pairs-undecided",
        ),
        pytest.param(
            "이전일일일일",
            "고객명,연락처,방문일,,결제일,",
            f"오나래,{_PHONE},방문 전,부재중,결제 전,보류",
            id="pairs-phone",
        ),
        pytest.param(
            "이부일일일일",
            "고객명,부서,방문일,,결제일,",
            "오나래,영업,방문 전,부재중,결제 전,보류",
            id="pairs-category",
        ),
        pytest.param(
            "이수수수수",
            "고객명,수량,,금액,",
            "오나래,300,재고 없음,입금 전,보류",
            id="pairs-number",
        ),
        pytest.param(
            "이수수수수", "이름,입학,,졸업,", "오나래,2025,재학 중,휴학 중,취업", id="pairs-year"
        ),
        pytest.param(
            "이일일일일",
            "고객명,시작일,,종료일,",
            "오나래,2025,연장 전,2026,해지 전",
            id="pairs-years-as-dates",
        ),
    ],
)
@pytest.mark.parametrize("count", [4, _COUNT], ids=["short", "long"])
def test_first_row_with_words_among_dates_and_numbers_stays_a_row(
    tmp_path: Path, kinds: str, titles: str, first: str, count: int
) -> None:
    spec = _probe(tmp_path, kinds, [titles], *first.split(","), count=count)

    assert (spec.header_row_count, spec.row_count) == (1, count)
    assert spec.header == _column_names(titles)
    assert spec.warnings == []


def test_first_row_under_two_title_lines_stays_a_row(tmp_path: Path) -> None:
    titles = ["지점,2025년,,2026년,", ",상반기,하반기,상반기,하반기"]
    spec = _probe(tmp_path, "점수수수수", titles, "본점", "휴업", "휴업", "정상", "정상")

    assert (spec.header_row_count, spec.row_count) == (2, _COUNT)
    assert spec.header == _column_names(titles[-1])


def test_several_rows_with_words_all_stay_rows(tmp_path: Path) -> None:
    rows = _rows("이일수")
    for number, words in enumerate(
        [("입고 후", "본사 결재"), ("발주 전", "문의"), ("단종", "품절")]
    ):
        rows[number][1:] = words
    spec = probe_source(_write(tmp_path, [["고객명", "납기일", "단가"], *rows]))

    assert (spec.header, spec.row_count) == (["고객명", "납기일", "단가"], _COUNT)


@pytest.mark.parametrize(
    ("kinds", "titles"),
    [
        pytest.param(
            "이부수수수수", ["이름,부서,1분기,,2분기,", ",,매출,이익,매출,이익"], id="groups"
        ),
        pytest.param(
            "점수수수수", ["구분,상반기,,하반기,", "지점,예정,완료,예정,완료"], id="label"
        ),
        pytest.param(
            "점수수수수", ["구분,상반기,,하반기,", "지점,확정,미정,확정,미정"], id="undecided"
        ),
        pytest.param("점수수수수", ["지역,인구,면적,소득,비율", ",(명),(㎢),만원,%"], id="units"),
        pytest.param("점수수수", ["지역,인구,면적,소득", "단위,명,㎢,(만원)"], id="unit-label"),
        pytest.param("이수수수수", ["이름,1일,2일,3일,4일", ",목,금,토,일"], id="weekdays"),
        pytest.param("점수수수", ["지점,1월,2월,3월", ",실적,실적,계획"], id="same-word"),
        pytest.param(
            "점수수", ["시도별,2025년,2026년", "시도별,보급률 (%),보급률 (%)"], id="repeated"
        ),
        pytest.param(
            "점수수수수",
            [
                "시도별,2025년,2025년,2026년,2026년",
                "시도별,주택,주택,주택,주택",
                "시도별,남자,여자,남자,여자",
            ],
            id="repeated-three-lines",
        ),
        pytest.param(
            "점수수수수", ["지점,미정,,확정,", ",건수,금액,건수,금액"], id="undecided-on-top"
        ),
        pytest.param(
            "이부일수", ["이름,부서,입사일,연봉", "EMP_NM,DEPT,HIRE_DT,BASE_PAY"], id="english"
        ),
        pytest.param(
            "코이일수", ["ORDER_NO,NAME,DUE,AMT", "주문번호,이름,납기일,금액(원)"], id="korean"
        ),
        pytest.param(
            "점큰큰큰큰큰큰",
            ["구분,매출,,,이익,,", "지점,2025,합계,평균,2025,합계,평균"],
            id="years",
        ),
        pytest.param(
            "점수수수수",
            ["지점,2025년,,2026년,", ",상반기,하반기,상반기,하반기", ",(원),(원),(원),(원)"],
            id="three-lines",
        ),
    ],
)
def test_lines_that_name_the_columns_stay_titles(
    tmp_path: Path, kinds: str, titles: list[str]
) -> None:
    spec = _probe(tmp_path, kinds, titles)

    assert (spec.header_row_count, spec.row_count) == (len(titles), _COUNT)
    assert spec.header == _column_names(titles[-1])
    assert spec.warnings == [
        f"명단.csv: 표의 위쪽 {len(titles)}줄을 열 제목으로 읽는다. 그 가운데 자료가 있으면 "
        "저장되지 않으니 파일을 열어 확인해야 한다."
    ]


def test_titles_repeated_on_every_page_do_not_count_as_rows_below(tmp_path: Path) -> None:
    titles = [["지점", "1분기", "", "2분기", ""], ["", "매출", "이익", "매출", "이익"]]
    rows = _rows("점수수수수", count=20)
    spec = probe_source(_write(tmp_path, [*titles, *rows, *titles, *rows]))

    assert (spec.header_row_count, spec.header[1]) == (2, "매출")


@pytest.mark.parametrize(
    ("kinds", "first"),
    [
        pytest.param("이전", "", id="phone"),
        pytest.param("이섞", "", id="phone-sometimes-missing"),
        pytest.param("이폰", "", id="phone-without-hyphens"),
        pytest.param("이@", "", id="email"),
        pytest.param("이일", "", id="date"),
        pytest.param("이코", "", id="code"),
        pytest.param("큰수", "", id="numbers-only"),
        pytest.param(
            "이전부일수", f"이서준, {_PHONE} ,영업,미정,협의", id="words-in-the-first-row"
        ),
    ],
)
@pytest.mark.parametrize("count", [4, _COUNT], ids=["short", "long"])
def test_file_without_titles_keeps_its_first_row(
    tmp_path: Path, kinds: str, first: str, count: int
) -> None:
    spec = _probe(tmp_path, kinds, [], *(first.split(",") if first else []), count=count)

    assert (spec.header_row_count, spec.row_count) == (0, count)
    assert spec.header == [f"col_{index}" for index in range(1, len(kinds) + 1)]
    assert spec.warnings == [
        "명단.csv: 제목 줄이 없는 표로 보고 첫 줄부터 자료로 읽는다. 열 이름은 `col_1`처럼 "
        "차례대로 짓는다."
    ]


@pytest.mark.parametrize(
    ("kinds", "titles"),
    [
        pytest.param("점수수", "지점,2026-01-01,2026-01-02", id="dates-over-numbers"),
        pytest.param("점큰", "지점,20260101", id="date-digits-over-numbers"),
        pytest.param("이@", "이름,이메일(예: a@example.com)", id="example-in-a-title"),
        pytest.param("이코", "이름,A1", id="another-code"),
        pytest.param("부이", "영업 1팀,영업 2팀", id="names-with-digits"),
        pytest.param("이이", "이름,09:00", id="time"),
        pytest.param("코소", "시료,0.5", id="amount"),
        pytest.param("이차", "이름,1차", id="round"),
    ],
)
def test_titles_with_digits_stay_titles(tmp_path: Path, kinds: str, titles: str) -> None:
    spec = _probe(tmp_path, kinds, [titles])

    assert (spec.header_row_count, spec.header) == (1, titles.split(","))


@pytest.fixture(params=ENGINES)
def db(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[AppendDb]:
    with open_append_db(request.param, tmp_path) as opened:
        yield opened


def _stored(db: AppendDb, table: str) -> str:
    """사용자 표와 관리 표에 남은 모든 글자."""
    management = ("_etl_column_registry", "_etl_datasets", "_etl_load_batches")
    return "\n".join(str(db.rows(f'SELECT * FROM "{name}"')) for name in (table, *management))


def _title_notices(result: DbLoadResult) -> list[str]:
    return [warning for warning in result.warnings if "제목" in warning]


def test_first_person_is_saved_and_masked(db: AppendDb) -> None:
    rows = _rows("코이전일수")
    rows[0][3:] = ["입고 후", "본사 결재"]
    titles = ["주문번호", "고객명", "연락처", "납기일", "단가"]
    result = db.load(_write(db.folder, [titles, *rows]), auto_mask_pii=True)

    assert result.total_rows_read == _COUNT
    assert db.columns("명단")[:5] == titles
    assert _title_notices(result) == []
    stored = _stored(db, "명단")
    assert _NAME not in stored
    assert _PHONE not in stored


def test_person_in_a_file_without_titles_does_not_name_a_column(db: AppendDb) -> None:
    result = db.load(_write(db.folder, _rows("이전")), auto_mask_pii=True)

    assert result.total_rows_loaded == _COUNT
    assert db.columns("명단")[:2] == ["col_1", "col_2"]
    assert _PHONE not in _stored(db, "명단")
    assert _title_notices(result) == [
        "`명단` (명단.csv): 제목 줄이 없는 표로 보고 첫 줄부터 자료로 저장했습니다. 열 이름은 "
        "`col_1`처럼 차례대로 지었습니다. 맨 위에 제목 줄을 넣고 저장하면 그 제목을 열 이름으로 "
        "쓰고, 가려야 할 열도 더 잘 찾습니다."
    ]


def _write_xlsx(
    folder: Path, rows: Sequence[Sequence[str]], *merged: str, name: str = "명단"
) -> Path:
    """글자 칸만 있는 시트 하나짜리 엑셀 파일. `merged`는 합친 칸의 범위다."""
    main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    office = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    package = "http://schemas.openxmlformats.org/package/2006/relationships"
    lines = "".join(
        f'<row r="{number}">'
        + "".join(
            f'<c r="{chr(65 + index)}{number}" t="inlineStr"><is><t>{escape(cell)}</t></is></c>'
            for index, cell in enumerate(row)
            if cell
        )
        + "</row>"
        for number, row in enumerate(rows, start=1)
    )
    merges = "".join(f'<mergeCell ref="{cells}"/>' for cells in merged)
    parts = {
        "_rels/.rels": f'<Relationships xmlns="{package}"><Relationship Id="rId1" '
        f'Type="{office}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        "xl/workbook.xml": f'<workbook xmlns="{main}" xmlns:r="{office}"><sheets>'
        f'<sheet name="{name}" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": f'<Relationships xmlns="{package}"><Relationship Id="rId1" '
        f'Type="{office}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>',
        "xl/worksheets/sheet1.xml": f'<worksheet xmlns="{main}"><sheetData>{lines}</sheetData>'
        + (f"<mergeCells>{merges}</mergeCells>" if merges else "")
        + "</worksheet>",
    }
    path = folder / f"{name}.xlsx"
    with zipfile.ZipFile(path, "w") as package_file:
        for part, xml in parts.items():
            package_file.writestr(part, xml)
    return path


def _names_and_rows(path: Path) -> tuple[list[str], int]:
    (table,) = analyze_tables([path]).tables
    return [column.name for column in table.ingest.columns], table.ingest.row_count


def test_sheet_without_titles_keeps_its_first_row(tmp_path: Path) -> None:
    rows = _rows("이전부일")
    rows[0][2] = ""
    path = _write_xlsx(tmp_path, rows)
    bundle = analyze_tables([path])

    assert _names_and_rows(path) == (["col_1", "col_2", "col_3", "col_4"], _COUNT)
    assert bundle.tables[0].ingest.header_row_count == 0
    assert bundle.warnings[0].startswith("명단.xlsx::명단: 제목 줄이 없는 표로 보고")


def test_person_in_a_sheet_does_not_join_the_titles(db: AppendDb) -> None:
    rows = _rows("이전부점일")
    titles = ["이름", "연락처", "주소", "", "가입일"]
    path = _write_xlsx(db.folder, [titles, *rows], "C1:D1")
    result = db.load(path, auto_mask_pii=True)

    assert result.total_rows_loaded == _COUNT
    assert db.columns("명단")[:5] == ["이름", "연락처", "주소", "주소_2", "가입일"]
    stored = _stored(db, "명단")
    for value in (_NAME, _PHONE, "강남점"):
        assert value not in stored


def test_sheet_without_titles_saves_a_blank_first_cell_as_blank(db: AppendDb) -> None:
    rows = _rows("이전부")
    rows[0][2] = ""
    result = db.load(_write_xlsx(db.folder, rows))

    assert result.total_rows_loaded == _COUNT
    assert db.rows(f'SELECT "col_1", "col_3" FROM "명단" WHERE "col_2" = \'{_PHONE}\'') == [
        (_NAME, None)
    ]
    assert len(_title_notices(result)) == 1


def test_category_in_a_sheet_does_not_join_the_titles(tmp_path: Path) -> None:
    titles = ["이름", "부서", "주소", ""]
    path = _write_xlsx(tmp_path, [titles, *_rows("이부점점")], "C1:D1")

    assert _names_and_rows(path) == (["이름", "부서", "주소", "주소#2"], _COUNT)


@pytest.mark.parametrize(
    ("kinds", "titles", "merged", "names"),
    [
        pytest.param(
            "점수수수수",
            ["지점,1분기,,2분기,", ",매출,이익,매출,이익"],
            ["A1:A2", "B1:C1", "D1:E1"],
            ["지점", "1분기 / 매출", "1분기 / 이익", "2분기 / 매출", "2분기 / 이익"],
            id="merged-down",
        ),
        pytest.param(
            "점수수수수",
            ["지점,1분기,,2분기,", ",매출,이익,매출,이익"],
            ["B1:C1", "D1:E1"],
            ["지점", "1분기 / 매출", "1분기 / 이익", "2분기 / 매출", "2분기 / 이익"],
            id="merged-across",
        ),
        pytest.param(
            "점일일",
            ["지점,2026-03-02,", ",시작,종료"],
            ["A1:A2", "B1:C1"],
            ["지점", "2026-03-02 / 시작", "2026-03-02 / 종료"],
            id="date-over-dates",
        ),
        pytest.param(
            "점수수수수",
            ["지점,실적,,,", "이름,1월,2월,3월,4월"],
            ["B1:E1"],
            ["지점 / 이름", "실적 / 1월", "실적 / 2월", "실적 / 3월", "실적 / 4월"],
            id="own-second-title",
        ),
    ],
)
def test_two_title_rows_of_a_sheet_stay_titles(
    tmp_path: Path, kinds: str, titles: list[str], merged: list[str], names: list[str]
) -> None:
    lines = [line.split(",") for line in titles]
    rows = _rows(kinds)
    rows[-1][0] = ""
    path = _write_xlsx(tmp_path, [*lines, *rows, *lines, *rows], *merged)

    assert _names_and_rows(path) == (names, 2 * _COUNT + 2)


@pytest.mark.parametrize("extension", ["csv", "xlsx"])
def test_result_tells_how_many_lines_were_read_as_titles(db: AppendDb, extension: str) -> None:
    titles = [["지점", "1분기", "", "2분기", ""], ["", "매출", "이익", "매출", "이익"]]
    rows = [*titles, *_rows("점수수수수")]
    path = (
        _write(db.folder, rows)
        if extension == "csv"
        else _write_xlsx(db.folder, rows, "B1:C1", "D1:E1")
    )
    bundle = analyze_tables([path])
    result = db.load(path)

    assert bundle.tables[0].ingest.header_row_count == 2
    assert "표의 위쪽 2줄을 열 제목으로 읽는다" in bundle.warnings[0]
    assert result.total_rows_loaded == _COUNT
    (notice,) = _title_notices(result)
    assert notice.startswith(f"`명단` (명단.{extension}")
    assert notice.endswith(
        "): 표의 위쪽 2줄을 열 제목으로 읽었습니다. 그 가운데 자료가 있으면 저장되지 않았으니 "
        "파일을 열어 확인해 주세요."
    )


def test_people_beside_a_cell_merged_down_do_not_join_the_titles(tmp_path: Path) -> None:
    path = _write_xlsx(tmp_path, _rows("부이전"), "A1:A3")

    assert _names_and_rows(path) == (["col_1", "col_2", "col_3"], _COUNT)
