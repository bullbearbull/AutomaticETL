"""Milestone E2: 칼럼 정밀 유형 분류(7대 범주), S4 심화 통계, 문자열 내부 규칙성 분해 테스트."""

from __future__ import annotations

import re

import pytest

from autoetl.adapters.detectors import Detector, NormalizationRule, TypeGuess
from autoetl.contracts import (
    ColumnRoleCategory,
    PhysicalType,
    SemanticType,
    StatsKind,
    StringSegmentKind,
)
from autoetl.core.column_classifier import detect_ordinal_order
from autoetl.core.multi_context import MultiTableContext, NamedTableInput, profile_all_tables
from autoetl.core.stages import s03_types
from autoetl.core.string_pattern import analyze_string_pattern


def test_string_pattern_decomposition_delimiter_charclass_and_fixed_width() -> None:
    """구분자·문자클래스·고정폭·한국어 공통접두사 문자열 분해와 자유텍스트 비분해를 검증한다."""
    # 1. 구분자 기반 복합 주문번호: 공통 고정부('ORD', '-') vs 가변 슬롯(year, cat, seq)
    orders = [
        "ORD-2024-KR-00001",
        "ORD-2025-US-00002",
        "ORD-2026-JP-00003",
        "ORD-2026-KR-00004",
        "ORD-2025-KR-00005",
    ]
    d1 = analyze_string_pattern(orders)
    assert d1 is not None
    assert d1.strategy == "delimiter"
    assert d1.coverage == 1.0
    assert d1.variable_slot_count == 3
    literals = [s.literal_value for s in d1.segments if s.kind is StringSegmentKind.LITERAL]
    assert "ORD" in literals
    assert "-" in literals
    slots = [s for s in d1.segments if s.kind is StringSegmentKind.SLOT]
    assert slots[0].slot_name == "year"
    assert slots[0].slot_physical_type is PhysicalType.INTEGER
    assert slots[1].slot_category is ColumnRoleCategory.CATEGORICAL_NOMINAL
    assert slots[2].zero_padded is True
    assert slots[2].extract_sql_hint is not None
    # 생성된 정규식이 원본 표본 전체와 정확히 매칭 + 캡처되는지 검증
    rx = re.compile(d1.regex_pattern)
    m = rx.fullmatch("ORD-2026-KR-00004")
    assert m is not None
    assert m.groups() == ("2026", "KR", "00004")

    # 2. 구분자 없는 문자 클래스 경계 분할: PRJ2026KR001
    no_delim = [
        "PRJ2024KR001",
        "PRJ2025US002",
        "PRJ2026JP003",
        "PRJ2026KR004",
    ]
    d2 = analyze_string_pattern(no_delim)
    assert d2 is not None
    assert d2.strategy == "char_class"
    assert d2.variable_slot_count == 3
    assert any(s.literal_value == "PRJ" for s in d2.segments)
    m2 = re.fullmatch(d2.regex_pattern, "PRJ2025US002")
    assert m2 is not None
    assert m2.groups() == ("2025", "US", "002")

    # 3. 고정폭 숫자 코드(YYYYMMDD + 순번): 202604010001
    fixed_codes = [
        "202604010001",
        "202604010002",
        "202604020003",
        "202604030004",
    ]
    d3 = analyze_string_pattern(fixed_codes)
    assert d3 is not None
    assert d3.strategy == "fixed_width"
    slots3 = [s for s in d3.segments if s.kind is StringSegmentKind.SLOT]
    assert len(slots3) == 2
    assert slots3[0].slot_category is ColumnRoleCategory.TEMPORAL
    assert slots3[1].zero_padded is True

    # 4. 한국어 공백 구분 공통 고정 접두사: 서울시 <구> <동>
    addrs = [
        "서울시 강남구 역삼동",
        "서울시 서초구 서초동",
        "서울시 강남구 삼성동",
        "서울시 송파구 잠실동",
    ]
    d4 = analyze_string_pattern(addrs)
    assert d4 is not None
    assert d4.variable_slot_count == 2
    assert any(s.literal_value == "서울시" for s in d4.segments)

    # 5. 자유 텍스트 문장은 억지로 분해하지 않는다
    prose = [
        "오늘 오후 회의에서 3분기 예산안을 확정했습니다.",
        "고객 요청으로 배송 일정이 하루 연기됨",
        "담당자 검토 완료 후 최종 승인 부탁드립니다.",
        "시스템 점검 공지 발송 완료",
    ]
    assert analyze_string_pattern(prose) is None


