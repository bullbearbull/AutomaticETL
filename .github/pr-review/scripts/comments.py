"""ReviewResult를 GitHub PR 요약·인라인·실패 코멘트 본문으로 변환한다."""

from __future__ import annotations

import html
import re
from textwrap import indent
from typing import Any
from unicodedata import normalize

from diffutil import FileDiff, is_valid_line
from markdown_it import MarkdownIt
from reviewer import ReviewResult

SUMMARY_MARKER = "<!-- claude-pr-review -->"
FAILURE_NOTICE_START = "<!-- review-failure-notice-start -->"
FAILURE_NOTICE_END = "<!-- review-failure-notice-end -->"
SEVERITY_ORDER = {"critical": 0, "major": 1, "minor": 2, "nit": 3}
SEVERITY_LABEL = {
    "critical": "🔴 critical",
    "major": "🟠 major",
    "minor": "🟡 minor",
    "nit": "⚪ nit",
}
PREVIOUS_SUMMARY_LIMIT = 4000
MAX_COMMENT_LENGTH = 65_536
COMMENT_TRUNCATION_SUFFIX = "\n\n*(GitHub 코멘트 길이 제한으로 일부 내용이 생략되었습니다)*\n"

_FAILURE_NOTICE_RE = re.compile(
    re.escape(FAILURE_NOTICE_START) + r".*?" + re.escape(FAILURE_NOTICE_END),
    flags=re.S,
)


_ACTIVE_CONTENT_RE = re.compile(
    r"[a-z][a-z0-9+.-]*://|\bwww\.|\b(?:mailto|tel):|@[a-z0-9]|(?:#|\bGH-)\d+"
    r"|\]\s*\(|\[[^\[\]\r\n]+\][ \t]*:|<[a-z!/?]",
    flags=re.IGNORECASE,
)
_CODE_SPAN_UNSAFE_RE = re.compile(r"[\x00-\x1f\x7f`]")
_POLICY_ERROR = "자동 코멘트 게시 정책 위반으로 리뷰 내용을 생략했습니다."


_MARKDOWN = MarkdownIt("commonmark").enable(["table", "strikethrough"])
_ACTIVE_TOKENS = frozenset({"link_open", "image", "html_block", "html_inline"})
_RICH_FENCES = frozenset(
    {"mermaid", "geojson", "topojson", "stl", "math", "suggestion", "csv", "tsv"}
)


def _looks_active(value: str) -> bool:
    return _ACTIVE_CONTENT_RE.search(normalize("NFKC", html.unescape(value))) is not None


def _has_active_content(markdown: str) -> bool:
    """게시될 Markdown을 파싱해 실제 링크/HTML과 코드 밖의 자동 참조를 차단한다."""
    env: dict[str, Any] = {}
    tokens = _MARKDOWN.parse(markdown, env)
    if env.get("references"):
        return True
    for block in tokens:
        for token in (block, *(block.children or ())):
            if token.type in _ACTIVE_TOKENS:
                return True
            if token.type in {"text", "text_special"} and _looks_active(token.content):
                return True
            if (
                token.type == "fence"
                and token.info.strip().lower().partition(" ")[0] in _RICH_FENCES
            ):
                return True
    return False


def summary_comment_policy_error(body: str, sha: str) -> str | None:
    content = body.removeprefix(f"{_markers(sha)}\n\n")
    return _POLICY_ERROR if _has_active_content(content) else None


def model_comment_policy_error(result: ReviewResult, omitted: list[str], sha: str) -> str | None:
    """인라인과 요약 경로에 게시 가능한 모델 출력인지 검증한다."""
    for finding in result.findings:
        if not isinstance(finding, dict):
            return _POLICY_ERROR
        path, line, severity = finding.get("path"), finding.get("line"), finding.get("severity")
        title, body = finding.get("title"), finding.get("body")
        if (
            not isinstance(path, str)
            or type(line) is not int
            or not isinstance(severity, str)
            or severity not in SEVERITY_LABEL
            or not isinstance(title, str)
            or not isinstance(body, str)
            or _has_active_content(inline_comment(finding)["body"])
        ):
            return _POLICY_ERROR
    return summary_comment_policy_error(format_summary(result, result.findings, omitted, sha), sha)


def _comment_literal(value: str) -> str:
    if _CODE_SPAN_UNSAFE_RE.search(value) or _looks_active(value):
        value = "게시 정책으로 표시 생략"
    return f"`{value}`"


def _markers(sha: str) -> str:
    return f"{SUMMARY_MARKER}\n<!-- reviewed-sha: {sha} -->"


def has_reviewed_sha(comment_body: str | None, sha: str) -> bool:
    """요약 코멘트 본문에 지정 커밋 SHA의 완료 마커가 있는지 확인한다."""
    return comment_body is not None and f"<!-- reviewed-sha: {sha} -->" in comment_body


def _rank(finding: dict[str, Any]) -> int:
    sev = finding.get("severity")
    return SEVERITY_ORDER.get(str(sev), len(SEVERITY_ORDER))


