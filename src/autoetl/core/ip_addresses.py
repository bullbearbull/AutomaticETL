"""IP 주소를 알아보고 뒤쪽을 가린다. IPv4와 IPv6을 함께 다룬다."""

from __future__ import annotations

import re
from ipaddress import IPv6Address

_OCTET = r"(?:25[0-5]|2[0-4]\d|[01]?\d\d?)"
# `192.0.2.8`, `192.0.2.8:443`, `192.0.2.0/24`
_IPV4_RE = re.compile(rf"(?:{_OCTET}\.){{3}}{_OCTET}(?::\d{{1,5}}|/\d{{1,2}})?")
# `2001:db8::8`, `fe80::1%eth0`, `2001:db8::/32`
_IPV6_RE = re.compile(r"([0-9A-Fa-f:.]+)(?:%[^/\s]+)?(?:/\d{1,3})?")
# `[2001:db8::8]:443`
_BRACKETED_IPV6_RE = re.compile(r"\[([0-9A-Fa-f:.]+)(?:%[^\]\s]+)?\](?::\d{1,5})?")
# `50:06:01:60:3b:20:18:5d`처럼 두 자리씩 여덟 묶음인 장비 번호는 IPv6 주소가 아니다.
_HARDWARE_ID_RE = re.compile(r"(?:[0-9A-Fa-f]{2}:){7}[0-9A-Fa-f]{2}")


def _ipv6(text: str) -> IPv6Address | None:
    if ":" not in text or _HARDWARE_ID_RE.fullmatch(text):
        return None
    matched = _IPV6_RE.fullmatch(text) or _BRACKETED_IPV6_RE.fullmatch(text)
    try:
        return IPv6Address(matched[1]) if matched else None
    except ValueError:
        return None


def is_ip_address(text: str) -> bool:
    """IP 주소 하나인지 본다. 뒤에 포트나 네트워크 길이가 붙은 것도 주소로 본다."""
    return _IPV4_RE.fullmatch(text) is not None or _ipv6(text) is not None


def mask_ip_address(text: str) -> str | None:
    """IPv4는 마지막 숫자를, IPv6은 앞의 세 묶음 뒤를 가린다. 모양이 다르면 ``None``."""
    address = _ipv6(text)
    if address is not None and address.ipv4_mapped is None:
        kept = address.packed[:6].hex(":", 2).split(":")
        return ":".join(f"{int(group, 16):x}" for group in kept) + ":***"
    if address is not None:
        text = f"::ffff:{address.ipv4_mapped}"
    parts = text.split(".")
    return ".".join((*parts[:3], "***")) if len(parts) == 4 else None


__all__ = ["is_ip_address", "mask_ip_address"]
