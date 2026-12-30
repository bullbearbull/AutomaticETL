"""A data row is never taken for column titles, and real titles are found where they are."""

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
from autoetl.core.header_rows import column_titles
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
        "생": str(date(1970, 1, 1) + timedelta(days=400 * number)),
        "계": f"110-{230 + number}-{456_700 + number}",
        "주": f"서울시 강남구 테헤란로 {number + 1}",
        "출": "O" if number % 3 else "X",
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


def _column_names(*titles: str) -> list[str]:
    """열마다 맨 아래에 적은 제목. 제목이 없으면 `col_1`처럼 짓는다."""
    columns = zip(*(line.split(",") for line in reversed(titles)), strict=True)
    return [next(filter(None, cells), f"col_{index}") for index, cells in enumerate(columns, 1)]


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
    assert spec.header == _column_names(*titles)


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
        pytest.param(
            "점수수", ["시도,인구,면적", "시도,(명),(㎢)", "시도,POP,AREA"], id="three-ways-to-name"
        ),
        pytest.param(
            "점큰큰큰큰", ["지점,2025,,2026,", ",상반기,하반기,상반기,하반기"], id="years-on-top"
        ),
        pytest.param("점큰큰큰", ["지점,매출,비용,이익", "지점,2025,합계,평균"], id="years-below"),
        pytest.param("점수수", ["지점,미정,협의", "지점,(건),(건)"], id="undecided-above-units"),
    ],
)
def test_lines_that_name_the_columns_stay_titles(
    tmp_path: Path, kinds: str, titles: list[str]
) -> None:
    spec = _probe(tmp_path, kinds, titles)

    assert (spec.header_row_count, spec.row_count) == (len(titles), _COUNT)
    assert spec.header == _column_names(*titles)
    assert spec.warnings == [
        f"명단.csv: 표의 위쪽 {len(titles)}줄을 열 제목으로 읽는다. 그 가운데 자료가 있으면 "
        "저장되지 않으니 파일을 열어 확인해야 한다."
    ]


_MEMBER_KINDS = "이전생계주수수"
_MEMBER_TITLES = "이름,전화번호,생년월일,계좌번호,주소,1월,2월"
_DOCUMENT = "2026년 회원 실적,,,,,,"
_GROUPS = "고객정보,,,,,실적,"


@pytest.mark.parametrize(
    ("above", "titles"),
    [
        pytest.param([_DOCUMENT], _MEMBER_TITLES, id="document-name"),
        pytest.param(["2026년 회원 실적"], _MEMBER_TITLES, id="document-name-alone"),
        pytest.param([_DOCUMENT, ",,,,,,"], _MEMBER_TITLES, id="line-of-commas"),
        pytest.param([",,,,,,"], _MEMBER_TITLES, id="only-commas"),
        pytest.param([_DOCUMENT, "작성일,2026-01-05,,,,,"], _MEMBER_TITLES, id="written-on"),
        pytest.param([_DOCUMENT, ",,,,,,(단위: 원)"], _MEMBER_TITLES, id="unit-on-the-right"),
        pytest.param(["담당자,오나래,연락처,02-555-1234,,,"], _MEMBER_TITLES, id="who-to-call"),
        pytest.param([_DOCUMENT, "합계,,,,,28932,28932"], _MEMBER_TITLES, id="sums-on-top"),
        pytest.param([_GROUPS], _MEMBER_TITLES, id="groups"),
        pytest.param([_DOCUMENT, _GROUPS], _MEMBER_TITLES, id="document-name-and-groups"),
        pytest.param(["필수,필수,필수,필수,선택,선택,선택"], _MEMBER_TITLES, id="repeated-groups"),
        pytest.param(["A,B,C,D,E,F,G"], _MEMBER_TITLES, id="letters"),
        pytest.param(["1,2,3,4,5,6,7"], _MEMBER_TITLES, id="numbers"),
        pytest.param(["열1,열2,열3,열4,열5,열6,열7"], _MEMBER_TITLES, id="numbered-titles"),
        pytest.param(
            ["회원 실적,Unnamed: 1,Unnamed: 2,Unnamed: 3,Unnamed: 4,Unnamed: 5,Unnamed: 6"],
            "이름,번호1,생년월일,번호2,주소,1월,2월",
            id="numbered-titles-beside-the-document-name",
        ),
        pytest.param(
            ["A,B,C,D,E,F,G"], "성명*,연락처1*,생일*,계좌*,주소*,1월,2월", id="required-marks"
        ),
        pytest.param([_DOCUMENT], "이름,전화번호,생년월일,계좌번호,주소,1,2", id="days"),
        pytest.param([_DOCUMENT], "이름,전화번호,생년월일,계좌번호,주소,2025,2026", id="years"),
        pytest.param(
            [_DOCUMENT], "이름,전화번호,생년월일,계좌번호,주소,2025-01,2025-02", id="months"
        ),
        pytest.param(
            ["Member report 2026,,,,,,"],
            "name,phone,birthDate,account_no,address,jan,feb",
            id="english",
        ),
    ],
)
@pytest.mark.parametrize("count", [3, _COUNT], ids=["short", "long"])
def test_titles_below_other_lines_name_the_columns(
    tmp_path: Path, above: list[str], titles: str, count: int
) -> None:
    lines = [*above, titles]
    spec = _probe(tmp_path, _MEMBER_KINDS, lines, count=count)

    assert (spec.header, spec.header_row_count) == (titles.split(","), len(lines))
    assert spec.row_count == count
    assert spec.warnings[-1] == (
        f"명단.csv: 표의 위쪽 {len(lines)}줄을 열 제목으로 읽는다. 그 가운데 자료가 있으면 "
        "저장되지 않으니 파일을 열어 확인해야 한다."
    )


