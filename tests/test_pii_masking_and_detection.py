"""S7 pattern detection and security level decisions with synthetic data."""

import pytest

from autoetl.contracts import (
    PhysicalType,
    SemanticType,
    SensitiveType,
    SensitivityLevel,
    SensitivityMap,
    TableProfileBundle,
    TypeAssignment,
)
from autoetl.core.multi_context import MultiTableContext, NamedTableInput
from autoetl.core.stages import s00_ingest, s01_sampling, s07_sensitivity
from autoetl.security.levels import (
    LogLevel,
    SecureMode,
    TrustZone,
    allows_metadata,
    allows_raw_value,
    is_loopback_address,
    is_private_address,
    is_registrable_internal,
    log_level_for_value,
    prompt_log_level,
    trust_zone,
)


def _detect(columns: dict[str, list[str]]) -> SensitivityMap:
    table = NamedTableInput(
        name="synthetic",
        headers=tuple(columns),
        rows=tuple(zip(*columns.values(), strict=True)),
    )
    with MultiTableContext(extra_tables=[table], threads=1) as ctx:
        return s07_sensitivity.run(ctx.activate("t0"))


def test_blank_cells_do_not_use_the_pattern_sample_budget() -> None:
    result = _detect(
        {
            "mixed_values": ["\t"] * 500
            + [
                "\tcanary-one@example.invalid ",
                "canary-two@example.invalid",
                "canary-three@example.invalid",
                "no match",
                "another miss",
                "",
                " \t\n\u2003 ",
                "\u0085",
            ],
        }
    )

    assert [assignment.column for assignment in result.assignments] == ["mixed_values"]
    (email,) = result.assignments
    assert email.types == [SensitiveType.EMAIL]
    assert email.level is SensitivityLevel.L2
    assert email.matched_rate == 0.60


def test_patterns_classify_contacts_and_ignore_below_threshold_columns() -> None:
    email = "synthetic-contact@example.invalid"
    result = _detect(
        {
            "local_contact": ["010-0000-0000"] * 5,
            "other_contact": ["+1 202-555-0100"] * 5,
            "web_client": ["192.0.2.26"] * 5,
            "invalid_octets": ["192.0.2.256"] * 5,
            "contact_values": [email, email, email, "no match", "missing"],
            "mixed_values": [email, email, "oak", "elm", "fir"],
        }
    )

    detected = [
        (item.column, item.types, item.level, item.matched_rate) for item in result.assignments
    ]
    assert detected == [
        ("local_contact", [SensitiveType.PHONE_NUMBER], SensitivityLevel.L2, 1.0),
        ("other_contact", [SensitiveType.PHONE_NUMBER], SensitivityLevel.L2, 1.0),
        ("web_client", [SensitiveType.IP_ADDRESS], SensitivityLevel.L2, 1.0),
        ("contact_values", [SensitiveType.EMAIL], SensitivityLevel.L2, 0.60),
    ]
    assert all(item.detector == "pattern" for item in result.assignments)


@pytest.mark.parametrize(
    "value",
    [
        "10.0.1.11",
        "010.000.001.011",
        "192.0.2.8:443",
        "192.0.2.0/24",
        "2001:db8::8",
        "2001:0DB8:85a3:0000:0000:8a2e:0370:7334",
        "fe80::1%eth0",
        "2001:db8::/32",
        "[2001:db8::8]:443",
        "[fe80::1%eth0]",
        "::ffff:192.0.2.8",
    ],
)
def test_every_way_of_writing_an_ip_address_is_found(value: str) -> None:
    (found,) = _detect({"client": [value] * 5}).assignments
    assert (found.types, found.level) == ([SensitiveType.IP_ADDRESS], SensitivityLevel.L2)
    assert "(L2)" in s07_sensitivity.masking_recommendation(SensitiveType.IP_ADDRESS)


@pytest.mark.parametrize(
    "value",
    [
        "192.0.2",
        "192.0.2.8.1",
        "192.0.2.8 ok",
        "12:30:45",
        "00:1a:2b:3c:4d:5e",
        "50:06:01:60:3b:20:18:5d",
        "2001:db8:8",
        "2001:db8::8::1",
        "[2001:db8::8",
        "2001:db8::8]:443",
        "[192.0.2.8]:443",
        "std::map",
    ],
)
def test_text_that_only_resembles_an_ip_address_is_left_alone(value: str) -> None:
    assert _detect({"client": [value] * 5}).assignments == []


