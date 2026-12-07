"""
Main Entrypoint for Bot 7: Thep Trader V2 (Sniper Elite + THEP MACD 4/9/4 Runner).
Modes:
  python -m thep_trader.src.main --once      (Daily scan + Auto Paper Trade + Dashboard + Telegram)
  python -m thep_trader.src.main --loop      (Continuous monitor + Telegram commands)
  python -m thep_trader.src.main --backtest  (Run 5-Year & 3-Year Out-of-Sample Backtest + Dashboard)
"""

import argparse
from dataclasses import asdict
import json
import os
import sys
import tempfile
import time
from typing import Dict, List

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from .backtester import fetch_market_universe, run_multi_horizon_backtest
from .command_handler import ThepCommandPoller
from .dashboard_builder import LATEST_SCAN_PATH, build_thep_dashboard
from .earnings_filter import EarningsBlackoutChecker
from .exit_tracker import ThepExitTracker
from .risk_manager import ThepRiskManager
from .strategy_engine import ThepSignalResult, ThepStrategyEngine
from .telegram_notifier import ThepTelegramNotifier
from .time_utils import format_ny_timestamp, is_nyse_regular_session, now_ny

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
CONFIG_PATH = os.path.join(BASE_DIR, "config", "config.json")


def load_config(path: str = CONFIG_PATH) -> Dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_config(cfg: Dict, path: str = CONFIG_PATH) -> None:
    """Atomic JSON state persistence with fsync and Windows PermissionError backoff."""
    dir_name = os.path.dirname(os.path.abspath(path))
    os.makedirs(dir_name, exist_ok=True)
    temp_fd, temp_path = tempfile.mkstemp(dir=dir_name, text=True)
    try:
        with os.fdopen(temp_fd, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        for attempt in range(6):
            try:
                os.replace(temp_path, path)
                break
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(0.05 * (2 ** attempt))
    finally:
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass


def run_single_scan(
    config: Dict,
    notify_telegram: bool = True,
) -> Dict:
    tf = str(config.get("timeframe", "1d"))
    universe: List[str] = config.get("universe", [])
    cur_ny = now_ny()
    is_daily = tf.lower() == "1d"

    # Anti-repaint for daily bars: if scanned mid-session (09:30-16:00 ET), drop today's unclosed daily bar
    in_live_session = is_nyse_regular_session(cur_ny, grace_after_close_min=0)

    print("=" * 72)
    print(f"⚡ BOT 7: THEP TRADER V2 ({tf.upper()} | {config.get('filter_mode', 'SNIPER_ELITE')}) • {format_ny_timestamp(cur_ny)}")
    print(f"   Account Equity: ${float(config.get('account_equity', 5000.0)):,.2f}")
    print("=" * 72)

    engine = ThepStrategyEngine(config)
    risk_mgr = ThepRiskManager(config)
    exit_trk = ThepExitTracker(config)
    notifier = ThepTelegramNotifier()

    f_cfg = config.get("filters", {})
    earnings_checker = EarningsBlackoutChecker(
        days_before=int(f_cfg.get("earnings_blackout_days_before", 2)),
        days_after=int(f_cfg.get("earnings_blackout_days_after", 1)),
        enabled=bool(f_cfg.get("earnings_filter_enabled", True)),
    )

    lookback = "2y" if is_daily else "30d"
    all_symbols = sorted(set(universe) | set(config.get("active_positions", {}).keys()) | {"SPY"})
    raw_map = fetch_market_universe(all_symbols, interval=tf, period=lookback, ref_now=cur_ny)

    enriched_map = {}
    for sym, df in raw_map.items():
        if is_daily and in_live_session and not df.empty:
            last_dt = df.index[-1]
            if getattr(last_dt, "date", lambda: None)() == cur_ny.date():
                df = df.iloc[:-1]
        if len(df) >= 205:
            enriched_map[sym] = engine.prepare_dataframe(df)

    spy_regime = engine.detect_spy_regime(enriched_map.get("SPY"), bar_idx=-1)
    print(f"   Macro Benchmark (SPY) Regime: {spy_regime}")

    active_positions: Dict[str, Dict] = config.get("active_positions", {})
    trade_history: List[Dict] = config.get("trade_history", [])
    last_acted_bars: Dict[str, str] = config.get("last_acted_bars", {})
    equity = float(config.get("account_equity", 5000.0))

    # 1. Evaluate Active Positions
    updated_active: Dict[str, Dict] = {}
    for ticker, pos in list(active_positions.items()):
        edf = enriched_map.get(ticker)
        if edf is None or edf.empty:
            updated_active[ticker] = pos
            continue

        prev_realized = float(pos.get("total_realized_pnl", 0.0))
        up_pos, actions = exit_trk.evaluate_dataframe(pos, edf)
        delta_realized = float(up_pos.get("total_realized_pnl", 0.0)) - prev_realized
        if delta_realized != 0.0:
            equity = round(equity + delta_realized, 2)

        for act in actions:
            print(f"[Exit/Update] {act['ticker']} ({act['side']}): {act['reason']} @ ${act['price']:.2f}")
            if notify_telegram:
                notifier.send_message(notifier.format_exit_action(act, up_pos))

        if up_pos.get("current_shares", 0) <= 0 or str(up_pos.get("status", "")).startswith("CLOSED"):
            trade_history.append(exit_trk.build_closed_trade_record(pos, up_pos))
        else:
            updated_active[ticker] = up_pos

    active_positions = updated_active

    # 2. Scan Universe on latest closed bar
    scan_items: List[Dict] = []
    actionable_signals: List[ThepSignalResult] = []

    for sym in universe:
        edf = enriched_map.get(sym)
        if edf is None or len(edf) < 50:
            continue

        sig = engine.evaluate_bar(sym, edf, bar_idx=-1, spy_regime=spy_regime)
        if sig is None:
            continue

        if sig.is_actionable and str(config.get("filter_mode", "SNIPER_ELITE")).upper() != "PURE_THEP":
            blocked, blk_reason = earnings_checker.is_blackout(sym, ref_date=cur_ny.date())
            if blocked:
                sig.is_actionable = False
                sig.reject_reasons.append(blk_reason)

        scan_items.append(asdict(sig))
        if sig.is_actionable:
            actionable_signals.append(sig)

    # Sort scan list: Actionable first, then lowest CumRSI(2) (closest to panic dip)
    scan_items.sort(key=lambda x: (0 if x["is_actionable"] else 1, x["cum_rsi2"]))

    os.makedirs(os.path.dirname(LATEST_SCAN_PATH), exist_ok=True)
    with open(LATEST_SCAN_PATH, "w", encoding="utf-8") as f:
        json.dump(
            {
                "scanned_at": format_ny_timestamp(cur_ny),
                "spy_regime": spy_regime,
                "timeframe": tf,
                "filter_mode": config.get("filter_mode", "SNIPER_ELITE"),
                "items": scan_items,
            },
            f,
            indent=2,
            ensure_ascii=False,
        )

    # 3. Enter New Paper Positions
    max_open = int(config.get("max_open_positions", 5))
    actionable_signals.sort(key=lambda s: s.priority_score, reverse=True)

    entered_count = 0
    for sig in actionable_signals:
        if len(active_positions) >= max_open:
            break
        if sig.ticker in active_positions:
            continue
        if last_acted_bars.get(sig.ticker) == sig.bar_time:
            continue

        plan = risk_mgr.build_position_plan(
            side=sig.side,
            entry_price=sig.close,
            atr=sig.atr,
            account_equity=equity,
            sma_5=sig.sma_5,
        )
        if not plan.is_valid or plan.shares <= 0:
            print(f"[Skip Sizing] {sig.ticker} ({sig.side}): {plan.invalid_reason}")
            continue

        active_positions[sig.ticker] = {
            "ticker": sig.ticker,
            "side": plan.side,
            "entry_date": sig.bar_time,
            "entry_bar_time": sig.bar_time,
            "last_eval_bar": sig.bar_time,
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
        last_acted_bars[sig.ticker] = sig.bar_time
        entered_count += 1
        print(f"[NEW {plan.side}] {sig.ticker} @ ${plan.entry_price:.2f} | SL ${plan.stop_loss:.2f} | Sh {plan.shares}")
        if notify_telegram:
            notifier.send_message(notifier.format_entry_alert(sig, plan, tf, spy_regime=spy_regime))

    config["account_equity"] = round(equity, 2)
    config["active_positions"] = active_positions
    config["trade_history"] = trade_history
    config["last_acted_bars"] = last_acted_bars
    save_config(config)

    if notify_telegram:
        summary_txt, summary_markup = notifier.format_scan_summary_report(
            config=config,
            scan_items=scan_items,
            entered_count=entered_count,
            spy_regime=spy_regime,
            scanned_at_str=format_ny_timestamp(cur_ny),
        )
        notifier.send_message(summary_txt, reply_markup=summary_markup)

    dash_path = build_thep_dashboard(config)
    print(
        f"[Thep Trader V2] Scan finished: {len(scan_items)} tickers | "
        f"Actionable: {len(actionable_signals)} | Entered: {entered_count} | "
        f"Active: {len(active_positions)} | Dashboard -> {dash_path}"
    )
    return {
        "scanned": len(scan_items),
        "actionable": len(actionable_signals),
        "entered": entered_count,
        "active": len(active_positions),
    }


def run_realtime_loop(poll_seconds: int = 30) -> None:
    notifier = ThepTelegramNotifier()
    poller = ThepCommandPoller(notifier)
    last_scan_date = ""
    print("[Thep Trader V2] Starting monitor loop (Ctrl+C to stop)...")

    while True:
        try:
            cfg = load_config()
            poller.poll_once(cfg, save_config_fn=save_config)

            cur = now_ny()
            d_str = cur.strftime("%Y-%m-%d")
            # Auto-scan once right after 16:02 ET NYSE close
            if cur.weekday() < 5 and cur.hour == 16 and cur.minute >= 2 and d_str != last_scan_date:
                run_single_scan(cfg, notify_telegram=True)
                last_scan_date = d_str

            time.sleep(poll_seconds)
        except KeyboardInterrupt:
            print("\n[Thep Trader V2] Stopped loop.")
            break
        except Exception as e:
            print(f"[Thep Trader V2] Loop error: {e}")
            time.sleep(poll_seconds)


def main() -> None:
    parser = argparse.ArgumentParser(description="Bot 7: Thep Trader V2 (Sniper Elite)")
    parser.add_argument("--once", action="store_true", help="Run single scan & dashboard update")
    parser.add_argument("--loop", action="store_true", help="Run continuous monitor + Telegram commands")
    parser.add_argument("--backtest", action="store_true", help="Run 5-Year & 3-Year Out-of-Sample backtest")
    parser.add_argument("--no-telegram", action="store_true", help="Suppress Telegram messages")
    args = parser.parse_args()

    cfg = load_config()
    if args.backtest:
        print("[Thep Trader V2] Running 5-Year (2022-2026) & 3-Year OOS (2024-2026) Backtest...")
        report = run_multi_horizon_backtest(cfg)
        s5 = report["sniper_elite_5y"]
        s3 = report["sniper_elite_3y"]
        pt = report["pure_thep"]
        print(
            f"  [SNIPER 3Y OOS] Trades: {s3['total_trades']} ({s3['long_trades']}L/{s3['short_trades']}S) | "
            f"WR: {s3['win_rate_pct']:.1f}% | PF: {s3['profit_factor']:.2f} | "
            f"Equity: ${s3['ending_equity']:,.2f} ({s3['return_pct']:+.2f}%) | DD: -{s3['max_drawdown_pct']:.2f}%"
        )
        print(
            f"  [SNIPER 5Y ALL] Trades: {s5['total_trades']} ({s5['long_trades']}L/{s5['short_trades']}S) | "
            f"WR: {s5['win_rate_pct']:.1f}% | PF: {s5['profit_factor']:.2f} | "
            f"Equity: ${s5['ending_equity']:,.2f} ({s5['return_pct']:+.2f}%) | DD: -{s5['max_drawdown_pct']:.2f}%"
        )
        print(
            f"  [PURE_THEP 5Y]  Trades: {pt['total_trades']} ({pt['long_trades']}L/{pt['short_trades']}S) | "
            f"WR: {pt['win_rate_pct']:.1f}% | PF: {pt['profit_factor']:.2f} | "
            f"Equity: ${pt['ending_equity']:,.2f} ({pt['return_pct']:+.2f}%) | DD: -{pt['max_drawdown_pct']:.2f}%"
        )
        build_thep_dashboard(cfg)
        return

    if args.loop:
        run_realtime_loop()
        return

    run_single_scan(cfg, notify_telegram=not args.no_telegram)


if __name__ == "__main__":
    main()