@pytest.mark.parametrize(
    ("kinds", "lines"),
    [
        pytest.param(
            "일이큰수",
            [
                "거래내역조회,,,",
                "계좌번호,123-456-789012,예금주,오나래",
                "조회기간,2026-01-01 ~ 2026-01-31,,",
                "거래일시,적요,입금액,잔액",
            ],
            id="account",
        ),
        pytest.param(
            "점수수", ["3월 보고,,", "작성일,2026-03-31,", "지점,매출,비용"], id="amounts"
        ),
        pytest.param("점수수", ["3월 보고,,", "지점,신규,해지"], id="words"),
        pytest.param("점수수", ["3월 보고,,", ",,2026-03-31", "지점,신규,해지"], id="date-alone"),
        pytest.param("점수수", ["3월 보고,,", "지점,1주,2주"], id="weeks"),
        pytest.param("점큰큰", ["3월 보고,,", "지점,2025,2026"], id="years"),
        pytest.param("차수", ["3월 결과,", "상태,점수"], id="column-that-rarely-holds-digits"),
        pytest.param("이섞", ["회원 명단,", "이름,연락처"], id="column-that-mostly-holds-digits"),
        pytest.param("e@부", ["회원 명단,,", "이름,이메일,부서"], id="email"),
        pytest.param("이수", [",", "이름,신규"], id="two-columns-below-commas"),
        pytest.param("생부", ["직원 명부,", "생일,부서"], id="one-numbered-column"),
        pytest.param("이생", ["직원 명부,", "이름,생년월일"], id="two-columns"),
        pytest.param(
            "점수수수수",
            ["인구 현황,,,,", "시도별,2025년,,2026년,", "시도별,남자,여자,남자,여자"],
            id="title-repeated-below-a-document-name",
        ),
        pytest.param(
            "점수수수수",
            ["3월 보고,,,,", ",상반기,,하반기,", "지점,예정,완료,예정,완료"],
            id="groups-beside-an-empty-cell",
        ),
        pytest.param(
            "이생부수일",
            ["직원 명부,,,,", "문의,help@example.com,담당,오나래,총무", "이름,생일,부서,직급,비고"],
            id="email-to-ask",
        ),
        pytest.param(
            "이생부수일",
            ["직원 명부,,,,", "작성자,오나래,작성일,,2026. 1. 5.", "이름,생일,부서,직급,비고"],
            id="short-date",
        ),
    ],
)
def test_other_titles_below_a_document_name_are_found(
    tmp_path: Path, kinds: str, lines: list[str]
) -> None:
    spec = _probe(tmp_path, kinds, lines)

    assert (spec.header, spec.header_row_count) == (lines[-1].split(","), len(lines))
    assert spec.row_count == _COUNT


