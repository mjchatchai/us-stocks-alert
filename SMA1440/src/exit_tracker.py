"""
Exit Tracker for SMA1440 Bot (supports both LONG and SHORT positions).
Tracks:
- Stop Loss hit (swing low for LONG, swing high for SHORT)
- Take Profit hit (SMA 20 target fixed at entry, or trailing SMA 20 if configured)
- Max holding bars expiration
Outputs closed records compatible with Master Dashboard (`pnl_r`, `pnl_pct`, `r_multiple`).
"""

from __future__ import annotations

from typing import Dict, List, Tuple
import pandas as pd


class ExitTracker:
    def __init__(self, config: Dict):
        sig_cfg = config.get("signal_settings", {})
        self.max_holding_bars = int(sig_cfg.get("max_holding_bars", 200))

    def evaluate_position(
        self,
        ticker: str,
        pos: Dict,
        df: pd.DataFrame,
        exit_date: str,
    ) -> Tuple[Dict, List[Dict]]:
        """
        Evaluate a single open position against the latest bar(s).
        Returns (updated_pos, events).
        Each event has: {"type": "SL"|"TP"|"TIMEOUT", "ticker": ..., "message": ..., "record": ...}
        """
        updated = dict(pos)
        events: List[Dict] = []

        if df is None or df.empty:
            return updated, events

        direction = str(updated.get("direction", "LONG")).upper()
        entry_price = float(updated.get("entry_price", 0.0))
        shares = int(updated.get("current_shares", updated.get("entry_shares", 0)))
        current_sl = float(updated.get("current_sl", 0.0))
        target_tp = float(updated.get("target_tp", 0.0))
        initial_risk_dollar = float(updated.get("initial_risk_dollar", 0.0))
        bars_held = int(updated.get("bars_held", 0))

        if shares <= 0 or entry_price <= 0:
            updated["status"] = "CLOSED_INVALID"
            return updated, events

        last_bar = df.iloc[-1]
        bar_high = float(last_bar["High"])
        bar_low = float(last_bar["Low"])
        bar_close = float(last_bar["Close"])
        bars_held += 1
        updated["bars_held"] = bars_held
        updated["last_price"] = round(bar_close, 4)

        exit_reason = None
        exit_price = None

        if direction == "LONG":
            # Conservative: check SL before TP if both hit in the same bar
            if current_sl > 0 and bar_low <= current_sl:
                exit_reason = "STOP_LOSS"
                exit_price = current_sl
            elif target_tp > entry_price and bar_high >= target_tp:
                exit_reason = "TAKE_PROFIT_SMA20"
                exit_price = target_tp
        else:  # SHORT
            if current_sl > 0 and bar_high >= current_sl:
                exit_reason = "STOP_LOSS"
                exit_price = current_sl
            elif 0 < target_tp < entry_price and bar_low <= target_tp:
                exit_reason = "TAKE_PROFIT_SMA20"
                exit_price = target_tp

        if exit_reason is None and self.max_holding_bars > 0 and bars_held >= self.max_holding_bars:
            exit_reason = "MAX_BARS_EXIT"
            exit_price = bar_close

        if exit_reason is not None and exit_price is not None:
            if direction == "LONG":
                realized_pnl = (exit_price - entry_price) * shares
                pnl_pct = ((exit_price - entry_price) / entry_price) * 100.0
            else:
                realized_pnl = (entry_price - exit_price) * shares
                pnl_pct = ((entry_price - exit_price) / entry_price) * 100.0

            pnl_r = (realized_pnl / initial_risk_dollar) if initial_risk_dollar > 0 else 0.0
            realized_pnl = round(realized_pnl, 2)
            pnl_pct = round(pnl_pct, 2)
            pnl_r = round(pnl_r, 2)

            updated["current_shares"] = 0
            updated["status"] = f"CLOSED_{exit_reason}"
            updated["total_realized_pnl"] = round(float(updated.get("total_realized_pnl", 0.0)) + realized_pnl, 2)

            record = {
                "ticker": ticker,
                "direction": direction,
                "entry_source": updated.get("entry_source", "SMA"),
                "entry_date": updated.get("entry_date", exit_date),
                "exit_date": exit_date,
                "entry_price": round(entry_price, 4),
                "exit_price": round(exit_price, 4),
                "shares": shares,
                "exit_reason": exit_reason,
                "realized_pnl": realized_pnl,
                "pnl_r": pnl_r,
                "pnl_pct": pnl_pct,
                "r_multiple": pnl_r,
            }
            events.append(
                {
                    "type": exit_reason,
                    "ticker": ticker,
                    "record": record,
                    "message": (
                        f"{'✅' if realized_pnl >= 0 else '🛑'} <b>{exit_reason}</b> {ticker} ({direction}) "
                        f"Exit ${exit_price:.2f} | PnL ${realized_pnl:+.2f} ({pnl_r:+.2f}R / {pnl_pct:+.2f}%)"
                    ),
                }
            )
        else:
            # Update unrealized PnL & blended R
            if direction == "LONG":
                unrealized = (bar_close - entry_price) * shares
            else:
                unrealized = (entry_price - bar_close) * shares
            updated["unrealized_pnl"] = round(unrealized, 2)
            updated["blended_r"] = (
                round(unrealized / initial_risk_dollar, 2) if initial_risk_dollar > 0 else 0.0
            )

        return updated, events
