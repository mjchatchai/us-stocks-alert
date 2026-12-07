"""
2-Stage Exit Tracker for Bot 7: Thep Trader V2 (Sniper Elite + THEP MACD 4/9/4 Runner).
  - Stage 1 (70% Profit Lock): When price snaps back above SMA(5) or RSI(2) >= 70 in profit,
    locks 70% of shares and moves Stop Loss to Breakeven (securing 80%+ Win Rate).
  - Stage 2 (30% THEP Runner): Rides remaining risk-free 30% shares until THEP MACD 4/9/4
    crosses back (เทพ SELL for LONG / เทพ BUY for SHORT) or reaches runner max hold!
  - Protections: Gap-realistic Catastrophe Stop Loss + 10-bar Time Stop if stagnant.
"""

from typing import Dict, List, Tuple
import pandas as pd


class ThepExitTracker:
    def __init__(self, config: Dict):
        self.config = config
        self.filter_mode = str(config.get("filter_mode", "SNIPER_ELITE")).upper()
        tm = config.get("trade_management", {})
        self.tp1_fraction = float(tm.get("tp1_sell_fraction", 0.70))
        self.runner_fraction = float(tm.get("thep_runner_fraction", 0.30))
        self.snap_rsi_long = float(tm.get("snap_exit_rsi2_long", 70.0))
        self.snap_rsi_short = float(tm.get("snap_exit_rsi2_short", 30.0))
        self.max_hold_init = int(tm.get("max_holding_bars_initial", 10))
        self.max_hold_runner = int(tm.get("max_holding_bars_runner", 22))

    @staticmethod
    def _calc_leg_pnl(side: str, entry_price: float, exit_price: float, shares: int) -> float:
        if side.upper() == "SHORT":
            return (entry_price - exit_price) * shares
        return (exit_price - entry_price) * shares

    def evaluate_single_bar(
        self,
        pos: Dict,
        bar: pd.Series,
        bar_time_str: str,
        mode_override: str = "",
    ) -> Tuple[Dict, List[Dict]]:
        up = dict(pos)
        actions: List[Dict] = []

        curr_shares = int(up.get("current_shares", up.get("shares", 0)))
        if curr_shares <= 0 or str(up.get("status", "OPEN")).startswith("CLOSED"):
            return up, actions

        last_eval = str(up.get("last_eval_bar", up.get("entry_bar_time", "")))
        if last_eval and bar_time_str <= last_eval:
            return up, actions

        mode = (mode_override or self.filter_mode).upper()
        side = str(up.get("side", "LONG")).upper()
        ticker = str(up.get("ticker", ""))
        entry = float(up.get("entry_price", 0.0))
        sl = float(up.get("current_sl", up.get("stop_loss", 0.0)))
        init_shares = int(up.get("initial_shares", curr_shares))
        bars_held = int(up.get("bars_held", 0)) + 1

        b_open = float(bar["Open"])
        b_high = float(bar["High"])
        b_low = float(bar["Low"])
        b_close = float(bar["Close"])
        sma_5 = float(bar.get("sma_5", b_close))
        rsi_2 = float(bar.get("rsi_2", 50.0))
        thep_buy = bool(bar.get("thep_buy", False))
        thep_sell = bool(bar.get("thep_sell", False))

        up["bars_held"] = bars_held
        up["last_eval_bar"] = bar_time_str
        up["last_price"] = round(b_close, 2)

        # 1. Catastrophe / Breakeven Stop Loss Check (with overnight gap realism)
        sl_hit = (b_low <= sl) if side == "LONG" else (b_high >= sl)
        if sl_hit:
            fill_price = round(min(b_open, sl) if side == "LONG" else max(b_open, sl), 2)
            leg_pnl = self._calc_leg_pnl(side, entry, fill_price, curr_shares)
            up["total_realized_pnl"] = round(float(up.get("total_realized_pnl", 0.0)) + leg_pnl, 2)
            up["current_shares"] = 0
            up["exit_price"] = fill_price
            up["exit_date"] = bar_time_str
            if up.get("tp1_hit") and abs(sl - entry) < 0.02:
                reason = "Snapback Locked (70%) + Runner BE"
            else:
                reason = "Catastrophe Stop Loss"
            up["exit_reason"] = reason
            up["status"] = "CLOSED_SL"
            actions.append(
                {
                    "type": "EXIT_SL",
                    "ticker": ticker,
                    "side": side,
                    "price": fill_price,
                    "shares": curr_shares,
                    "reason": reason,
                    "bar_time": bar_time_str,
                }
            )
            return up, actions

        # Baseline PURE_THEP mode: exit 100% immediately on opposite THEP 4/9/4 arrow
        if mode == "PURE_THEP":
            if (side == "LONG" and thep_sell) or (side == "SHORT" and thep_buy):
                fill_price = round(b_close, 2)
                leg_pnl = self._calc_leg_pnl(side, entry, fill_price, curr_shares)
                up["total_realized_pnl"] = round(float(up.get("total_realized_pnl", 0.0)) + leg_pnl, 2)
                up["current_shares"] = 0
                up["exit_price"] = fill_price
                up["exit_date"] = bar_time_str
                up["exit_reason"] = "THEP 4/9/4 Opposite Cross"
                up["status"] = "CLOSED_REVERSAL"
                actions.append(
                    {
                        "type": "EXIT_REVERSAL",
                        "ticker": ticker,
                        "side": side,
                        "price": fill_price,
                        "shares": curr_shares,
                        "reason": up["exit_reason"],
                        "bar_time": bar_time_str,
                    }
                )
            return up, actions

        # 2. SNIPER_ELITE Stage 1: Profitable Snapback Lock (SMA 5 or RSI(2) >= 70)
        in_profit = (b_close > entry) if side == "LONG" else (b_close < entry)
        ma_snap = (b_close >= sma_5) if side == "LONG" else (b_close <= sma_5)
        rsi_snap = (rsi_2 >= self.snap_rsi_long) if side == "LONG" else (rsi_2 <= self.snap_rsi_short)

        if not up.get("tp1_hit", False) and in_profit and (ma_snap or rsi_snap):
            fill_price = round(b_close, 2)
            if self.runner_fraction > 0 and curr_shares >= 2:
                sell_sh = max(1, min(curr_shares - 1, int(round(init_shares * self.tp1_fraction))))
                leg_pnl = self._calc_leg_pnl(side, entry, fill_price, sell_sh)
                up["total_realized_pnl"] = round(float(up.get("total_realized_pnl", 0.0)) + leg_pnl, 2)
                up["current_shares"] = curr_shares - sell_sh
                up["tp1_hit"] = True
                up["be_active"] = True
                up["current_sl"] = entry
                actions.append(
                    {
                        "type": "PARTIAL_TP1",
                        "ticker": ticker,
                        "side": side,
                        "price": fill_price,
                        "shares": sell_sh,
                        "remaining_shares": up["current_shares"],
                        "reason": f"Snapback Lock ({sell_sh} sh) -> Ride THEP 4/9/4 Runner (BE SL)",
                        "bar_time": bar_time_str,
                    }
                )
                return up, actions

            # Single-share position or 0% runner configured -> full 100% profit exit cleanly
            leg_pnl = self._calc_leg_pnl(side, entry, fill_price, curr_shares)
            up["total_realized_pnl"] = round(float(up.get("total_realized_pnl", 0.0)) + leg_pnl, 2)
            up["current_shares"] = 0
            up["tp1_hit"] = True
            up["exit_price"] = fill_price
            up["exit_date"] = bar_time_str
            up["exit_reason"] = "Snapback Target Hit (Full Exit)"
            up["status"] = "CLOSED_TP1"
            actions.append(
                {
                    "type": "EXIT_TP1_FULL",
                    "ticker": ticker,
                    "side": side,
                    "price": fill_price,
                    "shares": curr_shares,
                    "reason": up["exit_reason"],
                    "bar_time": bar_time_str,
                }
            )
            return up, actions

        # 3. SNIPER_ELITE Stage 2: THEP MACD 4/9/4 Trend Runner Exit
        if up.get("tp1_hit", False):
            thep_flip = (side == "LONG" and thep_sell) or (side == "SHORT" and thep_buy)
            if thep_flip or bars_held >= self.max_hold_runner:
                fill_price = round(b_close, 2)
                leg_pnl = self._calc_leg_pnl(side, entry, fill_price, curr_shares)
                up["total_realized_pnl"] = round(float(up.get("total_realized_pnl", 0.0)) + leg_pnl, 2)
                up["current_shares"] = 0
                up["tp2_hit"] = True
                up["exit_price"] = fill_price
                up["exit_date"] = bar_time_str
                opp_lbl = "เทพ SELL" if side == "LONG" else "เทพ BUY"
                up["exit_reason"] = (
                    f"THEP 4/9/4 Runner Exit ({opp_lbl})"
                    if thep_flip
                    else f"Runner Max Hold ({self.max_hold_runner}d) Exit"
                )
                up["status"] = "CLOSED_TP2"
                actions.append(
                    {
                        "type": "EXIT_TP2",
                        "ticker": ticker,
                        "side": side,
                        "price": fill_price,
                        "shares": curr_shares,
                        "reason": up["exit_reason"],
                        "bar_time": bar_time_str,
                    }
                )
                return up, actions

        # 4. Initial Time Stop (recycle stagnant capital if no snapback within 10 bars)
        if not up.get("tp1_hit", False) and bars_held >= self.max_hold_init:
            fill_price = round(b_close, 2)
            leg_pnl = self._calc_leg_pnl(side, entry, fill_price, curr_shares)
            up["total_realized_pnl"] = round(float(up.get("total_realized_pnl", 0.0)) + leg_pnl, 2)
            up["current_shares"] = 0
            up["exit_price"] = fill_price
            up["exit_date"] = bar_time_str
            up["exit_reason"] = f"Time Stop ({self.max_hold_init}d Recycle)"
            up["status"] = "CLOSED_TIME"
            actions.append(
                {
                    "type": "EXIT_TIME",
                    "ticker": ticker,
                    "side": side,
                    "price": fill_price,
                    "shares": curr_shares,
                    "reason": up["exit_reason"],
                    "bar_time": bar_time_str,
                }
            )
            return up, actions

        return up, actions

    def evaluate_dataframe(self, pos: Dict, enriched_df: pd.DataFrame) -> Tuple[Dict, List[Dict]]:
        if enriched_df is None or enriched_df.empty:
            return pos, []

        up = dict(pos)
        all_actions: List[Dict] = []
        last_eval = str(up.get("last_eval_bar", up.get("entry_bar_time", "")))

        for ts, row in enriched_df.iterrows():
            ts_str = ts.strftime("%Y-%m-%d") if hasattr(ts, "strftime") and getattr(ts, "hour", 0) == 0 else (
                ts.strftime("%Y-%m-%d %H:%M") if hasattr(ts, "strftime") else str(ts)
            )
            if last_eval and ts_str <= last_eval:
                continue
            up, bar_actions = self.evaluate_single_bar(up, row, ts_str)
            all_actions.extend(bar_actions)
            if up.get("current_shares", 0) <= 0 or str(up.get("status", "")).startswith("CLOSED"):
                break

        return up, all_actions

    @staticmethod
    def build_closed_trade_record(pos: Dict, final_pos: Dict) -> Dict:
        init_shares = int(pos.get("initial_shares", pos.get("shares", 0)))
        init_entry = float(pos.get("entry_price", 0.0))
        risk_per_sh = float(pos.get("risk_per_share", 0.0))
        tot_realized = round(float(final_pos.get("total_realized_pnl", 0.0)), 2)

        init_risk_dollar = init_shares * risk_per_sh
        notional = init_shares * init_entry

        true_r = round(tot_realized / init_risk_dollar, 2) if init_risk_dollar > 0 else 0.0
        pnl_pct = round((tot_realized / notional) * 100.0, 2) if notional > 0 else 0.0

        return {
            "ticker": pos.get("ticker", "-"),
            "side": pos.get("side", "LONG"),
            "entry_date": pos.get("entry_date", "-"),
            "exit_date": final_pos.get("exit_date", "-"),
            "entry_price": init_entry,
            "exit_price": float(final_pos.get("exit_price", 0.0)),
            "shares": init_shares,
            "realized_pnl": tot_realized,
            "r_multiple": true_r,
            "pnl_r": true_r,
            "pnl_pct": pnl_pct,
            "exit_reason": final_pos.get("exit_reason", "-"),
        }
