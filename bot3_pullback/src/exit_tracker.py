"""
Exit Tracker & Trade Management Engine (Step [4/4])
- Monitors Active Positions against:
  * Close-Based Stop Loss + Catastrophic Intraday Guard (-1.5R / Gap-Down Open)
  * Pre-TP1 Breakeven Ratchet (+1.0R)
  * Target TP1 (+1.5R) Hit (Partial TP 1 + Move SL to Breakeven, or Full Exit if 1 share)
  * Target TP2 (+3.0R) Hit (Partial TP 2)
  * Daily EMA Trailing Stop for Runner
  * Overextended / Climax Alert
"""

from typing import Dict, List, Tuple
import pandas as pd

from .indicators import compute_ema, compute_atr


class ExitTracker:
    def __init__(self, config: Dict):
        self.config = config
        self.tp1_ratio = float(config.get("tp1_sell_ratio", 0.5))
        self.tp2_ratio = float(config.get("tp2_sell_ratio", 0.5))
        self.tp1_r = float(config.get("tp1_r_multiple", 1.5))
        self.tp2_r = float(config.get("tp2_r_multiple", 3.0))
        self.trailing_ema_period = int(config.get("trailing_ema", 10))
        self.overextended_pct = float(config.get("overextended_ema_threshold_pct", 15.0))
        self.be_ratchet_r = float(config.get("be_ratchet_r_multiple", 1.0))

    def _update_metrics(
        self,
        pos: Dict,
        entry: float,
        risk_per_share: float,
        initial_shares: int,
        curr_close: float,
    ):
        """Calculates true cumulative blended R-multiple and return metrics."""
        initial_dollar_risk = initial_shares * risk_per_share
        tot_realized = float(pos.get("total_realized_pnl", 0.0))
        rem_shares = int(pos.get("current_shares", 0))

        if rem_shares > 0:
            unrealized = round((curr_close - entry) * rem_shares, 2)
            pos["unrealized_pnl"] = unrealized
            pos["unrealized_pct"] = round(((curr_close - entry) / entry) * 100.0, 2) if entry > 0 else 0.0
            blended_pnl = tot_realized + unrealized
        else:
            pos["unrealized_pnl"] = 0.0
            pos["unrealized_pct"] = 0.0
            blended_pnl = tot_realized

        pos["current_r"] = round(blended_pnl / initial_dollar_risk, 2) if initial_dollar_risk > 0 else 0.0
        pos["total_pnl"] = round(blended_pnl, 2)
        pos["current_price"] = round(curr_close, 2)

    def evaluate_position(
        self, position: Dict, df: pd.DataFrame
    ) -> Tuple[Dict, List[Dict]]:
        actions = []
        pos = dict(position)

        df_clean = df.dropna(subset=["Close", "High", "Low"])
        if df_clean.empty:
            return pos, actions

        close = df_clean["Close"]
        high = df_clean["High"]
        low = df_clean["Low"]

        curr_close = float(close.iloc[-1])
        curr_high = float(high.iloc[-1])
        curr_low = float(low.iloc[-1])
        curr_open = float(df_clean["Open"].iloc[-1]) if "Open" in df_clean.columns and pd.notna(df_clean["Open"].iloc[-1]) else curr_close
        date_str = str(df_clean.index[-1])[:10]

        ema_trail = float(compute_ema(close, self.trailing_ema_period).iloc[-1])
        _ = float(compute_atr(df_clean, 14).iloc[-1]) if len(df_clean) >= 15 else 1.0

        entry = float(pos["entry_price"])
        sl = float(pos["current_sl"])
        risk_per_share = float(pos["risk_per_share"])
        curr_shares = int(pos["current_shares"])
        initial_shares = int(pos.get("initial_shares", pos.get("shares", curr_shares)))
        target_tp1 = float(pos.get("target_3r", round(entry + self.tp1_r * risk_per_share, 2)))
        target_tp2 = float(pos.get("target_5r", round(entry + self.tp2_r * risk_per_share, 2)))
        tp1_hit = bool(pos.get("tp1_hit", False))
        tp2_hit = bool(pos.get("tp2_hit", False))
        be_ratchet_hit = bool(pos.get("be_ratchet_hit", pos.get("be_ratcheted", False)))

        # Initial metrics calculation
        self._update_metrics(pos, entry, risk_per_share, initial_shares, curr_close)

        # Skip exit evaluation on entry bar itself (prevent day-0 stop-outs)
        entry_date_str = str(pos.get("entry_date") or "")[:10]
        if entry_date_str and date_str <= entry_date_str:
            return pos, actions

        # 1. Close-Based Stop Loss + Catastrophic Intraday Guard
        disaster_sl = round(sl - (0.5 * risk_per_share), 2)
        if curr_open <= sl or curr_close <= sl or curr_low <= disaster_sl:
            if curr_open <= sl:
                exit_price = round(curr_open, 2)
            elif curr_low <= disaster_sl:
                exit_price = round(min(curr_close, disaster_sl), 2)
            else:
                exit_price = round(curr_close, 2)

            pnl = round((exit_price - entry) * curr_shares, 2)
            pos["status"] = "CLOSED_SL"
            pos["exit_price"] = exit_price
            pos["exit_date"] = date_str
            pos["exit_reason"] = (
                "Breakeven Stop Loss Hit"
                if (tp1_hit or be_ratchet_hit or sl >= entry)
                else "Stop Loss Hit (Close-Confirmed)"
            )
            pos["current_shares"] = 0
            pos["total_realized_pnl"] = round(pos.get("total_realized_pnl", 0.0) + pnl, 2)
            actions.append({
                "type": "STOP_LOSS",
                "ticker": pos["ticker"],
                "shares_sold": curr_shares,
                "price": exit_price,
                "pnl": pnl,
                "message": f"🛑 {pos['ticker']} ปิดหลุดจุด Stop Loss ที่ ${exit_price:.2f} (ปิดออเดอร์ทั้งหมด)",
            })
            self._update_metrics(pos, entry, risk_per_share, initial_shares, exit_price)
            return pos, actions

        # 1.5 Intermediate Breakeven Ratchet (+1.0R Pre-TP1 Protection)
        ratchet_price = round(entry + (self.be_ratchet_r * risk_per_share), 2)
        if not tp1_hit and not be_ratchet_hit and curr_high >= ratchet_price and curr_high < target_tp1 and curr_shares > 0:
            pos["be_ratchet_hit"] = True
            pos["be_ratcheted"] = True
            pos["current_sl"] = round(max(float(pos["current_sl"]), entry), 2)
            sl = pos["current_sl"]
            actions.append({
                "type": "BREAKEVEN_RATCHET",
                "ticker": pos["ticker"],
                "new_sl": pos["current_sl"],
                "message": (
                    f"🛡 <b>${pos['ticker']} บวกทะลุ +{self.be_ratchet_r:.1f}R (@ ${ratchet_price:.2f})</b>\n"
                    f"• ยก Stop Loss มาบังทุนอัตโนมัติที่ <code>${pos['current_sl']:.2f}</code> (ไร้ความเสี่ยงขาดทุน!)"
                ),
            })

        # 2. Check Target TP1 (+1.5R)
        if not tp1_hit and curr_high >= target_tp1 and curr_shares > 0:
            pos["tp1_hit"] = True
            pos["be_ratchet_hit"] = True
            pos["be_ratcheted"] = True
            pos["current_sl"] = round(max(float(pos["current_sl"]), entry), 2)

            if curr_shares <= 1:
                sell_qty = curr_shares
                pnl = round((target_tp1 - entry) * sell_qty, 2)
                pos["status"] = "CLOSED_TP1"
                pos["exit_price"] = target_tp1
                pos["exit_date"] = date_str
                pos["exit_reason"] = f"Target TP1 (+{self.tp1_r:.1f}R) Hit (100% Exit for 1 Share)"
                pos["total_realized_pnl"] = round(pos.get("total_realized_pnl", 0.0) + pnl, 2)
                pos["current_shares"] = 0
                curr_shares = 0

                actions.append({
                    "type": "TP1_3R_FULL",
                    "ticker": pos["ticker"],
                    "shares_sold": sell_qty,
                    "price": target_tp1,
                    "pnl": pnl,
                    "message": (
                        f"🎯 <b>${pos['ticker']} บรรลุเป้าหมาย TP1 (+{self.tp1_r:.1f}R) ที่ ${target_tp1:.2f}</b>\n"
                        f"• ปิดทำกำไร 100% (ถือ 1 หุ้น) จำนวน {sell_qty} หุ้น (+${pnl:.2f})"
                    ),
                })
                self._update_metrics(pos, entry, risk_per_share, initial_shares, target_tp1)
                return pos, actions
            else:
                raw_sell = int(curr_shares * self.tp1_ratio)
                sell_qty = max(1, raw_sell)
                if sell_qty >= curr_shares:
                    sell_qty = curr_shares - 1

                pnl = round((target_tp1 - entry) * sell_qty, 2)
                pos["current_shares"] = curr_shares - sell_qty
                pos["total_realized_pnl"] = round(pos.get("total_realized_pnl", 0.0) + pnl, 2)
                curr_shares = pos["current_shares"]

                actions.append({
                    "type": "TP1_3R",
                    "ticker": pos["ticker"],
                    "shares_sold": sell_qty,
                    "price": target_tp1,
                    "pnl": pnl,
                    "new_sl": pos["current_sl"],
                    "remaining_shares": curr_shares,
                    "message": (
                        f"🎯 {pos['ticker']} บรรลุเป้าหมาย TP1 (+{self.tp1_r:.1f}R) ที่ ${target_tp1:.2f}!\n"
                        f"• ขายทำกำไร 50% จำนวน {sell_qty} หุ้น (+${pnl:.2f})\n"
                        f"• เลื่อน Stop Loss บังทุนมาที่ ${pos['current_sl']:.2f} (พอร์ตไร้ความเสี่ยงแล้ว!)"
                    ),
                })

        # 3. Check Target TP2 (+3.0R)
        if pos.get("tp1_hit", False) and not tp2_hit and curr_high >= target_tp2 and curr_shares > 0:
            if curr_shares <= 1:
                sell_qty = curr_shares
                pnl = round((target_tp2 - entry) * sell_qty, 2)
                pos["tp2_hit"] = True
                pos["status"] = "CLOSED_TP2"
                pos["exit_price"] = target_tp2
                pos["exit_date"] = date_str
                pos["exit_reason"] = f"Target TP2 (+{self.tp2_r:.1f}R) Hit (100% Exit)"
                pos["total_realized_pnl"] = round(pos.get("total_realized_pnl", 0.0) + pnl, 2)
                pos["current_shares"] = 0
                curr_shares = 0

                actions.append({
                    "type": "TP2_5R_FULL",
                    "ticker": pos["ticker"],
                    "shares_sold": sell_qty,
                    "price": target_tp2,
                    "pnl": pnl,
                    "message": (
                        f"🎯🎯 <b>${pos['ticker']} บรรลุเป้าหมายใหญ่ TP2 (+{self.tp2_r:.1f}R) ที่ ${target_tp2:.2f}</b>\n"
                        f"• ปิดทำกำไร 100% จำนวน {sell_qty} หุ้น (+${pnl:.2f})"
                    ),
                })
                self._update_metrics(pos, entry, risk_per_share, initial_shares, target_tp2)
                return pos, actions
            else:
                raw_sell = int(curr_shares * self.tp2_ratio)
                sell_qty = max(1, raw_sell)
                if sell_qty >= curr_shares:
                    sell_qty = curr_shares - 1

                pnl = round((target_tp2 - entry) * sell_qty, 2)
                pos["tp2_hit"] = True
                pos["current_shares"] = curr_shares - sell_qty
                pos["total_realized_pnl"] = round(pos.get("total_realized_pnl", 0.0) + pnl, 2)
                curr_shares = pos["current_shares"]

                actions.append({
                    "type": "TP2_5R",
                    "ticker": pos["ticker"],
                    "shares_sold": sell_qty,
                    "price": target_tp2,
                    "pnl": pnl,
                    "remaining_shares": curr_shares,
                    "message": (
                        f"🎯🎯 {pos['ticker']} บรรลุเป้าหมายใหญ่ TP2 (+{self.tp2_r:.1f}R) ที่ ${target_tp2:.2f}!\n"
                        f"• ขายทำกำไรก้อนที่สองจำนวน {sell_qty} หุ้น (+${pnl:.2f})\n"
                        f"• หุ้นที่เหลือ {curr_shares} หุ้น ปล่อยรันเทรนด์ต่อด้วย Daily EMA {self.trailing_ema_period}"
                    ),
                })

        # 4. Check Trailing EMA Stop for Runner
        if curr_shares > 0 and pos.get("tp1_hit", False) and curr_close < ema_trail:
            pnl = round((curr_close - entry) * curr_shares, 2)
            pos["status"] = "CLOSED_RUNNER"
            pos["exit_price"] = round(curr_close, 2)
            pos["exit_date"] = date_str
            pos["exit_reason"] = f"Closed below EMA {self.trailing_ema_period} (${ema_trail:.2f})"
            pos["total_realized_pnl"] = round(pos.get("total_realized_pnl", 0.0) + pnl, 2)
            pos["current_shares"] = 0

            actions.append({
                "type": "TRAILING_EMA9_EXIT",
                "ticker": pos["ticker"],
                "shares_sold": curr_shares,
                "price": round(curr_close, 2),
                "pnl": pnl,
                "message": (
                    f"📉 {pos['ticker']} แท่งเทียนปิดหลุด Daily EMA {self.trailing_ema_period} ที่ ${curr_close:.2f}\n"
                    f"• ปิดทำกำไรหุ้นส่วนที่เหลือ {curr_shares} หุ้น (+${pnl:.2f})"
                ),
            })
            self._update_metrics(pos, entry, risk_per_share, initial_shares, curr_close)
            return pos, actions

        # 5. Check Climax / Overextension Warning
        dist_ema9_pct = ((curr_close - ema_trail) / ema_trail) * 100.0 if ema_trail > 0 else 0.0
        pos["dist_ema9_pct"] = round(dist_ema9_pct, 1)

        if dist_ema9_pct >= self.overextended_pct and curr_shares > 0:
            actions.append({
                "type": "OVEREXTENDED_WARNING",
                "ticker": pos["ticker"],
                "dist_pct": round(dist_ema9_pct, 1),
                "message": (
                    f"⚡ {pos['ticker']} ราคาพุ่งแรงและอยู่ห่างจาก Daily EMA {self.trailing_ema_period} ถึง +{dist_ema9_pct:.1f}%\n"
                    f"💡 แนะนำ: พิจารณาทยอยแบ่งขายล็อคกำไรเพิ่ม ป้องกันการย่อตัวแรง"
                ),
            })

        self._update_metrics(pos, entry, risk_per_share, initial_shares, curr_close)
        return pos, actions
