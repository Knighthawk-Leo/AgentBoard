"""Time handling: UTC everywhere, clock-skew guard, and temporal-expression parsing for time-anchored recall."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

UTC = timezone.utc
_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_UNITS = {
    "minute": timedelta(minutes=1),
    "min": timedelta(minutes=1),
    "hour": timedelta(hours=1),
    "hr": timedelta(hours=1),
    "day": timedelta(days=1),
    "week": timedelta(weeks=1),
    "month": timedelta(days=30),
}


def utcnow() -> datetime:
    return datetime.now(UTC)


def ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def iso(dt: datetime | None) -> str | None:
    dt = ensure_utc(dt)
    return dt.isoformat().replace("+00:00", "Z") if dt else None


def ts(dt: datetime) -> float:
    return ensure_utc(dt).timestamp()  # type: ignore[union-attr]


def from_ts(value: float) -> datetime:
    return datetime.fromtimestamp(value, UTC)


def guard_occurred_at(
    occurred: datetime | None, received: datetime, future_s: int, past_s: int
) -> tuple[datetime, bool]:
    """Clamp agent-supplied event time so a skewed agent clock cannot corrupt memory timelines."""
    if occurred is None:
        return received, False
    occurred = ensure_utc(occurred)  # type: ignore[assignment]
    delta = (occurred - received).total_seconds()  # type: ignore[operator]
    if delta > future_s or -delta > past_s:
        return received, True
    return occurred, False  # type: ignore[return-value]


def _day_start(dt: datetime) -> datetime:
    return dt.replace(hour=0, minute=0, second=0, microsecond=0)


def parse_temporal(text: str, anchor: datetime) -> tuple[datetime, datetime] | None:
    """Resolve phrases like 'yesterday', 'last 3 days', 'since monday' against the query timestamp.

    Returns a [start, end] window in UTC, or None if the text has no temporal expression.
    """
    t = (text or "").lower()
    anchor = ensure_utc(anchor)  # type: ignore[assignment]
    today = _day_start(anchor)

    m = re.search(r"\bsince\s+(\d{4}-\d{2}-\d{2})", t)
    if m:
        try:
            return datetime.fromisoformat(m.group(1)).replace(tzinfo=UTC), anchor
        except ValueError:
            pass
    m = re.search(r"\bon\s+(\d{4}-\d{2}-\d{2})", t)
    if m:
        try:
            d = datetime.fromisoformat(m.group(1)).replace(tzinfo=UTC)
            return d, d + timedelta(days=1)
        except ValueError:
            pass
    m = re.search(r"\b(?:last|past)\s+(\d+)\s*(minute|min|hour|hr|day|week|month)s?\b", t)
    if m:
        return anchor - int(m.group(1)) * _UNITS[m.group(2)], anchor
    m = re.search(r"\b(last|past)\s+(hour|day|week|month)\b", t)
    # "past week" is a rolling window; "last week" / "last month" are calendar periods (handled below).
    if m and not (m.group(1) == "last" and m.group(2) in ("week", "month")):
        return anchor - _UNITS[m.group(2)], anchor
    if re.search(r"\bsince\s+yesterday\b", t):
        return today - timedelta(days=1), anchor
    if re.search(r"\byesterday\b", t):
        return today - timedelta(days=1), today
    if re.search(r"\btoday\b|\bthis morning\b|\bso far\b", t):
        return today, anchor
    m = re.search(r"\bsince\s+(?:last\s+)?(" + "|".join(_WEEKDAYS) + r")\b", t)
    if m:
        back = (anchor.weekday() - _WEEKDAYS.index(m.group(1))) % 7 or 7
        return today - timedelta(days=back), anchor
    week_start = today - timedelta(days=anchor.weekday())
    if re.search(r"\bthis week\b", t):
        return week_start, anchor
    if re.search(r"\blast week\b", t):
        return week_start - timedelta(weeks=1), week_start
    month_start = today.replace(day=1)
    if re.search(r"\bthis month\b", t):
        return month_start, anchor
    if re.search(r"\blast month\b", t):
        prev = (month_start - timedelta(days=1)).replace(day=1)
        return prev, month_start
    if re.search(r"\bjust now\b", t):
        return anchor - timedelta(hours=1), anchor
    if re.search(r"\brecent(ly)?\b|\blately\b|\blatest\b|\bwhat changed\b", t):
        return anchor - timedelta(hours=24), anchor
    return None