def test_detect_ordinal_order_korean_and_english() -> None:
    """한국어/영어 서열 범주 사전과 숫자 단계 접미/접두 서열을 순서대로 인식한다."""
    assert detect_ordinal_order(["높음", "낮음", "보통"]) == ["낮음", "보통", "높음"]
    assert detect_ordinal_order(["3단계", "1단계", "2단계"]) == ["1단계", "2단계", "3단계"]
    assert detect_ordinal_order(["Lv3", "Lv1", "Lv2"]) == ["Lv1", "Lv2", "Lv3"]
    assert detect_ordinal_order(["XL", "S", "M", "L"]) == ["S", "M", "L", "XL"]
    assert detect_ordinal_order(["서울", "부산", "대구"]) == []


@pytest.mark.parametrize("sequence_base", [0, 135000])
def test_fixed_width_year_and_sequence_accept_new_year_and_larger_sequence(
    sequence_base: int,
) -> None:
    codes = [f"2026{sequence_base + i:06d}" for i in range(1, 20)]
    table = NamedTableInput(
        name="orders",
        headers=("order_id", "amount"),
        rows=tuple((code, code) for code in codes),
    )
    with MultiTableContext(extra_tables=[table]) as mctx:
        order_id, amount = profile_all_tables(mctx)[0].classifications
    decomposition = order_id.string_pattern

    assert amount.string_pattern is None
    assert decomposition is not None
    assert decomposition.template == "{year}{seq}"
    for year, i in [("2026", 1), ("2027", 1), ("2026", 100)]:
        sequence = f"{sequence_base + i:06d}"
        match = re.fullmatch(decomposition.regex_pattern, f"{year}{sequence}")
        assert match is not None
        assert match.groups() == (year, sequence)


def test_fixed_width_year_and_sequence_merges_trailing_constant_digits() -> None:
    codes = [f"2026{135000 + i * 10:06d}" for i in range(1, 20)]
    table = NamedTableInput(
        name="orders",
        headers=("order_id",),
        rows=tuple((code,) for code in codes),
    )
    with MultiTableContext(extra_tables=[table]) as mctx:
        (order_id,) = profile_all_tables(mctx)[0].classifications
    decomposition = order_id.string_pattern

    assert order_id.category is ColumnRoleCategory.STRUCTURED_STRING
    assert decomposition is not None
    assert decomposition.template == "{year}{seq}"
    match = re.fullmatch(decomposition.regex_pattern, "2027135001")
    assert match is not None
    assert match.groups() == ("2027", "135001")


def test_fixed_width_year_code_supports_camelcase_and_ignores_year_month_amount() -> None:
    rows = tuple(
        (
            f"2026{130000 + i:06d}",
            f"2026{140000 + i:06d}",
            f"2026{150000 + i:06d}",
            f"2026{2026 + (i % 2)}{((i - 1) % 12) + 1:02d}",
        )
        for i in range(1, 20)
    )
    table = NamedTableInput(
        name="orders",
        headers=("orderID", "orderNo", "orderCode", "amount"),
        rows=rows,
    )
    with MultiTableContext(extra_tables=[table]) as mctx:
        classifications = profile_all_tables(mctx)[0].classifications
    cls_by = {c.column: c for c in classifications}

    for col_name in ("orderID", "orderNo", "orderCode"):
        assert cls_by[col_name].category is ColumnRoleCategory.STRUCTURED_STRING
        pat = cls_by[col_name].string_pattern
        assert pat is not None
        assert pat.template == "{year}{seq}"

    assert cls_by["amount"].category is ColumnRoleCategory.DISCRETE_NUMERIC
    assert cls_by["amount"].string_pattern is None


