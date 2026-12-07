"""
5-Year Multi-Regime Portfolio Backtester for Bot 7: Thep Trader V2.
Evaluates:
  1. SNIPER_ELITE (5-Year Full Cycle: Bear + Bull + Recovery, 2022-2026)
  2. SNIPER_ELITE_3Y (Recent 3-Year Out-of-Sample: 2024-2026)
  3. PURE_THEP (5-Year Raw Quadcode Lua MACD 4/9/4 Baseline)
"""

from datetime import datetime
import json
import os
from typing import Dict, List, Optional
import pandas as pd
import yfinance as yf

from .exit_tracker import ThepExitTracker
from .risk_manager import ThepRiskManager
from .strategy_engine import ThepStrategyEngine
from .time_utils import normalize_regular_closed_bars, now_ny

BACKTEST_REPORT_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "config", "backtest_report.json")
)


def fetch_market_universe(
    tickers: List[str],
    interval: str = "1d",
    period: str = "5y",
    ref_now: Optional[datetime] = None,
) -> Dict[str, pd.DataFrame]:
    cleaned = [t.strip().upper() for t in tickers if t and t.strip()]
    if not cleaned:
        return {}

    result: Dict[str, pd.DataFrame] = {}
    try:
        raw = yf.download(
            cleaned,
            period=period,
            interval=interval,
            group_by="ticker",
            auto_adjust=False,
            progress=False,
            threads=True,
        )
    except Exception as e:
        print(f"[Thep Backtest] Warning: Batch download failed ({e})")
        raw = None

    is_daily = interval.lower() in {"1d", "1wk"}
    if raw is not None and not raw.empty:
        if len(cleaned) == 1:
            df = raw.dropna(how="all")
            if not is_daily:
                df = normalize_regular_closed_bars(df, interval=interval, ref_now=ref_now)
            if not df.empty:
                result[cleaned[0]] = df
        else:
            top_cols = set(raw.columns.get_level_values(0)) if raw.columns.nlevels > 1 else set()
            for sym in cleaned:
                if sym in top_cols:
                    sub = raw[sym].dropna(how="all")
                    if not is_daily:
                        sub = normalize_regular_closed_bars(sub, interval=interval, ref_now=ref_now)
                    if not sub.empty:
                        result[sym] = sub
    return result


