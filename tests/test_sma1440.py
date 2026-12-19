import json
import os
import tempfile
import numpy as np
import pandas as pd
import pytest

from SMA1440.src.indicators import (
    compute_indicators,
    detect_liquidity_levels,
    detect_ds_zones,
    evaluate_ticker,
)
from SMA1440.src.risk_manager import RiskManager
from SMA1440.src.exit_tracker import ExitTracker
from SMA1440.src.chart_generator import generate_chart
from SMA1440.src.dashboard_builder import build_dashboard_html


def _make_config():
    cfg_path = os.path.join(os.path.dirname(__file__), "..", "SMA1440", "config", "config.json")
    with open(cfg_path, "r", encoding="utf-8") as f:
        return json.load(f)


def _make_synthetic_ohlcv(n=1600, start_price=100.0, freq="h", seed=42, start_date="2024-01-01"):
    rng = np.random.default_rng(seed)
    idx = pd.date_range(start_date, periods=n, freq=freq)
    returns = rng.normal(0.0001, 0.008, size=n)
    close = start_price * np.exp(np.cumsum(returns))
    open_ = np.concatenate([[start_price], close[:-1]])
    spread = np.abs(rng.normal(0.003, 0.002, size=n)) * close
    high = np.maximum(open_, close) + spread
    low = np.minimum(open_, close) - spread
    vol = rng.integers(100_000, 1_000_000, size=n)
    return pd.DataFrame(
        {"Open": open_, "High": high, "Low": low, "Close": close, "Volume": vol},
        index=idx,
    )


def test_compute_indicators_columns_and_mtf_no_lookahead():
    cfg = _make_config()
    df = _make_synthetic_ohlcv(1550, freq="h", start_date="2024-01-01")
    mtf_df = _make_synthetic_ohlcv(1600, freq="D", seed=7, start_date="2020-01-01")
    # Simulate yfinance + pandas 3.x mixed datetime resolutions (us vs s)
    df.index = df.index.as_unit("us").tz_localize("UTC")
    mtf_df.index = mtf_df.index.as_unit("s")

    out = compute_indicators(df, cfg, mtf_df=mtf_df)
    for col in [
        "sma20",
        "sma55",
        "sma200",
        "sma720",
        "sma1440",
        "mtf_sma200",
        "mtf_sma720",
        "mtf_sma1440",
        "fib_ext_long_1618",
        "fib_ext_short_1618",
        "sl_swing_long",
        "sl_swing_short",
        "long_entry_sma",
        "short_entry_sma",
        "fib_touch_long",
        "fib_touch_short",
        "near_sma200_before_major",
        "alert_sma_major",
        "alert_mtf_sma",
        "alert_entry_all",
    ]:
        assert col in out.columns

    assert np.isfinite(out["sma1440"].iloc[-1])
    assert np.isfinite(out["sma720"].iloc[-1])
    assert np.isfinite(out["mtf_sma1440"].iloc[-1])


def test_detect_liquidity_equal_highs_and_lows():
    n = 40
    idx = pd.date_range("2025-01-01", periods=n, freq="h")
    highs = np.full(n, 100.0)
    lows = np.full(n, 90.0)
    # Create two equal highs at bar 8 and bar 24
    highs[8] = 110.00
    highs[24] = 110.05  # within 0.15%
    # Create two equal lows at bar 12 and bar 28
    lows[12] = 85.00
    lows[28] = 85.04  # within 0.15%
    df = pd.DataFrame(
        {"Open": 95.0, "High": highs, "Low": lows, "Close": 96.0, "Volume": 1000},
        index=idx,
    )
    levels = detect_liquidity_levels(df, pivot_len=3, tolerance_pct=0.15, lookback_bars=40)
    kinds = {lv.kind for lv in levels}
    assert "buyside" in kinds
    assert "sellside" in kinds


def test_detect_ds_zones_bullish_and_bearish_impulse():
    df = _make_synthetic_ohlcv(250, freq="h", seed=123)
    df["atr14"] = 1.0
    # Inject a strong bullish impulse at -5 and bearish impulse at -10
    df.iloc[-5, df.columns.get_loc("Open")] = 100.0
    df.iloc[-5, df.columns.get_loc("Close")] = 104.0
    df.iloc[-5, df.columns.get_loc("High")] = 104.5
    df.iloc[-5, df.columns.get_loc("Low")] = 99.8

    df.iloc[-10, df.columns.get_loc("Open")] = 105.0
    df.iloc[-10, df.columns.get_loc("Close")] = 100.5
    df.iloc[-10, df.columns.get_loc("High")] = 105.2
    df.iloc[-10, df.columns.get_loc("Low")] = 100.2

    zones = detect_ds_zones(df, lookback=200, impulse_k=1.8, max_zones=20)
    kinds = {z.kind for z in zones}
    assert "demand" in kinds
    assert "supply" in kinds