_MERGED_DOWN = ["이름,전화번호,생년월일,계좌번호,주소,실적,", ",,,,,1월,2월"]


@pytest.mark.parametrize(
    ("kinds", "lines", "names"),
    [
        pytest.param(_MEMBER_KINDS, _MERGED_DOWN, _MEMBER_TITLES, id="on-top"),
        pytest.param(
            _MEMBER_KINDS, [_DOCUMENT, *_MERGED_DOWN], _MEMBER_TITLES, id="below-a-document-name"
        ),
        pytest.param(
            "점이전생",
            ["지점,회원 정보,,", ",,,", ",이름,전화번호,생일"],
            "지점,이름,전화번호,생일",
            id="above-a-line-of-commas",
        ),
        pytest.param(
            "이생계전",
            ["이름,생일,계좌번호,연락처", "NAME,BIRTH,ACCOUNT,"],
            "NAME,BIRTH,ACCOUNT,연락처",
            id="beside-other-titles",
        ),
        pytest.param(
            "이전생수",
            ["이름,전화번호,생일,점수", "NAME,TEL,BIRTH,"],
            "NAME,TEL,BIRTH,점수",
            id="numbers-beside-other-titles",
        ),
    ],
)
def test_title_merged_down_names_its_column(
    tmp_path: Path, kinds: str, lines: list[str], names: str
) -> None:
    spec = _probe(tmp_path, kinds, lines)

    assert (spec.header, spec.header_row_count) == (names.split(","), len(lines))


@pytest.mark.parametrize(
    ("lines", "names"),
    [
        pytest.param(["지점,실적,,", ",매출,,비용"], "지점,매출,col_3,비용", id="beside"),
        pytest.param(["지점,실적,,", ",,매출,비용"], "지점,col_2,매출,비용", id="above"),
        pytest.param(
            ["실적표,실적표,실적표,실적표", "지점,매출,비용,"],
            "지점,매출,비용,col_4",
            id="repeated-document-name",
        ),
    ],
)
def test_title_over_several_columns_does_not_name_an_untitled_one(
    tmp_path: Path, lines: list[str], names: str
) -> None:
    assert _probe(tmp_path, "점수수수", lines).header == names.split(",")


@pytest.mark.parametrize(
    ("kinds", "line", "titles"),
    [
        pytest.param("이전생수", ",,담당,작성일", "이름,전화번호,생일,", id="nearly-empty"),
        pytest.param(
            "이전수생",
            "작성자,오나래,연락처,02-555-1234",
            "이름,전화번호,,생일",
            id="beside-a-value",
        ),
    ],
)
def test_label_above_an_untitled_column_does_not_name_it(
    tmp_path: Path, kinds: str, line: str, titles: str
) -> None:
    spec = _probe(tmp_path, kinds, ["직원 명부" + "," * line.count(","), line, titles])

    assert spec.header == _column_names(titles)


def test_titles_of_a_column_are_listed_from_the_lowest() -> None:
    rows = [
        ["", "실적", "", "", "수수료"],
        ["", "", "매출", "비용", "FEE"],
        ["지점", "", "", "", "(원)"],
    ]

    assert column_titles(rows) == [["지점"], [], ["매출"], ["비용"], ["(원)", "FEE", "수수료"]]


