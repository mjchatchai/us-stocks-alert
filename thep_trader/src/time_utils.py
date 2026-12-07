"""
America/New_York (ET) timezone, NYSE trading session checks, and closed-bar
anti-repainting helpers for Bot 7: Thep Trader.
"""

from datetime import date, datetime, time as dt_time, timedelta
from typing import Optional
from zoneinfo import ZoneInfo
import pandas as pd

NY_TZ = ZoneInfo("America/New_York")

INTERVAL_MINUTES = {
    "1m": 1,
    "2m": 2,
    "5m": 5,
    "15m": 15,
    "30m": 30,
    "60m": 60,
    "1h": 60,
}


def now_ny() -> datetime:
    """Return current timezone-aware datetime in America/New_York."""
    return datetime.now(NY_TZ)


def today_ny() -> date:
    """Return current calendar date in America/New_York."""
    return now_ny().date()


def to_ny_datetime(dt: Optional[datetime] = None) -> datetime:
    """Convert any datetime to America/New_York; treat naive datetimes as NY wall-clock."""
    if dt is None:
        return now_ny()
    if isinstance(dt, pd.Timestamp):
        if dt.tzinfo is None:
            return dt.tz_localize(NY_TZ).to_pydatetime()
        return dt.tz_convert(NY_TZ).to_pydatetime()
    if dt.tzinfo is None:
        return dt.replace(tzinfo=NY_TZ)
    return dt.astimezone(NY_TZ)


def format_ny_timestamp(dt: Optional[datetime] = None) -> str:
    """Format a datetime as 'YYYY-MM-DD HH:MM ET'."""
    return to_ny_datetime(dt).strftime("%Y-%m-%d %H:%M ET")


def _easter_sunday(year: int) -> date:
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def _observed_holiday(d: date) -> date:
    if d.weekday() == 5:
        return d - timedelta(days=1)
    if d.weekday() == 6:
        return d + timedelta(days=1)
    return d


def _nth_weekday_of_month(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + (n - 1) * 7)


def _last_weekday_of_month(year: int, month: int, weekday: int) -> date:
    if month == 12:
        next_first = date(year + 1, 1, 1)
    else:
        next_first = date(year, month + 1, 1)
    last_day = next_first - timedelta(days=1)
    offset = (last_day.weekday() - weekday) % 7
    return last_day - timedelta(days=offset)


def is_us_market_holiday(d: date) -> bool:
    """Return True if date d is a standard NYSE full-day holiday."""
    y = d.year
    holidays = {
        _observed_holiday(date(y, 1, 1)),
        _observed_holiday(date(y + 1, 1, 1)),
        _nth_weekday_of_month(y, 1, 0, 3),
        _nth_weekday_of_month(y, 2, 0, 3),
        _easter_sunday(y) - timedelta(days=2),
        _last_weekday_of_month(y, 5, 0),
        _observed_holiday(date(y, 7, 4)),
        _nth_weekday_of_month(y, 9, 0, 1),
        _nth_weekday_of_month(y, 11, 3, 4),
        _observed_holiday(date(y, 12, 25)),
    }
    if y >= 2021:
        holidays.add(_observed_holiday(date(y, 6, 19)))
    return d in holidays


def is_nyse_regular_session(dt: Optional[datetime] = None, grace_after_close_min: int = 20) -> bool:
    """
    Return True if dt falls on a US market trading day during regular session
    09:30 ET through 16:00 ET (+ optional post-close grace window so the final 15:45-16:00 bar is scanned).
    """
    target = to_ny_datetime(dt)
    if target.weekday() >= 5:
        return False
    if is_us_market_holiday(target.date()):
        return False
    open_dt = target.replace(hour=9, minute=30, second=0, microsecond=0)
    close_dt = target.replace(hour=16, minute=0, second=0, microsecond=0) + timedelta(minutes=grace_after_close_min)
    return open_dt <= target <= close_dt


def normalize_regular_closed_bars(
    df: pd.DataFrame,
    interval: str = "15m",
    ref_now: Optional[datetime] = None,
) -> pd.DataFrame:
    """
    Normalize DataFrame index to America/New_York, retain only NYSE Regular Trading Hours
    [09:30, 16:00) bars, and drop any still-forming candle so THEP MACD 4/9/4 never repaints.
    """
    if df is None or df.empty:
        return pd.DataFrame()

    out = df.copy()
    if out.columns.nlevels > 1:
        out.columns = out.columns.get_level_values(0)

    if not isinstance(out.index, pd.DatetimeIndex):
        out.index = pd.to_datetime(out.index, utc=True)

    if out.index.tz is None:
        out.index = out.index.tz_localize(NY_TZ)
    else:
        out.index = out.index.tz_convert(NY_TZ)

    out = out[~out.index.duplicated(keep="last")].sort_index()

    # Keep regular trading hours [09:30, 16:00) Mon-Fri for intraday intervals
    bar_minutes = INTERVAL_MINUTES.get(interval.lower(), 0)
    if bar_minutes > 0:
        weekdays = out.index.weekday < 5
        times = out.index.time
        in_rth = (times >= dt_time(9, 30)) & (times < dt_time(16, 0))
        out = out[weekdays & in_rth]

        # Anti-repaint: drop the last bar if its close time is still in the future
        now_et = to_ny_datetime(ref_now)
        bar_delta = timedelta(minutes=bar_minutes)
        if not out.empty:
            last_bar_end = out.index[-1].to_pydatetime() + bar_delta
            if last_bar_end > now_et:
                out = out.iloc[:-1]

    required_cols = [c for c in ("Open", "High", "Low", "Close") if c in out.columns]
    if required_cols:
        out = out.dropna(subset=required_cols)

    return out
