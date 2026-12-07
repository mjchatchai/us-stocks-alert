"""
Bi-Directional Risk Manager for Bot 7: Thep Trader V2 (Sniper Elite).
Enforces strict 25% max capital allocation per position (zero leverage across 5 slots)
and wide 3.5x ATR catastrophe stop so short-term panic noise never shakes out winners.
"""

from dataclasses import dataclass
from typing import Dict


@dataclass
class PositionPlan:
    side: str                   # "LONG" or "SHORT"
    entry_price: float
    stop_loss: float
    risk_per_share: float
    shares: int
    snap_target_est: float      # Dynamic SMA(5) snapback reference at entry
    runner_target_est: float    # Reference +1.5R runner estimate for Master Dashboard display
    is_valid: bool
    invalid_reason: str = ""


class ThepRiskManager:
    def __init__(self, config: Dict):
        self.config = config
        self.risk_pct = float(config.get("risk_per_trade_pct", 3.5))
        self.max_alloc_pct = float(config.get("max_allocation_pct", 0.25))

        tm = config.get("trade_management", {})
        self.atr_mult = float(tm.get("atr_stop_multiplier", 3.5))
        self.min_stop_pct = float(tm.get("min_stop_distance_pct", 0.015))
        self.max_stop_pct = float(tm.get("max_stop_distance_pct", 0.15))

    def build_position_plan(
        self,
        side: str,
        entry_price: float,
        atr: float,
        account_equity: float,
        sma_5: float = 0.0,
    ) -> PositionPlan:
        side_u = side.upper()
        if side_u not in {"LONG", "SHORT"}:
            return PositionPlan(side_u, entry_price, 0.0, 0.0, 0, 0.0, 0.0, False, "Invalid side")
        if entry_price <= 0 or account_equity <= 0:
            return PositionPlan(side_u, entry_price, 0.0, 0.0, 0, 0.0, 0.0, False, "Non-positive price or equity")

        atr_val = max(0.0, float(atr))
        raw_r_sh = max(entry_price * self.min_stop_pct, self.atr_mult * atr_val)

        if side_u == "LONG":
            stop_loss = round(entry_price - raw_r_sh, 2)
            risk_per_share = round(entry_price - stop_loss, 4)
        else:
            stop_loss = round(entry_price + raw_r_sh, 2)
            risk_per_share = round(stop_loss - entry_price, 4)

        if risk_per_share <= 0:
            return PositionPlan(side_u, entry_price, stop_loss, 0.0, 0, 0.0, 0.0, False, "Invalid stop distance")

        stop_pct = risk_per_share / entry_price
        if stop_pct > self.max_stop_pct + 1e-9:
            return PositionPlan(
                side_u,
                round(entry_price, 2),
                stop_loss,
                risk_per_share,
                0,
                0.0,
                0.0,
                False,
                f"Stop distance {stop_pct*100:.1f}% exceeds max {self.max_stop_pct*100:.1f}%",
            )

        risk_budget = account_equity * (self.risk_pct / 100.0)
        max_alloc_dollars = account_equity * self.max_alloc_pct

        shares_by_risk = int(risk_budget // risk_per_share)
        shares_by_cap = int(max_alloc_dollars // entry_price)
        shares = min(shares_by_risk, shares_by_cap)

        if side_u == "LONG":
            snap_est = round(max(sma_5, entry_price * 1.025), 2)
            runner_est = round(entry_price + 1.5 * risk_per_share, 2)
        else:
            snap_est = round(min(sma_5 if sma_5 > 0 else entry_price * 0.975, entry_price * 0.975), 2)
            runner_est = round(entry_price - 1.5 * risk_per_share, 2)

        if shares <= 0:
            reason = (
                f"Share price ${entry_price:.2f} exceeds {self.max_alloc_pct*100:.0f}% cap (${max_alloc_dollars:.2f})"
                if shares_by_cap <= 0
                else f"Risk/sh (${risk_per_share:.2f}) exceeds budget (${risk_budget:.2f})"
            )
            return PositionPlan(
                side_u,
                round(entry_price, 2),
                stop_loss,
                risk_per_share,
                0,
                snap_est,
                runner_est,
                False,
                reason,
            )

        return PositionPlan(
            side=side_u,
            entry_price=round(entry_price, 2),
            stop_loss=stop_loss,
            risk_per_share=risk_per_share,
            shares=shares,
            snap_target_est=snap_est,
            runner_target_est=runner_est,
            is_valid=True,
            invalid_reason="",
        )
