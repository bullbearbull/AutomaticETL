"""`autoetl folder` 명령의 인자. 다른 명령이 느려지지 않게 폴더를 정리하는 코드는 부르지 않는다."""

from __future__ import annotations

import argparse
from pathlib import Path


def add_folder_command(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """`folder` 아래 명령의 인자를 더한다."""
    folder = subparsers.add_parser(
        "folder", help="자료 폴더에 넣은 파일을 표는 DB에, 문서는 검색용 색인에 넣기"
    )
    commands = folder.add_subparsers(dest="folder_command", required=True)

    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--folder", type=Path, help="이번에만 쓸 자료 폴더(기본: 골라 둔 폴더)")
    shared.add_argument("--json", action="store_true", help="결과를 JSON으로 출력")

    commands.add_parser("sync", parents=[shared], help="새 파일과 바뀐 파일을 넣기")
    commands.add_parser("status", parents=[shared], help="넣은 것, 확인할 것, 넣지 못한 것 보기")

    answer = commands.add_parser("answer", parents=[shared], help="확인할 것에 답하기")
    answer.add_argument("question", help="확인할 것의 번호(status에 나온다)")
    answer.add_argument("choice", help="고른 답(status에 나온다)")
    answer.add_argument("--name", default="", help="한 표로 이을 때 쓸 표 이름")
    answer.add_argument(
        "--file",
        action="append",
        default=[],
        help="없어진 파일 가운데 이 파일에만 답하기(여러 번 쓸 수 있다)",
    )

    retry = commands.add_parser("retry", parents=[shared], help="넣지 못한 파일을 다시 읽기")
    retry.add_argument("file", nargs="*", help="다시 읽을 파일(기본: 모두)")

    commands.add_parser(
        "rebuild", parents=[shared], help="DB와 색인을 지우고 폴더의 파일로 새로 만들기"
    )

    choose = commands.add_parser("set", help="자료 폴더 고르기")
    choose.add_argument("path", type=Path, nargs="?", help="자료 폴더로 쓸 폴더")
    choose.add_argument(
        "--mask-pii",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="개인정보로 보이는 컬럼을 가려 저장할지(기본: 가림)",
    )


__all__ = ["add_folder_command"]
