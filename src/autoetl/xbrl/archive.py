"""공시 폴더의 파일 읽기: 접수번호, 설명 JSON, ZIP.

파일은 이렇게 놓인다. 이름은 접수번호다.

    <받은 폴더>/opendart/<고유번호 8자리>/<접수번호>.json
    <받은 폴더>/opendart/<고유번호 8자리>/<접수번호>.zip
    <받은 폴더>/sec/<CIK 10자리>/<접수번호>.json
    <받은 폴더>/sec/<CIK 10자리>/<접수번호>.zip

JSON이 없으면 사람이 손으로 둔 ZIP으로 본다. 파일은 고치지 않는다.
"""

from __future__ import annotations

import hashlib
import json
import re
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import IO, Any

from autoetl.parser._zip import ZIP_MEMBER_ERRORS, ZIP_OPEN_ERRORS
from autoetl.xbrl.models import FilingError, FilingKey, FilingSource

#: 이 프로그램이 읽을 수 있는 설명 JSON의 판.
SIDECAR_FORMAT = 1

#: 설명 JSON 하나의 최대 크기.
MAX_SIDECAR_BYTES = 1024 * 1024
#: ZIP 하나에 든 파일의 최대 개수.
MAX_MEMBERS = 1_000
#: ZIP에 든 파일 하나를 풀었을 때의 최대 크기.
MAX_MEMBER_BYTES = 256 * 1024 * 1024
#: 공시 하나에서 푸는 파일의 크기를 모두 더한 최대 크기.
MAX_TOTAL_BYTES = 512 * 1024 * 1024

_CHUNK_BYTES = 256 * 1024

_DART_ID = re.compile(r"\d{14}", re.ASCII)
_SEC_ID = re.compile(r"(\d{10}-\d{2}-\d{6})(?:-xbrl)?", re.ASCII | re.IGNORECASE)
#: 공시 ZIP에만 있는 파일의 이름. 한국의 값 파일, 미국의 값 파일, 계정 이름 파일이다.
_XBRL_FILE = re.compile(r"(?:\.xbrl|_htm\.xml|_lab(?:-[a-z]{2})?\.xml)$", re.IGNORECASE)
_COMPANY_ID: dict[FilingSource, re.Pattern[str]] = {
    "opendart": re.compile(r"\d{8}", re.ASCII),
    "sec": re.compile(r"\d{10}", re.ASCII),
}
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)
_SHA256 = re.compile(r"[0-9a-f]{64}", re.ASCII | re.IGNORECASE)


def filing_key_from_name(path: Path) -> FilingKey | None:
    """파일 이름에서 접수번호를 읽는다. 접수번호가 아니면 None.

    ZIP을 열지 않고 이미 넣은 공시인지 알아보는 데 쓴다. SEC에서 손으로 받은 파일은
    접수번호 뒤에 `-xbrl`이 붙어 있을 수 있다.
    """
    if path.suffix.lower() != ".zip":
        return None
    if _DART_ID.fullmatch(path.stem):
        return FilingKey("opendart", path.stem)
    match = _SEC_ID.fullmatch(path.stem)
    if match is not None:
        return FilingKey("sec", match.group(1))
    return None


def unnamed_message(path: Path) -> str:
    """이름이 접수번호가 아닌 ZIP을 어떻게 고쳐야 하는지 알린다."""
    return (
        f"{path.name}은 이름이 접수번호가 아니라 어느 공시인지 알 수 없습니다. "
        "이름을 접수번호로 바꿔 주세요. 예: 20260320000045.zip, 0000320193-23-000106.zip"
    )


def holds_xbrl(path: Path, *, if_unreadable: bool) -> bool:
    """ZIP에 공시의 파일이 들어 있는지 파일 이름만 보고 가린다. 열 수 없으면 `if_unreadable`."""
    try:
        with zipfile.ZipFile(path) as archive:
            return any(_XBRL_FILE.search(name) for name in archive.namelist())
    except ZIP_OPEN_ERRORS:
        return if_unreadable


