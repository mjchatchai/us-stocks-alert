"""
Indicators & Signal Engine for SMA1440 Bot.
Direct Python/pandas port of Pine Script v5:
  "SMA 1440-720-55-20 + Fib 1.618 + LQ + D&S (200)"
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
import numpy as np
import pandas as pd


@dataclass
class LiquidityLevel:
    kind: str  # "buyside" | "sellside"
    price1: float
    price2: float
    bar_idx1: int
    bar_idx2: int
    time1: str
    time2: str


@dataclass
class SupplyDemandZone:
    kind: str  # "demand" | "supply"
    top: float
    bottom: float
    bar_idx: int
    time: str
    impulse_ratio: float


@dataclass
class SignalSnapshot:
    ticker: str
    bar_time: str
    close: float
    open: float
    high: float
    low: float
    sma20: float
    sma55: float
    sma200: float
    sma720: float
    sma1440: float
    mtf_sma200: Optional[float]
    mtf_sma720: Optional[float]
    mtf_sma1440: Optional[float]
    fib_ext_long_1618: float
    fib_ext_short_1618: float
    fib_touch_long: bool
    fib_touch_short: bool
    long_entry_sma: bool
    short_entry_sma: bool
    near_sma200_before_major: bool
    alert_sma_major: bool
    alert_mtf_sma: bool
    alert_entry_all: bool
    entry_direction: Optional[str]  # "LONG" | "SHORT" | None
    entry_source: Optional[str]     # "SMA" | "FIB_1618" | "SMA+FIB" | None
    entry_price: float
    stop_loss: float
    take_profit: float
    risk_reward: float
    sl_swing_long: float
    sl_swing_short: float
    lq_levels: List[LiquidityLevel] = field(default_factory=list)
    ds_zones: List[SupplyDemandZone] = field(default_factory=list)
    alert_tags: List[str] = field(default_factory=list)
    chart_path: Optional[str] = None


def _ta_cross(series_a: pd.Series, series_b: pd.Series) -> pd.Series:
    """Pine Script ta.cross(a, b): True when a crosses above or below b."""
    prev_a = series_a.shift(1)
    prev_b = series_b.shift(1)
    cross_over = (prev_a <= prev_b) & (series_a > series_b)
    cross_under = (prev_a >= prev_b) & (series_a < series_b)
    return (cross_over | cross_under).fillna(False)


def compute_atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Wilder's ATR matching Pine Script ta.atr(period)."""
    high = df["High"].astype(float)
    low = df["Low"].astype(float)
    close = df["Close"].astype(float)
    prev_close = close.shift(1)
    tr = pd.concat(
        [
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()


def normalize_ohlcv(df: pd.DataFrame) -> pd.DataFrame:
    """Ensure flat single-level OHLCV columns with clean numeric values."""
    out = df.copy()
    if isinstance(out.columns, pd.MultiIndex):
        out.columns = out.columns.get_level_values(0)
    required = ["Open", "High", "Low", "Close", "Volume"]
    for col in required:
        if col not in out.columns and col == "Volume":
            out["Volume"] = 0.0
    out = out[required].dropna(subset=["Open", "High", "Low", "Close"]).copy()
    for col in required:
        out[col] = pd.to_numeric(out[col], errors="coerce")
    out = out.dropna(subset=["Open", "High", "Low", "Close"])
    out = out.sort_index()
    # Remove duplicate timestamps keeping last
    out = out[~out.index.duplicated(keep="last")]
    return out


def _align_mtf_smas(
    df: pd.DataFrame,
    mtf_df: Optional[pd.DataFrame],
    sma200_len: int,
    sma720_len: int,
    sma1440_len: int,
) -> pd.DataFrame:
    """
    Compute MTF SMAs with lookahead_off semantics via backward merge_asof.
    Adds columns: mtf_sma200, mtf_sma720, mtf_sma1440.
    """
    out = df.copy()
    out["mtf_sma200"] = np.nan
    out["mtf_sma720"] = np.nan
    out["mtf_sma1440"] = np.nan

    if mtf_df is None or mtf_df.empty:
        return out

    m = normalize_ohlcv(mtf_df)
    if len(m) < 2:
        return out

    m_close = m["Close"]
    mtf_calc = pd.DataFrame(
        {
            "mtf_sma200": m_close.rolling(sma200_len, min_periods=sma200_len).mean(),
            "mtf_sma720": m_close.rolling(sma720_len, min_periods=sma720_len).mean(),
            "mtf_sma1440": m_close.rolling(sma1440_len, min_periods=sma1440_len).mean(),
        },
        index=m.index,
    )

    left_idx = out.index
    right_idx = mtf_calc.index
    # Normalize timezone to UTC naive for safe merge_asof
    if getattr(left_idx, "tz", None) is not None:
        left_ts = left_idx.tz_convert("UTC").tz_localize(None)
    else:
        left_ts = left_idx
    if getattr(right_idx, "tz", None) is not None:
        right_ts = right_idx.tz_convert("UTC").tz_localize(None)
    else:
        right_ts = right_idx

    left_ts = pd.to_datetime(left_ts).astype("datetime64[ns]")
    right_ts = pd.to_datetime(right_ts).astype("datetime64[ns]")

    left_frame = pd.DataFrame({"_ts": left_ts, "_pos": np.arange(len(out))})
    right_frame = mtf_calc.copy()
    right_frame["_ts"] = right_ts
    # Shift by 1 higher-TF bar to guarantee lookahead_off (completed bar only)
    right_frame[["mtf_sma200", "mtf_sma720", "mtf_sma1440"]] = right_frame[
        ["mtf_sma200", "mtf_sma720", "mtf_sma1440"]
    ].shift(1)

    merged = pd.merge_asof(
        left_frame.sort_values("_ts"),
        right_frame.sort_values("_ts"),
        on="_ts",
        direction="backward",
    ).sort_values("_pos")

    out["mtf_sma200"] = merged["mtf_sma200"].to_numpy()
    out["mtf_sma720"] = merged["mtf_sma720"].to_numpy()
    out["mtf_sma1440"] = merged["mtf_sma1440"].to_numpy()
    return out


def compute_indicators(
    df: pd.DataFrame,
    config: Dict,
    mtf_df: Optional[pd.DataFrame] = None,
) -> pd.DataFrame:
    """
    Compute all SMA, MTF SMA, Fib Extension 1.618, Swing SL, Entry, and Alert columns
    matching the Pine Script indicator.
    """
    sma_cfg = config.get("sma_settings", {})
    fib_cfg = config.get("fib_settings", {})
    sig_cfg = config.get("signal_settings", {})
    ds_cfg = config.get("ds_settings", {})

    sma20_len = int(sma_cfg.get("sma20_len", 20))
    sma55_len = int(sma_cfg.get("sma55_len", 55))
    sma200_len = int(sma_cfg.get("sma200_len", 200))
    sma720_len = int(sma_cfg.get("sma720_len", 720))
    sma1440_len = int(sma_cfg.get("sma1440_len", 1440))

    fib_len = int(fib_cfg.get("fib_len", 50))
    ext_mult = float(fib_cfg.get("ext_multiplier", 1.618))

    swing_sl_len = int(sig_cfg.get("swing_sl_len", 10))
    near_sma200_pct = float(sig_cfg.get("near_sma200_pct", 0.005))
    near_major_pct = float(sig_cfg.get("near_major_sma_pct", 0.015))
    atr_period = int(ds_cfg.get("atr_period", 14))

    out = normalize_ohlcv(df)

    # 1. SMAs
    close = out["Close"]
    high = out["High"]
    low = out["Low"]

    out["sma20"] = close.rolling(sma20_len, min_periods=sma20_len).mean()
    out["sma55"] = close.rolling(sma55_len, min_periods=sma55_len).mean()
    out["sma200"] = close.rolling(sma200_len, min_periods=sma200_len).mean()
    out["sma720"] = close.rolling(sma720_len, min_periods=sma720_len).mean()
    out["sma1440"] = close.rolling(sma1440_len, min_periods=sma1440_len).mean()
    out["atr14"] = compute_atr(out, period=atr_period)

    # 2. Multi-Timeframe SMAs
    out = _align_mtf_smas(out, mtf_df, sma200_len, sma720_len, sma1440_len)

    # 3. Fibonacci Extension 161.8%
    swing_hi_fib = high.rolling(fib_len, min_periods=fib_len).max()
    swing_lo_fib = low.rolling(fib_len, min_periods=fib_len).min()
    fib_range = swing_hi_fib - swing_lo_fib

    out["swing_hi_fib"] = swing_hi_fib
    out["swing_lo_fib"] = swing_lo_fib
    out["fib_ext_long_1618"] = swing_hi_fib - fib_range * ext_mult
    out["fib_ext_short_1618"] = swing_lo_fib + fib_range * ext_mult

    # Exact Pine Script touch logic (cross or wick pierce + close rejection)
    out["fib_touch_long"] = _ta_cross(low, out["fib_ext_long_1618"]) | (
        (low <= out["fib_ext_long_1618"]) & (close > out["fib_ext_long_1618"])
    )
    out["fib_touch_short"] = _ta_cross(high, out["fib_ext_short_1618"]) | (
        (high >= out["fib_ext_short_1618"]) & (close < out["fib_ext_short_1618"])
    )
    out["fib_touch_long"] = out["fib_touch_long"].fillna(False)
    out["fib_touch_short"] = out["fib_touch_short"].fillna(False)

    # 4. SMA 1440 / 720 Entry + Swing SL + SMA 20 TP
    out["sl_swing_long"] = low.rolling(swing_sl_len, min_periods=swing_sl_len).min()
    out["sl_swing_short"] = high.rolling(swing_sl_len, min_periods=swing_sl_len).max()

    touch_sma1440 = _ta_cross(close, out["sma1440"]) | (
        (low <= out["sma1440"]) & (high >= out["sma1440"])
    )
    touch_sma720 = _ta_cross(close, out["sma720"]) | (
        (low <= out["sma720"]) & (high >= out["sma720"])
    )
    touch_sma_major = (touch_sma1440 | touch_sma720).fillna(False)

    out["touch_sma_major"] = touch_sma_major
    out["long_entry_sma"] = (touch_sma_major & (close > out["sma200"])).fillna(False)
    out["short_entry_sma"] = (touch_sma_major & (close < out["sma200"])).fillna(False)

    # 7. Alerts
    safe_close = close.replace(0, np.nan)
    near_200 = (close - out["sma200"]).abs() / safe_close < near_sma200_pct
    near_1440 = (close - out["sma1440"]).abs() / safe_close < near_major_pct
    near_720 = (close - out["sma720"]).abs() / safe_close < near_major_pct

    out["near_sma200_before_major"] = (near_200 & (near_1440 | near_720)).fillna(False)
    out["alert_sma_major"] = (
        _ta_cross(close, out["sma1440"])
        | _ta_cross(close, out["sma720"])
        | out["near_sma200_before_major"]
    ).fillna(False)

    if config.get("mtf_enabled", True):
        out["alert_mtf_sma"] = (
            _ta_cross(close, out["mtf_sma1440"])
            | _ta_cross(close, out["mtf_sma720"])
            | _ta_cross(close, out["mtf_sma200"])
        ).fillna(False)
    else:
        out["alert_mtf_sma"] = False

    out["alert_entry_all"] = (
        out["fib_touch_long"]
        | out["fib_touch_short"]
        | out["long_entry_sma"]
        | out["short_entry_sma"]
    ).fillna(False)

    return out


def detect_liquidity_levels(
    df: pd.DataFrame,
    pivot_len: int = 5,
    tolerance_pct: float = 0.15,
    lookback_bars: int = 220,
) -> List[LiquidityLevel]:
    """
    Port of Pine Script section 5: Equal Highs (Buyside LQ) & Equal Lows (Sellside LQ)
    using pivot highs/lows with symmetric left=right=pivot_len.
    """
    if df is None or len(df) < pivot_len * 2 + 1:
        return []

    sub = df.tail(max(lookback_bars, pivot_len * 2 + 1))
    highs = sub["High"].to_numpy(dtype=float)
    lows = sub["Low"].to_numpy(dtype=float)
    times = [str(idx) for idx in sub.index]
    tol = tolerance_pct / 100.0

    levels: List[LiquidityLevel] = []
    last_ph: Optional[float] = None
    last_ph_idx: Optional[int] = None
    last_pl: Optional[float] = None
    last_pl_idx: Optional[int] = None

    n = len(sub)
    for i in range(pivot_len, n - pivot_len):
        h_win = highs[i - pivot_len : i + pivot_len + 1]
        l_win = lows[i - pivot_len : i + pivot_len + 1]

        if highs[i] == np.max(h_win) and np.sum(h_win == highs[i]) == 1:
            ph = float(highs[i])
            if last_ph is not None and last_ph > 0 and abs(ph - last_ph) / last_ph <= tol:
                levels.append(
                    LiquidityLevel(
                        kind="buyside",
                        price1=last_ph,
                        price2=ph,
                        bar_idx1=last_ph_idx,
                        bar_idx2=i,
                        time1=times[last_ph_idx],
                        time2=times[i],
                    )
                )
            last_ph = ph
            last_ph_idx = i

        if lows[i] == np.min(l_win) and np.sum(l_win == lows[i]) == 1:
            pl = float(lows[i])
            if last_pl is not None and last_pl > 0 and abs(pl - last_pl) / last_pl <= tol:
                levels.append(
                    LiquidityLevel(
                        kind="sellside",
                        price1=last_pl,
                        price2=pl,
                        bar_idx1=last_pl_idx,
                        bar_idx2=i,
                        time1=times[last_pl_idx],
                        time2=times[i],
                    )
                )
            last_pl = pl
            last_pl_idx = i

    return levels


def detect_ds_zones(
    df: pd.DataFrame,
    lookback: int = 200,
    impulse_k: float = 1.8,
    max_zones: int = 12,
) -> List[SupplyDemandZone]:
    """
    Port of Pine Script section 6: Demand & Supply zones over last `lookback` bars.
    Bullish impulse: close[i] > open[i] and |close[i] - open[i]| > atr[i] * impulse_k
      -> Demand Zone from bar i+1: [low[i+1], max(open[i+1], close[i+1])]
    Bearish impulse: close[i] < open[i] and |close[i] - open[i]| > atr[i] * impulse_k
      -> Supply Zone from bar i+1: [min(open[i+1], close[i+1]), high[i+1]]
    """
    if df is None or len(df) < 3 or "atr14" not in df.columns:
        return []

    opens = df["Open"].to_numpy(dtype=float)
    highs = df["High"].to_numpy(dtype=float)
    lows = df["Low"].to_numpy(dtype=float)
    closes = df["Close"].to_numpy(dtype=float)
    atrs = df["atr14"].to_numpy(dtype=float)
    times = [str(idx) for idx in df.index]

    n = len(df)
    last_idx = n - 1
    max_i = min(lookback, n - 2)
    zones: List[SupplyDemandZone] = []

    for i in range(1, max_i + 1):
        cur = last_idx - i
        prev = cur - 1
        if prev < 0:
            break
        atr_val = atrs[cur]
        if not np.isfinite(atr_val) or atr_val <= 0:
            continue

        body = abs(closes[cur] - opens[cur])
        ratio = body / atr_val
        if ratio <= impulse_k:
            continue

        if closes[cur] > opens[cur]:
            z_top = max(opens[prev], closes[prev])
            z_bot = lows[prev]
            zones.append(
                SupplyDemandZone(
                    kind="demand",
                    top=float(z_top),
                    bottom=float(z_bot),
                    bar_idx=prev,
                    time=times[prev],
                    impulse_ratio=round(float(ratio), 2),
                )
            )
        elif closes[cur] < opens[cur]:
            z_top = highs[prev]
            z_bot = min(opens[prev], closes[prev])
            zones.append(
                SupplyDemandZone(
                    kind="supply",
                    top=float(z_top),
                    bottom=float(z_bot),
                    bar_idx=prev,
                    time=times[prev],
                    impulse_ratio=round(float(ratio), 2),
                )
            )

        if len(zones) >= max_zones:
            break

    return zones


def evaluate_ticker(
    ticker: str,
    df: pd.DataFrame,
    config: Dict,
    mtf_df: Optional[pd.DataFrame] = None,
) -> Tuple[Optional[SignalSnapshot], Optional[pd.DataFrame]]:
    """
    Run full indicator suite on a ticker and return (SignalSnapshot, enriched_df).
    Returns (None, None) if insufficient bars for core calculation.
    """
    if df is None or len(df) < 210:
        return None, None

    enriched = compute_indicators(df, config, mtf_df=mtf_df)
    if len(enriched) < 210:
        return None, None

    last = enriched.iloc[-1]
    close = float(last["Close"])
    allow_short = bool(config.get("allow_short", True))

    lq_cfg = config.get("lq_settings", {})
    ds_cfg = config.get("ds_settings", {})
    chart_cfg = config.get("charts", {})

    lq_levels = detect_liquidity_levels(
        enriched,
        pivot_len=int(lq_cfg.get("pivot_len", 5)),
        tolerance_pct=float(lq_cfg.get("tolerance_pct", 0.15)),
        lookback_bars=int(chart_cfg.get("lookback_bars", 220)),
    )
    ds_zones = detect_ds_zones(
        enriched,
        lookback=int(ds_cfg.get("lookback", 200)),
        impulse_k=float(ds_cfg.get("impulse_k", 1.8)),
        max_zones=int(ds_cfg.get("max_zones_to_draw", 12)),
    )

    long_sma = bool(last["long_entry_sma"])
    short_sma = bool(last["short_entry_sma"]) and allow_short
    fib_long = bool(last["fib_touch_long"])
    fib_short = bool(last["fib_touch_short"]) and allow_short

    entry_dir: Optional[str] = None
    entry_src: Optional[str] = None

    has_long = long_sma or fib_long
    has_short = short_sma or fib_short

    if has_long and not has_short:
        entry_dir = "LONG"
        if long_sma and fib_long:
            entry_src = "SMA+FIB"
        elif long_sma:
            entry_src = "SMA"
        else:
            entry_src = "FIB_1618"
    elif has_short and not has_long:
        entry_dir = "SHORT"
        if short_sma and fib_short:
            entry_src = "SMA+FIB"
        elif short_sma:
            entry_src = "SMA"
        else:
            entry_src = "FIB_1618"
    elif has_long and has_short:
        # Tie-breaker: align with SMA 200 trend filter
        sma200_val = float(last["sma200"]) if np.isfinite(last["sma200"]) else close
        if close >= sma200_val:
            entry_dir = "LONG"
            entry_src = "SMA+FIB" if (long_sma and fib_long) else ("SMA" if long_sma else "FIB_1618")
        else:
            entry_dir = "SHORT"
            entry_src = "SMA+FIB" if (short_sma and fib_short) else ("SMA" if short_sma else "FIB_1618")

    sl_swing_long = float(last["sl_swing_long"]) if np.isfinite(last["sl_swing_long"]) else close * 0.98
    sl_swing_short = float(last["sl_swing_short"]) if np.isfinite(last["sl_swing_short"]) else close * 1.02
    sma20_val = float(last["sma20"]) if np.isfinite(last["sma20"]) else close

    if entry_dir == "LONG":
        stop_loss = sl_swing_long
        take_profit = sma20_val
        risk = close - stop_loss
        reward = take_profit - close
    elif entry_dir == "SHORT":
        stop_loss = sl_swing_short
        take_profit = sma20_val
        risk = stop_loss - close
        reward = close - take_profit
    else:
        stop_loss = sl_swing_long
        take_profit = sma20_val
        risk = 0.0
        reward = 0.0

    rr = round(reward / risk, 2) if (risk > 0 and reward > 0) else 0.0

    alert_tags: List[str] = []
    if long_sma:
        alert_tags.append("SMA_LONG")
    if short_sma:
        alert_tags.append("SMA_SHORT")
    if fib_long:
        alert_tags.append("FIB_1618_LONG")
    if fib_short:
        alert_tags.append("FIB_1618_SHORT")
    if bool(last["near_sma200_before_major"]):
        alert_tags.append("NEAR_SMA200_MAJOR")
    if bool(last["alert_sma_major"]):
        alert_tags.append("ALERT_SMA_MAJOR")
    if bool(last["alert_mtf_sma"]):
        alert_tags.append("ALERT_MTF_SMA")

    def _opt_float(val) -> Optional[float]:
        try:
            f = float(val)
            return round(f, 4) if np.isfinite(f) else None
        except (TypeError, ValueError):
            return None

    snap = SignalSnapshot(
        ticker=ticker,
        bar_time=str(enriched.index[-1]),
        close=round(close, 4),
        open=round(float(last["Open"]), 4),
        high=round(float(last["High"]), 4),
        low=round(float(last["Low"]), 4),
        sma20=_opt_float(last["sma20"]) or 0.0,
        sma55=_opt_float(last["sma55"]) or 0.0,
        sma200=_opt_float(last["sma200"]) or 0.0,
        sma720=_opt_float(last["sma720"]) or 0.0,
        sma1440=_opt_float(last["sma1440"]) or 0.0,
        mtf_sma200=_opt_float(last["mtf_sma200"]),
        mtf_sma720=_opt_float(last["mtf_sma720"]),
        mtf_sma1440=_opt_float(last["mtf_sma1440"]),
        fib_ext_long_1618=_opt_float(last["fib_ext_long_1618"]) or 0.0,
        fib_ext_short_1618=_opt_float(last["fib_ext_short_1618"]) or 0.0,
        fib_touch_long=fib_long,
        fib_touch_short=fib_short,
        long_entry_sma=long_sma,
        short_entry_sma=short_sma,
        near_sma200_before_major=bool(last["near_sma200_before_major"]),
        alert_sma_major=bool(last["alert_sma_major"]),
        alert_mtf_sma=bool(last["alert_mtf_sma"]),
        alert_entry_all=bool(entry_dir is not None),
        entry_direction=entry_dir,
        entry_source=entry_src,
        entry_price=round(close, 4),
        stop_loss=round(stop_loss, 4),
        take_profit=round(take_profit, 4),
        risk_reward=rr,
        sl_swing_long=round(sl_swing_long, 4),
        sl_swing_short=round(sl_swing_short, 4),
        lq_levels=lq_levels,
        ds_zones=ds_zones,
        alert_tags=alert_tags,
    )
    return snap, enriched
