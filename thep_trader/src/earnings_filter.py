"""
Earnings Announcement Blackout Filter for Bot 7: Thep Trader.
Prevents opening overnight swing trades right before binary earnings releases.
"""

from datetime import date, datetime
import re
from typing import Any, Dict, List, Optional
import numpy as np
import pandas as pd
import yfinance as yf

from .time_utils import NY_TZ, today_ny

ETF_TICKERS = {"SPY", "QQQ", "IWM", "DIA", "SOXL", "TQQQ", "SQQQ", "XLK", "XLF", "XLE"}


def _coerce_to_date(val: Any) -> Optional[date]:
    if val is None or isinstance(val, bool) or isinstance(val, (int, float, np.number)):
        return None
    try:
        if pd.isna(val):
            return None
    except (TypeError, ValueError):
        pass

    if isinstance(val, pd.Timestamp):
        return val.tz_convert(NY_TZ).date() if val.tzinfo is not None else val.date()
    if isinstance(val, datetime):
        return val.astimezone(NY_TZ).date() if val.tzinfo is not None else val.date()
    if isinstance(val, date):
        return val
    if isinstance(val, np.datetime64):
        ts = pd.Timestamp(val)
        return None if pd.isna(ts) else ts.date()
    if isinstance(val, str):
        s = val.strip()
        if not s or s.lower() in {"nat", "nan", "none", "null", "n/a"}:
            return None
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
            try:
                return date.fromisoformat(s)
            except ValueError:
                return None
        ts = pd.to_datetime(s, errors="coerce")
        if pd.isna(ts):
            return None
        return ts.tz_convert(NY_TZ).date() if ts.tzinfo is not None else ts.date()
    return None


def _extract_dates(raw: Any) -> List[date]:
    out: List[date] = []
    if isinstance(raw, (list, tuple, set, pd.Series, pd.Index, np.ndarray)):
        for item in raw:
            d = _coerce_to_date(item)
            if d is not None:
                out.append(d)
    else:
        d = _coerce_to_date(raw)
        if d is not None:
            out.append(d)
    return out


class EarningsBlackoutChecker:
    """Caches earnings calendar checks within a scan cycle."""

    def __init__(self, days_before: int = 2, days_after: int = 1, enabled: bool = True):
        self.days_before = max(0, int(days_before))
        self.days_after = max(0, int(days_after))
        self.enabled = bool(enabled)
        self._cache: Dict[str, List[date]] = {}

    def _fetch_earnings_dates(self, ticker: str) -> List[date]:
        sym = ticker.upper().strip()
        if sym in ETF_TICKERS:
            return []
        if sym in self._cache:
            return self._cache[sym]

        found: List[date] = []
        try:
            tk = yf.Ticker(sym)
            cal = getattr(tk, "calendar", None)
            if isinstance(cal, dict):
                for k, v in cal.items():
                    if str(k).strip().lower().replace("_", " ") in {"earnings date", "earningsdate"}:
                        found.extend(_extract_dates(v))
            elif isinstance(cal, pd.DataFrame) and not cal.empty:
                for idx_key in cal.index:
                    if str(idx_key).strip().lower().replace("_", " ") in {"earnings date", "earningsdate"}:
                        found.extend(_extract_dates(cal.loc[idx_key].values))
        except Exception:
            pass

        deduped = sorted(set(found))
        self._cache[sym] = deduped
        return deduped

    def is_blackout(self, ticker: str, ref_date: Optional[date] = None) -> tuple[bool, str]:
        """Return (is_blocked, reason) if ticker has earnings inside [-days_after, +days_before]."""
        if not self.enabled:
            return False, ""
        sym = ticker.upper().strip()
        if sym in ETF_TICKERS:
            return False, ""

        check_day = ref_date or today_ny()
        dates = self._fetch_earnings_dates(sym)
        for ed in dates:
            delta = (ed - check_day).days
            if -self.days_after <= delta <= self.days_before:
                return True, f"Earnings blackout ({ed.isoformat()}, {delta:+d}d)"
        return False, ""
