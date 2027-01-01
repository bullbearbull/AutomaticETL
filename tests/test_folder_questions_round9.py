"""폴더 질문 생성 시 지워진 파일과 겹치는 제안 이름 확인."""

from __future__ import annotations

from pathlib import Path

from autoetl.folder.questions import open_questions
from autoetl.folder.state import FileEntry, FolderState, TableEntry


def test_gone_file_does_not_ask_form_question(tmp_path: Path) -> None:
    """폴더에서 지워진 파일에는 서식 시트 질문을 다시 띄우지 않는다."""
    with FolderState(tmp_path / "state.db") as state:
        state.save_file(
            FileEntry(
                path="보고서.xlsx",
                kind="excel",
                status="done",
                forms=("신청서",),
                gone=True,
            )
        )
        state.save_tables(
            "보고서.xlsx",
            [
                TableEntry(
                    path="보고서.xlsx",
                    part="요약",
                    name="보고서_요약",
                    label="보고서.xlsx / 요약",
                    dataset_id="ds1",
                    columns=("항목", "금액"),
                    rows=2,
                )
            ],
        )

        questions = open_questions(state)

    assert [question.kind for question in questions] == ["gone"]


def test_open_join_questions_suggest_distinct_table_names(tmp_path: Path) -> None:
    """서로 다른 두 묶음의 합친 표 제안 이름이 겹치지 않는다."""
    with FolderState(tmp_path / "state.db") as state:
        state.save_tables(
            "매출_2024.csv",
            [
                TableEntry(
                    path="매출_2024.csv",
                    part="",
                    name="매출_2024",
                    label="매출_2024.csv",
                    dataset_id="ds1",
                    columns=("날짜", "금액"),
                    rows=1,
                )
            ],
        )
        state.save_tables(
            "매출_2025.csv",
            [
                TableEntry(
                    path="매출_2025.csv",
                    part="",
                    name="매출_2025",
                    label="매출_2025.csv",
                    dataset_id="ds2",
                    columns=("날짜", "금액"),
                    rows=1,
                )
            ],
        )
        state.save_tables(
            "매출_1분기.csv",
            [
                TableEntry(
                    path="매출_1분기.csv",
                    part="",
                    name="매출_1분기",
                    label="매출_1분기.csv",
                    dataset_id="ds3",
                    columns=("지역", "건수"),
                    rows=1,
                )
            ],
        )
        state.save_tables(
            "매출_2분기.csv",
            [
                TableEntry(
                    path="매출_2분기.csv",
                    part="",
                    name="매출_2분기",
                    label="매출_2분기.csv",
                    dataset_id="ds4",
                    columns=("지역", "건수"),
                    rows=1,
                )
            ],
        )

        suggested = [q.suggested_name for q in open_questions(state) if q.kind == "join"]

    assert len(suggested) == 2
    assert len(set(suggested)) == 2