def simulate_portfolio_mode(
    enriched_map: Dict[str, pd.DataFrame],
    config: Dict,
    filter_mode: str,
    min_year: int = 0,
    warmup_bars: int = 205,
) -> Dict:
    sim_cfg = json.loads(json.dumps(config))
    sim_cfg["filter_mode"] = filter_mode

    engine = ThepStrategyEngine(sim_cfg)
    risk_mgr = ThepRiskManager(sim_cfg)
    exit_trk = ThepExitTracker(sim_cfg)

    starting_equity = float(sim_cfg.get("starting_equity", 5000.0))
    equity = starting_equity
    peak_equity = starting_equity
    max_dd_pct = 0.0
    max_open = int(sim_cfg.get("max_open_positions", 5))

    all_timestamps = sorted(
        {
            ts
            for df in enriched_map.values()
            if len(df) > warmup_bars
            for ts in df.index[warmup_bars:]
            if (min_year <= 0 or getattr(ts, "year", 9999) >= min_year)
        }
    )

    ticker_ts_loc: Dict[str, Dict] = {}
    for sym, df in enriched_map.items():
        if len(df) > warmup_bars:
            ticker_ts_loc[sym] = {ts: idx for idx, ts in enumerate(df.index)}

    spy_df = enriched_map.get("SPY")
    spy_loc = ticker_ts_loc.get("SPY", {})

    active_positions: Dict[str, Dict] = {}
    closed_trades: List[Dict] = []

    for ts in all_timestamps:
        ts_str = ts.strftime("%Y-%m-%d") if getattr(ts, "hour", 0) == 0 else ts.strftime("%Y-%m-%d %H:%M")

        # 1. Update open positions
        for sym in list(active_positions.keys()):
            loc_map = ticker_ts_loc.get(sym)
            if not loc_map or ts not in loc_map:
                continue
            row = enriched_map[sym].iloc[loc_map[ts]]
            pos = active_positions[sym]
            prev_realized = float(pos.get("total_realized_pnl", 0.0))
            up_pos, _ = exit_trk.evaluate_single_bar(pos, row, ts_str, mode_override=filter_mode)
            delta_realized = float(up_pos.get("total_realized_pnl", 0.0)) - prev_realized
            if delta_realized != 0.0:
                equity = round(equity + delta_realized, 2)
                peak_equity = max(peak_equity, equity)
                if peak_equity > 0:
                    max_dd_pct = max(max_dd_pct, ((peak_equity - equity) / peak_equity) * 100.0)

            if up_pos.get("current_shares", 0) <= 0 or str(up_pos.get("status", "")).startswith("CLOSED"):
                closed_trades.append(exit_trk.build_closed_trade_record(pos, up_pos))
                del active_positions[sym]
            else:
                active_positions[sym] = up_pos

        if len(active_positions) >= max_open:
            continue

        # 2. Determine Macro Benchmark Regime on this bar
        spy_reg = "BULL"
        if spy_df is not None and ts in spy_loc:
            spy_reg = engine.detect_spy_regime(spy_df, bar_idx=spy_loc[ts])

        # 3. Scan candidates
        candidates = []
        for sym, loc_map in ticker_ts_loc.items():
            if sym in active_positions or ts not in loc_map:
                continue
            sig = engine.evaluate_bar(
                sym,
                enriched_map[sym],
                bar_idx=loc_map[ts],
                spy_regime=spy_reg,
                mode_override=filter_mode,
            )
            if sig is not None and sig.is_actionable:
                candidates.append(sig)

        candidates.sort(key=lambda s: s.priority_score, reverse=True)

        for sig in candidates:
            if len(active_positions) >= max_open:
                break
            plan = risk_mgr.build_position_plan(
                side=sig.side,
                entry_price=sig.close,
                atr=sig.atr,
                account_equity=equity,
                sma_5=sig.sma_5,
            )
            if not plan.is_valid or plan.shares <= 0:
                continue

            active_positions[sig.ticker] = {
                "ticker": sig.ticker,
                "side": plan.side,
                "entry_date": ts_str,
                "entry_bar_time": ts_str,
                "last_eval_bar": ts_str,
                "entry_price": plan.entry_price,
                "last_price": plan.entry_price,
                "stop_loss": plan.stop_loss,
                "current_sl": plan.stop_loss,
                "risk_per_share": plan.risk_per_share,
                "target_tp1": plan.snap_target_est,
                "target_tp2": plan.runner_target_est,
                "target_3r": plan.snap_target_est,
                "target_5r": plan.runner_target_est,
                "initial_shares": plan.shares,
                "shares": plan.shares,
                "current_shares": plan.shares,
                "bars_held": 0,
                "tp1_hit": False,
                "tp2_hit": False,
                "be_active": False,
                "total_realized_pnl": 0.0,
                "status": "OPEN",
            }

    total = len(closed_trades)
    wins = [t for t in closed_trades if t["realized_pnl"] > 0]
    losses = [t for t in closed_trades if t["realized_pnl"] <= 0]
    long_trades = [t for t in closed_trades if t["side"] == "LONG"]
    short_trades = [t for t in closed_trades if t["side"] == "SHORT"]

    win_rate = round((len(wins) / total) * 100.0, 2) if total > 0 else 0.0
    net_r = round(sum(t["pnl_r"] for t in closed_trades), 2)
    expectancy_r = round(net_r / total, 3) if total > 0 else 0.0
    gross_profit = sum(t["realized_pnl"] for t in closed_trades if t["realized_pnl"] > 0)
    gross_loss = abs(sum(t["realized_pnl"] for t in closed_trades if t["realized_pnl"] < 0))
    profit_factor = round(gross_profit / gross_loss, 2) if gross_loss > 0 else (99.0 if gross_profit > 0 else 0.0)
    net_pnl_usd = round(equity - starting_equity, 2)
    return_pct = round((net_pnl_usd / starting_equity) * 100.0, 2) if starting_equity > 0 else 0.0

    return {
        "filter_mode": filter_mode,
        "starting_equity": starting_equity,
        "ending_equity": round(equity, 2),
        "net_pnl_usd": net_pnl_usd,
        "return_pct": return_pct,
        "total_trades": total,
        "wins": len(wins),
        "losses": len(losses),
        "win_rate_pct": win_rate,
        "long_trades": len(long_trades),
        "short_trades": len(short_trades),
        "net_r": net_r,
        "expectancy_r": expectancy_r,
        "profit_factor": profit_factor,
        "max_drawdown_pct": round(max_dd_pct, 2),
        "open_at_end": len(active_positions),
        "recent_trades": closed_trades[-25:],
    }


def run_multi_horizon_backtest(config: Dict, save_path: str = BACKTEST_REPORT_PATH) -> Dict:
    tf = str(config.get("timeframe", "1d"))
    lookback = "5y" if tf.lower() == "1d" else "60d"
    universe = config.get("universe", [])
    raw_map = fetch_market_universe(universe, interval=tf, period=lookback, ref_now=now_ny())

    engine = ThepStrategyEngine(config)
    enriched_map: Dict[str, pd.DataFrame] = {}
    for sym, df in raw_map.items():
        if len(df) >= 210:
            enriched_map[sym] = engine.prepare_dataframe(df)

    sniper_5y = simulate_portfolio_mode(enriched_map, config, "SNIPER_ELITE", min_year=0)
    sniper_3y = simulate_portfolio_mode(enriched_map, config, "SNIPER_ELITE", min_year=2024)
    pure_5y = simulate_portfolio_mode(enriched_map, config, "PURE_THEP", min_year=0)

    report = {
        "generated_at": now_ny().strftime("%Y-%m-%d %H:%M:%S ET"),
        "timeframe": tf,
        "lookback_period": lookback,
        "tickers_tested": len(enriched_map),
        "sniper_elite_5y": sniper_5y,
        "sniper_elite_3y": sniper_3y,
        "pure_thep": pure_5y,
    }

    os.makedirs(os.path.dirname(save_path), exist_ok=True)
    with open(save_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)

    return report
