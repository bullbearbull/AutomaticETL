"""XBRL 값 파일 읽기의 기간, 단위, 이름 공간 접두어를 본다."""

from __future__ import annotations

from datetime import date

import pytest

from autoetl.xbrl.instance import Instance, InstanceHandler
from autoetl.xbrl.models import FilingError
from autoetl.xbrl.xml_stream import read_xml
from tests import _xbrl_helpers as x


def _parse(body: str, namespaces: dict[str, str] | None = None) -> Instance:
    handler = InstanceHandler("값 파일")
    content = x.instance(body, namespaces or x.SEC_NAMESPACES)
    read_xml([content.encode()], handler, name="값 파일")
    return handler.result()


@pytest.mark.parametrize(
    "period",
    [
        "2099-12-31T99:99:99",
        "2099-12-31T12:60:00",
        "2099-12-31T24:00:01",
        "2099-12-31T12:00:00+99:99",
        "2099-12-31T12:00:00+14:01",
    ],
)
def test_period_with_impossible_time_is_refused(period: str) -> None:
    with pytest.raises(FilingError):
        _parse(x.context("c", period))


def test_midnight_at_the_end_of_the_day_starts_the_next_day() -> None:
    duration = _parse(x.context("c", "2099-01-01T24:00:00/2099-12-31"))
    instant = _parse(x.context("c", "2099-12-31T24:00:00"))
    leap = _parse(x.context("c", "2099-12-31T23:59:60"))
    assert duration.contexts["c"].period_start == date(2099, 1, 2)
    assert instant.contexts["c"].period_end == date(2099, 12, 31)
    assert leap.contexts["c"].period_end == date(2099, 12, 31)


def test_measure_namespace_is_not_mixed_up() -> None:
    body = (
        x.unit("usd", "iso4217:USD")
        + x.unit("own", "acme:USD")
        + x.unit("per-own", "iso4217:USD", per="acme:shares")
        + x.unit("per-share", "iso4217:USD", per="xbrli:shares")
        + '<xbrli:unit id="eur" xmlns:cur="http://www.xbrl.org/2003/iso4217">'
        "<xbrli:measure>cur:EUR</xbrli:measure></xbrli:unit>"
    )
    units = _parse(body).units
    assert {name: unit.label() for name, unit in units.items()} == {
        "usd": "USD",
        "own": "acme:USD",
        "per-own": "USD/acme:shares",
        "per-share": "USD/shares",
        "eur": "EUR",
    }


def test_prefix_declared_later_is_used_for_the_same_namespace() -> None:
    namespaces = {prefix: uri for prefix, uri in x.SEC_NAMESPACES.items() if prefix != "acme"}
    body = (
        x.context("c", "2099-12-31")
        + x.unit("usd", "iso4217:USD")
        + f'<Profit xmlns="{x.ACME}" contextRef="c" unitRef="usd">1</Profit>'
        + f'<acme:Profit xmlns:acme="{x.ACME}" contextRef="c" unitRef="usd">2</acme:Profit>'
    )
    facts = _parse(body, namespaces).facts
    assert [(fact.name.namespace, fact.name.prefix, fact.name.local) for fact in facts] == [
        (x.ACME, "acme", "Profit"),
        (x.ACME, "acme", "Profit"),
    ]
