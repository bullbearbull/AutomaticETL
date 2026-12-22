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
from autoetl.core.context import RAW_TABLE, quote_identifier
from autoetl.core.embedded_values import ColumnKey
from autoetl.core.errors import InputError
from autoetl.core.load_planner import (
    chosen_column_names,
    planned_column_names,
    resolve_column_overrides,
    surrogate_ident,
)
from autoetl.core.multi_context import MultiTableContext
from autoetl.core.stages.s02_profile import DEFAULT_MISSING_MARKERS
from autoetl.core.stored_tables import StoredTable

_SAME_KEY = "이어서 저장할 표가 이미 이 키로 행을 구분하고 있어 그대로 따름"
_NO_KEY = "이어서 저장할 표에 이번 파일의 행을 구분할 키가 없어 새 행으로만 더함"
_CHECK_FILE = "파일의 열과 저장 설정이 앞서 저장할 때와 같은지 확인하거나 새 DB에 저장해 주세요."


def follow_stored_keys(
    mctx: MultiTableContext,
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
            mctx=mctx,
            bundle=bundle,
            stored=stored[name],
            columns=columns,
            partly_masked={column for table, column in partly_masked if table == name},
            name_style=name_style,
        )
        primary_keys[name], notice = follower.follow(primary_keys[name])
        if notice:
            notices.append(notice)
    return relations.model_copy(update={"primary_keys": primary_keys}), notices, hashed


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
        if any(src == columns[number] and col in stored.types for col, src in beside.items()):
            return beside
    return columns


def _listed(columns: Collection[str]) -> str:
    return ", ".join(f"`{column}`" for column in columns)


@dataclass(frozen=True)
class _KeyFollower:
    """파일 하나의 키를 앞서 만든 표의 키에 맞춘다."""

    mctx: MultiTableContext
    bundle: TableProfileBundle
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
            raise self._refusal(
                f"DB가 스스로 채우는 열({_listed(sorted(computed))})에는 파일의 값을 넣을 수 "
                "없습니다. 파일에서 그 열을 빼고 다시 저장해 주세요."
            )
        missing = [column for column in stored.primary_key if column not in self.columns]
        if stored.primary_key and not missing:
            return self._natural(pk), None
        if missing == [self._planned_number(pk)] and missing[0] in stored.maybe_numbered:
            return pk, None
        lacking = [c for c in missing if c in stored.required and c not in stored.numbered]
        if lacking:
            raise self._refusal(
                f"이 표는 {_listed(stored.primary_key)} 값으로 행을 구분하는데 이번 파일에는 "
                f"{_listed(lacking)} 열이 없습니다. {_CHECK_FILE}"
            )
        if self._upserts_by_unique(pk, missing):
            return pk, None
        number = next((column for column in missing if column in stored.numbered), None)
        if number is not None:
            return self._numbered(pk, number), None
        if pk.recommend_surrogate:
            return pk, None
        return self._changed(pk, _NO_KEY), (
            f"`{stored.name}` 표에서 이번 파일의 행을 구분할 키를 찾지 못해 모두 새 행으로 "
            "더했습니다. 같은 행이 이미 있으면 두 번 들어갑니다."
        )

    def _refusal(self, reason: str) -> InputError:
        return InputError(f"`{self.stored.name}` 표에 이어서 저장할 수 없습니다. {reason}")

    def _planned_number(self, pk: PrimaryKeyRecommendation) -> str | None:
        """파일만 보고 정한 계획이 번호를 매기려는, 표에 이미 있는 열을 찾는다."""
        if not pk.recommend_surrogate or not pk.surrogate_column_name:
            return None
        name = surrogate_ident(
            pk.surrogate_column_name, used=set(), stored=self.stored, name_style=self.name_style
        )
        return self.stored.column(name)

    def _upserts_by_unique(self, pk: PrimaryKeyRecommendation, missing: Sequence[str]) -> bool:
        """파일의 키가 표에 따로 걸린 유일 제약과 같아 그 값으로 행을 찾을 수 있는지 본다."""
        sources = set(pk.columns)
        planned = {column for column, source in self.columns.items() if source in sources}
        filled = all(
            c in self.stored.numbered_by_db or c not in self.stored.required for c in missing
        )
        return bool(planned) and filled and planned in map(set, self.stored.unique_sets)

    def _natural(self, pk: PrimaryKeyRecommendation) -> PrimaryKeyRecommendation:
        sources = [self.columns[column] for column in self.stored.primary_key]
        if not pk.recommend_surrogate and set(pk.columns) == set(sources):
            return pk
        masked = [source for source in sources if source in self.partly_masked]
        if masked:
            raise self._refusal(
                f"{_listed(masked)} 열은 이 표에서 행을 구분하는 키라서 일부만 가려 저장할 수 "
                "없습니다. 해시(hash)를 고르거나 새 DB에 저장해 주세요."
            )
        repeated = self._repeated_keys(sources)
        if repeated:
            raise self._refusal(
                f"이 표는 {_listed(self.stored.primary_key)} 값으로 행을 구분하는데 이번 파일에는 "
                f"두 번 이상 나오는 값이 {repeated:,}개 있습니다. 그대로 저장하면 앞 행이 뒤 "
                "행으로 바뀌어 없어집니다. 겹치는 행을 정리하거나 새 DB에 저장해 주세요."
            )
        return self._changed(pk, _SAME_KEY, columns=sources, is_composite=len(sources) > 1)

    def _repeated_keys(self, sources: Sequence[str]) -> int:
        """두 번 이상 나오는 키 값의 수를 센다. 빈 키는 저장할 때 따로 격리하므로 세지 않는다."""
        slot = self.mctx.get_by_name(self.stored.name)
        position = {col.name: col.index for col in self.bundle.ingest.columns}
        keys = [
            f"trim({quote_identifier(slot.columns[position[source]].column_id)})"
            for source in sources
        ]
        blanks = ["", *sorted(DEFAULT_MISSING_MARKERS)]
        marks = ", ".join("?" for _ in blanks)
        filled = " AND ".join(f"{key} NOT IN ({marks})" for key in keys)
        assert self.mctx.connection is not None
        row = self.mctx.connection.execute(
            f"SELECT COUNT(*) FROM (SELECT 1 FROM {slot.table_info.table_id}.{RAW_TABLE} "
            f"WHERE {filled} GROUP BY {', '.join(keys)} HAVING COUNT(*) > 1)",
            blanks * len(keys),
        ).fetchone()
        return int(row[0]) if row is not None else 0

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