def test_type_ambiguity_uses_ranked_runner_up_below_fit_threshold() -> None:
    def detector(name: str, confidence: float) -> Detector:
        guess = TypeGuess(
            physical_type=PhysicalType.STRING,
            semantic_type=SemanticType.FREE_TEXT,
            confidence=confidence,
            normalization=NormalizationRule.IDENTITY,
        )
        return Detector(name, priority=0, detect=lambda _: guess)

    table = NamedTableInput(name="values", headers=("label",), rows=(("alpha",), ("beta",)))
    detectors = (detector("low", 0.50), detector("winner", 0.90), detector("runner_up", 0.88))
    with MultiTableContext(extra_tables=[table]) as mctx:
        bundle = profile_all_tables(mctx)[0]
        slot = mctx.activate(bundle.source.table_id)
        (assignment,) = s03_types.run(slot, bundle.ingest, bundle.profiles, detectors=detectors)

    assert assignment.detector == "winner"
    assert s03_types.AMBIGUOUS_NOTE in assignment.notes


def test_end_to_end_column_classification_and_s4_stats() -> None:
    """7대 칼럼 정밀 분류(인덱스·이산/연속수치·범주·날짜·규칙문자열·결측)와 S4 통계를 검증한다."""
    table = NamedTableInput(
        name="orders_rich",
        headers=(
            "row_idx",
            "order_code",
            "erp_batch_no",
            "qty",
            "unit_price",
            "priority",
            "region",
            "order_date",
            "kr_date",
            "is_paid",
            "memo",
        ),
        rows=(
            (
                "1",
                "ORD-2025-KR-0001",
                "202604010001",
                "2",
                "12500.50",
                "1단계",
                "서울",
                "2026-04-01",
                "2026년 4월 1일",
                "Y",
                "배송 전 연락 부탁드립니다.",
            ),
            (
                "2",
                "ORD-2025-US-0002",
                "202604010002",
                "5",
                "8900.25",
                "2단계",
                "부산",
                "2026-04-02",
                "2026년 4월 2일",
                "N",
                "문 앞에 놓아주세요",
            ),
            (
                "3",
                "ORD-2026-KR-0003",
                "202604020003",
                "1",
                "34000.75",
                "3단계",
                "서울",
                "2026-04-05",
                "2026년 4월 5일",
                "Y",
                "포장 꼼꼼히 요청",
            ),
            (
                "4",
                "ORD-2026-JP-0004",
                "202604030004",
                "2",
                "15200.00",
                "2단계",
                "대구",
                "2026-04-06",
                "2026년 4월 6일",
                "Y",
                "",
            ),
            (
                "5",
                "ORD-2026-KR-0005",
                "202604040005",
                "3",
                "999999.99",
                "1단계",
                "부산",
                "2026-04-07",
                "2026년 4월 7일",
                "N",
                "특이사항 없음 및 영수증 동봉",
            ),
        ),
    )

    with MultiTableContext(extra_tables=[table]) as mctx:
        bundles = profile_all_tables(mctx)
        assert len(bundles) == 1
        bundle = bundles[0]

        cls_by = {c.column: c for c in bundle.classifications}
        stat_by = {s.column: s for s in bundle.stats}

        # 1. 인덱스 (단조증가 순번)
        assert cls_by["row_idx"].category is ColumnRoleCategory.INDEX
        assert cls_by["row_idx"].index_meta is not None
        assert cls_by["row_idx"].index_meta.likely_surrogate_index is True
        assert cls_by["row_idx"].index_meta.contiguous_step_rate == 1.0

        # 2. 규칙성 문자열 분해 (ORD-YYYY-CC-NNNN)
        assert cls_by["order_code"].category is ColumnRoleCategory.STRUCTURED_STRING
        assert cls_by["order_code"].string_pattern is not None
        assert cls_by["order_code"].string_pattern.variable_slot_count == 3

        # 3. 12자리 고정폭 복합 숫자 코드 (YYYYMMDD + 순번)
        assert cls_by["erp_batch_no"].category is ColumnRoleCategory.STRUCTURED_STRING
        assert cls_by["erp_batch_no"].string_pattern is not None
        assert cls_by["erp_batch_no"].string_pattern.strategy == "fixed_width"

        # 4. 이산 수치형 vs 연속 수치형 + S4 수치 통계
        assert cls_by["qty"].category is ColumnRoleCategory.DISCRETE_NUMERIC
        assert cls_by["unit_price"].category is ColumnRoleCategory.CONTINUOUS_NUMERIC
        assert stat_by["unit_price"].kind is StatsKind.NUMERIC
        assert stat_by["unit_price"].numeric is not None
        assert stat_by["unit_price"].numeric.max_decimal_digits == 2
        assert stat_by["unit_price"].numeric.outliers.count >= 1  # 999999.99 IQR 이상치

        # 5. 서열 범주형 vs 명목 범주형 + S4 범주 통계
        assert cls_by["priority"].category is ColumnRoleCategory.CATEGORICAL_ORDINAL
        assert cls_by["priority"].ordinal_order == ["1단계", "2단계", "3단계"]
        assert cls_by["region"].category is ColumnRoleCategory.CATEGORICAL_NOMINAL
        assert stat_by["region"].kind is StatsKind.CATEGORICAL
        assert stat_by["region"].categorical is not None
        assert stat_by["region"].categorical.entropy > 0.0

        # 6. 날짜 (ISO + 한국어 날짜) + S4 시계열 통계
        assert cls_by["order_date"].category is ColumnRoleCategory.TEMPORAL
        assert stat_by["order_date"].kind is StatsKind.DATETIME
        assert stat_by["order_date"].temporal is not None
        assert stat_by["order_date"].temporal.minimum == "2026-04-01"
        assert stat_by["order_date"].temporal.gaps.count == 1  # 4/2 → 4/5 결측 구간
        assert cls_by["kr_date"].category is ColumnRoleCategory.TEMPORAL

        # 7. 불리언 & 자유 텍스트(결측 포함)
        assert cls_by["is_paid"].category is ColumnRoleCategory.BOOLEAN
        assert cls_by["memo"].category is ColumnRoleCategory.FREE_TEXT
        assert cls_by["memo"].missing_count == 1


