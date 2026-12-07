"""
Strategy Engine for Bot 7: Thep Trader V2 (Sniper Elite + THEP MACD 4/9/4 Runner).
Supports two switchable modes for transparent comparison:
  - SNIPER_ELITE (Default Champion — 80.7% 5Y Win Rate, 83.2% OOS Win Rate, PF 2.26):
      1. Macro Benchmark Regime (SPY > EMA200 -> LONG; SPY < EMA50 < EMA200 -> SHORT)
      2. Stage-2 Institutional Leader (Close > EMA50 > EMA200 & 3M ROC >= 8%, 6M ROC >= 12%)
      3. Extreme 2-Bar Panic Dip (Mean 2-Bar RSI(2) <= 10 below SMA(5) for LONG; >= 90 above SMA(5) for SHORT)
      4. Exits 70% on Snapback above SMA(5)/RSI(2)>=70 in profit, and rides 30% Runner until THEP MACD 4/9/4 flips!
  - PURE_THEP (Baseline Original Quadcode Lua — Pure MACD 4/9/4 Crossover)
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional
import pandas as pd

from .indicators import enrich_thep_indicators


@dataclass
class ThepSignalResult:
    ticker: str
    bar_time: str
    raw_signal: str          # "SNIPER_BUY", "SNIPER_SELL", "THEP_BUY", "THEP_SELL", or "NONE"
    side: str                # "LONG", "SHORT", or "NONE"
    is_actionable: bool
    filter_mode: str         # "SNIPER_ELITE" or "PURE_THEP"
    close: float
    sma_5: float
    rsi_2: float
    cum_rsi2: float
    roc_63: float
    macd_line: float
    signal_line: float
    ema_50: float
    ema_200: float
    adx: float
    rvol: float
    atr: float
    priority_score: float = 0.0
    reject_reasons: List[str] = field(default_factory=list)


class ThepStrategyEngine:
    def __init__(self, config: Dict):
        self.config = config
        macd_cfg = config.get("thep_macd", {})
        self.fast_period = int(macd_cfg.get("fast_period", 4))
        self.slow_period = int(macd_cfg.get("slow_period", 9))
        self.signal_period = int(macd_cfg.get("signal_period", 4))

        self.filter_mode = str(config.get("filter_mode", "SNIPER_ELITE")).upper()
        self.allow_long = bool(config.get("allow_long", True))
        self.allow_short = bool(config.get("allow_short", True))

        f_cfg = config.get("filters", {})
        self.require_spy_regime = bool(f_cfg.get("require_spy_regime", True))
        self.ema_trend_period = int(f_cfg.get("ema_trend_period", 200))
        self.ema_mid_period = int(f_cfg.get("ema_mid_period", 50))
        self.sma_snap_period = int(f_cfg.get("sma_snap_period", 5))
        self.rsi_period = int(f_cfg.get("rsi_period", 2))
        self.cum_rsi2_long_max = float(f_cfg.get("cum_rsi2_long_max", 10.0))
        self.cum_rsi2_short_min = float(f_cfg.get("cum_rsi2_short_min", 90.0))
        self.min_perf_3m_pct = float(f_cfg.get("min_perf_3m_pct", 8.0))
        self.min_perf_6m_pct = float(f_cfg.get("min_perf_6m_pct", 12.0))

        tm_cfg = config.get("trade_management", {})
        self.atr_period = int(tm_cfg.get("atr_period", 14))

    def prepare_dataframe(self, df: pd.DataFrame) -> pd.DataFrame:
        return enrich_thep_indicators(
            df,
            fast_period=self.fast_period,
            slow_period=self.slow_period,
            signal_period=self.signal_period,
            sma_snap_period=self.sma_snap_period,
            ema_mid_period=self.ema_mid_period,
            ema_trend_period=self.ema_trend_period,
            rsi_period=self.rsi_period,
            atr_period=self.atr_period,
        )

    @staticmethod
    def detect_spy_regime(spy_enriched_df: Optional[pd.DataFrame], bar_idx: int = -1) -> str:
        """
        Determine market regime from SPY at bar_idx:
          - 'BULL': SPY Close > EMA200
          - 'BEAR': SPY Close < EMA200 AND Close < EMA50
          - 'NEUTRAL': Transitional chop
        """
        if spy_enriched_df is None or len(spy_enriched_df) < 50:
            return "BULL"
        row = spy_enriched_df.iloc[bar_idx]
        c = float(row["Close"])
        e50 = float(row["ema_50"])
        e200 = float(row["ema_200"])
        if c > e200:
            return "BULL"
        if c < e200 and c < e50:
            return "BEAR"
        return "NEUTRAL"

    def evaluate_bar(
        self,
        ticker: str,
        enriched_df: pd.DataFrame,
        bar_idx: int = -1,
        spy_regime: str = "BULL",
        mode_override: Optional[str] = None,
    ) -> Optional[ThepSignalResult]:
        if enriched_df is None or len(enriched_df) < 30:
            return None

        row = enriched_df.iloc[bar_idx]
        ts = enriched_df.index[bar_idx]
        ts_str = ts.strftime("%Y-%m-%d") if hasattr(ts, "strftime") and getattr(ts, "hour", 0) == 0 else (
            ts.strftime("%Y-%m-%d %H:%M") if hasattr(ts, "strftime") else str(ts)
        )

        mode = (mode_override or self.filter_mode).upper()
        close = float(row["Close"])
        sma_5 = float(row["sma_5"])
        rsi_2 = float(row["rsi_2"])
        cum_rsi2 = float(row["cum_rsi2"])
        roc_63 = float(row["roc_63"])
        roc_126 = float(row["roc_126"])
        macd_val = float(row["macd_line"])
        sig_val = float(row["signal_line"])
        ema_50 = float(row["ema_50"])
        ema_200 = float(row["ema_200"])
        adx = float(row["adx"])
        rvol = float(row["rvol"])
        atr = float(row["atr"])
        thep_buy = bool(row["thep_buy"])
        thep_sell = bool(row["thep_sell"])

        # Mode B: Raw Quadcode Lua baseline (PURE_THEP)
        if mode == "PURE_THEP":
            raw_sig = "THEP_BUY" if thep_buy else ("THEP_SELL" if thep_sell else "NONE")
            side = "LONG" if thep_buy else ("SHORT" if thep_sell else "NONE")
            reasons: List[str] = []
            if side == "LONG" and not self.allow_long:
                reasons.append("LONG disabled")
            if side == "SHORT" and not self.allow_short:
                reasons.append("SHORT disabled")
            return ThepSignalResult(
                ticker=ticker,
                bar_time=ts_str,
                raw_signal=raw_sig,
                side=side,
                is_actionable=(raw_sig != "NONE" and len(reasons) == 0),
                filter_mode=mode,
                close=close,
                sma_5=sma_5,
                rsi_2=rsi_2,
                cum_rsi2=cum_rsi2,
                roc_63=roc_63,
                macd_line=macd_val,
                signal_line=sig_val,
                ema_50=ema_50,
                ema_200=ema_200,
                adx=adx,
                rvol=rvol,
                atr=atr,
                priority_score=adx * rvol,
                reject_reasons=reasons,
            )

        # Mode A: SNIPER_ELITE (80%+ Win Rate Panic-Dip + THEP 4/9/4 Runner)
        dip_long = cum_rsi2 <= self.cum_rsi2_long_max and close < sma_5
        spike_short = cum_rsi2 >= self.cum_rsi2_short_min and close > sma_5

        if not dip_long and not spike_short:
            # Report current THEP crossover status as informational context even when no panic dip
            info_sig = "THEP_BUY" if thep_buy else ("THEP_SELL" if thep_sell else "NONE")
            return ThepSignalResult(
                ticker=ticker,
                bar_time=ts_str,
                raw_signal=info_sig,
                side="NONE",
                is_actionable=False,
                filter_mode=mode,
                close=close,
                sma_5=sma_5,
                rsi_2=rsi_2,
                cum_rsi2=cum_rsi2,
                roc_63=roc_63,
                macd_line=macd_val,
                signal_line=sig_val,
                ema_50=ema_50,
                ema_200=ema_200,
                adx=adx,
                rvol=rvol,
                atr=atr,
                priority_score=0.0,
                reject_reasons=["Waiting for CumRSI(2) <= 10 panic dip"] if info_sig != "NONE" else [],
            )

        side = "LONG" if dip_long else "SHORT"
        raw_sig = "SNIPER_BUY" if dip_long else "SNIPER_SELL"
        reject_reasons: List[str] = []

        if side == "LONG":
            if not self.allow_long:
                reject_reasons.append("LONG disabled")
            if self.require_spy_regime and spy_regime != "BULL":
                reject_reasons.append(f"SPY regime is {spy_regime} (requires BULL)")
            if not (close > ema_200 and ema_50 > ema_200):
                reject_reasons.append("Not in Stage-2 Uptrend (Close & EMA50 > EMA200)")
            if roc_63 < self.min_perf_3m_pct or roc_126 < self.min_perf_6m_pct:
                reject_reasons.append(f"Weak RS (3M {roc_63:+.1f}%, 6M {roc_126:+.1f}%)")
            score = (100.0 - cum_rsi2) * 2.0 + roc_63
        else:
            if not self.allow_short:
                reject_reasons.append("SHORT disabled")
            if self.require_spy_regime and spy_regime != "BEAR":
                reject_reasons.append(f"SPY regime is {spy_regime} (requires BEAR)")
            if not (close < ema_200 and ema_50 < ema_200):
                reject_reasons.append("Not in Stage-4 Downtrend (Close & EMA50 < EMA200)")
            if roc_63 > -self.min_perf_3m_pct:
                reject_reasons.append(f"Insufficient downside momentum (3M {roc_63:+.1f}%)")
            score = cum_rsi2 * 2.0 + abs(roc_63)

        return ThepSignalResult(
            ticker=ticker,
            bar_time=ts_str,
            raw_signal=raw_sig,
            side=side,
            is_actionable=(len(reject_reasons) == 0),
            filter_mode=mode,
            close=close,
            sma_5=sma_5,
            rsi_2=rsi_2,
            cum_rsi2=cum_rsi2,
            roc_63=roc_63,
            macd_line=macd_val,
            signal_line=sig_val,
            ema_50=ema_50,
            ema_200=ema_200,
            adx=adx,
            rvol=rvol,
            atr=atr,
            priority_score=score,
            reject_reasons=reject_reasons,
        )
