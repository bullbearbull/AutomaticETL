"""기상청 단기예보 조회서비스 프리셋 — 발표일자·발표시각·격자별 예보 수집."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from autoetl.collect.client import RateLimiter, Transport, write_rows_csv
from autoetl.collect.presets.data_go_kr import DataGoKrClient

SERVICE_PATH = "/1360000/VilageFcstInfoService_2.0/getVilageFcst"
CSV_NAME = "village_forecast.csv"
DATA_TYPE = "JSON"

#: 단기예보 발표 시각 — 하루 여덟 번, 2시간 간격.
BASE_TIMES = ("0200", "0500", "0800", "1100", "1400", "1700", "2000", "2300")

_DATE_PATTERN = re.compile(r"\d{8}", re.ASCII)
_GRID_PATTERN = re.compile(r"\d+", re.ASCII)


def village_forecast(
    base_date: str,
    base_time: str,
    nx: int | str,
    ny: int | str,
    *,
    api_key: str | None = None,
    transport: Transport | None = None,
    limiter: RateLimiter | None = None,
) -> list[dict[str, Any]]:
    """한 발표 시각·한 격자의 단기예보를 모두 읽는다.

    위경도를 격자로 바꾸는 일은 부르는 쪽 몫이다.
    """
    client = DataGoKrClient(api_key, transport=transport, limiter=limiter)
    return _fetch(client, base_date, base_time, nx, ny)


def collect_village_forecast(
    out_dir: Path,
    *,
    base_date: str,
    base_time: str,
    nx: int | str,
    ny: int | str,
    api_key: str | None = None,
    transport: Transport | None = None,
    limiter: RateLimiter | None = None,
) -> Path:
    """단기예보를 받아 `village_forecast.csv`로 저장하고 경로를 돌려준다."""
    client = DataGoKrClient(api_key, transport=transport, limiter=limiter)
    rows = _fetch(client, base_date, base_time, nx, ny)
    return write_rows_csv(rows, Path(out_dir) / CSV_NAME)


def _fetch(
    client: DataGoKrClient,
    base_date: str,
    base_time: str,
    nx: int | str,
    ny: int | str,
) -> list[dict[str, Any]]:
    """확인한 인자로 단기예보 한 건을 요청한다."""
    params = {
        "base_date": _check_base_date(base_date),
        "base_time": _check_base_time(base_time),
        "nx": str(_grid_value(nx, "nx")),
        "ny": str(_grid_value(ny, "ny")),
    }
    return client.get_items(SERVICE_PATH, params, data_type=DATA_TYPE)


def _check_base_date(value: str) -> str:
    """발표일자가 `YYYYMMDD` 8자리 숫자인지 확인한다."""
    date = value.strip()
    if _DATE_PATTERN.fullmatch(date) is None:
        raise ValueError("base_date는 YYYYMMDD 8자리 숫자여야 합니다.")
    return date


def _check_base_time(value: str) -> str:
    """발표시각이 문서의 여덟 시각 가운데 하나인지 확인한다."""
    time = value.strip()
    if time not in BASE_TIMES:
        raise ValueError(f"base_time은 {', '.join(BASE_TIMES)} 중 하나여야 합니다.")
    return time


def _grid_value(value: int | str, name: str) -> int:
    """격자 좌표를 0 이상의 정수로 바꾼다. 정수가 아니거나 음수면 `ValueError`."""
    if isinstance(value, bool):
        raise ValueError(f"{name}는 정수여야 합니다.")
    if isinstance(value, int):
        if value < 0:
            raise ValueError(f"{name}는 0 이상의 정수여야 합니다.")
        return value
    text = value.strip()
    if _GRID_PATTERN.fullmatch(text) is None:
        raise ValueError(f"{name}는 정수여야 합니다.")
    return int(text)