def test_string_pattern_rejects_title_case_words_and_two_word_names() -> None:
    """영문 Title-Case 단어와 공백 2단어 인명은 규칙성 문자열로 오분해하지 않는다."""
    months = ["January", "February", "March", "April", "May", "June", "July", "August"]
    bands = ["High", "Medium", "Low", "None", "High", "Medium", "Low"]
    cities = ["London", "Berlin", "Madrid", "Seattle", "Tokyo", "Paris"]
    names = [
        "Maria Anders",
        "Ana Trujillo",
        "Antonio Moreno",
        "Thomas Hardy",
        "Christina Berglund",
        "Hanna Moos",
    ]

    assert analyze_string_pattern(months) is None
    assert analyze_string_pattern(bands) is None
    assert analyze_string_pattern(cities) is None
    assert analyze_string_pattern(names) is None


def test_single_year_code_keeps_year_slot_variable_and_extracts_future_years() -> None:
    """2026년 단일 연도 표본에서도 연도를 리터럴 고정하지 않고 2027년·미매칭 행을 안전 추출한다."""
    import duckdb

    codes = [
        "ORD-2026-SEL-00001",
        "ORD-2026-BSN-00002",
        "ORD-2026-ICN-00003",
        "ORD-2026-SEL-00004",
        "ORD-2026-DJN-00005",
        "ORD-2026-BSN-00006",
    ]
    decomp = analyze_string_pattern(codes)
    assert decomp is not None
    # '2026'이 고정 리터럴로 굳지 않고 가변 연도 슬롯으로 유지되어야 함
    assert "2026" not in decomp.regex_pattern
    assert "([0-9]{4})" in decomp.regex_pattern

    slots = [s for s in decomp.segments if s.kind is StringSegmentKind.SLOT]
    assert len(slots) == 3
    assert slots[0].slot_name == "year"
    region_slot = slots[1]
    assert region_slot.extract_sql_hint is not None
    assert "NULLIF(" in region_slot.extract_sql_hint

    # 생성된 DuckDB 추출식이 2026년, 2027년 미래 코드, 미매칭 코드(NULL) 모두 정확히 처리
    con = duckdb.connect(":memory:")
    try:
        con.execute("CREATE TABLE t (col VARCHAR)")
        con.executemany(
            "INSERT INTO t VALUES (?)",
            [("ORD-2026-SEL-00001",), ("ORD-2027-SEL-00099",), ("MALFORMED",)],
        )
        rows = con.execute(f"SELECT {region_slot.extract_sql_hint} FROM t").fetchall()
        assert [r[0] for r in rows] == ["SEL", "SEL", None]
    finally:
        con.close()


