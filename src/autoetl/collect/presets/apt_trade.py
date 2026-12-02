"""국토교통부 아파트 매매 실거래가 상세 프리셋 — 법정동·계약월별 거래 수집."""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from autoetl.collect.client import RateLimiter, Transport, write_rows_csv
from autoetl.collect.presets.data_go_kr import DataGoKrClient

SERVICE_PATH = "/1613000/RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev"
CSV_NAME = "apt_trades.csv"

_LAWD_CD_PATTERN = re.compile(r"\d{5}", re.ASCII)
_DEAL_YMD_PATTERN = re.compile(r"(\d{4})(\d{2})", re.ASCII)


def apt_trades(
    lawd_cd: str,
    deal_ymd: str,
    *,
    api_key: str | None = None,
    transport: Transport | None = None,
    limiter: RateLimiter | None = None,
) -> list[dict[str, Any]]:
    """한 지역·한 달의 아파트 매매 실거래를 모두 읽는다.

    응답 필드 이름과 금액 표기(`"82,500"`)는 바꾸지 않고 그대로 둔다.
    """
    client = DataGoKrClient(api_key, transport=transport, limiter=limiter)
    return _fetch_month(client, lawd_cd, deal_ymd)


def collect_apt_trades(
    out_dir: Path,
    *,
    lawd_cd: str,
    deal_ymds: str | Sequence[str],
    api_key: str | None = None,
    transport: Transport | None = None,
    limiter: RateLimiter | None = None,
) -> Path:
    """여러 달의 아파트 매매 실거래를 모아 `apt_trades.csv` 하나로 저장한다.

    `deal_ymds`는 `YYYYMM` 문자열 하나나 그 목록이다. 저장한 파일 경로를 돌려준다.
    """
    client = DataGoKrClient(api_key, transport=transport, limiter=limiter)
    months = [deal_ymds] if isinstance(deal_ymds, str) else list(deal_ymds)
    rows = [row for month in months for row in _fetch_month(client, lawd_cd, month)]
    return write_rows_csv(rows, Path(out_dir) / CSV_NAME)


def _fetch_month(client: DataGoKrClient, lawd_cd: str, deal_ymd: str) -> list[dict[str, Any]]:
    """한 달치 실거래를 요청해 행 목록으로 돌려준다."""
    params = {"LAWD_CD": _check_lawd_cd(lawd_cd), "DEAL_YMD": _check_deal_ymd(deal_ymd)}
    return client.get_items(SERVICE_PATH, params)


def _check_lawd_cd(value: str) -> str:
    """법정동코드 앞 5자리(숫자)인지 확인하고 다듬은 값을 돌려준다."""
    code = value.strip()
    if _LAWD_CD_PATTERN.fullmatch(code) is None:
        raise ValueError("LAWD_CD는 숫자 5자리여야 합니다.")
    return code


def _check_deal_ymd(value: str) -> str:
    """계약년월이 `YYYYMM` 6자리이고 월이 01~12인지 확인한다."""
    ymd = value.strip()
    match = _DEAL_YMD_PATTERN.fullmatch(ymd)
    if match is None or not 1 <= int(match.group(2)) <= 12:
        raise ValueError("DEAL_YMD는 YYYYMM 6자리이고 월이 01~12여야 합니다.")
    return ymd
