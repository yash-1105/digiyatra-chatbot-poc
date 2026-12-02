"""Exact display formatting for quantities already identified by the answer pipeline."""

import re
from decimal import Decimal

_SCALES = {
    "lakh": Decimal(100_000), "crore": Decimal(10_000_000),
    "million": Decimal(1_000_000), "billion": Decimal(1_000_000_000),
}
_HINDI = {"lakh": "लाख", "crore": "करोड़", "million": "मिलियन", "billion": "अरब"}
_FORMAT = re.compile(r"\b(?:in|using|as)\s+(lakhs?|crores?|millions?|billions?|(?:an?\s+)?exact (?:count|number)|(?:raw|whole) numbers?)\b", re.I)


def requested_scale(question: str) -> str | None:
    if match := _FORMAT.search(question):
        unit = match[1].lower().rstrip("s")
        return unit if unit in _SCALES else "exact"
    if match := re.search(r"(लाख|करोड़|करोड|मिलियन|बिलियन|अरब)\s+में", question):
        return {"लाख":"lakh", "करोड़":"crore", "करोड":"crore", "मिलियन":"million",
                "बिलियन":"billion", "अरब":"billion"}[match[1]]
    return None


def plain(value: Decimal) -> str:
    whole, dot, fraction = format(value, "f").partition(".")
    return whole + (dot + fraction.rstrip("0") if fraction.rstrip("0") else "")


def indian_group(value: Decimal) -> str:
    whole, dot, fraction = plain(abs(value)).partition(".")
    prefix, tail = whole[:-3], whole[-3:]
    while prefix:
        tail = prefix[-2:] + "," + tail
        prefix = prefix[:-2]
    return ("-" if value < 0 else "") + tail + dot + fraction


def quantity(value: Decimal, *, hi: bool = False, scale: str | None = None, exact: bool = False) -> str:
    if scale == "exact" or (exact and scale is None):
        return indian_group(value)
    if scale is None:
        magnitude = abs(value)
        scale = "crore" if magnitude >= _SCALES["crore"] else "lakh" if magnitude >= _SCALES["lakh"] else None
    if scale is None:
        return indian_group(value)
    return f"{plain(value / _SCALES[scale])} {_HINDI[scale] if hi else scale}"