def test_two_value_two_digit_slot_not_misnamed_month_and_phones_not_decomposed() -> None:
    """고유값 2개뿐인 2자리 코드('01'/'02')는 month로 오명명하지 않고 전화번호는 분해하지 않는다."""
    acct_codes = [
        "ACC-01-0001",
        "ACC-02-0002",
        "ACC-01-0003",
        "ACC-02-0004",
        "ACC-01-0005",
        "ACC-02-0006",
    ]
    decomp = analyze_string_pattern(acct_codes)
    assert decomp is not None
    slot_names = [s.slot_name for s in decomp.segments if s.kind is StringSegmentKind.SLOT]
    assert "month" not in slot_names

    tbl = NamedTableInput(
        name="contacts",
        headers=("contact_id", "kr_phone", "us_phone"),
        rows=(
            ("1", "010-1234-5678", "(206) 555-9857"),
            ("2", "010-2345-6789", "(206) 555-3412"),
            ("3", "010-3456-7890", "(206) 555-8122"),
            ("4", "010-4567-8901", "(206) 555-1189"),
            ("5", "010-5678-9012", "(206) 555-9482"),
        ),
    )
    with MultiTableContext(extra_tables=[tbl]) as mctx:
        bundle = profile_all_tables(mctx)[0]
        cls_by = {c.column: c for c in bundle.classifications}
        assert cls_by["kr_phone"].string_pattern is None
        assert cls_by["us_phone"].string_pattern is None


def test_phone_classification_keeps_optional_parts_and_requires_final_digits() -> None:
    table = NamedTableInput(
        name="observations",
        headers=("accepted", "rejected"),
        rows=(
            ("+1 (206) 555-0182", "+1 (206) 555-018"),
            (
                "\uff10\uff11\uff10-\uff11\uff12\uff13\uff14-\uff15\uff16\uff17\uff18",
                "010-1234-5678x",
            ),
            ("31.206.555.0123", "31.206.555.01234"),
            ("(206555\t0123", "(2065550123"),
            ("020) 5899-7451", "020) 5899-745"),
        ),
    )
    with MultiTableContext(extra_tables=[table]) as context:
        classifications = profile_all_tables(context)[0].classifications
        columns = {column.column: column for column in classifications}

    assert columns["accepted"].category is ColumnRoleCategory.CODE_IDENTIFIER
    assert any(reason.startswith("전화번호 형식") for reason in columns["accepted"].reasons)
    assert columns["rejected"].category is ColumnRoleCategory.FREE_TEXT


@pytest.mark.parametrize(
    "values,expected",
    [
        (["고급", "초급", "중급"], ["초급", "중급", "고급"]),
        (["우수", "미흡", "보통"], ["미흡", "보통", "우수"]),
        (
            ["매우 만족", "보통", "매우 불만족", "만족", "불만족"],
            ["매우 불만족", "불만족", "보통", "만족", "매우 만족"],
        ),
        (["2학기", "1학기"], ["1학기", "2학기"]),
        (["10주차", "2주차", "1주차"], ["1주차", "2주차", "10주차"]),
        (["2일차", "1일차", "10일차"], ["1일차", "2일차", "10일차"]),
        (["제10차", "제2차", "제1차"], ["제1차", "제2차", "제10차"]),
        (["제2분기", "제1분기"], ["제1분기", "제2분기"]),
        (["제 2 차", "제 1 차"], ["제 1 차", "제 2 차"]),
        (["서울", "부산", "대구"], []),
        (["사원", "대리", "과장"], []),
        (["제1차", "제2분기"], []),
        (["1주차", "2일차"], []),
        (["만족", "보통", "불만족"], ["불만족", "보통", "만족"]),
    ],
)
def test_detect_ordinal_order_additional_korean_scales(
    values: list[str], expected: list[str]
) -> None:
    assert detect_ordinal_order(values) == expected
