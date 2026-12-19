"""
Main Scanner Pipeline for SMA1440 Bot (US Stocks, 1H primary + 1D MTF).
Usage:
    python -m SMA1440.src.main
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
import json
import os
import sys
import tempfile
import time
from typing import Dict, List, Optional
import pandas as pd
import yfinance as yf

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
REPO_ROOT = os.path.abspath(os.path.join(BASE_DIR, ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from SMA1440.src.indicators import evaluate_ticker, SignalSnapshot
from SMA1440.src.risk_manager import RiskManager
from SMA1440.src.exit_tracker import ExitTracker
from SMA1440.src.telegram_notifier import TelegramNotifier, sanitize_html
from SMA1440.src.chart_generator import generate_chart
from SMA1440.src.dashboard_builder import build_dashboard_html

CONFIG_PATH = os.path.join(BASE_DIR, "config", "config.json")
DOCS_DIR = os.path.join(BASE_DIR, "docs")
CHARTS_DIR = os.path.join(DOCS_DIR, "charts")
DASHBOARD_PATH = os.path.join(DOCS_DIR, "index.html")


def load_config() -> Dict:
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def save_config(cfg: Dict) -> None:
    """Atomic state persistence using tempfile, fsync, and os.replace."""
    dir_name = os.path.dirname(os.path.abspath(CONFIG_PATH))
    os.makedirs(dir_name, exist_ok=True)
    temp_fd, temp_path = tempfile.mkstemp(dir=dir_name, text=True)
    try:
        with os.fdopen(temp_fd, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        for attempt in range(6):
            try:
                os.replace(temp_path, CONFIG_PATH)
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


def download_ohlcv(symbol: str, period: str, interval: str) -> Optional[pd.DataFrame]:
    try:
        df = yf.download(
            symbol,
            period=period,
            interval=interval,
            auto_adjust=False,
            progress=False,
        )
        if df is None or df.empty:
            return None
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        return df
    except Exception as e:
        print(f"  [WARN] Download failed for {symbol} ({interval}): {e}")
        return None


def _snapshot_to_dict(snap: SignalSnapshot) -> Dict:
    return {
        "ticker": snap.ticker,
        "bar_time": snap.bar_time,
        "close": snap.close,
        "sma20": snap.sma20,
        "sma55": snap.sma55,
        "sma200": snap.sma200,
        "sma720": snap.sma720,
        "sma1440": snap.sma1440,
        "mtf_sma200": snap.mtf_sma200,
        "mtf_sma720": snap.mtf_sma720,
        "mtf_sma1440": snap.mtf_sma1440,
        "fib_ext_long_1618": snap.fib_ext_long_1618,
        "fib_ext_short_1618": snap.fib_ext_short_1618,
        "entry_direction": snap.entry_direction,
        "entry_source": snap.entry_source,
        "entry_price": snap.entry_price,
        "stop_loss": snap.stop_loss,
        "take_profit": snap.take_profit,
        "risk_reward": snap.risk_reward,
        "alert_tags": snap.alert_tags,
        "lq_count": len(snap.lq_levels),
        "ds_count": len(snap.ds_zones),
        "chart_path": snap.chart_path,
    }


ETF_NAMES = {
    "SPY": "S&P 500",
    "QQQ": "Nasdaq-100",
    "IWM": "Russell 2000",
    "DIA": "Dow 30",
    "SMH": "Semiconductor",
    "XLK": "Tech SPDR",
    "XLF": "Financials",
    "XLV": "Health Care",
}


def _ticker_label(ticker: str) -> str:
    name = ETF_NAMES.get(ticker.upper())
    t_esc = sanitize_html(ticker)
    return f"{t_esc} ({sanitize_html(name)})" if name else t_esc


def format_telegram_report(
    scan_ts: str,
    timeframe: str,
    mtf_tf: str,
    equity: float,
    exit_events: List[Dict],
    entry_signals: List[Dict],
    alerts: List[Dict],
    active_count: int,
    universe_count: int,
) -> Optional[str]:
    if not exit_events and not entry_signals and not alerts:
        return None

    lines = [f"📊 <b>SMA1440 ({sanitize_html(timeframe.upper())})</b> • <code>{sanitize_html(scan_ts)}</code>"]

    if entry_signals:
        for s in entry_signals[:10]:
            icon = "🟢" if s["entry_direction"] == "LONG" else "🔴"
            lines.append(
                f"\n{icon} <b>{_ticker_label(s['ticker'])} {sanitize_html(s['entry_direction'])}</b> <code>${s['entry_price']:.2f}</code>\n"
                f"SL <code>${s['stop_loss']:.2f}</code> | TP <code>${s['take_profit']:.2f}</code> | RR <code>{s['risk_reward']:.2f}</code>"
            )

    if exit_events:
        lines.append("")
        for ev in exit_events:
            rec = ev["record"]
            icon = "✅" if rec["realized_pnl"] >= 0 else "🛑"
            lines.append(
                f"{icon} ปิด <b>{_ticker_label(rec['ticker'])}</b> <code>{rec['pnl_r']:+.2f}R</code> (<code>${rec['realized_pnl']:+.2f}</code>)"
            )

    if alerts:
        tickers = ", ".join(_ticker_label(a["ticker"]) for a in alerts[:10])
        lines.append(f"\n📡 เฝ้าระวัง: {tickers}")

    return "\n".join(lines)


def run_pipeline(dry_run: bool = False) -> Dict:
    print("=" * 64)
    print("🇺🇸 STARTING BOT: SMA1440 (SMA 1440-720-55-20 + Fib 1.618 + LQ + D&S)")
    print("=" * 64)

    config = load_config()
    scan_ts = datetime.now().strftime("%Y-%m-%d %H:%M")
    today_str = datetime.now().strftime("%Y-%m-%d")

    timeframe = str(config.get("timeframe", "1h"))
    period = str(config.get("period", "730d"))
    mtf_enabled = bool(config.get("mtf_enabled", True))
    mtf_tf = str(config.get("mtf_timeframe", "1d"))
    mtf_period = str(config.get("mtf_period", "10y"))
    equity = float(config.get("account_equity", 10000.0))
    max_open = int(config.get("max_open_positions", 8))

    chart_cfg = config.get("charts", {})
    charts_enabled = bool(chart_cfg.get("enabled", True))
    max_charts = int(chart_cfg.get("max_charts_per_run", 10))
    chart_lookback = int(chart_cfg.get("lookback_bars", 220))

    risk_mgr = RiskManager(config)
    exit_tracker = ExitTracker(config)
    notifier = TelegramNotifier()

    universe = config.get("universe", [])
    active_positions: Dict[str, Dict] = dict(config.get("active_positions", {}))
    trade_history: List[Dict] = list(config.get("trade_history", []))
    exit_events: List[Dict] = []

    # Step 1: Evaluate active positions
    if active_positions:
        print(f"Evaluating {len(active_positions)} active positions...")
        still_open: Dict[str, Dict] = {}
        for ticker, pos in list(active_positions.items()):
            df_pos = download_ohlcv(ticker, period="10d", interval=timeframe)
            updated_pos, events = exit_tracker.evaluate_position(ticker, pos, df_pos, today_str)
            if events:
                exit_events.extend(events)
                for ev in events:
                    trade_history.append(ev["record"])
            if int(updated_pos.get("current_shares", 0)) > 0:
                still_open[ticker] = updated_pos
        active_positions = still_open

    # Step 2: Scan universe
    entry_signals: List[Dict] = []
    zone_alerts: List[Dict] = []
    charts_generated = 0

    for ticker in universe:
        print(f"Scanning {ticker} ({timeframe} / {period})...")
        df = download_ohlcv(ticker, period=period, interval=timeframe)
        if df is None or len(df) < 210:
            print(f"  [SKIP] {ticker}: insufficient bars ({0 if df is None else len(df)})")
            continue

        mtf_df = None
        if mtf_enabled:
            mtf_df = download_ohlcv(ticker, period=mtf_period, interval=mtf_tf)

        snap, enriched = evaluate_ticker(ticker, df, config, mtf_df=mtf_df)
        if snap is None or enriched is None:
            continue

        if snap.entry_direction is not None:
            # Generate chart for entry signals
            if charts_enabled and charts_generated < max_charts:
                chart_path = generate_chart(ticker, enriched, snap, CHARTS_DIR, lookback_bars=chart_lookback)
                if chart_path:
                    snap.chart_path = chart_path
                    charts_generated += 1

            s_dict = _snapshot_to_dict(snap)
            entry_signals.append(s_dict)

            # Paper-trade position opening if valid and slot available
            if ticker not in active_positions and len(active_positions) < max_open:
                plan = risk_mgr.calculate_position_size(
                    direction=snap.entry_direction,
                    entry_price=snap.entry_price,
                    stop_loss=snap.stop_loss,
                    take_profit=snap.take_profit,
                    account_equity=equity,
                )
                if plan.is_valid and plan.shares > 0:
                    active_positions[ticker] = {
                        "ticker": ticker,
                        "direction": plan.direction,
                        "entry_source": snap.entry_source,
                        "entry_date": today_str,
                        "entry_bar_time": snap.bar_time,
                        "entry_price": plan.entry_price,
                        "entry_shares": plan.shares,
                        "current_shares": plan.shares,
                        "current_sl": plan.stop_loss,
                        "target_tp": plan.take_profit,
                        "initial_risk_dollar": plan.initial_risk_dollar,
                        "total_realized_pnl": 0.0,
                        "unrealized_pnl": 0.0,
                        "blended_r": 0.0,
                        "bars_held": 0,
                        "last_price": plan.entry_price,
                        "status": "OPEN",
                    }
                    print(f"  [OPEN] {ticker} {plan.direction} x{plan.shares} @ ${plan.entry_price:.2f} (SL ${plan.stop_loss:.2f} / TP ${plan.take_profit:.2f})")
                else:
                    print(f"  [SKIP POS] {ticker}: {plan.invalid_reason}")
        elif snap.alert_sma_major or snap.alert_mtf_sma or snap.near_sma200_before_major:
            zone_alerts.append(_snapshot_to_dict(snap))

    # Step 3: Persist state & rebuild dashboard
    config["active_positions"] = active_positions
    config["trade_history"] = trade_history
    config["last_signals"] = entry_signals
    config["last_alerts"] = zone_alerts
    config["last_scan_date"] = scan_ts

    if not dry_run:
        save_config(config)

    build_dashboard_html(config, entry_signals, zone_alerts, DASHBOARD_PATH)
    print(f"Dashboard generated: {DASHBOARD_PATH}")

    # Step 4: Send Telegram summary + photos for top signals
    msg = format_telegram_report(
        scan_ts=scan_ts,
        timeframe=timeframe,
        mtf_tf=mtf_tf,
        equity=equity,
        exit_events=exit_events,
        entry_signals=entry_signals,
        alerts=zone_alerts,
        active_count=len(active_positions),
        universe_count=len(universe),
    )
    if not dry_run:
        if msg:
            notifier.send_message(msg)
            for s in entry_signals[:3]:
                if s.get("chart_path"):
                    cap = (
                        f"<b>{_ticker_label(s['ticker'])} {sanitize_html(s['entry_direction'])}</b> "
                        f"<code>${s['entry_price']:.2f}</code> | SL <code>${s['stop_loss']:.2f}</code> | TP <code>${s['take_profit']:.2f}</code>"
                    )
                    notifier.send_photo(s["chart_path"], caption=cap)
        else:
            print("No signals/alerts/exits this round — skipped Telegram message.")

    print("=" * 64)
    print(f"DONE: {len(entry_signals)} entry signals | {len(zone_alerts)} alerts | {len(active_positions)} active")
    print("=" * 64)
    return {
        "entry_signals": entry_signals,
        "zone_alerts": zone_alerts,
        "active_positions": active_positions,
        "exit_events": exit_events,
    }


if __name__ == "__main__":
    run_pipeline()
