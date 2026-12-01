"""사용자에게 보이는 스키마 식별자 이름의 검증 규칙(단일 정의).

사용자·LLM이 정하는 테이블·컬럼 이름은 유니코드 문자(한글 포함)를 허용하되,
첫 글자는 문자, 나머지는 문자·숫자·밑줄만 쓸 수 있고 UTF-8 인코딩 길이가
63바이트(PostgreSQL NAMEDATALEN) 이하여야 한다. 내부 식별자(`_etl_…`, 샘플
테이블 `t0…`, 값 정규화 뷰)는 기존 ASCII 전용 규칙을 그대로 쓴다. 이름 생성
로직은 이 모듈의 대상이 아니며 검증만 담당한다.
"""

from __future__ import annotations

import re
from typing import Annotated

from pydantic import AfterValidator

# 사람이 읽는 식별자: 유니코드 문자로 시작, 문자·숫자·밑줄 연속.
NAME_PATTERN = r"^[\p{L}][\p{L}\p{Nd}_]*$"

# `re`는 `\p{…}`를 모르므로 같은 규칙의 파이썬 정규식을 따로 둔다. `validate_name`은
# 이 정규식 대신 문자별 판정(`isalpha`·`isdecimal`)을 쓴다 — `\w`는 `²` 같은
# 십진수 아닌 숫자까지 통과해 `\p{Nd}`와 다르기 때문이다(테스트로 확인).
NAME_RE = re.compile(r"^[^\W\d_][\w]*$")

# 내부 식별자: ASCII 소문자로 시작, ASCII 소문자·숫자·밑줄 연속.
INTERNAL_NAME_PATTERN = r"^[a-z][a-z0-9_]*$"
INTERNAL_NAME_RE = re.compile(INTERNAL_NAME_PATTERN)

# JSON Schema의 `pattern`은 JSON Schema 정규식(Re2 계열)이라 `\p{…}`를 쓸 수 있다.
# Pydantic은 `pattern`을 그대로 내보내므로 `NAME_PATTERN`을 쓴다.
NAME_MAX_BYTES = 63


def _matches_name_pattern(value: str) -> bool:
    """`NAME_PATTERN`(`^[\\p{L}][\\p{L}\\p{Nd}_]*$`)과 같은 판정.

    `\\w`는 `²` 같은 십진수가 아닌 숫자까지 통과하므로 쓰지 않고, 첫 글자는
    `isalpha()`, 나머지는 `isalpha()`·`isdecimal()`·`_`만 인정한다.
    """
    if not value or not value[0].isalpha():
        return False
    return all(ch == "_" or ch.isalpha() or ch.isdecimal() for ch in value[1:])


def validate_name(value: str) -> str:
    """사용자에게 보이는 식별자 이름을 검증한다.

    첫 글자는 유니코드 문자, 이후는 문자·숫자·밑줄, UTF-8 길이 63바이트 이하.
    """
    if not _matches_name_pattern(value):
        raise ValueError("이름은 문자로 시작해야 하고 문자·숫자·밑줄만 쓸 수 있습니다")
    encoded = value.encode("utf-8")
    if len(encoded) > NAME_MAX_BYTES:
        raise ValueError(
            f"이름의 UTF-8 길이는 {NAME_MAX_BYTES}바이트 이하여야 합니다(현재 {len(encoded)}바이트)"
        )
    return value


def is_valid_name(value: str) -> bool:
    """`validate_name`의 예외 없는 판정."""
    try:
        validate_name(value)
    except ValueError:
        return False
    return True


def is_valid_internal_name(value: str) -> bool:
    """내부 식별자(ASCII 소문자·숫자·밑줄) 여부."""
    return INTERNAL_NAME_RE.fullmatch(value) is not None


UserName = Annotated[str, AfterValidator(validate_name)]


__all__ = [
    "INTERNAL_NAME_PATTERN",
    "INTERNAL_NAME_RE",
    "NAME_MAX_BYTES",
    "NAME_PATTERN",
    "NAME_RE",
    "UserName",
    "is_valid_internal_name",
    "is_valid_name",
    "validate_name",
]
