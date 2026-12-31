"""이은 표의 열을 모든 파일에서 똑같이 가린다.

한 파일에서라도 가린 열은 이은 표 전체에서 가린다. 폴더에 있는 파일은 다시 읽어 제대로
가리지만, 지운 파일처럼 다시 읽을 수 없는 것도 있어 이미 넣은 값부터 먼저 가린다.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping

from autoetl.contracts import MaskingPolicy
from autoetl.core.db_loader import mask_value
from autoetl.folder.state import column_key

_STRENGTH = {"": 0, "none": 0, "mask": 1, "hash": 2}


def by_key(masking: Mapping[str, str]) -> dict[str, str]:
    """원본 열 제목 대신 `column_key`로 찾는 가리는 방법."""
    return {column_key(column): policy for column, policy in masking.items()}


def strongest(policies: Iterable[Mapping[str, str]]) -> dict[str, str]:
    """열마다 가장 세게 가리는 방법."""
    found: dict[str, str] = {}
    for masking in policies:
        found.update(stronger(found, masking))
    return found


def stronger(masking: Mapping[str, str], wanted: Mapping[str, str]) -> dict[str, str]:
    """``wanted`` 가운데 ``masking``보다 세게 가리는 열만 고른다."""
    return {
        name: policy
        for name, policy in wanted.items()
        if _STRENGTH[policy] > _STRENGTH[masking.get(name, "")]
    }


Cell = str | int | float | None


def hide_value(value: Cell, policy: str, key: bytes | None) -> Cell:
    """이미 넣은 값 하나를 가린다. 빈 값은 그대로 둔다."""
    if value is None or value == "":
        return value
    return mask_value(str(value), None, MaskingPolicy(policy), hash_key=key)


def hide_row(raw: str, policies: Mapping[str, str], key: bytes | None) -> str:
    """담지 못해 따로 적어 둔 행(JSON)에서 같은 열을 가린다."""
    row = json.loads(raw)
    hidden = {
        name: hide_value(value, policies[column_key(name)], key)
        if column_key(name) in policies
        else value
        for name, value in row.items()
    }
    return json.dumps(hidden, ensure_ascii=False)


__all__ = ["by_key", "hide_row", "hide_value", "stronger", "strongest"]