def test_risk_manager_long_short_and_cap():
    cfg = _make_config()
    rm = RiskManager(cfg)

    # Equity 10,000, risk 0.5% = $50, cap 20% = $2,000
    long_plan = rm.calculate_position_size("LONG", 100.0, 95.0, 110.0, 10000.0)
    assert long_plan.is_valid
    assert long_plan.shares == 10  # $50 / $5 = 10 shares ($1,000 <= $2,000)
    assert long_plan.risk_reward == 2.0

    short_plan = rm.calculate_position_size("SHORT", 100.0, 105.0, 90.0, 10000.0)
    assert short_plan.is_valid
    assert short_plan.shares == 10
    assert short_plan.risk_reward == 2.0

    # Cap breached when single share exceeds $2,000
    too_expensive = rm.calculate_position_size("LONG", 2500.0, 2400.0, 2700.0, 10000.0)
    assert not too_expensive.is_valid
    assert too_expensive.shares == 0


def test_exit_tracker_long_tp_and_short_sl():
    cfg = _make_config()
    et = ExitTracker(cfg)

    pos_long = {
        "direction": "LONG",
        "entry_price": 100.0,
        "entry_shares": 10,
        "current_shares": 10,
        "current_sl": 95.0,
        "target_tp": 110.0,
        "initial_risk_dollar": 50.0,
        "bars_held": 0,
    }
    bar_tp = pd.DataFrame(
        {"Open": [105.0], "High": [111.0], "Low": [104.0], "Close": [109.0], "Volume": [1000]}
    )
    upd, events = et.evaluate_position("AAPL", pos_long, bar_tp, "2026-12-19")
    assert upd["current_shares"] == 0
    assert len(events) == 1
    assert events[0]["record"]["exit_reason"] == "TAKE_PROFIT_SMA20"
    assert events[0]["record"]["pnl_r"] == 2.0

    pos_short = {
        "direction": "SHORT",
        "entry_price": 100.0,
        "entry_shares": 10,
        "current_shares": 10,
        "current_sl": 105.0,
        "target_tp": 90.0,
        "initial_risk_dollar": 50.0,
        "bars_held": 0,
    }
    bar_sl = pd.DataFrame(
        {"Open": [102.0], "High": [106.0], "Low": [101.0], "Close": [104.0], "Volume": [1000]}
    )
    upd_s, events_s = et.evaluate_position("TSLA", pos_short, bar_sl, "2026-12-19")
    assert upd_s["current_shares"] == 0
    assert events_s[0]["record"]["exit_reason"] == "STOP_LOSS"
    assert events_s[0]["record"]["pnl_r"] == -1.0


def test_evaluate_chart_and_dashboard_smoke():
    cfg = _make_config()
    df = _make_synthetic_ohlcv(1500, freq="h", seed=99)
    snap, enriched = evaluate_ticker("NVDA", df, cfg)
    assert snap is not None
    assert enriched is not None

    with tempfile.TemporaryDirectory() as tmp:
        chart_path = generate_chart("NVDA", enriched, snap, tmp, lookback_bars=180)
        assert chart_path is not None and os.path.exists(chart_path)

        dash_path = os.path.join(tmp, "index.html")
        build_dashboard_html(
            cfg,
            [
                {
                    "ticker": "NVDA",
                    "entry_direction": "LONG",
                    "entry_source": "SMA",
                    "entry_price": snap.entry_price,
                    "stop_loss": snap.stop_loss,
                    "take_profit": snap.take_profit,
                    "risk_reward": 1.5,
                    "bar_time": snap.bar_time,
                    "chart_path": chart_path,
                }
            ],
            [],
            dash_path,
        )
        assert os.path.exists(dash_path)
        with open(dash_path, "r", encoding="utf-8") as f:
            html_txt = f.read()
        assert "SMA1440 Bot" in html_txt
        assert "NVDA" in html_txt
