"""`autoetl folder` 명령."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import asdict

from autoetl.core.errors import InputError
from autoetl.error_reporting import report_current_exception
from autoetl.folder.places import (
    FolderSettings,
    check_folder,
    open_folder,
    read_settings,
    save_settings,
)
from autoetl.folder.questions import Question
from autoetl.folder.report import FileReport, FolderReport, folder_report
from autoetl.folder.state import shown
from autoetl.folder.sync import FolderSync, SyncResult


def _print_files(title: str, files: Sequence[FileReport]) -> None:
    if not files:
        return
    print(f"\n{title} {len(files)}개")
    for file in files:
        name = shown(file.path)
        print(f"  {name}: {file.note}" if file.note else f"  {name}")


def _print_question(question: Question) -> None:
    print(f"  [{question.id}] {question.title}")
    for item in question.items:
        print(f"      - {shown(item)}")
    for choice in question.choices:
        print(f"      {choice.label}: autoetl folder answer {question.id} {choice.value}")
    if question.suggested_name:
        print(f"      이을 때의 표 이름: {question.suggested_name} (--name으로 바꿀 수 있다)")


def _print_answers(report: FolderReport) -> None:
    if report.answers:
        print("\n열이 같은 표에 정해 둔 답")
    for answer in report.answers:
        joined = answer.choice == "together"
        now, other = ("이음", "apart") if joined else ("따로 둠", "together")
        print(f"  [{answer.id}] {now}: {', '.join(answer.tables)}")
        print(f"      바꾸기: autoetl folder answer {answer.id} {other}")


def _print_report(report: FolderReport) -> None:
    print(f"자료 폴더: {report.folder}")
    print(f"표 DB: {report.data_db}")
    print(f"문서 색인: {report.documents_db}")
    if report.tables:
        print(f"\n표 {len(report.tables)}개")
    for table in report.tables:
        held = f", 담지 못한 행 {table.held_rows:,}개" if table.held_rows else ""
        masked = f" [가린 컬럼: {', '.join(table.masked_columns)}]" if table.masked_columns else ""
        print(f"  {table.name}: {table.rows:,}행{held}{masked}")
        for file in table.files:
            print(f"      - {file}")
    _print_files("문서", report.documents)
    if report.questions:
        print(f"\n확인할 것 {len(report.questions)}개")
    for question in report.questions:
        _print_question(question)
    _print_answers(report)
    _print_files("넣지 못함", report.not_loaded)
    _print_files("다음에 다시 넣을 파일", report.waiting)
    copies = [FileReport(file.path, f"{file.note}와 내용이 같음") for file in report.copies]
    _print_files("내용이 같아 한 번만 넣은 파일", copies)
    _print_files("폴더에는 없지만 그대로 둔 파일", report.kept)


def _sync(sync: FolderSync) -> SyncResult:
    result = sync.run_until_settled()
    if result.busy:
        raise InputError("다른 창이나 프로그램이 이 폴더를 정리하고 있습니다.")
    if result.folder_missing:
        raise InputError(f"자료 폴더를 열 수 없습니다: {sync.workspace.folder}")
    if result.notice:
        print(f"주의: {result.notice}", file=sys.stderr)
    for path in result.waiting:
        print(f"주의: 아직 바뀌고 있어 이번에는 넣지 않았다: {path}", file=sys.stderr)
    return result


def _set_folder(args: argparse.Namespace) -> None:
    settings = read_settings()
    folder = settings.folder if args.path is None else check_folder(args.path)
    mask = settings.mask_personal if args.mask_pii is None else args.mask_pii
    save_settings(FolderSettings(folder, mask_personal=mask))
    how = "가려 저장" if mask else "그대로 저장"
    print(f"자료 폴더: {folder} (개인정보로 보이는 컬럼: {how})")


def _run(args: argparse.Namespace) -> None:
    if args.folder_command == "set":
        _set_folder(args)
        return
    workspace, settings = open_folder(args.folder)
    sync = FolderSync(workspace, mask_personal=settings.mask_personal)
    if args.folder_command == "answer":
        sync.answer(args.question, args.choice, name=args.name, items=args.file)
    elif args.folder_command == "retry":
        sync.retry(args.file)
    elif args.folder_command == "rebuild":
        sync.rebuild()
    if args.folder_command != "status":
        _sync(sync)
    report = folder_report(workspace)
    if args.json:
        print(json.dumps(asdict(report), ensure_ascii=False, indent=2))
    else:
        _print_report(report)


def run_folder_command(args: argparse.Namespace) -> int:
    """`autoetl folder` 명령을 실행하고 종료 코드를 돌려준다."""
    try:
        _run(args)
    except InputError as exc:
        print(f"자료 폴더를 정리하지 못했다: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        report_current_exception("cli.folder")
        print(
            f"자료 폴더를 정리하는 중 내부 오류가 발생했다({type(exc).__name__}). "
            "파일 내용은 보호를 위해 표시하지 않는다.",
            file=sys.stderr,
        )
        return 3
    return 0


__all__ = ["run_folder_command"]
