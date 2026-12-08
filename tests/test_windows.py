from datetime import datetime, date
from zoneinfo import ZoneInfo
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kit import windows as w

UTC = ZoneInfo("UTC")


def at(state, tz, y, m, d, hh, mm=0):
    return w.allowed(state, datetime(y, m, d, hh, mm, tzinfo=ZoneInfo(tz)).astimezone(UTC))


def test_federal_default():
    assert at("NY", "America/New_York", 2026, 12, 15, 8, 0)
    assert at("NY", "America/New_York", 2026, 12, 15, 20, 45)
    assert not at("NY", "America/New_York", 2026, 12, 15, 21, 0)
    assert not at("NY", "America/New_York", 2026, 12, 15, 7, 59)


def test_florida_8pm_and_two_zones():
    assert not at("FL", "America/New_York", 2026, 12, 15, 20, 30)
    # 8:30 a.m. Eastern is 7:30 a.m. in the Panhandle: not yet allowed statewide
    assert not at("FL", "America/New_York", 2026, 12, 15, 8, 30)
    assert at("FL", "America/New_York", 2026, 12, 15, 9, 0)
    assert w.cap_24h("FL") == 3


def test_texas_sunday_noon():
    assert not at("TX", "America/Chicago", 2026, 12, 13, 10, 0)
    # noon Central is 11 a.m. Mountain (El Paso), so 1 p.m. Central is the first allowed
    assert not at("TX", "America/Chicago", 2026, 12, 13, 12, 30)
    assert at("TX", "America/Chicago", 2026, 12, 13, 13, 0)


def test_sunday_and_holiday_bans():
    assert not at("AL", "America/Chicago", 2026, 12, 13, 14, 0)
    assert not at("LA", "America/Chicago", 2026, 12, 25, 14, 0)   # Christmas
    assert at("LA", "America/Chicago", 2026, 12, 24, 14, 0)


def test_rhode_island_short_days():
    assert not at("RI", "America/New_York", 2026, 12, 15, 18, 30)
    assert at("RI", "America/New_York", 2026, 12, 12, 16, 30)     # Saturday
    assert not at("RI", "America/New_York", 2026, 12, 12, 17, 30)


def test_weekly_hours():
    assert w.weekly_hours("NY") == 91
    assert w.weekly_hours("RI") == 52
    assert w.weekly_hours("FL") < w.weekly_hours("GA")


def test_next_allowed_after_florida_evening():
    t = datetime(2026, 12, 15, 20, 30, tzinfo=ZoneInfo("America/New_York")).astimezone(UTC)
    n = w.next_allowed("FL", t).astimezone(ZoneInfo("America/New_York"))
    assert (n.date(), n.hour) == (date(2026, 12, 16), 9)


def test_weekend_holidays_block_actual_and_observed():
    from datetime import datetime, date
    from zoneinfo import ZoneInfo
    from kit import windows
    def at(y, m, d, h, tz="America/New_York"):
        return datetime(y, m, d, h, tzinfo=ZoneInfo(tz)).astimezone(ZoneInfo("UTC"))
    assert not windows.allowed("PA", at(2027, 12, 25, 12))   # Saturday Christmas
    assert not windows.allowed("PA", at(2027, 12, 24, 12))   # observed Friday
    assert not windows.allowed("PA", at(2027, 12, 31, 12))   # New Year's 2028 observed
    assert not windows.allowed("UT", at(2026, 7, 4, 12, "America/Denver"))
    assert windows.allowed("PA", at(2027, 12, 28, 12))
    assert date(2022, 12, 25) in windows.us_holidays(2022)
