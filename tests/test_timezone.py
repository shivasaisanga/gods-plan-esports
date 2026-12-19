from datetime import datetime
from app.utils.helpers import parse_dt
from app.utils.tz import fmt_input, fmt_local, tz_label


def test_ist_roundtrip_and_storage_is_utc():
    stored = parse_dt("2026-12-19T20:08")           # typed in IST
    assert stored == datetime(2026, 12, 19, 14, 38)  # stored as UTC (IST = UTC+5:30)
    assert fmt_input(stored) == "2026-12-19T20:08"   # shown back in IST
    assert fmt_local(stored, "%H:%M") == "20:08" and tz_label() == "IST"


def test_other_timezone_via_env(monkeypatch):
    monkeypatch.setenv("APP_TIMEZONE", "UTC")
    assert parse_dt("2026-12-19T20:08") == datetime(2026, 12, 19, 20, 8) and tz_label() == "UTC"