@pytest.mark.parametrize(
    ("kinds", "titles", "first"),
    [
        pytest.param(
            "이일일일", "고객명,방문일,,", ["이름,방문 전,부재중,취소"], id="merged-title"
        ),
        pytest.param("코주", "코드,", ["C-1000,부산시 해운대구 센텀로 200"], id="code-and-address"),
        pytest.param("전주", "연락처,", ["번호 변경,주소 불명"], id="two-columns"),
        pytest.param("이전", "이름,연락처", ["김하늘,이메일"], id="another-way-to-call"),
        pytest.param("이전", "이름,", [f"오나래,{_PHONE}", "김하늘,이메일"], id="below-a-full-row"),
        pytest.param(
            "이전일수", "이름,연락처,2025,비고", ["김하늘,이메일,보류,협의"], id="year-title"
        ),
        pytest.param("점수수수", "지점,,,", ["본점,1200,휴무,보류"], id="number"),
        pytest.param("점수수수", "지점,,,", ["본점,2025,휴무,보류"], id="number-like-a-year"),
        pytest.param("점수부", "지점,,", ["본점,휴무,정상"], id="one-word"),
        pytest.param(
            "점수수부", "지점,,,", ["본점,3층 이전,휴무 2일,정상"], id="words-with-digits"
        ),
        pytest.param("점수수", "지점,,", ["본점,휴업,휴업"], id="same-word"),
        pytest.param("점수수", "지점,,", ["본점,미정,협의"], id="undecided"),
        pytest.param("점수수", "지점,,", ["본점,N/A,-"], id="missing"),
        pytest.param("점수수", "지점,,", ["강남점,휴업,보류"], id="name-that-comes-again"),
        pytest.param("점수수수수수", "지점,,,,,", ["본점,휴무,,,,보류"], id="mostly-blank"),
        pytest.param(
            "점수수수", "지점,,,", ["본점,,1200,", "수원점,휴무,보류,정상"], id="below-blank-cells"
        ),
    ],
)
def test_first_rows_below_few_titles_stay_rows(
    tmp_path: Path, kinds: str, titles: str, first: list[str]
) -> None:
    rows = [line.split(",") for line in (titles, *first)] + _rows(kinds)[len(first) :]
    spec = probe_source(_write(tmp_path, rows))

    assert (spec.header, spec.row_count) == (_column_names(titles), _COUNT)


def test_titles_of_a_second_table_stay_a_row(tmp_path: Path) -> None:
    kinds, titles = "이전생", ["이름", "전화", "생일"]
    rows = [titles, *_rows(kinds, count=2), ["성명", "전화번호", "생년월일"], *_rows(kinds)]
    spec = probe_source(_write(tmp_path, rows))

    assert (spec.header, spec.row_count) == (titles, _COUNT + 3)


def test_person_in_a_line_above_the_rows_does_not_name_a_column(tmp_path: Path) -> None:
    line = "성명,오나래,이메일,전화번호,02-555-1234,,"
    spec = _probe(tmp_path, _MEMBER_KINDS, [_DOCUMENT, line])

    assert spec.header == _column_names(_DOCUMENT)


def test_titles_repeated_on_every_page_do_not_count_as_rows_below(tmp_path: Path) -> None:
    titles = [["지점", "1분기", "", "2분기", ""], ["", "매출", "이익", "매출", "이익"]]
    rows = _rows("점수수수수", count=20)
    spec = probe_source(_write(tmp_path, [*titles, *rows, *titles, *rows]))

    assert (spec.header_row_count, spec.header[1]) == (2, "매출")


@pytest.mark.parametrize(
    "first", ["강남점,1007,1014", "강남점,휴업,보류"], ids=["numbers", "words"]
)
def test_row_between_repeated_titles_stays_a_row(tmp_path: Path, first: str) -> None:
    titles = ["지점", "입고일", "금액"]
    rows = _rows("점수수")
    spec = probe_source(_write(tmp_path, [titles, first.split(","), titles, *rows, titles, *rows]))

    assert (spec.header, spec.header_row_count) == (titles, 1)
    assert spec.row_count == 2 * _COUNT + 3