@pytest.mark.parametrize(
    ("title", "is_address"),
    [
        ("app_version", False),
        ("appVersion", False),
        ("Driver Ver.", False),
        ("앱 버전", False),
        ("펌웨어", False),
        ("조항번호", False),
        ("WBS", False),
        ("server", True),
        ("driver", True),
        ("접속지", True),
        ("ip_version_4", True),
    ],
)
def test_titles_tell_version_and_section_numbers_from_addresses(
    title: str, is_address: bool
) -> None:
    result = _detect({title: ["2.0.1.5", "2.0.1.6", "2.1.0.1"]})
    assert [item.types for item in result.assignments] == (
        [[SensitiveType.IP_ADDRESS]] if is_address else []
    )


def _fake_rrns() -> tuple[str, str]:
    # An impossible date guarantees that even the checksum-valid value is synthetic.
    prefix = "000000112345"
    weights = (2, 3, 4, 5, 6, 7, 8, 9, 2, 3, 4, 5)
    total = sum(int(digit) * weight for digit, weight in zip(prefix, weights, strict=True))
    check = (11 - total % 11) % 10
    return f"{prefix[:6]}-{prefix[6:]}{check}", f"{prefix}{(check + 1) % 10}"


def _fake_brns() -> tuple[str, str]:
    # Keep the registration office and registration category at all zeroes.
    prefix = "000001237"
    weights = (1, 3, 7, 1, 3, 7, 1, 3, 5)
    total = sum(int(digit) * weight for digit, weight in zip(prefix, weights, strict=True))
    check = -(total + int(prefix[-1]) * 5 // 10) % 10
    formatted = f"{prefix[:3]}-{prefix[3:5]}-{prefix[5:]}"
    return f"{formatted}{check}", f"{formatted}{(check + 1) % 10}"


def test_resident_and_business_patterns_report_checksum_results() -> None:
    valid_rrn, bad_rrn = _fake_rrns()
    valid_brn, bad_brn = _fake_brns()
    masked_rrn = "000000-1******"
    result = _detect(
        {
            "resident_values": [valid_rrn, bad_rrn, masked_rrn, "unknown", "pending"],
            "invalid_resident": [bad_rrn] * 5,
            "masked_resident": [masked_rrn] * 5,
            "foreign_values": ["000000-5000000"] * 5,
            "business_values": [valid_brn, bad_brn, "pending", "", ""],
            "invalid_business": [bad_brn] * 5,
        }
    )

    by_column = {item.column: item for item in result.assignments}
    assert set(by_column) == {
        "resident_values",
        "invalid_resident",
        "masked_resident",
        "foreign_values",
        "business_values",
        "invalid_business",
    }
    for column in ("resident_values", "invalid_resident", "masked_resident"):
        item = by_column[column]
        assert item.types == [SensitiveType.RESIDENT_REGISTRATION_NUMBER]
        assert item.level is SensitivityLevel.L3
    assert by_column["foreign_values"].types == [SensitiveType.FOREIGNER_REGISTRATION_NUMBER]
    assert by_column["foreign_values"].level is SensitivityLevel.L3
    for column in ("business_values", "invalid_business"):
        item = by_column[column]
        assert item.types == [SensitiveType.BUSINESS_REGISTRATION_NUMBER]
        assert item.level is SensitivityLevel.L1
    assert {item.column for item in result.assignments if item.checksum_validated} == {
        "resident_values",
        "business_values",
    }
    assert by_column["resident_values"].matched_rate == 0.60
    assert by_column["business_values"].matched_rate == 0.6667
    assert not result.notes


def test_card_luhn_uses_evidence_and_keeps_raw_samples_out_of_outputs(
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    dashed = "4111-1111-1111-1111"  # Public payment processor test number.
    compact = dashed.replace("-", "")
    spaced = dashed.replace("-", " ")
    # This variation would pass if doubling 5 skipped the required subtraction of 9.
    bad_check = f"{dashed[:2]}5{dashed[3:-1]}3"
    result = _detect(
        {
            "payment_values": [dashed, bad_check],
            "other_payment_values": [spaced, spaced],
            "card_number_email": [compact, compact],
            "card_no": [bad_check, bad_check],
            "unlabeled_values": [bad_check, bad_check],
        }
    )

    by_column = {item.column: item for item in result.assignments}
    assert set(by_column) == {
        "payment_values",
        "other_payment_values",
        "card_number_email",
        "card_no",
    }
    assert by_column["payment_values"].detector == "pattern+luhn"
    assert by_column["other_payment_values"].detector == "pattern+luhn"
    assert by_column["card_number_email"].types == [SensitiveType.CARD_NUMBER, SensitiveType.EMAIL]
    assert by_column["card_number_email"].detector == "pattern+luhn+name_hint"
    assert by_column["card_no"].types == [SensitiveType.CARD_NUMBER]
    assert by_column["card_no"].detector.startswith("name_hint+pattern")
    assert all(item.level is SensitivityLevel.L3 for item in result.assignments)
    assert {item.column for item in result.assignments if item.checksum_validated} == {
        "payment_values",
        "other_payment_values",
        "card_number_email",
    }
    (failure_note,) = result.notes
    assert all(part in failure_note for part in ("card_no", "Luhn", "2건"))
    captured = capsys.readouterr()
    for output in (result.model_dump_json(), caplog.text, captured.out, captured.err):
        assert all(value not in output for value in (dashed, compact, spaced, bad_check))
    assert "PCI-DSS" in s07_sensitivity.masking_recommendation(SensitiveType.CARD_NUMBER)


def test_name_hints_distinguish_people_addresses_and_accounts() -> None:
    result = _detect(
        {
            "Name": ["synthetic person"],
            "Customer Name": ["synthetic person"],
            "company_customer_name": ["synthetic entity"],
            "birth date": [""],
            "Email Address": [""],
            "home address": [""],
            "ip_address": [""],
            "clientIPv4Address": [""],
            "residentNo2": [""],
            "contact phone": [""],
            "bank account": ["00-00-00"],
            "account_number": ["unspecified"],
        }
    )

    assert [(item.column, item.types, item.matched_rate) for item in result.assignments] == [
        ("Name", [SensitiveType.NAME], 0.80),
        ("Customer Name", [SensitiveType.NAME], 0.80),
        ("birth date", [SensitiveType.DATE_OF_BIRTH], 0.85),
        ("Email Address", [SensitiveType.EMAIL], 0.80),
        ("home address", [SensitiveType.ADDRESS], 0.80),
        ("residentNo2", [SensitiveType.RESIDENT_REGISTRATION_NUMBER], 0.80),
        ("contact phone", [SensitiveType.PHONE_NUMBER], 0.80),
        ("bank account", [SensitiveType.BANK_ACCOUNT], 1.0),
        ("account_number", [SensitiveType.BANK_ACCOUNT], 0.85),
    ]


_PERSON_NAME_HEADERS = (
    "담당자",
    "담당자명",
    "담당자이름",
    "작성자",
    "작성자명",
    "신청자",
    "신청자명",
    "신청인",
    "신청인성명",
    "성함",
    "수령인",
    "수령인명",
    "수령자",
    "수령자명",
    "보호자",
    "보호자명",
    "보호자성명",
    "대표자",
    "대표자명",
    "대표자이름",
    "applicant",
    "applicant_name",
    "co_applicant_name",
    "guardian",
    "guardian_name",
    "recipient",
    "recipient_name",
    "manager_name",
    "author_name",
    "owner_name",
    "representative_name",
)


@pytest.mark.parametrize("header", _PERSON_NAME_HEADERS)
def test_person_name_header_hints_detect_managers_writers_applicants_and_guardians(
    header: str,
) -> None:
    result = _detect({header: ["synthetic person"]})

    (assignment,) = result.assignments
    assert assignment.column == header
    assert assignment.types == [SensitiveType.NAME]
    assert assignment.level is SensitivityLevel.L2
    assert assignment.detector == "name_hint"


_PERSON_ROLE_HEADERS = (
    "주문자",
    "구매자",
    "입금자명",
    "받는 사람",
    "보내는 사람",
    "환자명",
    "학생명",
    "참석자",
    "참가자",
    "수강생",
    "예약자",
    "계약자",
    "세입자",
    "대리인",
    "buyer_name",
    "student_name",
    "patient",
    # 같은 낱말을 다르게 적은 제목
    "구매자명",
    "받는_분",
    "보내시는 분",
    "상담사",
    "자녀명",
    "법정대리인",
    "상품 구매자",
    "참석자1",
    "참석자 2",
    "환자명 (필수)",
    "성 명",
    "patientName",
    "Guest Name",
    "buyername",
    "attendee_3",
    "sender_name_required",
)


@pytest.mark.parametrize("header", _PERSON_ROLE_HEADERS)
def test_headers_that_end_with_a_person_role_are_names(header: str) -> None:
    result = _detect({header: ["synthetic person"]})

    (assignment,) = result.assignments
    assert assignment.column == header
    assert assignment.types == [SensitiveType.NAME]
    assert assignment.level is SensitivityLevel.L2
    assert assignment.detector == "name_hint"


def test_headers_with_more_words_after_a_person_role_are_not_names() -> None:
    """`환자번호`·`학생학년`·`강사료`는 사람에 딸린 다른 정보다."""
    headers = (
        "환자번호",
        "환자유형",
        "환자수",
        "학생번호",
        "학생학년",
        "구매자등급",
        "예약자 국적",
        "참가자구분",
        "강사료",
        "자녀",
        "자녀수",
        "배우자",
        "patient_id",
        "patient_type",
        "student_grade",
        "buyer_count",
        "outpatient",
        "parent_name",
    )

    assert _detect({header: ["synthetic value"] for header in headers}).assignments == []


def test_person_role_headers_of_other_personal_data_keep_their_type() -> None:
    result = _detect(
        {
            "받는 사람 주소": [""],
            "구매자 연락처": [""],
            "환자생년월일": [""],
            "student_email": [""],
            "주문자": ["010-0000-0000"],
        }
    )

    assert {item.column: item.types for item in result.assignments} == {
        "받는 사람 주소": [SensitiveType.ADDRESS],
        "구매자 연락처": [SensitiveType.PHONE_NUMBER],
        "환자생년월일": [SensitiveType.DATE_OF_BIRTH],
        "student_email": [SensitiveType.EMAIL],
        # 값이 전화번호면 전화번호로 가린다. 첫 유형이 가리는 방법을 정한다.
        "주문자": [SensitiveType.PHONE_NUMBER, SensitiveType.NAME],
    }


_REQUIRED_MARK_NAME_HEADERS = (
    "성명_필수",
    "고객명 필수",
    "고객명 (필수)",
    "이름_필수",
    "이름*",
    "담당자명 필수",
    "customer_name_required",
)


@pytest.mark.parametrize("header", _REQUIRED_MARK_NAME_HEADERS)
def test_person_name_headers_with_required_marks_are_still_names(header: str) -> None:
    """`필수`의 `수`를 수량 접미사(`신청자수`)로 읽어 성명 열을 놓치지 않는다."""
    result = _detect({header: ["synthetic person"]})

    (assignment,) = result.assignments
    assert assignment.types == [SensitiveType.NAME]
    assert assignment.detector == "name_hint"


def test_count_headers_stay_excluded_next_to_required_marks() -> None:
    result = _detect({"신청자수": ["3"], "담당자수": ["2"], "담당자수 필수": ["2"]})

    assert result.assignments == []


_ORGANIZATION_NAME_HEADERS = (
    "회사명",
    "지점명",
    "부서명",
    "법인명",
    "기관명",
    "가맹점명",
    "상품명",
    "업체명",
    "거래처명",
    "company_name",
    "branch_name",
    "department_name",
    "vendor_name",
)


def test_organization_name_headers_are_not_person_names() -> None:
    result = _detect({header: ["synthetic entity"] for header in _ORGANIZATION_NAME_HEADERS})

    assert result.assignments == []


def test_person_hint_headers_for_affiliates_contacts_and_flags_are_not_person_names() -> None:
    """사람 힌트가 들어가도 성명이 아닌 열은 성명으로 분류하지 않는다.

    `신청자구분`·`담당자부서`·`보호자동의여부`는 부가 정보이고 `담당자연락처`·
    `신청자생년월일`은 다른 개인정보 유형이다.
    """
    result = _detect(
        {
            "신청자구분": ["individual"],
            "신청자유형": ["individual"],
            "신청자수": ["3"],
            "담당자인원": ["2"],
            "담당자코드": ["A-1"],
            "작성자소속": ["synthetic team"],
            "작성자직급": ["staff"],
            "보호자동의여부": ["Y"],
            "대표자여부": ["N"],
            "수령인관계": ["family"],
            "applicant_count": ["3"],
            "guardian_consent_flag": ["Y"],
            "manager_id": ["A-1"],
            "담당자연락처": ["010-0000-0000"],
            "보호자휴대폰": ["010-0000-0000"],
            "작성자이메일": ["synthetic@example.invalid"],
            "신청자생년월일": [""],
            "수령인계좌번호": ["00-00-00"],
        }
    )

    assert {item.column: item.types for item in result.assignments} == {
        "담당자연락처": [SensitiveType.PHONE_NUMBER],
        "보호자휴대폰": [SensitiveType.PHONE_NUMBER],
        "작성자이메일": [SensitiveType.EMAIL],
        "신청자생년월일": [SensitiveType.DATE_OF_BIRTH],
        "수령인계좌번호": [SensitiveType.BANK_ACCOUNT],
    }


def test_s7_uses_manifest_positions_and_upstream_semantic_types() -> None:
    type_cases = (
        (
            "code",
            SemanticType.RESIDENT_REGISTRATION_NUMBER,
            SensitiveType.RESIDENT_REGISTRATION_NUMBER,
        ),
        (
            "code#2",
            SemanticType.BUSINESS_REGISTRATION_NUMBER,
            SensitiveType.BUSINESS_REGISTRATION_NUMBER,
        ),
        ("other", SemanticType.PHONE, SensitiveType.PHONE_NUMBER),
        ("lookup", SemanticType.EMAIL, SensitiveType.EMAIL),
        ("place", SemanticType.ADDRESS, SensitiveType.ADDRESS),
    )
    table = NamedTableInput(
        name="synthetic",
        headers=("code", "code", "other", "lookup", "place", "name", "contact values"),
        rows=(
            ("pending", "pending", "pending", "pending", "pending", "1", "canary@example.invalid"),
        ),
    )
    types = [
        TypeAssignment(
            column=column,
            physical_type=PhysicalType.STRING,
            semantic_type=semantic_type,
            detector="synthetic",
            confidence=0.99,
        )
        for column, semantic_type, _ in type_cases
    ]
    types.append(
        TypeAssignment(
            column="name",
            physical_type=PhysicalType.INTEGER,
            semantic_type=SemanticType.FREE_TEXT,
            detector="synthetic",
            confidence=0.99,
        )
    )
    with MultiTableContext(extra_tables=[table], threads=1) as ctx:
        slot = ctx.activate("t0")
        ingest = s00_ingest.run(slot, slot.spec)
        slot.stage_artifacts["s00_ingest"] = ingest
        slot.stage_artifacts["s03_types"] = [*types, {"column": "name"}]
        bundle = TableProfileBundle(
            source=slot.table_info,
            ingest=ingest,
            sampling=s01_sampling.run(slot),
            types=types,
        )
        result = s07_sensitivity.run(slot)
        without_slot = s07_sensitivity.detect_table_sensitivity(bundle)
        assert s07_sensitivity.detect_table_sensitivity(bundle, slot) == result

    assert [(item.column, item.types, item.detector) for item in without_slot.assignments] == [
        (column, [sensitive_type], "semantic_type") for column, _, sensitive_type in type_cases
    ]
    assert result.assignments[:-1] == without_slot.assignments
    assert result.assignments[-1].column == "contact values"
    assert result.assignments[-1].types == [SensitiveType.EMAIL]
    assert result.assignments[-1].detector == "pattern"


@pytest.mark.parametrize(
    ("level", "raw_log_level"),
    [
        (SensitivityLevel.L0, LogLevel.CONFIDENTIAL),
        (SensitivityLevel.L1, LogLevel.CONFIDENTIAL),
        (SensitivityLevel.L2, LogLevel.RESTRICTED),
        (SensitivityLevel.L3, LogLevel.RESTRICTED),
    ],
)
def test_value_log_level_requires_masking_for_sensitive_data(
    level: SensitivityLevel, raw_log_level: LogLevel
) -> None:
    assert log_level_for_value(level, masked=False) is raw_log_level
    assert log_level_for_value(level, masked=True) is LogLevel.CONFIDENTIAL


@pytest.mark.parametrize(
    ("raw_levels", "masked", "secret", "floor", "expected"),
    [
        ((), False, False, None, LogLevel.INTERNAL),
        ((), True, False, None, LogLevel.CONFIDENTIAL),
        ((SensitivityLevel.L0, SensitivityLevel.L1), False, False, None, LogLevel.CONFIDENTIAL),
        ((SensitivityLevel.L0, SensitivityLevel.L2), True, False, None, LogLevel.RESTRICTED),
        ((SensitivityLevel.L3, SensitivityLevel.L1), False, False, None, LogLevel.RESTRICTED),
        ((SensitivityLevel.L0,), True, True, None, LogLevel.RESTRICTED),
        ((), False, True, None, LogLevel.RESTRICTED),
        ((), False, False, LogLevel.CONFIDENTIAL, LogLevel.CONFIDENTIAL),
        ((SensitivityLevel.L0,), False, False, LogLevel.RESTRICTED, LogLevel.RESTRICTED),
        ((SensitivityLevel.L3,), False, False, LogLevel.INTERNAL, LogLevel.RESTRICTED),
    ],
)
def test_prompt_log_level_keeps_the_highest_content_or_request_level(
    raw_levels: tuple[SensitivityLevel, ...],
    masked: bool,
    secret: bool,
    floor: LogLevel | None,
    expected: LogLevel,
) -> None:
    assert (
        prompt_log_level(
            raw_levels, masked_value_present=masked, secret_value_present=secret, at_least=floor
        )
        is expected
    )


@pytest.mark.parametrize(
    ("host", "registered", "zone", "private"),
    [
        (" 127.0.0.2 ", (), TrustZone.LOOPBACK, False),
        ("::1", (), TrustZone.LOOPBACK, False),
        ("::ffff:127.0.0.1", (), TrustZone.LOOPBACK, False),
        ("::ffff:192.168.0.8", ("invalid", "192.168.0.8"), TrustZone.REGISTERED_INTERNAL, True),
        ("fd00::1", ("fd00::1",), TrustZone.REGISTERED_INTERNAL, True),
        ("10.1.1.2", ("10.1.1.3",), TrustZone.EXTERNAL, True),
        ("169.254.0.1", ("169.254.0.1",), TrustZone.EXTERNAL, False),
        ("192.0.2.26", ("192.0.2.26",), TrustZone.EXTERNAL, False),
        ("synthetic.example.invalid", ("synthetic.example.invalid",), TrustZone.EXTERNAL, False),
    ],
)
def test_only_loopback_and_registered_private_addresses_are_trusted(
    host: str,
    registered: tuple[str, ...],
    zone: TrustZone,
    private: bool,
) -> None:
    assert trust_zone(host, registered_internal=registered) is zone
    assert is_loopback_address(host) is (zone is TrustZone.LOOPBACK)
    assert is_private_address(host) is private
    assert is_registrable_internal(host) is private


@pytest.mark.parametrize("mode", list(SecureMode))
def test_transmission_policy_preserves_zone_boundaries(mode: SecureMode) -> None:
    levels = (SensitivityLevel.L0, SensitivityLevel.L1, SensitivityLevel.L2, SensitivityLevel.L3)
    assert [allows_raw_value(TrustZone.LOOPBACK, level, mode) for level in levels] == [True] * 4
    assert [allows_raw_value(TrustZone.REGISTERED_INTERNAL, level, mode) for level in levels] == [
        True,
        True,
        True,
        False,
    ]
    assert [allows_raw_value(TrustZone.EXTERNAL, level, mode) for level in levels] == [
        mode is SecureMode.OFF,
        mode is SecureMode.OFF,
        False,
        False,
    ]
    assert allows_metadata(TrustZone.LOOPBACK, mode)
    assert allows_metadata(TrustZone.REGISTERED_INTERNAL, mode)
    assert allows_metadata(TrustZone.EXTERNAL, mode) is (mode is not SecureMode.STRICT)
