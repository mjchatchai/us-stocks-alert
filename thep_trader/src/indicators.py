"""
Indicator calculations for Bot 7: Thep Trader V2 (Sniper Elite + THEP MACD 4/9/4 Runner).
Combines Institutional Relative Strength & Cumulative RSI(2) Panic-Dip detection
with exact Quadcode/Lua THEP MACD 4/9/4 momentum crossover tracking.
"""

import numpy as np
import pandas as pd


def calc_ema(series: pd.Series, period: int) -> pd.Series:
    """Standard recursive Exponential Moving Average matching TradingView / Quadcode Lua."""
    return series.astype(float).ewm(span=period, adjust=False).mean()


def calc_rsi(series: pd.Series, period: int = 2) -> pd.Series:
    """Wilder's Relative Strength Index (default 2-period for Connors panic-dip precision)."""
    delta = series.astype(float).diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.ewm(alpha=1.0 / period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    return (100.0 - (100.0 / (1.0 + rs))).fillna(50.0)


def calc_atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Wilder's Average True Range (RMA smoothing)."""
    high = df["High"].astype(float)
    low = df["Low"].astype(float)
    close = df["Close"].astype(float)
    prev_close = close.shift(1)
    tr = pd.concat(
        [high - low, (high - prev_close).abs(), (low - prev_close).abs()],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1.0 / period, adjust=False).mean()


def calc_adx(df: pd.DataFrame, period: int = 14) -> pd.DataFrame:
    """Wilder's ADX (+DI, -DI, ADX)."""
    high = df["High"].astype(float)
    low = df["Low"].astype(float)
    close = df["Close"].astype(float)

    up_move = high.diff()
    down_move = -low.diff()

    plus_dm = pd.Series(
        np.where((up_move > down_move) & (up_move > 0), up_move, 0.0),
        index=df.index,
    )
    minus_dm = pd.Series(
        np.where((down_move > up_move) & (down_move > 0), down_move, 0.0),
        index=df.index,
    )

    prev_close = close.shift(1)
    tr = pd.concat(
        [high - low, (high - prev_close).abs(), (low - prev_close).abs()],
        axis=1,
    ).max(axis=1)

    atr_rma = tr.ewm(alpha=1.0 / period, adjust=False).mean()
    plus_di = 100.0 * (plus_dm.ewm(alpha=1.0 / period, adjust=False).mean() / atr_rma.replace(0.0, np.nan))
    minus_di = 100.0 * (minus_dm.ewm(alpha=1.0 / period, adjust=False).mean() / atr_rma.replace(0.0, np.nan))

    di_sum = (plus_di + minus_di).replace(0.0, np.nan)
    dx = 100.0 * ((plus_di - minus_di).abs() / di_sum)
    adx = dx.ewm(alpha=1.0 / period, adjust=False).mean().fillna(0.0)

    return pd.DataFrame(
        {
            "plus_di": plus_di.fillna(0.0),
            "minus_di": minus_di.fillna(0.0),
            "adx": adx,
        },
        index=df.index,
    )


def enrich_thep_indicators(
    df: pd.DataFrame,
    fast_period: int = 4,
    slow_period: int = 9,
    signal_period: int = 4,
    sma_snap_period: int = 5,
    ema_mid_period: int = 50,
    ema_trend_period: int = 200,
    rsi_period: int = 2,
    adx_period: int = 14,
    atr_period: int = 14,
    vol_ma_period: int = 20,
    swing_lookback: int = 5,
) -> pd.DataFrame:
    """
    Compute THEP MACD 4/9/4 crossover signals, Cumulative RSI(2) panic-dip metrics,
    SMA(5) dynamic snapback level, EMA50/200 Stage-2 trend, and 3M/6M Relative Strength.
    """
    if df is None or df.empty:
        return pd.DataFrame()

    out = df.copy()
    close = out["Close"].astype(float)
    high = out["High"].astype(float)
    low = out["Low"].astype(float)
    vol = out["Volume"].astype(float) if "Volume" in out.columns else pd.Series(0.0, index=out.index)

    # 1. Core THEP MACD 4/9/4 (Quadcode Lua exact parity)
    out["ema_fast"] = calc_ema(close, fast_period)
    out["ema_slow"] = calc_ema(close, slow_period)
    out["macd_line"] = out["ema_fast"] - out["ema_slow"]
    out["signal_line"] = calc_ema(out["macd_line"], signal_period)
    out["macd_hist"] = out["macd_line"] - out["signal_line"]

    prev_macd = out["macd_line"].shift(1)
    prev_sig = out["signal_line"].shift(1)
    out["thep_buy"] = (out["macd_line"] > out["signal_line"]) & (prev_macd <= prev_sig)
    out["thep_sell"] = (out["macd_line"] < out["signal_line"]) & (prev_macd >= prev_sig)

    # 2. Moving Averages & Snapback Targets
    out["sma_5"] = close.rolling(sma_snap_period, min_periods=1).mean()
    out["ema_9"] = out["ema_slow"] if slow_period == 9 else calc_ema(close, 9)
    out["ema_50"] = calc_ema(close, ema_mid_period)
    out["ema_200"] = calc_ema(close, ema_trend_period)

    # 3. Connors RSI(2) & 2-Bar Cumulative Mean RSI(2)
    out["rsi_2"] = calc_rsi(close, rsi_period)
    out["cum_rsi2"] = out["rsi_2"].rolling(2, min_periods=1).mean()

    # 4. Multi-Month Institutional Relative Strength (3M = 63d, 6M = 126d)
    out["roc_63"] = (((close / close.shift(63)) - 1.0) * 100.0).fillna(0.0)
    out["roc_126"] = (((close / close.shift(126)) - 1.0) * 100.0).fillna(0.0)

    # 5. Volatility, ADX & Relative Volume
    out["atr"] = calc_atr(out, atr_period)
    adx_df = calc_adx(out, adx_period)
    out["plus_di"] = adx_df["plus_di"]
    out["minus_di"] = adx_df["minus_di"]
    out["adx"] = adx_df["adx"]

    vol_ma = vol.rolling(vol_ma_period, min_periods=1).mean().replace(0.0, np.nan)
    out["rvol"] = (vol / vol_ma).fillna(1.0)

    out["swing_low"] = low.rolling(swing_lookback, min_periods=1).min()
    out["swing_high"] = high.rolling(swing_lookback, min_periods=1).max()

    return out