@pytest.mark.parametrize(
    ("kinds", "titles", "untitled"),
    [
        pytest.param("이전생", "2026년 회원 실적,,", True, id="only-a-document-name"),
        pytest.param("이전생계", "이름,전화번호,,", True, id="half"),
        pytest.param("이전생계주", "이름,전화번호,생년월일,,", False, id="less-than-half"),
    ],
)
def test_file_with_few_titles_is_told(
    tmp_path: Path, kinds: str, titles: str, untitled: bool
) -> None:
    spec = _probe(tmp_path, kinds, [titles])

    assert spec.header_row_count == 1
    assert spec.untitled is untitled
    assert spec.warnings == untitled * [
        "명단.csv: 열의 절반 이상에 제목이 없어 `col_2`처럼 이름을 짓는다. 진짜 제목이 더 아래에 "
        "있으면 그 위의 줄을 지우고 다시 넣어야 한다."
    ]


def test_empty_columns_need_no_titles(tmp_path: Path) -> None:
    spec = _probe(tmp_path, "이수빈빈빈", ["이름,점수,,,"])

    assert (spec.untitled, spec.warnings) == (False, [])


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


@pytest.mark.parametrize(
    "names",
    [
        ["홍길동", "김가온", "이나래"],
        ["홍길동과장", "김가온대리", "", "이나래님"],
        ["Alice Brown", "Peter Stone", "Kim Minsu"],
    ],
    ids=["names", "ranks", "english"],
)
def test_first_person_without_a_number_is_not_a_title(tmp_path: Path, names: list[str]) -> None:
    rows = [
        [name, team] for name, team in zip(names, ["영업", "총무", "개발", "영업"], strict=False)
    ]

    without_titles = probe_source(_write(tmp_path, rows))
    with_titles = probe_source(_write(tmp_path, [["신청자", "부서"], *rows], name="제목"))
    sheet = _names_and_rows(_write_xlsx(tmp_path, rows))

    assert (without_titles.header, without_titles.row_count) == (["col_1", "col_2"], len(rows))
    assert (with_titles.header, with_titles.row_count) == (["신청자", "부서"], len(rows))
    assert sheet == (["col_1", "col_2"], len(rows))


@pytest.mark.parametrize("title", ["지점장", "강사진", "한방병원장"])
def test_a_title_shaped_like_a_name_stays_a_title(db: AppendDb, title: str) -> None:
    births = ["1990-01-02", "1985-11-30", "1978-07-15"]
    rows = [
        [title, "생년월일"],
        *map(list, zip(["홍길동", "김가온", "이나래"], births, strict=True)),
    ]
    sheet = _names_and_rows(_write_xlsx(db.folder, rows))
    db.load(_write(db.folder, rows, name="제목"), auto_mask_pii=True)

    assert sheet == ([title, "생년월일"], 3)
    assert db.columns("제목")[:2] == [title, "생년월일"]
    stored = _stored(db, "제목")
    assert not [value for value in ("홍길동", *births) if value in stored]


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


@pytest.mark.parametrize(
    ("lines", "merged"),
    [
        pytest.param([_DOCUMENT, _MEMBER_TITLES], [], id="document-name"),
        pytest.param([_GROUPS, _MEMBER_TITLES], [], id="groups"),
        pytest.param(
            [_DOCUMENT, ",,,,,,(단위: 원)", _MEMBER_TITLES], ["A1:G1"], id="unit-on-the-right"
        ),
        pytest.param(
            [_DOCUMENT, "작성일,2026-01-05,,,,,", _GROUPS, _MEMBER_TITLES], [], id="written-on"
        ),
    ],
)
def test_titles_below_other_rows_of_a_sheet_name_the_columns(
    tmp_path: Path, lines: list[str], merged: list[str]
) -> None:
    rows = [*(line.split(",") for line in lines), *_rows(_MEMBER_KINDS)]
    path = _write_xlsx(tmp_path, rows, *merged)

    assert _names_and_rows(path) == (_MEMBER_TITLES.split(","), _COUNT)
    assert analyze_tables([path]).tables[0].ingest.header_row_count == len(lines)


def test_first_row_below_the_titles_of_a_sheet_stays_a_row(tmp_path: Path) -> None:
    rows = _rows("이전일수")
    rows[0] = ["김하늘", "이메일", "방문 전", "보류"]
    path = _write_xlsx(tmp_path, [["이름", "연락처", "방문일", ""], *rows])

    assert _names_and_rows(path) == (["이름", "연락처", "방문일", "col_4"], _COUNT)


