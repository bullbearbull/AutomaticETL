"""이어서 저장할 때 새 파일의 키를 앞서 만든 표의 키에 맞춘다.

키는 파일마다 값의 모양을 보고 정한다. 그래서 같은 표에 이어서 저장할 파일이라도 행이 적거나
값이 겹치면 다른 키가 나온다. 그대로 저장하면 DB가 거절하거나 앞서 저장한 행을 엉뚱하게
덮어쓴다. 여기서는 DB에 있는 키를 따르게 고치고, 따를 수 없는 파일은 저장하기 전에 멈춘다.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from autoetl.contracts import (
    MaskingPolicy,
    MultiTableRelationAnalysis,
    NameStyle,
    PrimaryKeyRecommendation,
    SchemaOverrideSpec,
    TableProfileBundle,
    TargetTable,
)
from autoetl.contracts.names import is_valid_name
from autoetl.core.embedded_values import ColumnKey
from autoetl.core.errors import InputError
from autoetl.core.load_planner import (
    chosen_column_names,
    planned_column_names,
    resolve_column_overrides,
    surrogate_ident,
)
from autoetl.core.stored_tables import StoredTable

_SAME_KEY = "이어서 저장할 표가 이미 이 키로 행을 구분하고 있어 그대로 따름"
_NO_KEY = "이어서 저장할 표에 이번 파일의 행을 구분할 키가 없어 새 행으로만 더함"
_CHECK_FILE = "파일의 열과 저장 설정이 앞서 저장할 때와 같은지 확인하거나 새 DB에 저장해 주세요."


def follow_stored_keys(
    bundles: Sequence[TableProfileBundle],
    relations: MultiTableRelationAnalysis,
    overrides: SchemaOverrideSpec,
    stored: Mapping[str, StoredTable],
    *,
    name_style: NameStyle | str,
) -> tuple[MultiTableRelationAnalysis, list[str], set[ColumnKey]]:
    """앞서 만든 표의 키를 따르도록 고친 분석 결과를 돌려준다.

    사용자에게 알릴 말과, 앞서 키로 해시해 저장해서 이번에도 해시로만 가릴 수 있는 원본 열을
    함께 준다.
    """
    if not stored:
        return relations, [], set()
    spec, _ = resolve_column_overrides(bundles, relations, overrides, name_style=name_style)
    chosen = chosen_column_names(spec)
    partly_masked = {
        (ov.table, ov.source_column) for ov in spec.columns if ov.masking is MaskingPolicy.MASK
    }
    primary_keys = dict(relations.primary_keys)
    notices: list[str] = []
    hashed: set[ColumnKey] = set()
    for bundle in bundles:
        name = bundle.source.table_name
        if name not in stored or name not in primary_keys:
            continue
        columns = _file_columns(bundle, chosen.get(name, {}), stored[name], name_style)
        hashed.update((name, columns[c]) for c in stored[name].key_hashes if c in columns)
        follower = _KeyFollower(
            stored=stored[name],
            columns=columns,
            partly_masked={column for table, column in partly_masked if table == name},
            name_style=name_style,
        )
        primary_keys[name], notice = follower.follow(primary_keys[name])
        if notice:
            notices.append(notice)
    return relations.model_copy(update={"primary_keys": primary_keys}), notices, hashed


def repeated_key_refusal(stored: StoredTable, key: Sequence[str], repeated: int) -> InputError:
    """한 파일의 여러 행이 이미 있는 표에서 같은 행이 되어 앞 행이 없어질 때 알릴 까닭."""
    return _refusal(
        stored,
        f"이 표는 {_listed(key)} 값으로 행을 구분하는데 이번 파일에는 그 값이 앞 행과 같은 행이 "
        f"{repeated:,}개 있습니다(`1200`과 `1,200`처럼 모양만 다른 값도 같은 값으로 봅니다). "
        "그대로 저장하면 앞 행이 뒤 행으로 바뀌어 없어집니다. 겹치는 행을 정리하거나 새 DB에 "
        "저장해 주세요.",
    )


def reject_masked_links(
    stored: Mapping[str, StoredTable],
    tables: Iterable[TargetTable],
    policies: Mapping[str, Mapping[str, MaskingPolicy]],
) -> None:
    """다른 표와 이어진 열을 한쪽 표에서만 가리면 이어지는 행이 하나도 없으므로 먼저 멈춘다."""
    for table in tables:
        before = stored.get(table.name)
        if before is None:
            continue
        for column in table.columns:
            parent, parent_column = before.links.get(column.name, (table.name, ""))
            if parent == table.name or policies[table.name][column.name] is MaskingPolicy.NONE:
                continue
            # 계획이 두 열을 이었거나 앞서 두 열을 함께 해시했으면 같은 값은 같은 해시가 된다.
            if column.foreign_key is None and column.name not in before.key_hashes:
                raise InputError(
                    f"`{table.name}` 표에 이어서 저장할 수 없습니다. `{column.name}` 열은 "
                    f"`{parent}` 표의 `{parent_column}` 열과 이어져 있어 이 표에서만 가리면 "
                    "이어지지 않습니다. 앞서 저장할 때와 같은 보호 설정을 고르거나 새 DB에 "
                    "저장해 주세요."
                )


def _file_columns(
    bundle: TableProfileBundle,
    chosen: Mapping[str, str],
    stored: StoredTable,
    name_style: NameStyle | str,
) -> dict[str, str]:
    """파일의 열을 `{DB 열 이름: 원본 열}`로 모은다."""

    def named(used: set[str]) -> dict[str, str]:
        planned = planned_column_names(
            bundle, chosen, used=used, stored=stored, name_style=name_style
        )
        return {column: source for source, column in planned.items()}

    columns = named(set())
    for number in stored.primary_key:
        if number not in stored.numbered or number not in columns:
            continue
        # 원본에 자동 번호와 이름이 같은 열이 있으면 앞서 저장할 때 `_2`를 붙여 따로 두었다.
        beside = named({number})
        moved = [
            col for col, src in beside.items() if src == columns[number] and col in stored.types
        ]
        if not moved:
            continue
        # 파일에 `_2`로 따로 둔 열 이름이 그대로 있으면 표에서 내보낸 파일이므로 그 이름대로 맞춘다.
        # 다만 그 원본 열도 `_2`를 붙인 이름으로 표에 있으면 처음부터 두 이름이 다 있던 원본이다.
        renamed = {source: col for col, source in beside.items()}
        if any(col in columns and renamed.get(columns[col]) not in stored.types for col in moved):
            return columns
        return beside
    return columns


def _listed(columns: Collection[str]) -> str:
    return ", ".join(f"`{column}`" for column in columns)


def _refusal(stored: StoredTable, reason: str) -> InputError:
    return InputError(f"`{stored.name}` 표에 이어서 저장할 수 없습니다. {reason}")


@dataclass(frozen=True)
class _KeyFollower:
    """파일 하나의 키를 앞서 만든 표의 키에 맞춘다."""

    stored: StoredTable
    # DB 열 이름과 원본 열.
    columns: Mapping[str, str]
    # 값의 일부만 가려 달라고 한 원본 열.
    partly_masked: Collection[str]
    name_style: NameStyle | str

    def follow(self, pk: PrimaryKeyRecommendation) -> tuple[PrimaryKeyRecommendation, str | None]:
        stored = self.stored
        computed = [column for column in stored.computed if column in self.columns]
        if computed:
            raise _refusal(
                stored,
                f"DB가 스스로 채우는 열({_listed(sorted(computed))})에는 파일의 값을 넣을 수 "
                "없습니다. 파일에서 그 열을 빼고 다시 저장해 주세요.",
            )
        missing = [column for column in stored.primary_key if column not in self.columns]
        if stored.primary_key and not missing:
            return self._natural(pk), None
        if missing == [self._planned_number(pk)] and missing[0] in stored.maybe_numbered:
            return pk, None
        lacking = [c for c in missing if c in stored.required and c not in stored.numbered]
        if lacking:
            raise _refusal(
                stored,
                f"이 표는 {_listed(stored.primary_key)} 값으로 행을 구분하는데 이번 파일에는 "
                f"{_listed(lacking)} 열이 없습니다. {_CHECK_FILE}",
            )
        unique = self._upserts_by_unique(pk, missing)
        if unique is not None:
            masked = [source for source in unique if source in self.partly_masked]
            if masked:
                raise _refusal(
                    stored,
                    f"{_listed(masked)} 열은 이 표에서 행을 구분하는 키라서 일부만 가려 저장할 수 "
                    "없습니다. 해시(hash)를 고르거나 새 DB에 저장해 주세요.",
                )
            if unique == pk.columns and not pk.recommend_surrogate:
                return pk, None
            return (
                self._changed(pk, _SAME_KEY, columns=unique, is_composite=len(unique) > 1),
                None,
            )
        number = next((column for column in missing if column in stored.numbered), None)
        if number is not None:
            return self._numbered(pk, number), None
        if pk.recommend_surrogate:
            return pk, None
        return self._changed(pk, _NO_KEY), (
            f"`{stored.name}` 표에서 이번 파일의 행을 구분할 키를 찾지 못해 모두 새 행으로 "
            "더했습니다. 같은 행이 이미 있으면 두 번 들어갑니다."
        )

    def _planned_number(self, pk: PrimaryKeyRecommendation) -> str | None:
        """파일만 보고 정한 계획이 번호를 매기려는, 표에 이미 있는 열을 찾는다."""
        if not pk.recommend_surrogate or not pk.surrogate_column_name:
            return None
        name = surrogate_ident(
            pk.surrogate_column_name, used=set(), stored=self.stored, name_style=self.name_style
        )
        return self.stored.column(name)

    def _upserts_by_unique(
        self, pk: PrimaryKeyRecommendation, missing: Sequence[str]
    ) -> list[str] | None:
        """표에 따로 걸린 유일 제약과 같은 파일의 키를 찾아 그 원본 열을 돌려준다.

        파일만 보고 뽑은 키가 다른 열이어도, 대안 키 가운데 유일 제약과 같은 것이 있으면
        그 값으로 행을 찾을 수 있다.
        """
        filled = all(
            c in self.stored.numbered_by_db or c not in self.stored.required for c in missing
        )
        if not filled:
            return None
        candidates = [pk.columns, *pk.alternative_keys] if pk.columns else pk.alternative_keys
        for candidate in candidates:
            sources = set(candidate)
            planned = {column for column, source in self.columns.items() if source in sources}
            if (
                sources
                and sources <= set(self.columns.values())
                and len(planned) == len(sources)
                and planned in map(set, self.stored.unique_sets)
            ):
                return list(candidate)
        return None

    def _natural(self, pk: PrimaryKeyRecommendation) -> PrimaryKeyRecommendation:
        sources = [self.columns[column] for column in self.stored.primary_key]
        if not pk.recommend_surrogate and set(pk.columns) == set(sources):
            return pk
        masked = [source for source in sources if source in self.partly_masked]
        if masked:
            raise _refusal(
                self.stored,
                f"{_listed(masked)} 열은 이 표에서 행을 구분하는 키라서 일부만 가려 저장할 수 "
                "없습니다. 해시(hash)를 고르거나 새 DB에 저장해 주세요.",
            )
        return self._changed(pk, _SAME_KEY, columns=sources, is_composite=len(sources) > 1)

    def _numbered(self, pk: PrimaryKeyRecommendation, number: str) -> PrimaryKeyRecommendation:
        if pk.recommend_surrogate and pk.surrogate_column_name == number:
            return pk
        if not is_valid_name(number):
            # 계획에 적을 수 없는 이름이면 열을 빼고 저장해 DB가 번호를 매기게 둔다.
            return self._changed(pk, _NO_KEY)
        return self._changed(pk, _SAME_KEY, recommend_surrogate=True, surrogate_column_name=number)

    @staticmethod
    def _changed(pk: PrimaryKeyRecommendation, reason: str, **key: Any) -> PrimaryKeyRecommendation:
        blank = {
            "columns": [],
            "is_composite": False,
            "recommend_surrogate": False,
            "surrogate_column_name": None,
        }
        return pk.model_copy(update={**blank, **key, "reasons": [*pk.reasons, reason]})
