"""
Risk Manager for SMA1440 Bot (supports LONG and SHORT US equities).
Enforces:
- Risk budget per trade (% of account equity)
- Max capital allocation cap (% of account equity)
- Max stop distance validation
- No max(1, shares) override: rejects trades when budget < 1 share or cap breached
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Dict


@dataclass
class PositionPlan:
    direction: str  # "LONG" | "SHORT"
    entry_price: float
    stop_loss: float
    take_profit: float
    shares: int
    risk_per_share: float
    initial_risk_dollar: float
    position_value: float
    risk_reward: float
    is_valid: bool
    invalid_reason: str = ""


class RiskManager:
    def __init__(self, config: Dict):
        self.risk_per_trade_pct = float(config.get("risk_per_trade_pct", 0.5)) / 100.0
        self.max_allocation_pct = float(config.get("max_allocation_per_trade_pct", 20.0)) / 100.0
        sig_cfg = config.get("signal_settings", {})
        self.min_risk_pct = float(sig_cfg.get("min_risk_pct", 0.001))
        self.max_stop_distance_pct = float(sig_cfg.get("max_stop_distance_pct", 0.15))

    def calculate_position_size(
        self,
        direction: str,
        entry_price: float,
        stop_loss: float,
        take_profit: float,
        account_equity: float,
    ) -> PositionPlan:
        direction = direction.upper()
        if entry_price <= 0 or account_equity <= 0:
            return PositionPlan(
                direction=direction,
                entry_price=entry_price,
                stop_loss=stop_loss,
                take_profit=take_profit,
                shares=0,
                risk_per_share=0.0,
                initial_risk_dollar=0.0,
                position_value=0.0,
                risk_reward=0.0,
                is_valid=False,
                invalid_reason="Invalid entry price or account equity",
            )

        if direction == "LONG":
            risk_per_share = entry_price - stop_loss
            reward_per_share = take_profit - entry_price
        elif direction == "SHORT":
            risk_per_share = stop_loss - entry_price
            reward_per_share = entry_price - take_profit
        else:
            return PositionPlan(
                direction=direction,
                entry_price=entry_price,
                stop_loss=stop_loss,
                take_profit=take_profit,
                shares=0,
                risk_per_share=0.0,
                initial_risk_dollar=0.0,
                position_value=0.0,
                risk_reward=0.0,
                is_valid=False,
                invalid_reason=f"Unsupported direction: {direction}",
            )

        if risk_per_share <= 0:
            return PositionPlan(
                direction=direction,
                entry_price=entry_price,
                stop_loss=stop_loss,
                take_profit=take_profit,
                shares=0,
                risk_per_share=0.0,
                initial_risk_dollar=0.0,
                position_value=0.0,
                risk_reward=0.0,
                is_valid=False,
                invalid_reason="Stop loss is on the wrong side of entry",
            )

        stop_dist_pct = risk_per_share / entry_price
        if stop_dist_pct < self.min_risk_pct:
            return PositionPlan(
                direction=direction,
                entry_price=entry_price,
                stop_loss=stop_loss,
                take_profit=take_profit,
                shares=0,
                risk_per_share=round(risk_per_share, 4),
                initial_risk_dollar=0.0,
                position_value=0.0,
                risk_reward=0.0,
                is_valid=False,
                invalid_reason=f"Stop too tight ({stop_dist_pct*100:.2f}%)",
            )

        if stop_dist_pct > self.max_stop_distance_pct:
            return PositionPlan(
                direction=direction,
                entry_price=entry_price,
                stop_loss=stop_loss,
                take_profit=take_profit,
                shares=0,
                risk_per_share=round(risk_per_share, 4),
                initial_risk_dollar=0.0,
                position_value=0.0,
                risk_reward=0.0,
                is_valid=False,
                invalid_reason=f"Stop too wide ({stop_dist_pct*100:.2f}%)",
            )

        risk_budget = account_equity * self.risk_per_trade_pct
        max_alloc = account_equity * self.max_allocation_pct

        shares_by_risk = math.floor(risk_budget / risk_per_share)
        shares_by_cap = math.floor(max_alloc / entry_price)
        shares = min(shares_by_risk, shares_by_cap)

        rr = round(reward_per_share / risk_per_share, 2) if reward_per_share > 0 else 0.0

        if shares <= 0:
            reason = (
                f"Price ${entry_price:.2f} exceeds allocation cap ${max_alloc:.2f}"
                if shares_by_cap <= 0
                else f"Risk budget ${risk_budget:.2f} < 1 share risk ${risk_per_share:.2f}"
            )
            return PositionPlan(
                direction=direction,
                entry_price=round(entry_price, 4),
                stop_loss=round(stop_loss, 4),
                take_profit=round(take_profit, 4),
                shares=0,
                risk_per_share=round(risk_per_share, 4),
                initial_risk_dollar=0.0,
                position_value=0.0,
                risk_reward=rr,
                is_valid=False,
                invalid_reason=reason,
            )

        return PositionPlan(
            direction=direction,
            entry_price=round(entry_price, 4),
            stop_loss=round(stop_loss, 4),
            take_profit=round(take_profit, 4),
            shares=int(shares),
            risk_per_share=round(risk_per_share, 4),
            initial_risk_dollar=round(shares * risk_per_share, 2),
            position_value=round(shares * entry_price, 2),
            risk_reward=rr,
            is_valid=True,
            invalid_reason="",
        )