def _write_as(extension: str, folder: Path, rows: Sequence[Sequence[str]]) -> Path:
    return (_write if extension == "csv" else _write_xlsx)(folder, rows)


_BELOW_OTHER_LINES = [
    _DOCUMENT,
    "담당자,오나래,연락처,02-555-1234,,,",
    _GROUPS,
    _MEMBER_TITLES,
]
_ABOVE_OTHER_TITLES = [_MEMBER_TITLES, "EMP_NM,TEL_NO,BRTH_YMD,ACCT_NO,HOME,JAN_AMT,FEB_AMT"]
_ABOVE_UNITS = [_MEMBER_TITLES, ",,(YYYY-MM-DD),,,(원),(원)"]


@pytest.mark.parametrize(
    ("extension", "lines"),
    [
        pytest.param("csv", _BELOW_OTHER_LINES, id="csv-below-other-lines"),
        pytest.param("xlsx", _BELOW_OTHER_LINES, id="xlsx-below-other-lines"),
        pytest.param("csv", _ABOVE_OTHER_TITLES, id="csv-above-other-titles"),
        pytest.param("xlsx", _ABOVE_OTHER_TITLES, id="xlsx-above-other-titles"),
        pytest.param("csv", _ABOVE_UNITS, id="csv-above-units"),
    ],
)
def test_personal_data_is_masked_wherever_its_titles_are(
    db: AppendDb, extension: str, lines: list[str]
) -> None:
    rows = [*(line.split(",") for line in lines), *_rows(_MEMBER_KINDS)]
    result = db.load(_write_as(extension, db.folder, rows), auto_mask_pii=True)

    assert result.total_rows_loaded == _COUNT
    stored = _stored(db, "명단")
    for value in (_NAME, *(_value(kind, 0) for kind in "전생계주"), "오나래", "02-555-1234"):
        assert value not in stored


@pytest.mark.parametrize("extension", ["csv", "xlsx"])
@pytest.mark.parametrize(
    "line",
    [
        "작성일,2026-01-05,작성자,오나래",
        "작성자,오나래,연락처,02-555-1234",
        "담당,오나래,부서,총무",
    ],
    ids=["date", "phone", "words"],
)
def test_line_above_the_titles_does_not_name_an_untitled_column(
    tmp_path: Path, extension: str, line: str
) -> None:
    lines = ["직원 명부,,,", line, "이름,,전화번호,생일"]
    rows = [*(line.split(",") for line in lines), *_rows("이수전생")]
    path = _write_as(extension, tmp_path, rows)

    assert _names_and_rows(path) == (["이름", "col_2", "전화번호", "생일"], _COUNT)


@pytest.mark.parametrize("extension", ["csv", "xlsx"])
def test_result_tells_that_few_columns_have_titles(db: AppendDb, extension: str) -> None:
    titles = ["이름", "전화번호", "", "", "", "", ""]
    path = _write_as(extension, db.folder, [titles, *_rows(_MEMBER_KINDS)])
    bundle = analyze_tables([path])
    result = db.load(path)

    assert "열의 절반 이상에 제목이 없어 `col_2`처럼 이름을 짓는다" in "\n".join(bundle.warnings)
    (notice,) = _title_notices(result)
    assert notice.startswith(f"`명단` (명단.{extension}")
    assert notice.endswith(
        "): 열의 절반 이상에 제목이 없어 `col_2`처럼 이름을 지었습니다. 진짜 제목이 더 아래에 "
        "있으면 그 위의 줄을 지우고 다시 저장해 주세요. 생년월일이나 계좌번호는 제목을 보고 "
        "찾으므로 제목이 없으면 가리지 못합니다."
    )


def test_people_beside_a_cell_merged_down_do_not_join_the_titles(tmp_path: Path) -> None:
    path = _write_xlsx(tmp_path, _rows("부이전"), "A1:A3")

    assert _names_and_rows(path) == (["col_1", "col_2", "col_3"], _COUNT)
