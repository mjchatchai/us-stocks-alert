"""
Exit Tracker for Bot 5 (US Macro Trend Hybrid Scanner):
1. Close-Based Stop Loss + Catastrophic Intraday Guard (-1.5R / Opening Gap-Down) -> Full Exit
2. Intermediate Breakeven Ratchet (+1.0R) -> Raises SL to Entry before TP1 to prevent profit surrender
3. Target TP1 (+1.5R) Hit -> Partial Exit 50% + Move SL to Breakeven
4. Target TP2 (+3.0R) Hit -> Partial Exit 50% of remaining runner
5. Unconditional Structural Trend Failure Exit -> Close < EMA 50 and MACD < 0 (Pre- or Post-TP1)
6. Post-TP1 Trailing EMA Stop -> Trailing Stop on Daily EMA 10 with dynamic SL state persistence
7. Time-Based Stagnation Exit -> Exits dead-money trades held >= max_holding_bars with < +0.5R
"""
from typing import Dict, List, Tuple
import pandas as pd
from .indicators import compute_ema, compute_macd


class USHybridExitTracker:
    def __init__(self, config: Dict):
        self.config = config
        tm = config.get("trade_management", {})
        self.tp1_ratio = float(tm.get("tp1_sell_ratio", tm.get("tp1_sell_fraction", config.get("tp1_sell_ratio", 0.5))))
        self.tp1_r = float(tm.get("tp1_r_multiple", config.get("tp1_r_multiple", 1.5)))
        self.tp2_r = float(tm.get("tp2_r_multiple", config.get("tp2_r_multiple", 3.0)))
        self.trailing_ema = int(tm.get("trailing_ema", config.get("trailing_ema", 10)))
        self.be_ratchet_r = float(tm.get("be_ratchet_r_multiple", config.get("be_ratchet_r_multiple", 1.0)))
        self.max_holding_bars = int(tm.get("max_holding_bars", config.get("max_holding_bars", 20)))
        self.stagnation_min_r = float(tm.get("stagnation_min_r", config.get("stagnation_min_r", 0.5)))

    def evaluate_position(self, position: Dict, df: pd.DataFrame) -> Tuple[Dict, List[Dict]]:
        actions = []
        pos = dict(position)
        tk = pos.get("ticker", "")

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

        ema_trail = float(compute_ema(close, self.trailing_ema).iloc[-1])
        ema50 = float(compute_ema(close, 50).iloc[-1])
        macd, _, _ = compute_macd(close)
        m_val = float(macd.iloc[-1])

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

        pos["current_price"] = round(curr_close, 2)
        pos["unrealized_pnl"] = round((curr_close - entry) * curr_shares, 2)

        # Skip exit evaluation on entry bar itself
        entry_date_str = str(pos.get("entry_date") or "")[:10]
        if entry_date_str and date_str <= entry_date_str:
            self._update_metrics(pos, entry, risk_per_share, initial_shares, curr_close)
            return pos, actions

        pos["bars_held"] = int(pos.get("bars_held", 0)) + 1

        # -----------------------------------------------------------------
        # 1. Close-Based Stop Loss + Catastrophic Intraday Guard
        # -----------------------------------------------------------------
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
            pos["total_realized_pnl"] = round(pos.get("total_realized_pnl", 0.0) + pnl, 2)
            pos["current_shares"] = 0

            actions.append({
                "type": "STOP_LOSS",
                "ticker": tk,
                "shares_sold": curr_shares,
                "price": exit_price,
                "pnl": pnl,
                "message": (
                    f"🛑 <b>${tk} ปิดหลุด SL (<code>${exit_price:.2f}</code>)</b>\n"
                    f"└ ปิดสถานะ {curr_shares} sh ({pnl:+,.2f})"
                ),
            })
            self._update_metrics(pos, entry, risk_per_share, initial_shares, exit_price)
            return pos, actions

        # -----------------------------------------------------------------
        # 1.5 Intermediate Breakeven Ratchet (+1.0R Pre-TP1 Protection)
        # -----------------------------------------------------------------
        ratchet_price = round(entry + (self.be_ratchet_r * risk_per_share), 2)
        if not tp1_hit and not be_ratchet_hit and curr_high >= ratchet_price and curr_high < target_tp1 and curr_shares > 0:
            pos["be_ratchet_hit"] = True
            pos["be_ratcheted"] = True
            pos["current_sl"] = round(max(float(pos["current_sl"]), entry), 2)
            sl = pos["current_sl"]

        # -----------------------------------------------------------------
        # 2. Target TP1 (+1.5R) Hit
        # -----------------------------------------------------------------
        if not tp1_hit and curr_high >= target_tp1 and curr_shares > 0:
            pos["tp1_hit"] = True
            pos["be_ratchet_hit"] = True
            pos["current_sl"] = round(max(float(pos["current_sl"]), entry), 2)

            if curr_shares <= 1:
                sell_qty = 1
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
                    "ticker": tk,
                    "shares_sold": sell_qty,
                    "price": target_tp1,
                    "pnl": pnl,
                    "message": (
                        f"🎯 <b>${tk} ถึงเป้า TP1 (+{self.tp1_r:.1f}R) @ <code>${target_tp1:.2f}</code></b>\n"
                        f"└ ปิดทำกำไร 100% ({sell_qty} sh): <code>+${pnl:,.2f}</code>"
                    ),
                })
                self._update_metrics(pos, entry, risk_per_share, initial_shares, target_tp1)
                return pos, actions
            else:
                sell_qty = max(1, int(curr_shares * self.tp1_ratio))
                if sell_qty >= curr_shares:
                    sell_qty = curr_shares - 1

                pnl = round((target_tp1 - entry) * sell_qty, 2)
                pos["current_shares"] = curr_shares - sell_qty
                pos["total_realized_pnl"] = round(pos.get("total_realized_pnl", 0.0) + pnl, 2)
                curr_shares = pos["current_shares"]

                actions.append({
                    "type": "TP1_3R",
                    "ticker": tk,
                    "shares_sold": sell_qty,
                    "price": target_tp1,
                    "pnl": pnl,
                    "message": (
                        f"🎯 <b>${tk} ถึงเป้า TP1 (+{self.tp1_r:.1f}R) @ <code>${target_tp1:.2f}</code></b>\n"
                        f"├ ขายล็อคกำไร 50% ({sell_qty} sh): <code>+${pnl:,.2f}</code>\n"
                        f"└ ยก SL บังทุน: <code>${pos['current_sl']:.2f}</code>"
                    ),
                })

        # -----------------------------------------------------------------
        # 3. Target TP2 (+3.0R) Hit
        # -----------------------------------------------------------------
        if pos.get("tp1_hit", False) and not tp2_hit and curr_high >= target_tp2 and curr_shares > 0:
            pos["tp2_hit"] = True

            if curr_shares <= 1:
                sell_qty = 1
                pnl = round((target_tp2 - entry) * sell_qty, 2)
                pos["status"] = "CLOSED_TP2"
                pos["exit_price"] = target_tp2
                pos["exit_date"] = date_str
                pos["exit_reason"] = f"Target TP2 (+{self.tp2_r:.1f}R) Hit (Final Exit)"
                pos["total_realized_pnl"] = round(pos.get("total_realized_pnl", 0.0) + pnl, 2)
                pos["current_shares"] = 0
                curr_shares = 0

                actions.append({
                    "type": "TP2_5R_FULL",
                    "ticker": tk,
                    "shares_sold": sell_qty,
                    "price": target_tp2,
                    "pnl": pnl,
                    "message": (
                        f"🎯🎯 <b>${tk} ถึงเป้าใหญ่ TP2 (+{self.tp2_r:.1f}R) @ <code>${target_tp2:.2f}</code></b>\n"
                        f"└ ปิดทำกำไรไม้สุดท้าย ({sell_qty} sh): <code>+${pnl:,.2f}</code>"
                    ),
                })
                self._update_metrics(pos, entry, risk_per_share, initial_shares, target_tp2)
                return pos, actions
            else:
                sell_qty = max(1, curr_shares // 2)
                pnl = round((target_tp2 - entry) * sell_qty, 2)
                pos["current_shares"] = curr_shares - sell_qty
                pos["total_realized_pnl"] = round(pos.get("total_realized_pnl", 0.0) + pnl, 2)
                curr_shares = pos["current_shares"]

                actions.append({
                    "type": "TP2_5R",
                    "ticker": tk,
                    "shares_sold": sell_qty,
                    "price": target_tp2,
                    "pnl": pnl,
                    "message": (
                        f"🎯🎯 <b>${tk} ถึงเป้าใหญ่ TP2 (+{self.tp2_r:.1f}R) @ <code>${target_tp2:.2f}</code></b>\n"
                        f"├ ขายทำกำไรก้อนสอง ({sell_qty} sh): <code>+${pnl:,.2f}</code>\n"
                        f"└ หุ้นที่เหลือ {curr_shares} sh ปล่อยรันต่อด้วย Daily EMA {self.trailing_ema}"
                    ),
                })

        # -----------------------------------------------------------------
        # 4. Unconditional Macro Structural Breakdown Exit (Pre- or Post-TP1)
        # -----------------------------------------------------------------
        if curr_shares > 0 and (curr_close < ema50 and m_val < 0):
            sold_sh = curr_shares
            pnl = round((curr_close - entry) * sold_sh, 2)
            pos["status"] = "CLOSED_TRAILING" if pos.get("tp1_hit", False) else "CLOSED_STRUCTURAL_FAIL"
            pos["exit_price"] = round(curr_close, 2)
            pos["exit_date"] = date_str
            pos["exit_reason"] = "Macro Trend Breakdown (Close < EMA50 and MACD < 0)"
            pos["total_realized_pnl"] = round(pos.get("total_realized_pnl", 0.0) + pnl, 2)
            pos["current_shares"] = 0
            curr_shares = 0

            actions.append({
                "type": "STRUCTURAL_BREAKDOWN_EXIT",
                "ticker": tk,
                "shares_sold": sold_sh,
                "price": round(curr_close, 2),
                "pnl": pnl,
                "message": (
                    f"🚨 <b>${tk} โครงสร้างเทรนด์เสีย (หลุด EMA 50 & MACD &lt; 0) @ <code>${curr_close:.2f}</code></b>\n"
                    f"└ ปิดสถานะปกป้องพอร์ต: <code>{pnl:+,.2f}</code>"
                ),
            })
            self._update_metrics(pos, entry, risk_per_share, initial_shares, curr_close)
            return pos, actions

        # -----------------------------------------------------------------
        # 5. Trailing EMA Stop for Remaining Runner (Post-TP1)
        # -----------------------------------------------------------------
        if pos.get("tp1_hit", False) and curr_shares > 0:
            if curr_close < ema_trail or curr_close < ema50 or m_val < 0:
                sold_sh = curr_shares
                pnl = round((curr_close - entry) * sold_sh, 2)
                pos["status"] = "CLOSED_TRAILING"
                pos["exit_price"] = round(curr_close, 2)
                pos["exit_date"] = date_str
                pos["exit_reason"] = f"Trailing Stop Exit (Closed below EMA {self.trailing_ema})"
                pos["total_realized_pnl"] = round(pos.get("total_realized_pnl", 0.0) + pnl, 2)
                pos["current_shares"] = 0
                curr_shares = 0

                actions.append({
                    "type": "TRAILING_EXIT",
                    "ticker": tk,
                    "shares_sold": sold_sh,
                    "price": round(curr_close, 2),
                    "pnl": pnl,
                    "message": (
                        f"🚨 <b>${tk} หลุดเทรนด์ EMA {self.trailing_ema} @ <code>${curr_close:.2f}</code></b>\n"
                        f"└ ปิดรอบไม้ที่เหลือ: <code>{pnl:+,.2f}</code>"
                    ),
                })
                self._update_metrics(pos, entry, risk_per_share, initial_shares, curr_close)
                return pos, actions
            else:
                pos["current_sl"] = round(max(float(pos["current_sl"]), round(ema_trail, 2)), 2)

        # -----------------------------------------------------------------
        # 6. Time-Based Stagnation Exit
        # -----------------------------------------------------------------
        if not pos.get("tp1_hit", False) and curr_shares > 0 and pos["bars_held"] >= self.max_holding_bars:
            curr_r_gain = ((curr_close - entry) / risk_per_share) if risk_per_share > 0 else 0.0
            if curr_r_gain < self.stagnation_min_r:
                sold_sh = curr_shares
                pnl = round((curr_close - entry) * sold_sh, 2)
                pos["status"] = "CLOSED_STAGNATION"
                pos["exit_price"] = round(curr_close, 2)
                pos["exit_date"] = date_str
                pos["exit_reason"] = f"Time Stagnation Exit ({pos['bars_held']} bars held, < {self.stagnation_min_r}R)"
                pos["total_realized_pnl"] = round(pos.get("total_realized_pnl", 0.0) + pnl, 2)
                pos["current_shares"] = 0

                actions.append({
                    "type": "STAGNATION_EXIT",
                    "ticker": tk,
                    "shares_sold": sold_sh,
                    "price": round(curr_close, 2),
                    "pnl": pnl,
                    "message": (
                        f"⏳ <b>${tk} ถือครบ {pos['bars_held']} วัน ราคาไม่วิ่ง (&lt; +{self.stagnation_min_r}R)</b>\n"
                        f"└ ปิดสถานะหมุนเวียนทุน @ <code>${curr_close:.2f}</code> ({pnl:+,.2f})"
                    ),
                })

        self._update_metrics(pos, entry, risk_per_share, initial_shares, curr_close)
        return pos, actions

    def _update_metrics(self, pos: Dict, entry: float, risk_per_share: float, initial_shares: int, curr_close: float):
        """Calculates true blended R-multiple and percentage returns."""
        initial_dollar_risk = initial_shares * risk_per_share
        tot_realized = float(pos.get("total_realized_pnl", 0.0))
        rem_shares = int(pos.get("current_shares", 0))

        if rem_shares > 0:
            unrealized = round((curr_close - entry) * rem_shares, 2)
            pos["unrealized_pnl"] = unrealized
            blended_pnl = tot_realized + unrealized
        else:
            pos["unrealized_pnl"] = 0.0
            blended_pnl = tot_realized

        pos["current_r"] = round(blended_pnl / initial_dollar_risk, 2) if initial_dollar_risk > 0 else 0.0
        pos["total_pnl"] = round(blended_pnl, 2)
        pos["current_price"] = round(curr_close, 2)