def _cap_comment_body(body: str, limit: int = MAX_COMMENT_LENGTH) -> str:
    """GitHub 코멘트 길이 상한(65,536자)을 넘지 않도록 안전하게 자른다."""
    if len(body) <= limit:
        return body
    if limit <= len(COMMENT_TRUNCATION_SUFFIX):
        return body[:limit]
    head = body[: limit - len(COMMENT_TRUNCATION_SUFFIX)].rstrip()
    return head + COMMENT_TRUNCATION_SUFFIX


def strip_failure_notice(comment_body: str) -> str:
    """요약 코멘트 끝에 덧붙은 이전 실패 안내 블록을 제거한다."""
    return _FAILURE_NOTICE_RE.sub("", comment_body).rstrip()


def split_findings(
    result: ReviewResult, files: list[FileDiff]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """diff 유효 라인에 해당하는 지적과 요약으로 내릴 지적을 분리한다."""
    classified = [(f, is_valid_line(files, f["path"], f["line"])) for f in result.findings]
    inline = [f for f, valid in classified if valid]
    demoted = [f for f, valid in classified if not valid]
    return inline, demoted


def inline_comment(finding: dict[str, Any]) -> dict[str, Any]:
    """단일 지적을 GitHub PR review comment 페이로드로 변환한다."""
    label = SEVERITY_LABEL.get(finding["severity"], finding["severity"])
    body = _cap_comment_body(f"**[{label}] {finding['title']}**\n\n{finding['body']}")
    return {
        "path": finding["path"],
        "line": finding["line"],
        "side": "RIGHT",
        "body": body,
    }


def format_summary(
    result: ReviewResult,
    demoted: list[dict[str, Any]],
    omitted: list[str],
    sha: str,
) -> str:
    """요약 코멘트 본문을 생성하고 GitHub 길이 상한(65,536자) 이내로 보장한다."""
    parts = [_markers(sha), "## 🤖 자동 코드 리뷰", result.summary]
    if demoted:
        lines = ["### 라인에 직접 달 수 없는 지적"]
        for f in sorted(demoted, key=_rank):
            label = SEVERITY_LABEL.get(f["severity"], f["severity"])
            location = _comment_literal(f"{f['path']}:{f['line']}")
            finding_body = indent(f["body"], "  ")
            lines.append(f"- **[{label}]** {location} — {f['title']}\n\n{finding_body}")
        parts.append("\n".join(lines))
    if omitted:
        parts.append(
            "### 크기 제한으로 리뷰하지 못한 파일\n"
            + "\n".join(f"- {_comment_literal(p)}" for p in omitted)
        )
    return _cap_comment_body("\n\n".join(parts) + "\n")


def format_failure(error: str, sha: str) -> str:
    """이전 성공 요약이 없을 때 사용하는 실패 안내 코멘트를 생성한다."""
    body = (
        f"{SUMMARY_MARKER}\n<!-- review-failed-sha: {sha} -->\n## 🤖 자동 코드 리뷰\n"
        f"리뷰를 완료하지 못했습니다 ({_comment_literal(error)}). 이 실패는 머지를 막지 않습니다. "
        "새 커밋을 푸시하거나 워크플로를 다시 실행하면 재시도합니다.\n"
    )
    return _cap_comment_body(body)


def format_failure_preserving_previous(
    existing_body: str | None,
    error: str,
    sha: str,
) -> str:
    """이전 성공 요약이 이미 있으면 본문과 ``reviewed-sha``를 보존한 채 실패 안내만 덧붙인다."""
    if not existing_body or "<!-- reviewed-sha:" not in existing_body:
        return format_failure(error, sha)

    notice = (
        f"{FAILURE_NOTICE_START}\n"
        f"<!-- review-failed-sha: {sha} -->\n"
        "---\n"
        f"> ⚠️ 최근 커밋(`{sha[:7]}`)의 자동 리뷰를 완료하지 못했습니다 "
        f"({_comment_literal(error)}). "
        "이전 리뷰 요약은 유지되며, 이 실패는 머지를 막지 않습니다. "
        "새 커밋을 푸시하거나 워크플로를 다시 실행하면 재시도합니다.\n"
        f"{FAILURE_NOTICE_END}\n"
    )
    base = strip_failure_notice(existing_body)
    combined = f"{base}\n\n{notice}"
    if len(combined) <= MAX_COMMENT_LENGTH:
        return combined
    # 실패 안내 블록과 상단 마커는 온전히 유지하고 이전 요약 본문 끝만 잘라낸다.
    available = MAX_COMMENT_LENGTH - len(notice) - 2
    if available <= 0:
        return _cap_comment_body(notice)
    trimmed_base = _cap_comment_body(base, limit=available).rstrip()
    return f"{trimmed_base}\n\n{notice}"


def extract_previous_summary(comment_body: str) -> str | None:
    """이전 성공 요약 코멘트에서 HTML 마커와 실패 안내를 제거한 본문만 추출한다."""
    if SUMMARY_MARKER not in comment_body:
        return None
    cleaned = strip_failure_notice(comment_body)
    text = re.sub(r"<!--.*?-->", "", cleaned, flags=re.S).strip()
    return text[:PREVIOUS_SUMMARY_LIMIT] or None
