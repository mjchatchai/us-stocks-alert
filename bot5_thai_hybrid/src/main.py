from datetime import datetime
import os
import sys
import json
import time
import tempfile
import html
from dataclasses import asdict
import yfinance as yf
import pandas as pd

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from bot5_thai_hybrid.src.strategy_engine import ThaiHybridEngine
from bot5_thai_hybrid.src.risk_manager import ThaiRiskManager
from bot5_thai_hybrid.src.exit_tracker import ThaiHybridExitTracker
from bot5_thai_hybrid.src.telegram_notifier import ThaiTelegramNotifier
from bot5_thai_hybrid.src.dashboard_builder import build_dashboard_html

CONFIG_PATH = os.path.join(os.path.dirname(__file__), "..", "config", "config.json")


def load_config():
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def save_config(cfg):
    """Atomic state persistence using tempfile, fsync, and os.replace with Windows retry."""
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


def _download_df(symbol: str, period: str = "3y") -> pd.DataFrame | None:
    try:
        df = yf.download(symbol, period=period, interval="1d", progress=False)
        if df is not None and not df.empty:
            if df.columns.nlevels > 1:
                df.columns = df.columns.get_level_values(0)
            df = df.dropna(subset=["Close", "High", "Low"])
        return df if (df is not None and not df.empty) else None
    except Exception:
        return None


def _is_in_sl_cooldown(ticker: str, trade_history: list, ref_date_str: str, cooldown_days: int = 10) -> bool:
    if cooldown_days <= 0 or not trade_history:
        return False
    try:
        ref_dt = datetime.strptime(ref_date_str[:10], "%Y-%m-%d").date()
    except Exception:
        return False
    tk_up = ticker.upper()
    for t in reversed(trade_history):
        if str(t.get("ticker", "")).upper() != tk_up:
            continue
        r_val = float(t.get("pnl_r", t.get("r_multiple", 0.0)))
        if r_val < 0:
            ex_str = str(t.get("exit_date") or "")[:10]
            try:
                ex_dt = datetime.strptime(ex_str, "%Y-%m-%d").date()
                if 0 <= (ref_dt - ex_dt).days < cooldown_days:
                    return True
            except Exception:
                continue
    return False


def send_weekly_summary(notifier, config, is_thai=True, bot_label="TH HYBRID (Bot 6)"):
    history = config.get("trade_history", [])
    active = config.get("active_positions", {})
    total = len(history)
    wins = sum(1 for h in history if float(h.get("realized_pnl", 0)) > 0)
    win_rate = (wins / total * 100.0) if total > 0 else 0.0
    total_r = sum(float(h.get("pnl_r", h.get("r_multiple", 0))) for h in history)

    win_rs = [float(h.get("pnl_r", h.get("r_multiple", 0))) for h in history if float(h.get("pnl_r", h.get("r_multiple", 0))) > 0]
    loss_rs = [float(h.get("pnl_r", h.get("r_multiple", 0))) for h in history if float(h.get("pnl_r", h.get("r_multiple", 0))) < 0]
    avg_win_r = (sum(win_rs) / len(win_rs)) if win_rs else 0.0
    avg_loss_r = (sum(loss_rs) / len(loss_rs)) if loss_rs else 0.0

    today_str = datetime.now().strftime("%Y-%m-%d")
    lines = [
        f"📊 <b>WEEKLY FORWARD TEST REPORT</b> • <code>{today_str}</code>",
        f"<b>{bot_label}</b>",
        "━━━━━━━━━━━━━━━━",
        f"• หุ้นในพอร์ตปัจจุบัน: <code>{len(active)} ตัว</code>",
        f"• ไม้ปิดรอบสะสม: <code>{total} ไม้</code>",
        f"• Win Rate: <code>{win_rate:.1f}%</code> (ชนะ {wins} / แพ้ {total - wins})",
        f"• กำไรสะสมสุทธิ: <code>{total_r:+.2f}R</code>",
    ]
    if win_rs or loss_rs:
        lines.append(f"• ชนะเฉลี่ย: <code>+{avg_win_r:.2f}R</code> | SL เฉลี่ย: <code>{avg_loss_r:.2f}R</code>")

    notifier.send_message("\n".join(lines))


