"""`autoetl folder` 명령."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import asdict

from autoetl.core.errors import InputError
from autoetl.error_reporting import report_current_exception
from autoetl.folder.ai_choice import (
    Advice,
    advised,
    choice_for,
    downloads,
    is_full,
    labeler_for,
    memory_bytes,
    own_choice,
    own_model,
)
from autoetl.folder.places import (
    AiChoice,
    FolderSettings,
    Workspace,
    change_settings,
    check_folder,
    choose_ai,
    open_folder,
    read_settings,
)
from autoetl.folder.questions import Question
from autoetl.folder.report import (
    DocumentReport,
    FileReport,
    FolderReport,
    NameTag,
    TableReport,
    folder_report,
)
from autoetl.folder.state import shown
from autoetl.folder.sync import FolderSync, SyncResult
from autoetl.localai import own, running_servers

_MAKERS = {"rule": "", "ai": "AI가 붙임", "user": "직접 정함"}
_LABEL_QUESTIONS = ("type", "date")


def _print_files(title: str, files: Sequence[FileReport]) -> None:
    if not files:
        return
    print(f"\n{title} {len(files)}개")
    for file in files:
        name = shown(file.path)
        print(f"  {name}: {file.note}" if file.note else f"  {name}")


def _tagged(tag: NameTag) -> str:
    by = _MAKERS[tag.made_by]
    return f"{tag.value}({by})" if by else tag.value


def _print_documents(documents: Sequence[DocumentReport]) -> None:
    if documents:
        print(f"\n문서 {len(documents)}개")
    for document in documents:
        tags = ", ".join(_tagged(tag) for tag in (document.type, document.date) if tag)
        said = " ".join(filter(None, (f"[{tags}]" if tags else "", document.note)))
        name = shown(document.path)
        print(f"  {name}: {said}" if said else f"  {name}")


def _print_table(table: TableReport) -> None:
    label = f" [{_tagged(table.label)}]" if table.label else ""
    held = f", 담지 못한 행 {table.held_rows:,}개" if table.held_rows else ""
    masked = f" [가린 컬럼: {', '.join(table.masked_columns)}]" if table.masked_columns else ""
    print(f"  {table.name}{label}: {table.rows:,}행{held}{masked}")
    named = [f"{one.name}={_tagged(one.label)}" for one in table.columns if one.label]
    if named:
        print(f"      읽을 이름: {', '.join(named)}")
    for maker, who in (("ai", "AI가 이름을 읽어"), ("user", "직접 정해")):
        hidden = [one.name for one in table.columns if one.hidden_by == maker]
        if hidden:
            print(f"      {who} 더 가린 컬럼: {', '.join(hidden)}")
    for file in table.files:
        print(f"      - {file}")


def _print_label_questions(questions: Sequence[Question]) -> None:
    """문서마다 한 줄씩 묻는다. 고를 수 있는 종류는 한 번만 보여 준다."""
    if not questions:
        return
    print("  문서의 종류와 날짜")
    for question in questions:
        offered = next((c for c in question.choices if c.value == question.suggested), None)
        said = ""
        if offered and question.kind == "type":
            said = f" AI 추천: {offered.label}"
        print(f"  [{question.id}] {question.title}{said}")
    kinds = next((one.choices for one in questions if one.kind == "type"), ())
    if kinds:
        print(f"      종류: {', '.join(f'{one.label}({one.value})' for one in kinds)}")
    print("      답하기: autoetl folder answer <번호> <종류나 날짜>")
    if any(one.suggested_by == "ai" for one in questions):
        print("      AI 추천을 모두 그대로 쓰기: autoetl folder accept")


def _print_question(question: Question) -> None:
    print(f"  [{question.id}] {question.title}")
    for item in question.items:
        print(f"      - {shown(item)}")
    for choice in question.choices:
        mark = " (추천)" if choice.value == question.suggested else ""
        print(f"      {choice.label}{mark}: autoetl folder answer {question.id} {choice.value}")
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
        _print_table(table)
    _print_documents(report.documents)
    if report.questions:
        print(f"\n확인할 것 {len(report.questions)}개")
    for question in report.questions:
        if question.kind not in _LABEL_QUESTIONS:
            _print_question(question)
    _print_label_questions([one for one in report.questions if one.kind in _LABEL_QUESTIONS])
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
    folder = None if args.path is None else check_folder(args.path)
    settings = change_settings(folder=folder, mask_personal=args.mask_pii)
    how = "가려 저장" if settings.mask_personal else "그대로 저장"
    print(f"자료 폴더: {settings.folder} (개인정보로 보이는 컬럼: {how})")


def _size(size_bytes: int) -> str:
    return f", {size_bytes / 1e9:.1f}GB" if size_bytes else ""


def _jobs(is_full: bool) -> str:
    return "문서와 표의 이름표" if is_full else "문서의 종류와 날짜 추천만"


def _chosen(choice: AiChoice | None) -> str:
    if choice is None:
        return "없음"
    return f"{choice.model} ({'내려받은 AI' if choice.is_own else choice.url})"


def _show_downloads(advice: Advice) -> None:
    offered = downloads(advice)
    if not offered:
        return
    print("\n내려받아 쓸 수 있는 AI")
    for model in offered:
        mark = " (메모리에 맞음)" if model.is_suggested else ""
        here = _size(model.left_bytes) or ", 받아 둠"
        print(f"  {model.name}{mark}: {_jobs(model.is_full)}{here}")
    print("  받아서 쓰기: autoetl folder ai --get")


def _show_ai() -> None:
    """켜져 있는 서버와 모델, 내려받을 수 있는 모델을 보여 준다."""
    chosen = read_settings().ai
    print(f"쓰는 AI: {_chosen(chosen)}")
    servers = running_servers("" if chosen is None or chosen.is_own else chosen.url)
    for server in servers:
        print(f"\n{server.title} ({server.url})")
        for model in server.models():
            if model.is_cloud:
                print(f"  {model.name}: 인터넷의 서버에서 도는 모델이라 쓸 수 없음")
                continue
            if not server.can_answer(model):
                print(f"  {model.name}: 물음에 답하는 모델이 아니라 쓸 수 없음")
                continue
            print(f"  {model.name}: {_jobs(is_full(model))}{_size(model.size_bytes)}")
    if not servers:
        print("\n켜져 있는 Ollama나 llama-server가 없습니다.")
    advice = advised(memory_bytes())
    _show_downloads(advice)
    print(f"\n이 컴퓨터의 메모리에 맞는 모델: {advice.title}")
    print(f"  Ollama에 내려받기: ollama pull {advice.ollama_name}")
    print(f"  쓰기: autoetl folder ai --use {advice.ollama_name}")


def _get_ai(name: str) -> AiChoice:
    """이 컴퓨터의 AI를 내려받는다. 멈춰도 받은 데까지는 남는다."""
    model = own_model(name or advised(memory_bytes()).title)
    own.want(model)
    told = -1

    def tell(done: int, total: int) -> bool:
        nonlocal told
        percent = done * 100 // total
        if percent != told:
            told = percent
            print(
                f"\r{model.title} 받는 중 {percent}% ({done / 1e9:.1f}/{total / 1e9:.1f}GB)",
                end="",
                file=sys.stderr,
                flush=True,
            )
        return True

    try:
        own.get(model, tell)
    finally:
        if told >= 0:
            print(file=sys.stderr)
    return own_choice(model)


def _set_ai(args: argparse.Namespace) -> None:
    if args.off or args.remove:
        choose_ai(None)
        if args.remove:
            own.remove()
            print("내려받아 둔 AI를 지웠습니다.")
        print("AI를 쓰지 않습니다. 붙여 둔 이름표는 그대로 있습니다.")
    elif args.use or args.get is not None:
        choice = choice_for(args.use, args.url) if args.use else _get_ai(args.get)
        choose_ai(choice)
        print(f"쓰는 AI: {_chosen(choice)}")
        print("이름표 붙이기: autoetl folder label")
    else:
        _show_ai()


def _fix(sync: FolderSync, args: argparse.Namespace) -> None:
    of_document = bool(args.type or args.date)
    of_table = bool(args.name or args.mask is not None)
    if of_document == of_table:
        raise InputError(
            "문서는 --type이나 --date로, 표는 --name으로, 열은 --column과 함께 --name이나 "
            "--mask로 고쳐 주세요."
        )
    if of_document:
        sync.correct_document(args.target, kind=args.type, date=args.date)
        return
    if args.mask is not None and not args.column:
        raise InputError("가릴 열을 --column으로 골라 주세요.")
    sync.correct_table(args.target, column=args.column, name=args.name, hide=args.mask)


def _label(workspace: Workspace, settings: FolderSettings) -> None:
    """AI에게 묻는 동안 무엇을 묻는지 알린다. 멈춰도 그때까지 붙인 것은 남는다."""

    def tell(about: str, number: int, total: int) -> None:
        print(f"AI에게 묻는 중 {number}/{total}: {about}", file=sys.stderr)

    with labeler_for(workspace, settings) as labeler:
        result = labeler.run(telling=tell)
    if result.busy:
        raise InputError("다른 창이나 프로그램이 이미 AI에게 묻고 있습니다.")
    if result.trouble:
        raise InputError(result.trouble)


def _run(args: argparse.Namespace) -> None:
    if args.folder_command == "set":
        _set_folder(args)
        return
    if args.folder_command == "ai":
        _set_ai(args)
        return
    workspace, settings = open_folder(args.folder)
    sync = FolderSync(workspace, mask_personal=settings.mask_personal)
    if args.folder_command == "answer":
        sync.answer(args.question, args.choice, name=args.name, items=args.file)
    elif args.folder_command == "retry":
        sync.retry(args.file)
    elif args.folder_command == "rebuild":
        sync.rebuild()
    elif args.folder_command == "fix":
        _fix(sync, args)
    elif args.folder_command == "accept":
        sync.accept()
    elif args.folder_command == "label":
        _sync(sync)
        _label(workspace, settings)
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