@dataclass(frozen=True, slots=True)
class Sidecar:
    """ZIP 옆에 놓인 설명 JSON의 내용."""

    format: int
    company_id: str
    company_name: str | None
    report: str | None
    amended: bool | None
    period_end: date | None
    filed_at: date | None
    received_at: datetime | None
    source_urls: tuple[str, ...]
    zip_bytes: int
    zip_sha256: str


def read_sidecar(zip_path: Path, key: FilingKey) -> Sidecar | None:
    """ZIP 옆의 설명 JSON을 읽는다. 없으면 None.

    Raises:
        FilingError: JSON이 깨졌거나, 모르는 판이거나, 다른 공시의 것일 때.
    """
    path = zip_path.with_suffix(".json")
    try:
        with path.open("rb") as handle:
            raw = handle.read(MAX_SIDECAR_BYTES + 1)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise FilingError(f"{path.name} 파일을 읽을 수 없습니다.") from exc
    if len(raw) > MAX_SIDECAR_BYTES:
        raise FilingError(f"{path.name} 파일이 너무 큽니다.")
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise FilingError(f"{path.name} 파일이 올바른 JSON이 아닙니다.") from exc
    if not isinstance(data, dict):
        raise FilingError(f"{path.name} 파일이 올바른 형식이 아닙니다.")
    return _SidecarReader(path.name, data).read(key)


class _SidecarReader:
    """설명 JSON의 칸을 형식까지 확인하며 읽는다."""

    def __init__(self, name: str, data: dict[str, Any]) -> None:
        self._name = name
        self._data = data

    def read(self, key: FilingKey) -> Sidecar:
        version = self._format()
        if self._data.get("source") != key.source or self._data.get("filing_id") != key.filing_id:
            raise FilingError(
                f"{self._name}에 적힌 공시가 파일 이름의 접수번호와 다릅니다. "
                "source와 filing_id를 확인하세요."
            )
        return Sidecar(
            format=version,
            company_id=self._matching("company_id", _COMPANY_ID[key.source]),
            company_name=self._text("company_name"),
            report=self._text("report"),
            amended=self._boolean("amended"),
            period_end=self._date("period_end"),
            filed_at=self._date("filed_at"),
            received_at=self._datetime("received_at"),
            source_urls=self._texts("source_urls"),
            zip_bytes=self._count("zip_bytes"),
            zip_sha256=self._matching("zip_sha256", _SHA256).lower(),
        )

    def _format(self) -> int:
        value = self._data.get("format")
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            raise self._invalid("format")
        if value > SIDECAR_FORMAT:
            raise FilingError(
                f"{self._name}의 format이 {value}입니다. 이 버전은 {SIDECAR_FORMAT}까지 읽습니다. "
                "autoetl을 새 버전으로 올린 뒤 다시 실행하세요."
            )
        return value

    def _invalid(self, field: str) -> FilingError:
        return FilingError(f"{self._name}의 {field} 칸이 비었거나 올바르지 않습니다.")

    def _text(self, field: str) -> str | None:
        value = self._data.get(field)
        if value is None:
            return None
        if not isinstance(value, str):
            raise self._invalid(field)
        return value.strip() or None

    def _texts(self, field: str) -> tuple[str, ...]:
        value = self._data.get(field)
        if value is None:
            return ()
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise self._invalid(field)
        return tuple(value)

    def _matching(self, field: str, pattern: re.Pattern[str]) -> str:
        value = self._data.get(field)
        if not isinstance(value, str) or pattern.fullmatch(value) is None:
            raise self._invalid(field)
        return value

    def _boolean(self, field: str) -> bool | None:
        value = self._data.get(field)
        if value is not None and not isinstance(value, bool):
            raise self._invalid(field)
        return value

    def _count(self, field: str) -> int:
        value = self._data.get(field)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise self._invalid(field)
        return value

    def _date(self, field: str) -> date | None:
        value = self._text(field)
        if value is None:
            return None
        parsed = parse_date(value)
        if parsed is None:
            raise self._invalid(field)
        return parsed

    def _datetime(self, field: str) -> datetime | None:
        value = self._text(field)
        if value is None:
            return None
        try:
            # 파이썬 3.10의 fromisoformat은 UTC를 뜻하는 Z를 읽지 못한다.
            parsed = datetime.fromisoformat(re.sub(r"[Zz]$", "+00:00", value))
            if parsed.tzinfo is None:
                return parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc)
        except (ValueError, OverflowError) as exc:
            raise self._invalid(field) from exc


