"""
Telegram Notifier for Bot 7: Thep Trader V2 (Sniper Elite + THEP MACD 4/9/4 Runner).
"""

import html
import json
import os
from typing import Dict, List, Optional
import urllib.request

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass


class ThepTelegramNotifier:
    def __init__(self, token: Optional[str] = None, chat_id: Optional[str] = None):
        self.token = (
            token
            or os.environ.get("THEP_TRADER_TELEGRAM_TOKEN", "").strip()
            or os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
        )
        self.chat_id = (
            chat_id
            or os.environ.get("THEP_TRADER_CHAT_ID", "").strip()
            or os.environ.get("TELEGRAM_CHAT_ID", "").strip()
        )

    def send_message(self, text: str, reply_markup: Optional[Dict] = None) -> Optional[Dict]:
        if not self.token or not self.chat_id:
            print("[Thep Telegram Mock] Message:\n" + text)
            return None

        url = f"https://api.telegram.org/bot{self.token}/sendMessage"
        payload: Dict = {
            "chat_id": self.chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup

        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            print(f"[Thep Trader] Telegram send_message warning: {e}")
            return None

    @staticmethod
    def format_entry_alert(sig, plan, timeframe: str, spy_regime: str = "BULL") -> str:
        is_long = plan.side == "LONG"
        arrow_icon = "🔵" if is_long else "⚪"
        thep_label = "SNIPER BUY (LONG)" if is_long else "SNIPER SELL (SHORT)"
        tk = html.escape(str(sig.ticker))
        mode = html.escape(str(sig.filter_mode))
        tf = html.escape(str(timeframe).upper())
        notional = plan.shares * plan.entry_price

        lines = [
            f"{arrow_icon} <b>THEP TRADER V2 • {thep_label}</b>",
            f"🇺🇸 <b>{tk}</b>  |  TF: <code>{tf}</code>  |  <code>{html.escape(sig.bar_time)}</code>",
            "━━━━━━━━━━━━━━━━━━",
            f"• <b>Entry:</b> <code>${plan.entry_price:.2f}</code> ({plan.shares} sh • <code>${notional:,.2f}</code>)",
            f"• <b>Stage 1 (70% Lock):</b> ดีดแตะ <code>SMA(5) ~${plan.snap_target_est:.2f}</code> หรือ <code>RSI(2)≥70</code>",
            f"• <b>Stage 2 (30% Runner):</b> รันกำไรไร้ความเสี่ยงจนเกิด <code>THEP 4/9/4</code> ตัดกลับ",
            f"• <b>Catastrophe SL:</b> <code>${plan.stop_loss:.2f}</code>",
            "━━━━━━━━━━━━━━━━━━",
            f"🎯 <b>CumRSI(2):</b> <code>{sig.cum_rsi2:.1f}</code> (RSI2: <code>{sig.rsi_2:.1f}</code>) | <b>3M RS:</b> <code>{sig.roc_63:+.1f}%</code>",
            f"📈 <b>EMA200:</b> <code>${sig.ema_200:.2f}</code> | <b>SPY Regime:</b> <code>{html.escape(spy_regime)}</code> | <b>Mode:</b> <code>{mode}</code>",
        ]
        return "\n".join(lines)

    @staticmethod
    def format_exit_action(act: Dict, pos: Dict) -> str:
        atype = act.get("type", "")
        tk = html.escape(str(act.get("ticker", "-")))
        side = html.escape(str(act.get("side", "LONG")))
        price = float(act.get("price", 0.0))
        sh = int(act.get("shares", 0))
        reason = html.escape(str(act.get("reason", "-")))
        btime = html.escape(str(act.get("bar_time", "-")))

        if atype == "PARTIAL_TP1":
            icon = "💰"
            title = "STAGE 1 SNAPBACK LOCK (70%)"
        elif atype in {"EXIT_TP1_FULL", "EXIT_TP2"}:
            icon = "🎯"
            title = "THEP RUNNER / TARGET CLOSED"
        elif atype == "EXIT_TIME":
            icon = "⏱️"
            title = "TIME STOP RECYCLE"
        else:
            icon = "🛑"
            title = "STOP LOSS — CLOSED"

        lines = [
            f"{icon} <b>THEP TRADER V2 • {title}</b>",
            f"🇺🇸 <b>{tk}</b> (<code>{side}</code>) • <code>{btime}</code>",
            f"• <b>Price:</b> <code>${price:.2f}</code> | <b>Shares:</b> <code>{sh}</code>",
            f"• <b>Detail:</b> {reason}",
        ]
        if str(pos.get("status", "")).startswith("CLOSED"):
            tot_pnl = float(pos.get("total_realized_pnl", 0.0))
            init_sh = int(pos.get("initial_shares", pos.get("shares", 1)))
            init_entry = float(pos.get("entry_price", 1.0))
            pct = (tot_pnl / (init_sh * init_entry) * 100.0) if (init_sh * init_entry) > 0 else 0.0
            lines.append(f"• <b>Net Realized:</b> <code>${tot_pnl:+.2f}</code> (<code>{pct:+.2f}%</code>)")
        return "\n".join(lines)

    @staticmethod
    def format_status_summary(config: Dict) -> str:
        active = config.get("active_positions", {})
        history: List[Dict] = config.get("trade_history", [])
        equity = float(config.get("account_equity", 5000.0))
        start_eq = float(config.get("starting_equity", 5000.0))
        net_usd = equity - start_eq
        wins = sum(1 for t in history if float(t.get("realized_pnl", 0.0)) > 0)
        wr = (wins / len(history) * 100.0) if history else 0.0
        net_r = sum(float(t.get("pnl_r", 0.0)) for t in history)

        lines = [
            "⚡ <b>BOT 7: THEP TRADER V2 (SNIPER ELITE)</b>",
            f"• <b>Timeframe:</b> <code>{html.escape(str(config.get('timeframe', '1d')).upper())}</code> | <b>Mode:</b> <code>{html.escape(str(config.get('filter_mode', 'SNIPER_ELITE')))}</code>",
            f"• <b>Equity:</b> <code>${equity:,.2f}</code> (<code>${net_usd:+,.2f}</code>)",
            f"• <b>Active Positions:</b> <code>{len(active)}/{config.get('max_open_positions', 5)}</code>",
            f"• <b>Closed Trades:</b> <code>{len(history)}</code> | <b>Win Rate:</b> <code>{wr:.1f}%</code> | <b>Net R:</b> <code>{net_r:+.2f}R</code>",
        ]
        if active:
            lines.append("━━━━━━━━━━━━━━━━━━")
            for tk, p in active.items():
                s_badge = "🔵 LONG" if p.get("side") == "LONG" else "⚪ SHORT"
                lines.append(
                    f"• <b>{html.escape(tk)}</b> ({s_badge}) Entry <code>${float(p.get('entry_price', 0)):.2f}</code> | SL <code>${float(p.get('current_sl', 0)):.2f}</code> | Sh <code>{p.get('current_shares')}</code>"
                )
        return "\n".join(lines)

    @staticmethod
    def format_scan_summary_report(
        config: Dict,
        scan_items: List[Dict],
        entered_count: int,
        spy_regime: str,
        scanned_at_str: str,
    ) -> tuple[str, Dict]:
        tf = html.escape(str(config.get("timeframe", "1d")).upper())
        mode = html.escape(str(config.get("filter_mode", "SNIPER_ELITE")))
        equity = float(config.get("account_equity", 5000.0))
        active = config.get("active_positions", {})
        max_open = int(config.get("max_open_positions", 5))

        if spy_regime == "BULL":
            reg_str = "🟢 BULL (เน้นดักช้อน LONG หุ้นนำตลาด)"
        elif spy_regime == "BEAR":
            reg_str = "🔴 BEAR (ชะลอฝั่งซื้อ • เฝ้าระวังดัก SHORT)"
        else:
            reg_str = "🟡 NEUTRAL (ตลาดพักฐานรอเลือกทาง)"

        lines = [
            f"⚡ <b>THEP TRADER V2 SCAN (Bot 7)</b>",
            f"🕒 <code>{html.escape(scanned_at_str)}</code> • TF <code>{tf}</code> • <code>{mode}</code>",
            "━━━━━━━━━━━━━━━━━━",
            f"• <b>ภาวะตลาด (SPY):</b> {reg_str}",
            f"• <b>สแกนครบ:</b> <code>{len(scan_items)} หุ้นผู้นำ</code> | <b>ถืออยู่:</b> <code>{len(active)}/{max_open} ตัว</code>",
            f"• <b>พอร์ตจำลอง:</b> <code>${equity:,.2f}</code>",
            "━━━━━━━━━━━━━━━━━━",
        ]

        if entered_count > 0:
            lines.append(f"✅ <b>เปิดสถานะใหม่อัตโนมัติรอบนี้: {entered_count} ตัว</b>")
        else:
            lines.append("⚪ <b>ไม่มีสัญญาณเข้าใหม่ในรอบนี้</b>")
            # Show Top 3 closest candidates so user sees live market watchlist
            if spy_regime == "BEAR":
                watch = [
                    x for x in scan_items
                    if float(x.get("close", 0)) < float(x.get("ema_200", 0))
                ]
                watch.sort(key=lambda x: float(x.get("cum_rsi2", 50.0)), reverse=True)
                target_note = "เป้า SHORT ≥ 90"
            else:
                watch = [
                    x for x in scan_items
                    if float(x.get("close", 0)) > float(x.get("ema_200", 0))
                    and float(x.get("roc_63", 0)) >= 8.0
                ]
                watch.sort(key=lambda x: float(x.get("cum_rsi2", 50.0)))
                target_note = "เป้าช้อน ≤ 10"

            if watch[:3]:
                lines.append(f"\n👀 <b>3 อันดับเข้าใกล้โซนสไนเปอร์ ({target_note}):</b>")
                for w in watch[:3]:
                    tk = html.escape(str(w.get("ticker", "-")))
                    cl = float(w.get("close", 0.0))
                    crsi = float(w.get("cum_rsi2", 50.0))
                    rs3 = float(w.get("roc_63", 0.0))
                    lines.append(
                        f"• <b>${tk}</b> <code>${cl:.2f}</code> | CumRSI(2): <code>{crsi:.1f}</code> | 3M: <code>{rs3:+.1f}%</code>"
                    )

        markup = {
            "inline_keyboard": [
                [
                    {"text": "📊 แดชบอร์ด Bot 7", "url": "https://mjchatchai.github.io/us-stocks-alert/bot7.html"},
                    {"text": "🏠 รวม 7 บอท", "url": "https://mjchatchai.github.io/us-stocks-alert/"},
                ]
            ]
        }
        return "\n".join(lines), markup
