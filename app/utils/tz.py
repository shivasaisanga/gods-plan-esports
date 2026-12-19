"""Timezone helpers. The database always stores naive UTC; people see and type times in APP_TIMEZONE (default India, IST)."""
import os
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None

_IST_NAMES = ("Asia/Kolkata", "Asia/Calcutta")


def tz_name():
    return os.getenv("APP_TIMEZONE", "Asia/Kolkata")


def local_tz():
    name = tz_name()
    if ZoneInfo:
        try:
            return ZoneInfo(name)
        except Exception:
            pass
    if name in _IST_NAMES:
        return timezone(timedelta(hours=5, minutes=30), "IST")
    return timezone.utc


def tz_label():
    name = tz_name()
    if name in _IST_NAMES:
        return "IST"
    if name.upper() == "UTC":
        return "UTC"
    return datetime.now(local_tz()).tzname() or name


def to_local(dt):
    """Naive UTC datetime -> aware local datetime."""
    return dt.replace(tzinfo=timezone.utc).astimezone(local_tz())


def local_to_utc(dt):
    """Naive local datetime (what a person typed) -> naive UTC for storage."""
    return dt.replace(tzinfo=local_tz()).astimezone(timezone.utc).replace(tzinfo=None)


def fmt_local(dt, fmt="%d %b %Y, %H:%M"):
    return to_local(dt).strftime(fmt) if dt else ""


def fmt_input(dt):
    """Value for <input type=datetime-local> in local time."""
    return fmt_local(dt, "%Y-%m-%dT%H:%M") if dt else ""
