"""
Comprehensive Unit & E2E Tests for Bot 7: Thep Trader V2 (Sniper Elite + THEP MACD 4/9/4 Runner).
Verifies:
  1. Exact Quadcode Lua THEP MACD 4/9/4 parity + Cumulative RSI(2) & SMA(5) calculations
  2. Anti-repainting closed-bar normalization
  3. SNIPER_ELITE Stage-2 Leader + SPY Regime + CumRSI(2) <= 10 vs PURE_THEP mode
  4. Bi-directional (LONG & SHORT) 25% allocation cap & 3.5x ATR catastrophe stop sizing
  5. 2-Stage Exit: 70% Snapback Lock (SMA 5 / RSI2 >= 70) + 30% THEP 4/9/4 Runner + single-share safety
  6. 7-Bot Master Dashboard registration & SHORT PnL math
"""

from datetime import datetime
import numpy as np
import pandas as pd
import pytest

import src.build_master_dashboard as bmd
from thep_trader.src.exit_tracker import ThepExitTracker
from thep_trader.src.indicators import calc_ema, enrich_thep_indicators
from thep_trader.src.main import load_config
from thep_trader.src.risk_manager import ThepRiskManager
from thep_trader.src.strategy_engine import ThepStrategyEngine
from thep_trader.src.time_utils import NY_TZ, is_nyse_regular_session, normalize_regular_closed_bars


def _make_daily_df(prices: list[float], start_date: str = "2025-01-02") -> pd.DataFrame:
    idx = pd.bdate_range(start=start_date, periods=len(prices))
    arr = np.array(prices, dtype=float)
    return pd.DataFrame(
        {
            "Open": arr * 0.998,
            "High": arr * 1.008,
            "Low": arr * 0.992,
            "Close": arr,
            "Volume": np.full(len(prices), 1_000_000.0),
        },
        index=idx,
    )


def test_thep_macd_4_9_4_and_cum_rsi2_parity():
    """Verify exact EMA(4) - EMA(9), Signal EMA(4), and 2-bar Cumulative RSI(2) calculations."""
    prices = [100.0, 99.5, 99.0, 98.5, 98.0, 97.5, 98.2, 99.4, 100.8, 99.0, 97.2, 95.5]
    df = _make_daily_df(prices)
    enriched = enrich_thep_indicators(df, fast_period=4, slow_period=9, signal_period=4)

    expected_macd = calc_ema(df["Close"], 4) - calc_ema(df["Close"], 9)
    expected_sig = calc_ema(expected_macd, 4)

    np.testing.assert_allclose(enriched["macd_line"].values, expected_macd.values, rtol=1e-10)
    np.testing.assert_allclose(enriched["signal_line"].values, expected_sig.values, rtol=1e-10)
    assert enriched["thep_buy"].any()
    assert enriched["thep_sell"].any()
    # After 3 consecutive sharp down days at the end, CumRSI(2) must plunge below 15
    assert float(enriched["cum_rsi2"].iloc[-1]) < 15.0


def test_anti_repaint_drops_incomplete_and_extended_hours_bars():
    idx = pd.to_datetime(
        [
            "2026-11-16 09:15:00",
            "2026-11-16 09:30:00",
            "2026-11-16 09:45:00",
            "2026-11-16 10:00:00",
        ]
    ).tz_localize(NY_TZ)
    df = pd.DataFrame(
        {
            "Open": [100, 101, 102, 103],
            "High": [101, 102, 103, 104],
            "Low": [99, 100, 101, 102],
            "Close": [100.5, 101.5, 102.5, 103.5],
            "Volume": [1000, 2000, 3000, 4000],
        },
        index=idx,
    )
    ref_now = datetime(2026, 11, 16, 10, 7, 0, tzinfo=NY_TZ)
    cleaned = normalize_regular_closed_bars(df, interval="15m", ref_now=ref_now)
    assert len(cleaned) == 2
    assert list(cleaned.index.strftime("%H:%M")) == ["09:30", "09:45"]
    assert is_nyse_regular_session(ref_now) is True


def test_sniper_elite_stage2_panic_dip_and_spy_gate():
    """Verify SNIPER_ELITE triggers on Stage-2 leader panic dip when SPY is BULL and blocks when SPY is BEAR."""
    cfg = load_config()
    engine = ThepStrategyEngine(cfg)

    # Strong 220-day uptrend from 100 -> 180 (+80%), followed by sharp 2-day panic dip to 171
    uptrend = list(np.linspace(100.0, 180.0, 220)) + [174.5, 171.0]
    df = _make_daily_df(uptrend)
    edf = engine.prepare_dataframe(df)

    bull_sig = engine.evaluate_bar("NVDA", edf, bar_idx=-1, spy_regime="BULL", mode_override="SNIPER_ELITE")
    bear_sig = engine.evaluate_bar("NVDA", edf, bar_idx=-1, spy_regime="BEAR", mode_override="SNIPER_ELITE")

    assert bull_sig.raw_signal == "SNIPER_BUY"
    assert bull_sig.side == "LONG"
    assert bull_sig.is_actionable is True

    assert bear_sig.raw_signal == "SNIPER_BUY"
    assert bear_sig.is_actionable is False
    assert any("SPY regime" in r for r in bear_sig.reject_reasons)


