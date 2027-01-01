"""S7 민감도 분류 — 결정론적 개인정보(PII)·민감 컬럼 탐지(SensitivityMap).

원본 셀 값은 절대 로그·예외·노트·계약 출력에 포함하지 않으며, 컬럼명 신호,
S3 의미 타입, 정규식/체크섬(주민등록번호·사업자등록번호·Luhn 카드번호) 기반의
비율·등급·마스킹 권고만 산출한다.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from autoetl.adapters.detectors import name_matches
from autoetl.contracts import (
    IngestManifest,
    PhysicalType,
    SemanticType,
    SensitiveType,
    SensitivityAssignment,
    SensitivityLevel,
    SensitivityMap,
    SourceColumn,
    TableProfileBundle,
    TypeAssignment,
)
from autoetl.core.context import RAW_TABLE, AnalysisContext, quote_identifier
from autoetl.core.header_rows import names_personal_data
from autoetl.core.ip_addresses import is_ip_address
from autoetl.core.personal_values import address_share, is_filled, name_share
from autoetl.core.stages.s00_ingest import deduplicate_source_names

SAMPLE_LIMIT = 500
VALUE_MATCH_THRESHOLD = 0.60

# 빈칸이나 `-`만 적은 칸이 LIMIT 안의 자리를 차지하지 않게, 글자나 숫자가 있는 칸만 고른다.
_FILLED_SQL_PATTERN = r"[\p{L}\p{N}]"
_RRN_RE = re.compile(r"^\d{6}-?[1-4]\d{6}$")
_RRN_MASKED_RE = re.compile(r"^\d{6}-?[1-4]\*{6}$")
_FRN_RE = re.compile(r"^\d{6}-?[5-8]\d{6}$")
_BRN_RE = re.compile(r"^\d{3}-\d{2}-\d{5}$")
_CARD_SHAPE_RE = re.compile(r"^(?:\d{4}[- ]?){3}\d{1,7}$")
_PHONE_KR_RE = re.compile(r"^(?:01[016789]|02|0[3-6][1-5]|070)[- ]?\d{3,4}[- ]?\d{4}$")
_PHONE_INTL_RE = re.compile(r"^(?:\+\d{1,3}[-.\s]?)?\(?\d{2,4}\)?[-.\s]\d{3,4}[-.\s]\d{4}$")
# The domain alternatives separate a dot in position two from later dots, avoiding overlap.
_EMAIL_RE = re.compile(r"^[^@\s]+@(?:[^@\s]\.[^@\s]+|[^@\s][^@\s.]+\.[^@\s]+)$")
_BANK_ACCT_VALUE_RE = re.compile(r"^\d{2,4}-\d{2,6}-\d{2,7}(?:-\d{1,3})?$")
_CAMEL_WORD_BOUNDARY_RE = re.compile(
    r"(?<=[a-z0-9])(?=[A-Z])"
    r"|(?<=[A-Z])(?=(?!Pv[46](?:[^a-z]|$))[A-Z][a-z])"
    r"|(?<![Ii][Pp][Vv])(?<=[A-Za-z])(?=[0-9])"
)

_ENTITY_NAME_EXCLUSIONS = (
    "branch",
    "product",
    "company",
    "store",
    "dept",
    "department",
    "category",
    "item",
    "bank",
    "org",
    "merchant",
    "vendor",
    "지점",
    "상품",
    "회사",
    "부서",
    "법인",
    "기관",
    "가맹점",
)

_PERSON_NAME_HINTS = (
    "성명",
    "성함",
    "고객명",
    "회원명",
    "사용자명",
    "직원명",
    "사원명",
    "대표자명",
    "대표자",
    "담당자",
    "작성자",
    "신청자",
    "신청인",
    "예금주",
    "수취인",
    "수령인",
    "수령자",
    "보호자",
    "이름",
    "full_name",
    "person_name",
    "customer_name",
    "user_name",
    "member_name",
    "employee_name",
    "first_name",
    "last_name",
    "contact_name",
    "applicant",
    "applicant_name",
    "guardian",
    "guardian_name",
    "recipient",
    "recipient_name",
    "manager_name",
    "author_name",
    "owner_name",
    "representative_name",
)

# 맡은 일이나 처지로 사람을 가리키는 낱말. `환자번호`·`학생학년`·`강사료`처럼 뒤에 다른 말이
# 붙은 열이 많아, 제목이 이 낱말이나 이 낱말+`명`으로 끝날 때만 성명 열로 본다.
_PERSON_ROLE_WORDS = (
    "주문자",
    "주문인",
    "구매자",
    "구매인",
    "매수인",
    "매도인",
    "입금자",
    "입금인",
    "송금인",
    "예약자",
    "예약인",
    "계약자",
    "계약인",
    "임차인",
    "임대인",
    "세입자",
    "대리인",
    "의뢰인",
    "의뢰자",
    "수신인",
    "수신자",
    "발신인",
    "발신자",
    "발송인",
    "받는사람",
    "받는분",
    "받을사람",
    "받을분",
    "받으실분",
    "받으시는분",
    "보내는사람",
    "보내는분",
    "보내시는분",
    "보낸사람",
    "보낸분",
    "환자",
    "피보험자",
    "수익자",
    "수급자",
    "학생",
    "수강생",
    "수강자",
    "수험생",
    "응시자",
    "지원자",
    "후보자",
    "당첨자",
    "참석자",
    "참가자",
    "참여자",
    "가입자",
    "방문자",
    "방문객",
    "투숙객",
    "탑승객",
    "탑승자",
    "승객",
    "강사",
    "교사",
    "근로자",
    "상담사",
    "상담원",
    "문의자",
    "민원인",
    "신고자",
    "접수자",
    "등록자",
    "요청자",
    "승인자",
    "결재자",
)
_PERSON_ROLE_TITLES = (
    *_PERSON_ROLE_WORDS,
    *(f"{word}명" for word in _PERSON_ROLE_WORDS),
    # `자녀`·`배우자`만 있는 열은 이름보다 있고 없음이나 수를 적는 일이 많다.
    "자녀명",
    "배우자명",
    "학부모명",
    "원아명",
)
_PERSON_ROLE_TOKENS = frozenset(
    {
        "buyer",
        "purchaser",
        "payer",
        "payee",
        "depositor",
        "sender",
        "receiver",
        "addressee",
        "consignee",
        "patient",
        "student",
        "pupil",
        "attendee",
        "participant",
        "passenger",
        "guest",
        "visitor",
        "lessee",
        "lessor",
        "subscriber",
        "cardholder",
        "policyholder",
        "beneficiary",
        "candidate",
        "examinee",
        "instructor",
        "teacher",
        "tutor",
        "counselor",
        "counsellor",
        "doctor",
        "nurse",
        "approver",
        "requester",
        "reviewer",
        "assignee",
        "registrant",
    }
)
# 사람을 가리키지만 회사 이름, 등급, 사람 수를 적는 일도 많은 제목. 값도 이름으로 보일 때만
# 성명 열로 본다.
_PEOPLE_TITLES = (
    "고객",
    "회원",
    "담당",
    "담당자",
    "작성자",
    "신청자",
    "신청인",
    "수령인",
    "수령자",
    "수취인",
    "예금주",
    "보호자",
    "직원",
    "사원",
    "대표",
    "대표이사",
    "대표자",
    "지점장",
    "부서장",
    "기관장",
    "관리자",
    "책임자",
    "판매자",
    "판매원",
    "사용자",
    "이용자",
    "팀장",
    "팀원",
    "기사",
    "운전자",
    "소유자",
    "소유주",
    "차주",
    "세대주",
    "입주자",
    "명의자",
    "처리자",
    "확인자",
    "검토자",
    "기안자",
    "입력자",
    "수정자",
    "추천인",
    "추천자",
    "인수자",
    "인계자",
    "학부모",
    "부모",
    "아버지",
    "어머니",
    "배우자",
    "자녀",
    "의사",
    "주치의",
    "간호사",
    "원장",
    "선생님",
    "교수",
    "선수",
    "저자",
    "발표자",
    "연락인",
    "연락자",
    "이수자",
    "합격자",
    "근무자",
    "당직자",
    "인솔자",
    "멤버",
    "스태프",
    "매니저",
)
_PEOPLE_TOKENS = frozenset(
    {
        "customer",
        "client",
        "member",
        "user",
        "employee",
        "staff",
        "manager",
        "owner",
        "author",
        "seller",
        "driver",
        "contact",
        "agent",
        "person",
    }
)
# 지역 이름 없이 `가상로 12`나 `101동 1203호`만 적기도 하는 제목. `집`·`회사`나 지역만 적는 일도
# 많아, 값도 주소로 보일 때만 주소 열로 본다.
_PLACE_TITLES = (
    "배송지",
    "배달지",
    "수령지",
    "자택",
    "주거지",
    "본적",
    "등록기준지",
    "도로명",
    "지번",
)
# `성 명`처럼 글자 사이를 띄운 제목
_SPACED_NAME_TITLES = frozenset({"성명", "이름", "성함"})
_TITLE_SEPARATOR_RE = re.compile(r"[\W_]+")

# 사람 힌트와 함께 쓰이지만 성명 자체가 아닌 열: 소속·구분·수량·동의 여부 같은 부가 정보
_PERSON_NAME_NON_NAME_SUFFIXES = (
    "구분",
    "유형",
    "코드",
    "부서",
    "소속",
    "직급",
    "직위",
    "여부",
    "동의",
    "관계",
    "아이디",
    "인원",
    "수",
)
# `성명_필수`·`고객명 (필수)`·`이름*`처럼 머리글 끝에 붙는 입력 조건 표시. 접미사 판정 전에
# 떼어 내야 `필수`의 `수`를 수량 접미사로 읽지 않는다. Strip from the right in one pass:
# the old D*(keyword)?D* pattern could rescan long decoration runs quadratically.
_REQUIRED_FIELD_KEYWORD_RE = re.compile(r"(?:필수|required|mandatory)", re.IGNORECASE)
_REQUIRED_FIELD_DECORATIONS = frozenset("_-()[]*")
_PERSON_NAME_NON_NAME_TOKENS = (
    "count",
    "type",
    "flag",
    "code",
    "dept",
    "department",
    "yn",
    "id",
    "consent",
)

_DOB_HINTS = (
    "생년월일",
    "출생연월일",
    "출생일자",
    "출생일",
    "생일",
    "birth_date",
    "birthdate",
    "date_of_birth",
    "birth_dt",
    "birth_ymd",
    "brth_dt",
    "brth_ymd",
    "brthdy",
    "brdt",
    "dob",
)

_PHONE_HINTS = (
    "전화",
    "연락처",
    "휴대폰",
    "휴대전화",
    "핸드폰",
    "phone",
    "mobile",
    "tel_no",
    "telephone",
    "cell_phone",
)

_EMAIL_HINTS = ("이메일", "메일주소", "email", "e_mail", "e-mail")

_ADDRESS_HINTS = (
    "상세주소",
    "도로명주소",
    "지번주소",
    "거주지",
    "주소",
    "home_address",
    "street_address",
    "address",
    "addr",
)
_NETWORK_ADDRESS_HINTS = (
    "ip",
    "ipv4",
    "ipv6",
    "mac",
    "url",
    "ipaddress",
    "ipaddr",
    "ipv4address",
    "ipv4addr",
    "ipv6address",
    "ipv6addr",
    "macaddress",
    "macaddr",
    "urladdress",
    "urladdr",
    "web-address",
    "web-addr",
    "website-address",
    "website-addr",
    "webaddress",
    "webaddr",
    "wallet-address",
    "wallet-addr",
    "walletaddress",
    "walletaddr",
    "웹주소",
    "지갑주소",
)
# `2.0.1.5`처럼 점으로 나눈 번호를 담는 제목. 값의 모양은 IP 주소와 같다.
_DOTTED_NUMBER_HINTS = (
    "version",
    "ver",
    "release",
    "firmware",
    "section",
    "clause",
    "wbs",
    "버전",
    "릴리스",
    "펌웨어",
    "조항",
    "절번호",
    "목차",
)

_BANK_ACCOUNT_HINTS = (
    "계좌번호",
    "출금계좌",
    "입금계좌",
    "계좌",
    "bank_account",
    "account_no",
    "account_number",
    "acct_no",
    "iban",
)

_RRN_HINTS = ("주민등록번호", "주민번호")
_RRN_TOKENS = (
    "rrn",
    "ssn",
    "resident-no",
    "residentno",
    "resident-num",
    "residentnum",
    "resident-number",
    "residentnumber",
)
_CARD_HINTS = ("카드번호", "card_no", "card_number", "credit_card")
# 띄어쓰기를 빼고 견주어도 다른 제목과 섞이지 않는 말. `생일`처럼 짧은 말은 `학생 일정`에도 있고
# `주민번호`는 `입주민 번호`에도 있어, 제목 전체가 그 말일 때만 같다고 본다.
_LONG_TITLES = frozenset(
    {
        "생년월일",
        "출생연월일",
        "출생일자",
        "계좌번호",
        "카드번호",
        "주민등록번호",
        "메일주소",
    }
)
# 여권번호·운전면허번호·개인통관고유부호를 적는 제목. 띄어쓰기와 밑줄을 빼고 견준다.
_IDENTITY_NUMBER_TITLES = (
    "여권번호",
    "운전면허번호",
    "통관고유부호",
    "개인통관번호",
    "passportno",
    "passportnum",
    "passportnumber",
    "driverlicenseno",
    "driverlicensenumber",
    "driverslicenseno",
    "driverslicensenumber",
)
# `여권`·`면허번호`처럼 짧은 제목은 값의 모양까지 맞아야 한다.
_IDENTITY_NUMBER_SHAPES = (
    (("여권", "passport"), re.compile(r"[A-Z]{1,2}\d{7,8}|[A-Z]\d{3}[A-Z]\d{4}")),
    (
        ("면허", "license", "licence"),
        re.compile(r"(?:\d{2}|[가-힣]{2})[- ]?\d{2}[- ]?\d{6}[- ]?\d{2}"),
    ),
    (("통관", "customs"), re.compile(r"P\d{12}")),
)

_LEVEL_BY_TYPE: dict[SensitiveType, SensitivityLevel] = {
    SensitiveType.RESIDENT_REGISTRATION_NUMBER: SensitivityLevel.L3,
    SensitiveType.FOREIGNER_REGISTRATION_NUMBER: SensitivityLevel.L3,
    SensitiveType.IDENTITY_NUMBER: SensitivityLevel.L3,
    SensitiveType.CARD_NUMBER: SensitivityLevel.L3,
    SensitiveType.BANK_ACCOUNT: SensitivityLevel.L2,
    SensitiveType.PHONE_NUMBER: SensitivityLevel.L2,
    SensitiveType.EMAIL: SensitivityLevel.L2,
    SensitiveType.NAME: SensitivityLevel.L2,
    SensitiveType.DATE_OF_BIRTH: SensitivityLevel.L2,
    SensitiveType.ADDRESS: SensitivityLevel.L2,
    SensitiveType.BUSINESS_REGISTRATION_NUMBER: SensitivityLevel.L1,
    SensitiveType.IP_ADDRESS: SensitivityLevel.L2,
}

_LEVEL_RANK = {
    SensitivityLevel.L0: 0,
    SensitivityLevel.L1: 1,
    SensitivityLevel.L2: 2,
    SensitivityLevel.L3: 3,
}

_MASKING_POLICY: dict[SensitiveType, str] = {
    SensitiveType.RESIDENT_REGISTRATION_NUMBER: (
        "법정 고유식별정보(L3): 저장 암호화 필수, 조회 시 뒤 7자리 마스킹 및 별도 테이블 격리"
    ),
    SensitiveType.FOREIGNER_REGISTRATION_NUMBER: (
        "법정 고유식별정보(L3): 저장 암호화 필수, 조회 시 뒤 7자리 마스킹 및 접근 통제"
    ),
    SensitiveType.IDENTITY_NUMBER: (
        "여권·면허 등 신분 번호(L3): 저장 암호화 필수, 조회 시 가운데 글자 마스킹 및 접근 통제"
    ),
    SensitiveType.CARD_NUMBER: (
        "결제 민감정보(L3): 토큰화 또는 암호화 저장, 중간 8자리 마스킹(PCI-DSS)"
    ),
    SensitiveType.BANK_ACCOUNT: (
        "금융 식별정보(L2): 저장 암호화 및 중간 자릿수 마스킹(앞/뒤 일부만 노출)"
    ),
    SensitiveType.PHONE_NUMBER: "연락처(L2): 가운데 4자리 마스킹(예: 010-****-5678)",
    SensitiveType.EMAIL: "이메일(L2): 로컬부 일부 마스킹(예: ab***@domain) 또는 해시화",
    SensitiveType.NAME: "성명(L2): 가운데 글자 마스킹(예: 홍*동) 및 PII 권한 분리",
    SensitiveType.DATE_OF_BIRTH: "생년월일(L2): 분석 용도 시 출생연도·연령대 일반화 권고",
    SensitiveType.ADDRESS: "주소(L2): 상세주소 분리 및 분석 용도 시 시/군/구 단위 일반화",
    SensitiveType.BUSINESS_REGISTRATION_NUMBER: (
        "사업자 식별정보(L1): 외부 공유 시 마스킹 여부 정책 확인"
    ),
    SensitiveType.IP_ADDRESS: (
        "접속 IP(L2): IPv4는 마지막 숫자, IPv6은 앞의 세 묶음 뒤를 마스킹(예: 192.0.2.***)"
    ),
}


def masking_recommendation(stype: SensitiveType) -> str:
    """민감 유형별 권장 마스킹·격리 정책 안내 문자열을 반환한다."""
    return _MASKING_POLICY.get(stype, "접근 통제 및 마스킹 정책 검토")


def _valid_rrn_checksum(raw: str) -> bool:
    digits = [int(ch) for ch in raw if ch.isdigit()]
    if len(digits) != 13:
        return False
    weights = (2, 3, 4, 5, 6, 7, 8, 9, 2, 3, 4, 5)
    total = sum(d * w for d, w in zip(digits[:12], weights, strict=True))
    check = (11 - (total % 11)) % 10
    return check == digits[12]


def _valid_brn_checksum(raw: str) -> bool:
    digits = [int(ch) for ch in raw if ch.isdigit()]
    if len(digits) != 10:
        return False
    weights = (1, 3, 7, 1, 3, 7, 1, 3, 5)
    total = sum(d * w for d, w in zip(digits[:9], weights, strict=True))
    total += (digits[8] * 5) // 10
    check = (10 - (total % 10)) % 10
    return check == digits[9]


def _valid_luhn(raw: str) -> bool:
    digits = [int(ch) for ch in raw if ch.isdigit()]
    if not (13 <= len(digits) <= 19):
        return False
    total = 0
    parity = len(digits) % 2
    for idx, d in enumerate(digits):
        val = d
        if idx % 2 == parity:
            val *= 2
            if val > 9:
                val -= 9
        total += val
    return total % 10 == 0


def _contains_hint(col_name: str, hints: tuple[str, ...]) -> bool:
    low = col_name.strip().lower()
    compact = low.replace(" ", "_")
    return any(h in low or h in compact for h in hints)


def _titled(col_name: str, hints: tuple[str, ...]) -> bool:
    """제목에 힌트가 있는지, `생년 월일`·`계 좌`·`D.O.B`처럼 띄거나 나누어 적은 것까지 본다."""
    if _contains_hint(col_name, hints):
        return True
    joined = _TITLE_SEPARATOR_RE.sub("", col_name.lower())
    return any(
        joined == _TITLE_SEPARATOR_RE.sub("", hint) or (hint in _LONG_TITLES and hint in joined)
        for hint in hints
    )


def _strip_required_field_mark(value: str) -> str:
    """Remove a trailing required-field marker and its surrounding decoration characters."""
    end = len(value)
    while end and (value[end - 1].isspace() or value[end - 1] in _REQUIRED_FIELD_DECORATIONS):
        end -= 1

    for keyword_length in (2, 8, 9):
        start = end - keyword_length
        if start >= 0 and _REQUIRED_FIELD_KEYWORD_RE.fullmatch(value[start:end]) is not None:
            end = start
            while end and (
                value[end - 1].isspace() or value[end - 1] in _REQUIRED_FIELD_DECORATIONS
            ):
                end -= 1
            break

    return value[:end]


def _title_words(tokenized_name: str) -> tuple[list[str], str]:
    """제목의 낱말들과, 그 낱말을 이어 붙인 제목. 입력 조건 표시와 끝 번호는 뺀다."""
    title = _strip_required_field_mark(tokenized_name.lower())
    words = [word for word in _TITLE_SEPARATOR_RE.split(title) if word]
    # `참석자1`·`attendee_2`처럼 같은 열이 여러 개일 때 붙는 번호
    while words and words[-1].isdecimal():
        words.pop()
    return words, "".join(words).rstrip("0123456789")


def _ends_with_person_role(tokenized_name: str) -> bool:
    """제목이 `구매자`·`받는 사람`·`buyer_name`처럼 사람을 가리키는 말로 끝나는지 본다."""
    words, joined = _title_words(tokenized_name)
    if joined in _SPACED_NAME_TITLES or joined.endswith(_PERSON_ROLE_TITLES):
        return True
    if words and words[-1] == "name":
        words.pop()
    return bool(words) and words[-1].removesuffix("name") in _PERSON_ROLE_TOKENS


def _is_person_name_column(col_name: str, tokenized_name: str) -> bool:
    if _ends_with_person_role(tokenized_name):
        return True
    low = col_name.strip().lower()
    if any(ex in low for ex in _ENTITY_NAME_EXCLUSIONS):
        return False
    if low in {"name", "성명", "이름"}:
        return True
    if not _contains_hint(low, _PERSON_NAME_HINTS):
        return False
    # `신청자구분`·`담당자부서`·`보호자동의여부`처럼 사람 힌트가 들어간
    # 부가 정보 열은 성명이 아니다. `성명_필수` 같은 입력 조건 표시는 먼저 뗀다.
    if _strip_required_field_mark(low).endswith(_PERSON_NAME_NON_NAME_SUFFIXES):
        return False
    return not name_matches(tokenized_name, _PERSON_NAME_NON_NAME_TOKENS)


def _unquoted(title: str) -> str:
    """작은따옴표로 묶은 CSV의 `'Name'`처럼 제목에 남은 바깥 따옴표를 뗀다."""
    return title.strip().strip("'\"").strip()


def is_personal_title(title: str) -> bool:
    """제목만 보고 이름, 생년월일, 연락처, 주소 같은 개인정보 열로 볼 수 있는가."""
    title = _unquoted(title)
    tokenized = _CAMEL_WORD_BOUNDARY_RE.sub("_", title)
    return (
        _is_person_name_column(title, tokenized)
        or names_personal_data(title)
        or _titled(title, _ADDRESS_HINTS)
    )


def _identity_number_share(tokenized_name: str, samples: Sequence[str]) -> float:
    """여권번호·운전면허번호·개인통관고유부호 열이면 그렇게 보이는 값의 비율, 아니면 0."""
    _, title = _title_words(tokenized_name)
    share = 0.0
    for hints, shape in _IDENTITY_NUMBER_SHAPES:
        if samples and any(hint in title for hint in hints):
            hits = sum(shape.fullmatch(value.upper()) is not None for value in samples)
            share = max(share, hits / len(samples))
    if title.endswith(_IDENTITY_NUMBER_TITLES):
        return max(share, 0.80)
    return share if share >= VALUE_MATCH_THRESHOLD else 0.0


def _type_by_values(
    tokenized_name: str, samples: Sequence[str]
) -> tuple[SensitiveType, float] | None:
    """제목만으로는 알 수 없는 열에 사람 이름이나 주소가 들었는지 값을 보고 판정한다."""
    words, title = _title_words(tokenized_name)
    people = title.removesuffix("명").endswith(_PEOPLE_TITLES) or (
        bool(words) and words[-1] in _PEOPLE_TOKENS
    )
    if people or not any(word in title for word in _ENTITY_NAME_EXCLUSIONS):
        share = name_share(samples, about_people=people)
        if share:
            return SensitiveType.NAME, share
    share = address_share(samples, about_places=title.endswith(_PLACE_TITLES))
    return (SensitiveType.ADDRESS, share) if share else None


def _ip_address_share(col_name: str, samples: Sequence[str]) -> float:
    """IP 주소인 값의 비율. 제목이 버전이나 조항 번호라고 알려 주면 주소로 보지 않는다."""
    title = _CAMEL_WORD_BOUNDARY_RE.sub("_", col_name)
    if name_matches(title, _DOTTED_NUMBER_HINTS) and not name_matches(
        title, _NETWORK_ADDRESS_HINTS
    ):
        return 0.0
    return sum(map(is_ip_address, samples)) / len(samples)


def _fetch_column_sample(ctx: AnalysisContext, column_id: str) -> list[str]:
    qcol = quote_identifier(column_id)
    rows = ctx.connection.execute(
        f"SELECT {qcol} FROM {RAW_TABLE} "
        f"WHERE regexp_matches(CAST({qcol} AS VARCHAR), ?) "
        f"LIMIT {SAMPLE_LIMIT}",
        [_FILLED_SQL_PATTERN],
    ).fetchall()
    # 칸 안에서 줄을 바꿔 적은 카드 번호·주소도 한 줄로 적은 것과 같게 본다.
    lines = [_on_one_line(str(r[0])) for r in rows if r[0] is not None]
    # `-`나 `없음`이 많은 짧은 표에서 전화번호나 주민등록번호의 비율이 낮아 보이지 않게 한다.
    return list(filter(is_filled, lines))


def _on_one_line(value: str) -> str:
    """줄마다 앞뒤 공백을 떼고 빈칸 하나로 잇는다."""
    return " ".join(line.strip() for line in value.strip().splitlines())


def _classify_column(
    col_name: str,
    t_assign: TypeAssignment | None,
    samples: Sequence[str],
) -> tuple[SensitivityAssignment | None, list[str]]:
    """단일 컬럼의 민감 유형·등급·체크섬 결과를 판정한다(원본 값 비포함)."""
    detected: list[SensitiveType] = []
    detectors: list[str] = []
    notes: list[str] = []
    checksum_ok = False
    best_rate = 0.0
    best_conf = 0.0

    sem = t_assign.semantic_type if t_assign is not None else None
    phys = t_assign.physical_type if t_assign is not None else None
    n = len(samples)

    def _add(
        stype: SensitiveType,
        detector: str,
        conf: float,
        rate: float,
        *,
        validated: bool = False,
    ) -> None:
        nonlocal checksum_ok, best_rate, best_conf
        if stype not in detected:
            detected.append(stype)
        if detector not in detectors:
            detectors.append(detector)
        checksum_ok = checksum_ok or validated
        best_rate = max(best_rate, rate)
        best_conf = max(best_conf, conf)

    # 1. 값 패턴 + 체크섬 검증
    if n > 0:
        rrn_hits = [s for s in samples if _RRN_RE.fullmatch(s) or _RRN_MASKED_RE.fullmatch(s)]
        if len(rrn_hits) / n >= VALUE_MATCH_THRESHOLD:
            unmasked = [s for s in rrn_hits if "*" not in s]
            valid_chk = bool(unmasked) and (
                sum(1 for s in unmasked if _valid_rrn_checksum(s)) / len(unmasked) >= 0.5
            )
            _add(
                SensitiveType.RESIDENT_REGISTRATION_NUMBER,
                "pattern+checksum" if valid_chk else "pattern",
                0.98 if valid_chk else 0.90,
                len(rrn_hits) / n,
                validated=valid_chk,
            )

        frn_hits = sum(1 for s in samples if _FRN_RE.fullmatch(s))
        if frn_hits / n >= VALUE_MATCH_THRESHOLD:
            _add(
                SensitiveType.FOREIGNER_REGISTRATION_NUMBER,
                "pattern",
                0.92,
                frn_hits / n,
            )

        brn_hits = [s for s in samples if _BRN_RE.fullmatch(s)]
        if len(brn_hits) / n >= VALUE_MATCH_THRESHOLD:
            valid_brn = sum(1 for s in brn_hits if _valid_brn_checksum(s)) / len(brn_hits) >= 0.5
            _add(
                SensitiveType.BUSINESS_REGISTRATION_NUMBER,
                "pattern+checksum" if valid_brn else "pattern",
                0.95 if valid_brn else 0.85,
                len(brn_hits) / n,
                validated=valid_brn,
            )

        card_hits = [
            s
            for s in samples
            if _CARD_SHAPE_RE.fullmatch(s)
            and ("-" in s or " " in s or _titled(col_name, _CARD_HINTS))
        ]
        if len(card_hits) / n >= VALUE_MATCH_THRESHOLD:
            luhn_valid = sum(1 for s in card_hits if _valid_luhn(s))
            if luhn_valid / len(card_hits) >= 0.5:
                _add(
                    SensitiveType.CARD_NUMBER,
                    "pattern+luhn",
                    0.97,
                    len(card_hits) / n,
                    validated=True,
                )
            elif _titled(col_name, _CARD_HINTS):
                failed = len(card_hits) - luhn_valid
                notes.append(f"`{col_name}`: 카드번호 형식이나 Luhn 검증 실패 {failed}건 포함")
                _add(SensitiveType.CARD_NUMBER, "name_hint+pattern", 0.80, len(card_hits) / n)

        phone_hits = sum(
            1 for s in samples if _PHONE_KR_RE.fullmatch(s) or _PHONE_INTL_RE.fullmatch(s)
        )
        if phone_hits / n >= VALUE_MATCH_THRESHOLD:
            _add(SensitiveType.PHONE_NUMBER, "pattern", 0.95, phone_hits / n)

        email_hits = sum(1 for s in samples if _EMAIL_RE.fullmatch(s))
        if email_hits / n >= VALUE_MATCH_THRESHOLD:
            _add(SensitiveType.EMAIL, "pattern", 0.97, email_hits / n)

        ip_share = _ip_address_share(col_name, samples)
        if ip_share >= VALUE_MATCH_THRESHOLD:
            _add(SensitiveType.IP_ADDRESS, "pattern", 0.92, ip_share)

        if _titled(col_name, _BANK_ACCOUNT_HINTS):
            acct_hits = sum(1 for s in samples if _BANK_ACCT_VALUE_RE.fullmatch(s))
            rate = max(acct_hits / n, 0.85 if _titled(col_name, _BANK_ACCOUNT_HINTS) else 0.0)
            _add(SensitiveType.BANK_ACCOUNT, "name_hint+pattern", 0.90, min(1.0, rate))

    # 2. S3 의미 타입 연동
    if sem is SemanticType.RESIDENT_REGISTRATION_NUMBER:
        _add(
            SensitiveType.RESIDENT_REGISTRATION_NUMBER, "semantic_type", 0.96, max(best_rate, 0.95)
        )
    elif sem is SemanticType.BUSINESS_REGISTRATION_NUMBER:
        _add(
            SensitiveType.BUSINESS_REGISTRATION_NUMBER, "semantic_type", 0.92, max(best_rate, 0.95)
        )
    elif sem is SemanticType.PHONE:
        _add(SensitiveType.PHONE_NUMBER, "semantic_type", 0.95, max(best_rate, 0.95))
    elif sem is SemanticType.EMAIL:
        _add(SensitiveType.EMAIL, "semantic_type", 0.96, max(best_rate, 0.95))
    elif sem is SemanticType.ADDRESS:
        _add(SensitiveType.ADDRESS, "semantic_type", 0.88, max(best_rate, 0.85))

    # 3. 결정론적 컬럼명 힌트 (패턴만으로 잡기 어려운 성명·생년월일·주소·계좌 등)
    tokenized_name = _CAMEL_WORD_BOUNDARY_RE.sub("_", col_name)
    email_hint = _titled(col_name, _EMAIL_HINTS)
    rrn_hint = _titled(col_name, _RRN_HINTS) or name_matches(tokenized_name, _RRN_TOKENS)
    card_hint = _titled(col_name, _CARD_HINTS)
    bank_hint = _titled(col_name, _BANK_ACCOUNT_HINTS)
    phone_hint = _titled(col_name, _PHONE_HINTS)
    dob_hint = _titled(col_name, _DOB_HINTS)
    address_hint = _titled(col_name, _ADDRESS_HINTS) and not email_hint
    identity_share = _identity_number_share(tokenized_name, samples)
    if rrn_hint:
        _add(SensitiveType.RESIDENT_REGISTRATION_NUMBER, "name_hint", 0.92, max(best_rate, 0.80))
    if identity_share:
        _add(SensitiveType.IDENTITY_NUMBER, "name_hint", 0.90, identity_share)
    if card_hint:
        _add(SensitiveType.CARD_NUMBER, "name_hint", 0.88, max(best_rate, 0.80))
    if bank_hint:
        _add(SensitiveType.BANK_ACCOUNT, "name_hint", 0.86, max(best_rate, 0.80))
    if phone_hint:
        _add(SensitiveType.PHONE_NUMBER, "name_hint", 0.88, max(best_rate, 0.80))
    if email_hint:
        _add(SensitiveType.EMAIL, "name_hint", 0.88, max(best_rate, 0.80))
    if dob_hint:
        _add(SensitiveType.DATE_OF_BIRTH, "name_hint", 0.90, max(best_rate, 0.85))
    if (
        address_hint
        and not name_matches(col_name, _NETWORK_ADDRESS_HINTS)
        and not name_matches(tokenized_name, _NETWORK_ADDRESS_HINTS)
    ):
        _add(SensitiveType.ADDRESS, "name_hint", 0.85, max(best_rate, 0.80))
    # `담당자연락처`·`신청자생년월일`처럼 다른 개인정보 유형 힌트가 있으면
    # 그 유형의 열이지 성명이 아니다.
    has_other_type_hint = any(
        (
            rrn_hint,
            card_hint,
            bank_hint,
            phone_hint,
            email_hint,
            dob_hint,
            address_hint,
            identity_share,
        )
    )
    if (
        not has_other_type_hint
        and _is_person_name_column(col_name, tokenized_name)
        and phys in {None, PhysicalType.STRING}
    ):
        _add(SensitiveType.NAME, "name_hint", 0.86, max(best_rate, 0.80))

    # 4. 제목으로도 값의 형식으로도 알 수 없던 열은 값이 사람 이름이나 주소로 보이는지 살핀다.
    if not detected and phys in {None, PhysicalType.STRING}:
        found = _type_by_values(tokenized_name, samples)
        if found is not None:
            _add(found[0], "value_shape", 0.75, found[1])

    if not detected:
        return None, notes

    top_level = max(
        (_LEVEL_BY_TYPE.get(st, SensitivityLevel.L1) for st in detected),
        key=lambda lv: _LEVEL_RANK[lv],
    )
    return (
        SensitivityAssignment(
            column=col_name,
            types=detected,
            level=top_level,
            detector="+".join(detectors),
            confidence=round(min(1.0, best_conf), 3),
            checksum_validated=checksum_ok,
            matched_rate=round(min(1.0, best_rate), 4),
        ),
        notes,
    )


def _upper_titles(slot: AnalysisContext | None, index: int) -> Sequence[str]:
    """열 이름으로 쓰지 않은 윗줄 제목. `생년월일` 아래에 `BRDT`나 단위를 적은 표에서 쓴다."""
    if slot is None or index >= len(slot.spec.upper_titles):
        return ()
    return slot.spec.upper_titles[index]


def _detect_columns(
    columns: Sequence[SourceColumn],
    types: Sequence[TypeAssignment],
    slot: AnalysisContext | None,
) -> SensitivityMap:
    type_by_col = {t.column: t for t in types}
    col_id_by_position = {c.position: c.column_id for c in slot.columns} if slot is not None else {}
    assignments: list[SensitivityAssignment] = []
    notes: list[str] = []

    for col in columns:
        samples: list[str] = []
        if slot is not None:
            col_id = col_id_by_position.get(col.index)
            if col_id is not None:
                samples = _fetch_column_sample(slot, col_id)
        col_notes: list[str] = []
        for title in (col.name, *_upper_titles(slot, col.index)):
            assignment, col_notes = _classify_column(
                _unquoted(title), type_by_col.get(col.name), samples
            )
            if assignment is not None:
                assignments.append(assignment.model_copy(update={"column": col.name}))
                break
        notes.extend(col_notes)

    return SensitivityMap(assignments=assignments, notes=notes)


def detect_titled_column(
    title: str, samples: Sequence[str], *, is_text: bool = True
) -> SensitivityAssignment | None:
    """열 제목을 다른 말로 풀어 읽었을 때 개인정보 열인지 같은 규칙으로 본다.

    `CUST_NM`처럼 줄여 적어 규칙이 알아보지 못한 열을 `고객 이름`으로 읽은 뒤에 쓴다.
    """
    found, _ = _classify_column(title, None, samples)
    if found is None or (not is_text and found.types == [SensitiveType.NAME]):
        return None
    return found


def detect_table_sensitivity(
    bundle: TableProfileBundle,
    slot: AnalysisContext | None = None,
) -> SensitivityMap:
    """단일 테이블 번들(+선택 DuckDB 슬롯)에서 PII·민감 컬럼을 결정론적으로 탐지한다."""
    return _detect_columns(bundle.ingest.columns, bundle.types, slot)


def run(ctx: AnalysisContext) -> SensitivityMap:
    """단일 테이블 파이프라인 S7 단계 실행."""
    ingest_obj = ctx.stage_artifacts.get("s00_ingest")
    types_obj = ctx.stage_artifacts.get("s03_types")
    types = (
        [item for item in types_obj if isinstance(item, TypeAssignment)]
        if isinstance(types_obj, list)
        else []
    )

    if isinstance(ingest_obj, IngestManifest):
        columns = ingest_obj.columns
    else:
        names = deduplicate_source_names([c.original_name for c in ctx.columns])
        columns = [SourceColumn(name=name, index=i) for i, name in enumerate(names)]

    return _detect_columns(columns, types, ctx)


__all__ = [
    "detect_table_sensitivity",
    "detect_titled_column",
    "masking_recommendation",
    "run",
]
