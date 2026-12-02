"""
Time zone handling. Every datetime in IBPS is timezone-aware, in Asia/Kolkata (IST).

Indian Railways plans in IST, so:

- ``now_ist()`` replaces ``datetime.now()`` everywhere.
- ``to_ist()`` normalises a datetime: a naive value (a CSV cell, an old fixture file,
  an old database row) is read as IST wall-clock time; an aware value is converted to IST.
- ``ISTDatetime`` is the pydantic field type for domain models and API schemas, so
  every model holds IST-aware datetimes and the API returns them with a ``+05:30`` offset.

Asia/Kolkata has had no daylight-saving changes since 1945, so wall-clock arithmetic
(``dt + timedelta(...)``) on these values is always exact.
"""

from datetime import datetime
from typing import Annotated, Optional
from zoneinfo import ZoneInfo

from pydantic import AfterValidator

IST_NAME = "Asia/Kolkata"
IST = ZoneInfo(IST_NAME)


def now_ist() -> datetime:
    """The current time, IST-aware."""
    return datetime.now(IST)


def to_ist(value: datetime) -> datetime:
    """``value`` as an IST-aware datetime (naive values are taken to be IST already)."""
    if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
        return value.replace(tzinfo=IST)
    return value.astimezone(IST)


def to_ist_optional(value: Optional[datetime]) -> Optional[datetime]:
    return None if value is None else to_ist(value)


def ist_datetime(year: int, month: int, day: int, hour: int = 0, minute: int = 0, second: int = 0) -> datetime:
    """``datetime(...)`` in IST."""
    return datetime(year, month, day, hour, minute, second, tzinfo=IST)


# Pydantic field type: accepts anything pydantic parses as a datetime, stores IST-aware.
ISTDatetime = Annotated[datetime, AfterValidator(to_ist)]
