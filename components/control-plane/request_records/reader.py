"""What a gateway's export is read into, and the bounds every value must meet.

A reader is a function ``read(body) -> list[Record]`` for one gateway's format
(``integrations.gateway.selection.record_reader``). This module and a reader
need neither Django nor a database.
"""

import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

MAX_RECORDS = 600
MAX_ATTRIBUTES = 64
MAX_DEPTH = 10
MAX_TOKENS = 10_000_000
MAX_PRICE = Decimal(10_000)
ID_TEXT = re.compile(r"[0-9a-f]{32}")
PRICE_TEXT = re.compile(r"\d+(\.\d+)?", re.ASCII)
PRICE_CHARACTERS = 40

# Why a whole record is refused.
NO_ID = "no_id"
CONTENT = "content_field"
OVER_LIMIT = "over_limit"
MALFORMED = "malformed"


class BadPost(Exception):
    """The body is not this gateway's export. It carries no part of the body."""


class TooManyRecords(Exception):
    pass


@dataclass(frozen=True)
class Record:
    """One record. With ``refusal`` set, nothing else in it is used.

    Every value is None when it is absent or out of bounds. ``notes`` are names
    of counts, never a name or value taken from the record.
    """

    refusal: str | None = None
    request_id: str | None = None
    provider: str = "other"
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_creation_tokens: int | None = None
    reasoning_tokens: int | None = None
    price_usd: Decimal | None = None
    status: int | None = None
    time: datetime | None = None
    notes: tuple = ()


def tokens(value):
    return value if type(value) is int and 0 <= value <= MAX_TOKENS else None


def status(value):
    return value if type(value) is int and 100 <= value <= 599 else None


def price(text):
    """A price written as a plain decimal number; checked before it is one."""
    if not isinstance(text, str) or len(text) > PRICE_CHARACTERS:
        return None
    if not PRICE_TEXT.fullmatch(text):
        return None
    value = Decimal(text)
    return value.quantize(Decimal("0.0000000001")) if value <= MAX_PRICE else None
