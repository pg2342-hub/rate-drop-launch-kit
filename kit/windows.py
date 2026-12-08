"""Call windows: may the agent call a borrower in state S at time t?"""
from datetime import datetime, timedelta, date
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo
import yaml

ROOT = Path(__file__).resolve().parents[1]
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


@lru_cache()
def rules():
    return yaml.safe_load(open(ROOT / "config" / "call_rules.yml"))


def us_holidays(year):
    """Federal holidays (actual and observed dates) used for the 'no calls on holidays' states."""
    def nth(month, weekday, n):
        d = date(year, month, 1)
        while d.weekday() != weekday:
            d += timedelta(days=1)
        return d + timedelta(weeks=n - 1)

    def last(month, weekday):
        d = date(year, month + 1, 1) - timedelta(days=1) if month < 12 else date(year, 12, 31)
        while d.weekday() != weekday:
            d -= timedelta(days=1)
        return d

    def observed(d):
        if d.weekday() == 5:
            return d - timedelta(days=1)
        if d.weekday() == 6:
            return d + timedelta(days=1)
        return d

    fixed = [date(year, 1, 1), date(year, 6, 19), date(year, 7, 4), date(year, 11, 11), date(year, 12, 25)]
    days = {nth(1, 0, 3), nth(2, 0, 3), last(5, 0), nth(9, 0, 1), nth(10, 0, 2), nth(11, 3, 4)}
    # Block both the actual date and the observed weekday, since state rules name the holiday itself.
    for d in fixed:
        days |= {d, observed(d)}
    if date(year + 1, 1, 1).weekday() == 5:   # next New Year's Day observed on Dec 31
        days.add(date(year, 12, 31))
    return days


def day_window(state, d):
    """(start_hour, end_hour) local, or None if no calls that day."""
    r = rules()
    st = r["states"].get(state)
    fed = r["federal"]["hours"]
    if not st:
        return tuple(fed)
    wd = DAYS[d.weekday()]
    if d in us_holidays(d.year) and "holidays" in st:
        h = st["holidays"]
        return None if h == "none" else tuple(h)
    if "all" in st:
        w = st["all"]
    elif wd == "sun" and "sun" in st:
        w = st["sun"]
    elif wd == "sat" and "sat" in st:
        w = st["sat"]
    elif wd in ("mon", "tue", "wed", "thu", "fri") and "weekday" in st:
        w = st["weekday"]
    elif wd != "sun" and "mon_sat" in st:
        w = st["mon_sat"]
    else:
        w = fed
    if w == "none":
        return None
    # never wider than federal
    return (max(w[0], fed[0]), min(w[1], fed[1]))


def zones(state):
    return rules()["tz"].get(state, ["America/New_York"])


def allowed(state, when_utc):
    """True if a call at when_utc (aware datetime) is inside the window in every zone of the state."""
    for z in zones(state):
        local = when_utc.astimezone(ZoneInfo(z))
        w = day_window(state, local.date())
        if w is None:
            return False
        hour = local.hour + local.minute / 60
        if not (w[0] <= hour < w[1]):
            return False
    return True


def cap_24h(state):
    return rules()["states"].get(state, {}).get("cap_24h")


def weekly_hours(state, monday=date(2027, 1, 11)):
    """Callable hours in a normal (holiday-free) week, strictest zone reading."""
    from datetime import timezone
    start = datetime.combine(monday, datetime.min.time(), tzinfo=ZoneInfo("UTC")) - timedelta(hours=12)
    steps = 0
    t = start
    end = start + timedelta(days=8)
    while t < end:
        # count 15-minute slots whose local date (first zone) falls in Mon..Sun
        local = t.astimezone(ZoneInfo(zones(state)[0]))
        if monday <= local.date() < monday + timedelta(days=7) and allowed(state, t):
            steps += 1
        t += timedelta(minutes=15)
    return steps / 4


def next_allowed(state, after_utc):
    t = after_utc.replace(second=0, microsecond=0)
    t += timedelta(minutes=(15 - t.minute % 15) % 15)
    for _ in range(4 * 24 * 8):
        if allowed(state, t):
            return t
        t += timedelta(minutes=15)
    return None