def run_pipeline():
    print("=" * 60)
    print("🇹🇭 STARTING BOT 6: THAI SET HYBRID MASTER SCANNER")
    print("=" * 60)

    config = load_config()
    today_str = datetime.now().strftime("%Y-%m-%d")

    engine = ThaiHybridEngine(config)
    risk_manager = ThaiRiskManager(config)
    exit_tracker = ThaiHybridExitTracker(config)
    notifier = ThaiTelegramNotifier()

    active_positions = config.get("active_positions", {})
    trade_history = config.get("trade_history", [])
    updated_active = {}

    # 1. Evaluate Active Positions (use 1y history so EMA 50 is fully converged)
    if active_positions:
        print(f"Evaluating {len(active_positions)} active Thai positions...")
        for ticker, pos in list(active_positions.items()):
            df = _download_df(f"{ticker}.BK", period="1y")

            if df is not None and len(df) >= 30:
                up_pos, actions = exit_tracker.evaluate_position(pos, df)
                for act in actions:
                    print(f"Action: {act['message']}")
                    notifier.send_message(act["message"])

                if up_pos["current_shares"] == 0 or up_pos.get("status", "").startswith("CLOSED"):
                    init_shares = int(pos.get("initial_shares", pos.get("shares", 0)))
                    init_entry = float(pos.get("entry_price", 0.0))
                    risk_per_sh = float(pos.get("risk_per_share", 0.0))
                    tot_realized = float(up_pos.get("total_realized_pnl", 0.0))
                    init_risk_dollar = init_shares * risk_per_sh
                    true_r = round(tot_realized / init_risk_dollar, 2) if init_risk_dollar > 0 else 0.0
                    pnl_pct = round((tot_realized / (init_shares * init_entry)) * 100.0, 2) if (init_shares * init_entry) > 0 else 0.0

                    trade_history.append({
                        "ticker": ticker,
                        "entry_date": pos.get("entry_date", "-"),
                        "exit_date": up_pos.get("exit_date", today_str),
                        "entry_price": init_entry,
                        "exit_price": float(up_pos.get("exit_price", 0.0)),
                        "shares": init_shares,
                        "realized_pnl": tot_realized,
                        "r_multiple": true_r,
                        "pnl_r": true_r,
                        "pnl_pct": pnl_pct,
                        "exit_reason": up_pos.get("exit_reason", "-")
                    })
                else:
                    updated_active[ticker] = up_pos
            else:
                updated_active[ticker] = pos

        config["active_positions"] = updated_active
        config["trade_history"] = trade_history

    # 1.5 Evaluate Macro Benchmark Regime (^SET.BK / ^SET50.BK)
    macro_cfg = config.get("macro_regime", {})
    macro_status = {"allow_new_entries": True, "regime_label": "RISK_ON", "reason": "OK"}
    if macro_cfg.get("enabled", True):
        set_df = _download_df(macro_cfg.get("primary_benchmark", "^SET.BK"), period="3y")
        if set_df is None or len(set_df) < 120:
            set_df = _download_df(macro_cfg.get("secondary_benchmark", "^SET50.BK"), period="3y")
        if set_df is not None and len(set_df) >= 120:
            macro_status = engine.evaluate_macro_regime(set_df)
            print(f"Macro Regime: {macro_status['regime_label']} ({macro_status['reason']})")

    # 2. Scan Universe for New Signals (use 3y history so EMA 200 has >= 700 bars to converge)
    universe = config.get("universe", [])
    new_signals = []

    if macro_status.get("allow_new_entries", True):
        print(f"Scanning {len(universe)} SET Leaders...")
        for ticker in universe:
            if ticker in updated_active:
                continue
            df = _download_df(f"{ticker}.BK", period="3y")
            if df is None:
                continue

            sig = engine.evaluate_ticker(ticker, df)
            if sig:
                plan = risk_manager.calculate_trade_plan(
                    ticker=sig.ticker,
                    entry_price=sig.entry_price,
                    curr_low=sig.curr_low,
                    prior_low=sig.prior_low,
                    atr=sig.atr
                )
                # Only proceed if plan is viable and shares > 0
                if plan.is_valid and plan.shares > 0:
                    s_dict = asdict(sig)
                    s_dict["curr_close"] = sig.entry_price
                    s_dict["curr_high"] = sig.entry_price * 1.01
                    s_dict["zone_bottom"] = sig.support_level * 0.99
                    s_dict["zone_top"] = sig.support_level * 1.01
                    s_dict["ema9"] = sig.entry_price
                    s_dict["ema21"] = sig.support_level
                    s_dict["avwap"] = sig.support_level
                    s_dict["prior_high"] = sig.entry_price
                    s_dict["is_first_retest"] = True
                    s_dict["reversal_confirmed"] = True
                    s_dict["in_pullback_zone"] = True
                    s_dict["stage"] = "Stage 2 (Pullback Retest)"
                    new_signals.append({
                        "ticker": sig.ticker,
                        "signal": sig,
                        "setup": s_dict,
                        "plan": plan,
                        "close": sig.entry_price,
                        "rs_percentile": 85,
                        "ret_1m": sig.perf_3m / 3.0,
                        "ret_3m": sig.perf_3m,
                        "ret_6m": sig.perf_6m,
                        "vol_20": getattr(sig, 'volume_20d', getattr(sig, 'turnover_20d', 1000000)),
                        "higher_low_ok": True,
                        "vcp_ok": True,
                        "ema_flattening_or_up": True,
                        "bar_date": str(df.index[-1])[:10],
                    })
    else:
        print(f"Skipping new entries due to Macro Regime: {macro_status['reason']}")

    print(f"Found {len(new_signals)} valid Thai Hybrid setups!")

    # 2.5 Auto-Paper Trade Entry (จำกัดเพดานพอร์ต max_open_positions + Cooldown 10 วันหลังโดน SL)
    max_open = int(config.get("max_open_positions", config.get("risk_management", {}).get("max_open_positions", 5)))
    cooldown_days = int(config.get("sl_cooldown_days", 10))
    new_signals.sort(key=lambda x: (-getattr(x["signal"], "adx", 0.0), -getattr(x["signal"], "perf_3m", 0.0)))
    auto_bought = []
    for item in new_signals:
        if len(updated_active) >= max_open:
            break
        s = item["signal"]
        p = item["plan"]
        tk = s.ticker
        bar_dt = item.get("bar_date", today_str)
        if tk not in updated_active and p.is_valid and p.shares > 0:
            if _is_in_sl_cooldown(tk, trade_history, bar_dt, cooldown_days):
                print(f"[Cooldown] {tk} เพิ่งโดน SL ภายใน {cooldown_days} วัน -> พักรอรอบใหม่")
                continue
            r_per_sh = round(p.entry_price - p.stop_loss, 2)
            updated_active[tk] = {
                "ticker": tk,
                "entry_price": p.entry_price,
                "current_sl": p.stop_loss,
                "stop_loss": p.stop_loss,
                "risk_per_share": r_per_sh,
                "shares": p.shares,
                "current_shares": p.shares,
                "initial_shares": p.shares,
                "target_3r": p.target_3r,
                "target_5r": getattr(p, "target_5r", round(p.entry_price + 3.0 * r_per_sh, 2)),
                "entry_date": bar_dt,
                "auto_paper_trade": True
            }
            auto_bought.append(tk)
            print(f"Auto-Paper Trade Entry: {tk} @ {p.entry_price:.2f} B ({p.shares:,} shares) | TP1(1.5R): {p.target_3r:.2f} B")

    config["active_positions"] = updated_active

    # 3. Send Telegram Alerts
    lines = [
        f"🎯 <b>TH HYBRID SCAN (Bot 6)</b> • <code>{today_str}</code>",
        "━━━━━━━━━━━━━━━━"
    ]
    buttons = []
    if new_signals:
        for item in new_signals[:3]:
            s = item["signal"]
            p = item["plan"]
            r_pct = (((p.entry_price - p.stop_loss) / p.entry_price) * 100.0)

            lines.append(f"🟢 <b>{s.ticker}</b>")
            lines.append(f"├ เข้า: <code>{p.entry_price:.2f} ฿</code> | SL: <code>{p.stop_loss:.2f} ฿</code> (-{r_pct:.1f}%)")
            lines.append(f"├ ซื้อ: <b>{p.shares:,} หุ้น</b> ({p.capital_allocated:,.0f} ฿)")
            lines.append(f"└ เป้า TP1 (1.5R): <code>{p.target_3r:.2f} ฿</code> | เป้า TP2 (3R): <code>{p.target_5r:.2f} ฿</code>")
            if p.warning_note:
                lines.append(f"⚠️ <i>{html.escape(p.warning_note)}</i>")
            lines.append("")

            buttons.append([
                {"text": f"✅ ซื้อ {s.ticker} ({p.shares:,} หุ้น)", "callback_data": f"bot6_buy_{s.ticker}_{p.shares}_{p.entry_price:.2f}"},
                {"text": f"📈 กราฟ {s.ticker}", "url": f"https://www.tradingview.com/chart/?symbol=SET:{s.ticker}"}
            ])

        if auto_bought:
            lines.append(f"🤖 <b>[Auto-Paper Trade]</b> บันทึกเข้าพอร์ต {len(auto_bought)} ตัวแล้ว")
            lines.append("")
    else:
        if not macro_status.get("allow_new_entries", True):
            lines.append(f"🛡 <b>ชะลอการเปิดสถานะใหม่ (Macro Risk-Off)</b>\n<code>{html.escape(macro_status.get('reason', ''))}</code>")
        else:
            lines.append("⚪ <b>ไม่มีสัญญาณซื้อใหม่</b>")

    markup = {"inline_keyboard": buttons} if buttons else None
    notifier.send_message("\n".join(lines), reply_markup=markup)

    config["last_scan_date"] = today_str
    save_config(config)

    # 4. Build Web Dashboard
    os.makedirs("bot5_thai_hybrid/docs", exist_ok=True)
    build_dashboard_html(
        config=config,
        buy_signals=new_signals,
        pullback_candidates=new_signals,
        all_screened=new_signals,
        active_positions=config.get("active_positions", {}),
        trade_history=config.get("trade_history", []),
        last_scan_date=today_str,
        output_path="bot5_thai_hybrid/docs/index.html"
    )

    # Weekly Summary Report (Friday for Thai SET)
    if datetime.now().weekday() == 4:
        send_weekly_summary(notifier, config, is_thai=True, bot_label="TH HYBRID (Bot 6)")

    print("Bot 6 Thai Pipeline completed successfully!")


if __name__ == "__main__":
    run_pipeline()