def parse_date(value: str) -> date | None:
    """`YYYY-MM-DD`만 날짜로 읽는다. 파이썬 버전에 따라 결과가 달라지지 않게 한다."""
    if _DATE.fullmatch(value) is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


class FilingArchive:
    """연 공시 ZIP. 파일을 디스크에 풀지 않고, 푼 크기를 세면서 읽는다."""

    def __init__(self, archive: zipfile.ZipFile, name: str, size: int, sha256: str) -> None:
        self._archive = archive
        self._remaining = MAX_TOTAL_BYTES
        self.name = name
        self.size = size
        self.sha256 = sha256
        self.members = tuple(info for info in archive.infolist() if not info.is_dir())

    def chunks(self, member: zipfile.ZipInfo) -> Iterator[bytes]:
        """파일 하나를 조각으로 읽는다. ZIP에 적힌 크기를 믿지 않고 실제로 푼 크기를 센다.

        Raises:
            FilingError: 크기 한도를 넘거나, 암호가 걸렸거나, 깨졌을 때.
        """
        if member.flag_bits & 0x1:
            raise FilingError(f"{self.name}에 암호가 걸려 있어 열 수 없습니다.")
        left = MAX_MEMBER_BYTES
        try:
            with self._archive.open(member) as stream:
                while chunk := stream.read(_CHUNK_BYTES):
                    left -= len(chunk)
                    self._remaining -= len(chunk)
                    if left < 0 or self._remaining < 0:
                        raise FilingError(f"{self.name}의 압축을 푼 크기가 한도를 넘습니다.")
                    yield chunk
        except FilingError:
            raise
        except ZIP_MEMBER_ERRORS as exc:
            raise FilingError(f"{self.name}이 손상되어 읽을 수 없습니다.") from exc


@contextmanager
def open_archive(path: Path, sidecar: Sidecar | None) -> Iterator[FilingArchive]:
    """ZIP을 연다. 설명 JSON이 있으면 크기와 해시가 같은지 먼저 확인한다.

    Raises:
        FilingError: ZIP이 아니거나, 손상됐거나, JSON에 적힌 것과 다를 때.
    """
    try:
        handle = path.open("rb")
    except OSError as exc:
        raise FilingError(f"{path.name} 파일을 읽을 수 없습니다.") from exc
    with handle:
        size, sha256 = _measure(handle, path.name)
        if sidecar is not None and (sidecar.zip_bytes, sidecar.zip_sha256) != (size, sha256):
            raise FilingError(
                f"{path.name}의 크기나 해시가 옆의 JSON에 적힌 것과 다릅니다. "
                "파일이 바뀌었거나 덜 받아졌으니 다시 받아 주세요."
            )
        try:
            archive = zipfile.ZipFile(handle)
        except ZIP_OPEN_ERRORS as exc:
            raise FilingError(f"{path.name}은 열 수 있는 ZIP 파일이 아닙니다.") from exc
        with archive:
            opened = FilingArchive(archive, path.name, size, sha256)
            if len(opened.members) > MAX_MEMBERS:
                raise FilingError(f"{path.name}에 든 파일이 {MAX_MEMBERS:,}개를 넘습니다.")
            yield opened


def _measure(handle: IO[bytes], name: str) -> tuple[int, str]:
    """파일의 크기와 SHA-256을 구하고 처음으로 되돌린다."""
    digest = hashlib.sha256()
    size = 0
    try:
        while chunk := handle.read(_CHUNK_BYTES):
            digest.update(chunk)
            size += len(chunk)
        handle.seek(0)
    except OSError as exc:
        raise FilingError(f"{name} 파일을 읽을 수 없습니다.") from exc
    return size, digest.hexdigest()