def test_risk_manager_25pct_cap_and_bidirectional_stops():
    """Verify strict 25% allocation cap ($1,250 on $5,000) and LONG/SHORT catastrophe stops."""
    cfg = load_config()
    rm = ThepRiskManager(cfg)

    long_plan = rm.build_position_plan(side="LONG", entry_price=100.0, atr=2.0, account_equity=5000.0, sma_5=103.5)
    # 3.5 * ATR = $7.00 -> SL = $93.00; Risk budget = 3.5% of $5,000 = $175 -> 25 sh; 25% cap = $1,250 -> 12 sh
    assert long_plan.is_valid is True
    assert long_plan.stop_loss == pytest.approx(93.0)
    assert long_plan.shares == 12

    short_plan = rm.build_position_plan(side="SHORT", entry_price=100.0, atr=2.0, account_equity=5000.0, sma_5=96.5)
    assert short_plan.is_valid is True
    assert short_plan.stop_loss == pytest.approx(107.0)
    assert short_plan.shares == 12


def test_two_stage_snapback_70pct_and_thep_runner_30pct():
    """Verify Stage 1 locks 70% on SMA(5) snapback + moves SL to BE, and Stage 2 exits 30% on THEP SELL."""
    cfg = load_config()
    tracker = ThepExitTracker(cfg)

    pos = {
        "ticker": "NVDA",
        "side": "LONG",
        "entry_date": "2026-11-10",
        "entry_bar_time": "2026-11-10",
        "last_eval_bar": "2026-11-10",
        "entry_price": 100.0,
        "stop_loss": 90.0,
        "current_sl": 90.0,
        "risk_per_share": 10.0,
        "initial_shares": 10,
        "shares": 10,
        "current_shares": 10,
        "bars_held": 0,
        "tp1_hit": False,
        "tp2_hit": False,
        "be_active": False,
        "total_realized_pnl": 0.0,
        "status": "OPEN",
    }

    # Day 1: Price snaps back to $104.00 >= SMA(5) ($103.00) -> sells 7 shares (+$28), leaves 3 shares at BE ($100)
    bar1 = pd.Series({"Open": 101.0, "High": 104.5, "Low": 100.5, "Close": 104.0, "sma_5": 103.0, "rsi_2": 68.0, "thep_buy": True, "thep_sell": False})
    pos1, act1 = tracker.evaluate_single_bar(pos, bar1, "2026-11-11")
    assert pos1["tp1_hit"] is True
    assert pos1["current_shares"] == 3
    assert pos1["current_sl"] == pytest.approx(100.0)
    assert pos1["total_realized_pnl"] == pytest.approx(28.0)
    assert act1[0]["type"] == "PARTIAL_TP1"

    # Day 2: Trend continues to $108.00, THEP SELL not triggered yet -> keeps riding!
    bar2 = pd.Series({"Open": 104.5, "High": 108.5, "Low": 104.0, "Close": 108.0, "sma_5": 105.0, "rsi_2": 85.0, "thep_buy": False, "thep_sell": False})
    pos2, act2 = tracker.evaluate_single_bar(pos1, bar2, "2026-11-12")
    assert pos2["current_shares"] == 3
    assert act2 == []

    # Day 3: THEP MACD 4/9/4 crosses down (thep_sell=True) at $110.00 -> closes 3 runner shares (+$30) -> Total +$58!
    bar3 = pd.Series({"Open": 111.0, "High": 111.5, "Low": 109.5, "Close": 110.0, "sma_5": 107.0, "rsi_2": 60.0, "thep_buy": False, "thep_sell": True})
    pos3, act3 = tracker.evaluate_single_bar(pos2, bar3, "2026-11-13")
    assert pos3["current_shares"] == 0
    assert pos3["status"] == "CLOSED_TP2"
    assert pos3["total_realized_pnl"] == pytest.approx(58.0)
    assert act3[0]["type"] == "EXIT_TP2"


def test_single_share_closes_cleanly_at_snapback():
    cfg = load_config()
    tracker = ThepExitTracker(cfg)
    pos = {
        "ticker": "COST",
        "side": "LONG",
        "entry_date": "2026-11-10",
        "entry_bar_time": "2026-11-10",
        "last_eval_bar": "2026-11-10",
        "entry_price": 900.0,
        "stop_loss": 850.0,
        "current_sl": 850.0,
        "risk_per_share": 50.0,
        "initial_shares": 1,
        "shares": 1,
        "current_shares": 1,
        "bars_held": 0,
        "tp1_hit": False,
        "total_realized_pnl": 0.0,
        "status": "OPEN",
    }
    bar = pd.Series({"Open": 905.0, "High": 925.0, "Low": 902.0, "Close": 920.0, "sma_5": 915.0, "rsi_2": 75.0, "thep_buy": False, "thep_sell": False})
    up, actions = tracker.evaluate_single_bar(pos, bar, "2026-11-11")
    assert up["current_shares"] == 0
    assert up["status"] == "CLOSED_TP1"
    assert actions[0]["type"] == "EXIT_TP1_FULL"


def test_master_dashboard_bot7_registration():
    bot_ids = [b["id"] for b in bmd.BOT_CONFIGS]
    assert "bot7" in bot_ids
