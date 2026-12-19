"""
Chart Generator for SMA1440 Bot.
Renders dark-theme TradingView-style charts with:
- Candlesticks
- SMA 1440 (white), 720 (purple), 55 (blue), 20 (yellow), 200 (orange)
- Fib Extension 161.8% (Long lime / Short red)
- Liquidity (LQ Buyside / Sellside) dashed lines
- Demand & Supply zones (green / red translucent boxes)
- Signal Entry / SL / TP levels
"""

from __future__ import annotations

import os
from typing import Optional
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
import numpy as np
import pandas as pd

from SMA1440.src.indicators import SignalSnapshot


def generate_chart(
    ticker: str,
    df: pd.DataFrame,
    snapshot: SignalSnapshot,
    output_dir: str,
    lookback_bars: int = 220,
) -> Optional[str]:
    if df is None or df.empty:
        return None

    os.makedirs(output_dir, exist_ok=True)
    plot_df = df.tail(lookback_bars).copy()
    if len(plot_df) < 20:
        return None

    n = len(plot_df)
    xs = np.arange(n)
    opens = plot_df["Open"].to_numpy(dtype=float)
    highs = plot_df["High"].to_numpy(dtype=float)
    lows = plot_df["Low"].to_numpy(dtype=float)
    closes = plot_df["Close"].to_numpy(dtype=float)

    start_global_idx = len(df) - n

    fig, ax = plt.subplots(figsize=(13, 6.8), dpi=130)
    bg = "#0f1419"
    panel = "#131722"
    fig.patch.set_facecolor(bg)
    ax.set_facecolor(panel)

    # Demand & Supply Zones
    for z in snapshot.ds_zones:
        x0 = max(0, z.bar_idx - start_global_idx)
        if x0 >= n:
            continue
        width = n - x0 + 2
        height = max(z.top - z.bottom, 0.01)
        if z.kind == "demand":
            fc, ec = "#26a69a", "#26a69a"
        else:
            fc, ec = "#ef5350", "#ef5350"
        rect = Rectangle(
            (x0, z.bottom),
            width,
            height,
            facecolor=fc,
            edgecolor=ec,
            alpha=0.14,
            linewidth=0.9,
            zorder=1,
        )
        ax.add_patch(rect)

    # Candlesticks
    up = closes >= opens
    down = ~up
    ax.vlines(xs[up], lows[up], highs[up], color="#26a69a", linewidth=0.9, zorder=2)
    ax.vlines(xs[down], lows[down], highs[down], color="#ef5350", linewidth=0.9, zorder=2)
    body_w = 0.6
    for i in xs:
        c = "#26a69a" if up[i] else "#ef5350"
        y0 = min(opens[i], closes[i])
        h = max(abs(closes[i] - opens[i]), (highs[i] - lows[i]) * 0.02 + 1e-4)
        ax.add_patch(Rectangle((i - body_w / 2, y0), body_w, h, facecolor=c, edgecolor=c, linewidth=0.5, zorder=3))

    # SMAs matching Pine Script colors & weights
    sma_specs = [
        ("sma1440", "SMA 1440", "#ffffff", 2.8, 0.95),
        ("sma720", "SMA 720", "#ab47bc", 2.5, 0.95),
        ("sma55", "SMA 55", "#2962ff", 1.8, 0.9),
        ("sma200", "SMA 200", "#ff9800", 1.6, 0.75),
        ("sma20", "SMA 20 (TP)", "#ffeb3b", 1.2, 0.95),
    ]
    for col, label, color, lw, alpha in sma_specs:
        if col in plot_df.columns:
            vals = plot_df[col].to_numpy(dtype=float)
            if np.any(np.isfinite(vals)):
                ax.plot(xs, vals, label=label, color=color, linewidth=lw, alpha=alpha, zorder=4)

    # Fib 161.8% levels
    if snapshot.fib_ext_long_1618 > 0:
        ax.axhline(
            snapshot.fib_ext_long_1618,
            color="#00e676",
            linestyle="--",
            linewidth=1.1,
            alpha=0.65,
            label=f"Fib 161.8 L ({snapshot.fib_ext_long_1618:.2f})",
            zorder=2,
        )
    if snapshot.fib_ext_short_1618 > 0:
        ax.axhline(
            snapshot.fib_ext_short_1618,
            color="#ff5252",
            linestyle="--",
            linewidth=1.1,
            alpha=0.65,
            label=f"Fib 161.8 S ({snapshot.fib_ext_short_1618:.2f})",
            zorder=2,
        )

    # Liquidity (Equal Highs / Lows)
    for lq in snapshot.lq_levels[-6:]:
        c = "#ff9800" if lq.kind == "buyside" else "#26c6da"
        ax.plot(
            [lq.bar_idx1, lq.bar_idx2],
            [lq.price1, lq.price2],
            color=c,
            linestyle=":",
            linewidth=1.5,
            alpha=0.9,
            zorder=5,
        )

    # Entry / SL / TP lines if active signal
    if snapshot.entry_direction:
        ax.hlines(
            snapshot.entry_price,
            n - 20,
            n + 4,
            colors="#ffffff",
            linestyles=":",
            linewidth=1.2,
            label=f"Entry {snapshot.entry_price:.2f}",
            zorder=6,
        )
        ax.hlines(
            snapshot.stop_loss,
            n - 20,
            n + 4,
            colors="#ff1744",
            linestyles="-",
            linewidth=1.6,
            label=f"SL {snapshot.stop_loss:.2f}",
            zorder=6,
        )
        ax.hlines(
            snapshot.take_profit,
            n - 20,
            n + 4,
            colors="#ffea00",
            linestyles="-",
            linewidth=1.6,
            label=f"TP (SMA20) {snapshot.take_profit:.2f}",
            zorder=6,
        )

    # Focus y-axis around recent price action & SL/TP so chart stays readable
    p_min = float(np.nanmin(lows))
    p_max = float(np.nanmax(highs))
    pad = max((p_max - p_min) * 0.12, p_min * 0.01)
    y_lo = p_min - pad
    y_hi = p_max + pad
    if snapshot.entry_direction:
        y_lo = min(y_lo, snapshot.stop_loss - pad * 0.3, snapshot.take_profit - pad * 0.3)
        y_hi = max(y_hi, snapshot.stop_loss + pad * 0.3, snapshot.take_profit + pad * 0.3)
    ax.set_ylim(y_lo, y_hi)
    ax.set_xlim(-1, n + 6)

    # X-axis labels
    tick_step = max(1, n // 8)
    tick_pos = list(range(0, n, tick_step))
    tick_labels = []
    for idx in tick_pos:
        ts = plot_df.index[idx]
        if hasattr(ts, "strftime"):
            tick_labels.append(ts.strftime("%m-%d %H:%M"))
        else:
            tick_labels.append(str(ts)[:11])
    ax.set_xticks(tick_pos)
    ax.set_xticklabels(tick_labels, color="#b2b5be", fontsize=8)
    ax.tick_params(axis="y", colors="#b2b5be", labelsize=8)

    dir_txt = f" | {snapshot.entry_direction} ({snapshot.entry_source})" if snapshot.entry_direction else " | WATCH"
    ax.set_title(
        f"{ticker} (1H) — SMA 1440/720/55/20 + Fib 1.618 + LQ + D&S{dir_txt}",
        color="#e0e3eb",
        fontsize=11,
        fontweight="bold",
        loc="left",
        pad=10,
    )

    ax.grid(color="#2a2e39", linestyle="-", linewidth=0.5, alpha=0.6)
    for spine in ax.spines.values():
        spine.set_color("#2a2e39")

    ax.legend(
        loc="upper left",
        fontsize=7.5,
        facecolor="#1e222d",
        edgecolor="#2a2e39",
        labelcolor="#e0e3eb",
        ncol=2,
        framealpha=0.85,
    )

    out_path = os.path.join(output_dir, f"{ticker}.png")
    fig.tight_layout()
    fig.savefig(out_path, facecolor=bg, edgecolor="none")
    plt.close(fig)
    return out_path
