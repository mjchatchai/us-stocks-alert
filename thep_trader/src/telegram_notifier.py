"""
Concise Telegram Notifier for Bot 7: Thep Trader.
Shows only clear, actionable trade info: Ticker, Buy/Sell Entry, Shares, TP, and SL.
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
    def _format_signal_block(ticker: str, plan) -> str:
        tk = html.escape(str(ticker))
        is_long = plan.side == "LONG"
        icon = "🟢" if is_long else "🔴"
        action_lbl = "ซื้อ (LONG)" if is_long else "ขายชอร์ต (SHORT)"
        entry_lbl = "จุดซื้อ" if is_long else "จุดเปิดขาย"
        sl_pct = abs(plan.entry_price - plan.stop_loss) / plan.entry_price * 100.0 if plan.entry_price > 0 else 0.0

        return "\n".join([
            f"{icon} <b>{action_lbl} ${tk}</b> ({plan.shares} หุ้น)",
            f"├ {entry_lbl}: <code>${plan.entry_price:.2f}</code>",
            f"├ TP1 (แบ่งปิด 70%): <code>${plan.snap_target_est:.2f}</code> | TP2: <code>${plan.runner_target_est:.2f}</code>",
            f"└ SL (ตัดขาดทุน): <code>${plan.stop_loss:.2f}</code> (-{sl_pct:.1f}%)",
        ])

    @classmethod
    def format_entry_alert(cls, sig, plan, timeframe: str = "1d", spy_regime: str = "BULL") -> str:
        return "\n".join([
            f"⚡ <b>สัญญาณใหม่ • THEP TRADER (Bot 7)</b>",
            "━━━━━━━━━━━━━━━━",
            cls._format_signal_block(sig.ticker, plan),
        ])

    @staticmethod
    def format_exit_action(act: Dict, pos: Dict) -> str:
        atype = act.get("type", "")
        tk = html.escape(str(act.get("ticker", "-")))
        is_long = str(act.get("side", "LONG")).upper() == "LONG"
        price = float(act.get("price", 0.0))
        sh = int(act.get("shares", 0))
        exit_lbl = "จุดขาย" if is_long else "จุดซื้อคืน"

        if atype == "PARTIAL_TP1":
            rem_sh = int(act.get("remaining_shares", pos.get("current_shares", 0)))
            entry_p = float(pos.get("entry_price", price))
            return "\n".join([
                f"💰 <b>ถึงเป้า TP1 (แบ่งทำกำไร 70%) • ${tk}</b>",
                f"├ {exit_lbl}: <code>${price:.2f}</code> ({sh} หุ้น)",
                f"└ คงเหลือ: <b>{rem_sh} หุ้น</b> (เลื่อน SL บังทุน <code>${entry_p:.2f}</code>)",
            ])

        if atype in {"EXIT_TP1_FULL", "EXIT_TP2"}:
            icon, title = "🎯", "ปิดทำกำไรครบ (TP)"
        elif atype == "EXIT_TIME":
            icon, title = "⏱️", "ครบกำหนดเวลาถือ — ปิดสถานะ"
        else:
            icon, title = "🛑", "ตัดขาดทุน (SL) — ปิดสถานะ"

        tot_pnl = float(pos.get("total_realized_pnl", 0.0))
        init_sh = int(pos.get("initial_shares", pos.get("shares", 1)))
        init_entry = float(pos.get("entry_price", 1.0))
        pct = (tot_pnl / (init_sh * init_entry) * 100.0) if (init_sh * init_entry) > 0 else 0.0
        pnl_lbl = "กำไรสุทธิ" if tot_pnl >= 0 else "ขาดทุนสุทธิ"

        return "\n".join([
            f"{icon} <b>{title} • ${tk}</b>",
            f"├ {exit_lbl}: <code>${price:.2f}</code> ({sh} หุ้น)",
            f"└ {pnl_lbl}: <code>${tot_pnl:+.2f}</code> (<code>{pct:+.2f}%</code>)",
        ])

    @staticmethod
    def format_status_summary(config: Dict) -> str:
        active = config.get("active_positions", {})
        history: List[Dict] = config.get("trade_history", [])
        equity = float(config.get("account_equity", 5000.0))
        wins = sum(1 for t in history if float(t.get("realized_pnl", 0.0)) > 0)
        wr = (wins / len(history) * 100.0) if history else 0.0

        lines = [
            "📊 <b>สรุปพอร์ต THEP TRADER (Bot 7)</b>",
            "━━━━━━━━━━━━━━━━",
            f"• ทุนปัจจุบัน: <code>${equity:,.2f}</code>",
            f"• ถืออยู่: <code>{len(active)}/{config.get('max_open_positions', 5)} ตัว</code>",
            f"• ปิดแล้ว: <code>{len(history)} ไม้</code> (Win Rate <code>{wr:.1f}%</code>)",
        ]
        if active:
            lines.append("")
            for tk, p in active.items():
                is_long = str(p.get("side", "LONG")).upper() == "LONG"
                s_lbl = "ซื้อ" if is_long else "ชอร์ต"
                lines.append(
                    f"• <b>${html.escape(tk)}</b> ({s_lbl} {p.get('current_shares')} หุ้น)\n"
                    f"  ทุน <code>${float(p.get('entry_price', 0)):.2f}</code> | "
                    f"TP1 <code>${float(p.get('target_tp1', 0)):.2f}</code> | "
                    f"SL <code>${float(p.get('current_sl', 0)):.2f}</code>"
                )
        return "\n".join(lines)

    @classmethod
    def format_scan_summary_report(
        cls,
        config: Dict,
        new_entries: List[Dict],
        date_str: str,
    ) -> tuple[str, Dict]:
        active = config.get("active_positions", {})
        max_open = int(config.get("max_open_positions", 5))

        lines = [
            f"⚡ <b>ผลสแกน THEP TRADER (Bot 7)</b> • <code>{html.escape(date_str)}</code>",
            "━━━━━━━━━━━━━━━━",
        ]

        buttons = []
        if new_entries:
            for item in new_entries:
                sig = item["sig"]
                plan = item["plan"]
                lines.append(cls._format_signal_block(sig.ticker, plan))
                lines.append("")
                buttons.append([
                    {"text": f"📈 ดูกราฟ ${sig.ticker}", "url": f"https://www.tradingview.com/chart/?symbol={sig.ticker}"}
                ])
        else:
            lines.append("⚪ <b>วันนี้ไม่มีสัญญาณซื้อ/ขายใหม่</b>")

        if active:
            lines.append(f"\n💼 <b>หุ้นที่ถืออยู่ในพอร์ต ({len(active)}/{max_open} ตัว):</b>")
            for tk, p in active.items():
                is_long = str(p.get("side", "LONG")).upper() == "LONG"
                entry_lbl = "จุดซื้อ" if is_long else "จุดขายชอร์ต"
                ep = float(p.get("entry_price", 0.0))
                tp1 = float(p.get("target_tp1", 0.0))
                tp2 = float(p.get("target_tp2", 0.0))
                sl = float(p.get("current_sl", 0.0))
                sh = p.get("current_shares", p.get("shares", 0))
                lines.append(
                    f"• <b>${html.escape(tk)}</b> ({sh} หุ้น)\n"
                    f"  ├ {entry_lbl}: <code>${ep:.2f}</code>\n"
                    f"  ├ TP1: <code>${tp1:.2f}</code> | TP2: <code>${tp2:.2f}</code>\n"
                    f"  └ SL: <code>${sl:.2f}</code>"
                )
        else:
            lines.append(f"💼 <b>พอร์ตปัจจุบัน:</b> ว่าง (0/{max_open} ตัว)")

        buttons.append([
            {"text": "📊 แดชบอร์ด Bot 7", "url": "https://mjchatchai.github.io/us-stocks-alert/bot7.html"},
            {"text": "🏠 รวม 7 บอท", "url": "https://mjchatchai.github.io/us-stocks-alert/"},
        ])
        return "\n".join(lines).strip(), {"inline_keyboard": buttons}
