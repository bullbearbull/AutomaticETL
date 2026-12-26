"""앞서 만든 표에서 다른 열의 글을 떼어 채운 열을, 이어서 저장할 때도 채울 계획을 세운다.

글의 어느 자리를 뗄지는 파일마다 값의 모양을 보고 정한다. 이어서 저장할 파일은 행이 적거나 모양이
조금 달라 다른 자리가 나올 수 있으므로, 앞서 열 사전에 적어 둔 규칙으로 같은 자리를 뗀다.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field

from autoetl.contracts import PhysicalType, TableLoadStrategy, TargetColumn
from autoetl.core.split_rules import SplitRule, is_split_rule, read_rule
from autoetl.core.stored_tables import StoredPiece, StoredTable

# 조각을 비워 둔 까닭: 앞서 떼어 낸 모양과 다른 글, 이어진 표에 없는 값.
UNMATCHED = "unmatched"
UNLINKED = "unlinked"

# 날짜, 연도, 월처럼 글자 수가 정해진 조각의 이름.
_SET_LENGTH_RE = re.compile(r"_(?:date|year|month)(?:_\d+)?$", re.ASCII)


@dataclass(frozen=True)
class PieceLink:
    """떼어 낸 조각이 가리키는 다른 표의 열."""

    # `표(열)` 모양의 이름.
    target: str
    kind: PhysicalType


@dataclass(frozen=True)
class FollowedPieces:
    """앞서 한 열의 글에서 떼어 둔 열들을 이번 파일로 채울 계획."""

    columns: list[tuple[TargetColumn, SplitRule]] = field(default_factory=list)
    # 이번 파일에서 찾은 조각 가운데, 이미 있는 열에 담으므로 새 열로 더하지 않을 것의 규칙.
    covered: frozenset[str] = frozenset()
    # 새로 떼는 열에 쓸 수 없는 이름.
    reserved: frozenset[str] = frozenset()


def follow_pieces(
    stored: StoredTable | None,
    source: str,
    origin: str,
    found: Mapping[str, PieceLink | None],
    *,
    guarded: bool,
    taken: Collection[str],
) -> FollowedPieces:
    """앞서 만든 표에서 `source` 열의 글을 떼어 채운 열을 이번 파일로도 채운다.

    `origin`은 그 글이 든 이번 파일의 열이고, `found`는 이번 파일의 값에서 찾은 조각의 규칙과
    연결이다. `guarded`이면 글을 가려서 저장하므로 다른 표와 잇는 조각만 채운다. `taken`은 이번
    파일의 열이 이미 쓰는 이름이다.
    """
    recorded = stored.pieces.items() if stored is not None else ()
    pieces = {name: piece for name, piece in recorded if piece.source == source}
    if stored is None or not pieces:
        return FollowedPieces()
    columns: list[tuple[TargetColumn, SplitRule]] = []
    used: set[str] = set()
    for name, piece in pieces.items():
        rule, link = _choose_rule(piece, pieces.values(), found, name)
        hashed = name in stored.key_hashes
        if rule is None or name in taken or (guarded and link is None and not hashed):
            continue
        columns.append((_piece_column(stored, name, origin, link), rule))
        used.add(rule.text)
    return FollowedPieces(
        columns=columns,
        covered=frozenset(
            text
            for text, link in found.items()
            if text in used or not _is_new(text, link, pieces.values())
        ),
        reserved=frozenset(stored.types),
    )


def _choose_rule(
    piece: StoredPiece,
    siblings: Collection[StoredPiece],
    found: Mapping[str, PieceLink | None],
    name: str,
) -> tuple[SplitRule | None, PieceLink | None]:
    """조각을 뗄 규칙과, 이번 파일에서도 확인한 연결을 고른다."""
    recorded = read_rule(piece.rule)
    keep_length = _SET_LENGTH_RE.search(name) is not None
    wide = recorded.widened(keep_length=keep_length) if recorded is not None else None
    same_target = [
        (rule, link)
        for text, link in found.items()
        if link is not None and link.target == piece.link and (rule := read_rule(text)) is not None
    ]
    for rule, link in same_target:
        if wide is not None and rule.place == wide.place:
            # 넓힐 수 없는 규칙은 이번 파일에서 같은 자리로 확인한 규칙을 쓴다.
            return (rule if wide is recorded else wide), link
    # 글의 모양이 바뀌었어도 그 표를 가리키는 조각이 하나씩뿐이면 같은 조각이다.
    if len(same_target) == 1 and sum(other.link == piece.link for other in siblings) == 1:
        return same_target[0]
    return wide, None


def _piece_column(
    stored: StoredTable, name: str, origin: str, link: PieceLink | None
) -> TargetColumn:
    key_hash = stored.key_hashes.get(name)
    if link is not None:
        kind = link.kind
    elif name in stored.column_types:
        kind = stored.column_types[name].kind
    else:
        kind = PhysicalType.STRING
    return TargetColumn(
        name=name,
        physical_type=kind,
        source_columns=[origin],
        nullable=True,
        foreign_key=link.target if link is not None else None,
        key_hash_source_type=key_hash[0] if key_hash is not None else None,
        key_hash_currency=key_hash is not None and key_hash[1],
        description=f"`{origin}`에서 앞서 적어 둔 규칙으로 떼어 낸 열",
    )


def _is_new(text: str, link: PieceLink | None, pieces: Collection[StoredPiece]) -> bool:
    """이번 파일에서 찾은 조각을 새 열로 더할지 본다.

    같은 칸의 조각은 이미 있는 열에 담는다. 아직 떼지 않은 칸이거나 아직 잇지 않은 표를 가리키는
    조각만 더한다.
    """
    if link is not None and all(piece.link != link.target for piece in pieces):
        return True
    place = _place(text)
    others = [_place(piece.rule) for piece in pieces]
    return place is not None and all(
        other is not None and other[0] == place[0] and other[1] != place[1] for other in others
    )


def _place(text: str) -> tuple[str, int, int] | None:
    rule = read_rule(text)
    return rule.place if rule is not None else None


def filled_pieces(stored: StoredTable | None, plan: TableLoadStrategy) -> dict[str, StoredPiece]:
    """앞서 떼어 둔 열 가운데 이번 파일로도 떼어 채우는 것을 찾는다."""
    pieces = stored.pieces if stored is not None else {}
    return {
        mapping.target_column: pieces[mapping.target_column]
        for mapping in plan.column_mappings
        if mapping.target_column in pieces and is_split_rule(mapping.transform)
    }


def with_recorded_types(stored: StoredTable | None, plan: TableLoadStrategy) -> TableLoadStrategy:
    """떼어 둔 열의 형식을 처음 저장할 때 적어 둔 것으로 바꾼 계획을 만든다.

    이어진 표의 파일이 함께 있으면 조각도 그 표의 형식을 따르고, 없으면 원본 글의 형식을 따른다.
    구조가 바뀌었는지 견줄 때 이 차이를 빼려고 쓴다.
    """
    pieces = filled_pieces(stored, plan)
    mappings = [
        mapping.model_copy(update={"type_cast": pieces[mapping.target_column].label})
        if mapping.target_column in pieces
        else mapping
        for mapping in plan.column_mappings
    ]
    return plan.model_copy(update={"column_mappings": mappings})


def blank_notices(
    table: str,
    pieces: Mapping[str, StoredPiece],
    parents: Mapping[str, str],
    counts: Mapping[tuple[str, str], int],
) -> list[str]:
    """비워 둔 조각을 `{(열, 까닭): 수}`로 받아 사용자에게 알릴 문장을 만든다.

    `parents`는 열마다 가리키는 표의 이름이다.
    """
    notices: list[str] = []
    for (column, reason), count in counts.items():
        purpose, found = "둔", "앞서 떼어 낸 것과 모양이 다른 값"
        if reason == UNLINKED:
            parent = f"`{parents[column]}` 표"
            purpose, found = f"{parent}와 이은", f"{parent}에 없는 값"
        notices.append(
            f"`{table}` 표에서 `{column}` 열은 `{pieces[column].source}` 값의 일부를 떼어 "
            f"{purpose} 열인데 {found}이 {count:,}개 있어, 그 값이 든 새 행과 바뀐 행에서는 "
            "비워 두었습니다."
        )
    return notices
