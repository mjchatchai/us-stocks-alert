"""
Standalone Dark-Mode HTML Dashboard Builder for SMA1440 Bot.
Outputs: SMA1440/docs/index.html
"""

from __future__ import annotations

from datetime import datetime
import html
import os
from typing import Dict, List


def _esc(val) -> str:
    return html.escape(str(val))


def build_dashboard_html(
    config: Dict,
    signals: List[Dict],
    alerts: List[Dict],
    output_path: str,
) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)

    equity = float(config.get("account_equity", 10000.0))
    active = config.get("active_positions", {})
    history = config.get("trade_history", [])
    last_scan = config.get("last_scan_date") or datetime.now().strftime("%Y-%m-%d %H:%M")

    total_trades = len(history)
    wins = sum(1 for h in history if float(h.get("realized_pnl", 0)) > 0)
    win_rate = (wins / total_trades * 100.0) if total_trades > 0 else 0.0
    total_pnl = sum(float(h.get("realized_pnl", 0)) for h in history)
    total_r = sum(float(h.get("pnl_r", h.get("r_multiple", 0))) for h in history)
    unrealized_total = sum(float(p.get("unrealized_pnl", 0)) for p in active.values())

    signal_rows = []
    for s in signals:
        d = s.get("entry_direction") or ""
        badge_cls = "badge-long" if d == "LONG" else "badge-short"
        chart_rel = f"charts/{_esc(s['ticker'])}.png"
        chart_cell = (
            f'<a href="{chart_rel}" target="_blank" class="chart-link">View Chart</a>'
            if s.get("chart_path")
            else "—"
        )
        signal_rows.append(
            f"""
            <tr>
              <td><strong>{_esc(s['ticker'])}</strong></td>
              <td><span class="badge {badge_cls}">{_esc(d)}</span></td>
              <td>{_esc(s.get('entry_source', ''))}</td>
              <td>${float(s.get('entry_price', 0)):.2f}</td>
              <td class="neg">${float(s.get('stop_loss', 0)):.2f}</td>
              <td class="pos">${float(s.get('take_profit', 0)):.2f}</td>
              <td>{float(s.get('risk_reward', 0)):.2f}R</td>
              <td>{_esc(s.get('bar_time', ''))[:16]}</td>
              <td>{chart_cell}</td>
            </tr>
            """
        )

    alert_rows = []
    for a in alerts[:30]:
        tags_html = " ".join(
            f'<span class="tag">{_esc(t)}</span>' for t in a.get("alert_tags", [])
        )
        alert_rows.append(
            f"""
            <tr>
              <td><strong>{_esc(a['ticker'])}</strong></td>
              <td>${float(a.get('close', 0)):.2f}</td>
              <td>${float(a.get('sma200', 0)):.2f}</td>
              <td>${float(a.get('sma720', 0)):.2f}</td>
              <td>${float(a.get('sma1440', 0)):.2f}</td>
              <td>{tags_html}</td>
            </tr>
            """
        )

    active_rows = []
    for ticker, p in active.items():
        d = str(p.get("direction", "LONG")).upper()
        badge_cls = "badge-long" if d == "LONG" else "badge-short"
        upnl = float(p.get("unrealized_pnl", 0))
        ur = float(p.get("blended_r", 0))
        pnl_cls = "pos" if upnl >= 0 else "neg"
        active_rows.append(
            f"""
            <tr>
              <td><strong>{_esc(ticker)}</strong></td>
              <td><span class="badge {badge_cls}">{_esc(d)}</span></td>
              <td>{_esc(p.get('entry_source', 'SMA'))}</td>
              <td>{int(p.get('current_shares', 0))}</td>
              <td>${float(p.get('entry_price', 0)):.2f}</td>
              <td>${float(p.get('last_price', p.get('entry_price', 0))):.2f}</td>
              <td class="neg">${float(p.get('current_sl', 0)):.2f}</td>
              <td class="pos">${float(p.get('target_tp', 0)):.2f}</td>
              <td class="{pnl_cls}">${upnl:+.2f} ({ur:+.2f}R)</td>
            </tr>
            """
        )

    history_rows = []
    for h in reversed(history[-50:]):
        pnl = float(h.get("realized_pnl", 0))
        pnl_r = float(h.get("pnl_r", h.get("r_multiple", 0)))
        pnl_cls = "pos" if pnl >= 0 else "neg"
        history_rows.append(
            f"""
            <tr>
              <td><strong>{_esc(h.get('ticker', ''))}</strong></td>
              <td>{_esc(h.get('direction', 'LONG'))}</td>
              <td>{_esc(h.get('entry_date', ''))[:10]}</td>
              <td>{_esc(h.get('exit_date', ''))[:10]}</td>
              <td>${float(h.get('entry_price', 0)):.2f}</td>
              <td>${float(h.get('exit_price', 0)):.2f}</td>
              <td>{_esc(h.get('exit_reason', ''))}</td>
              <td class="{pnl_cls}">${pnl:+.2f} ({pnl_r:+.2f}R)</td>
            </tr>
            """
        )

    empty_row = lambda cols, msg: f'<tr><td colspan="{cols}" class="empty">{msg}</td></tr>'

    html_doc = f"""<!DOCTYPE html>
<html lang="th">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>SMA1440 Bot — US Stocks Dashboard</title>
  <style>
    :root {{
      --bg: #0b0e14;
      --card: #131822;
      --border: #232a38;
      --text: #e6edf3;
      --muted: #8b949e;
      --green: #26a69a;
      --red: #ef5350;
      --accent: #3b82f6;
      --gold: #f59e0b;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      padding: 24px;
    }}
    .container {{ max-width: 1280px; margin: 0 auto; }}
    header {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 12px;
      margin-bottom: 24px;
      padding-bottom: 16px;
      border-bottom: 1px solid var(--border);
    }}
    h1 {{ margin: 0; font-size: 1.5rem; }}
    .subtitle {{ color: var(--muted); font-size: 0.9rem; margin-top: 4px; }}
    .grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
      gap: 14px;
      margin-bottom: 24px;
    }}
    .kpi {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 16px;
    }}
    .kpi-label {{ color: var(--muted); font-size: 0.8rem; margin-bottom: 6px; }}
    .kpi-val {{ font-size: 1.35rem; font-weight: 700; }}
    .section {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 18px;
      margin-bottom: 20px;
      overflow-x: auto;
    }}
    .section h2 {{ margin: 0 0 14px 0; font-size: 1.05rem; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 0.88rem; }}
    th, td {{
      padding: 10px 8px;
      text-align: left;
      border-bottom: 1px solid var(--border);
      white-space: nowrap;
    }}
    th {{ color: var(--muted); font-weight: 600; font-size: 0.8rem; }}
    .badge {{
      display: inline-block;
      padding: 2px 8px;
      border-radius: 999px;
      font-size: 0.75rem;
      font-weight: 700;
    }}
    .badge-long {{ background: rgba(38,166,154,.2); color: var(--green); border: 1px solid var(--green); }}
    .badge-short {{ background: rgba(239,83,80,.2); color: var(--red); border: 1px solid var(--red); }}
    .tag {{
      display: inline-block;
      padding: 2px 6px;
      margin: 1px 2px;
      border-radius: 6px;
      background: rgba(59,130,246,.16);
      color: #93c5fd;
      font-size: 0.72rem;
    }}
    .pos {{ color: var(--green); }}
    .neg {{ color: var(--red); }}
    .empty {{ text-align: center; color: var(--muted); padding: 18px; }}
    .chart-link {{ color: var(--accent); text-decoration: none; font-weight: 600; }}
    .chart-link:hover {{ text-decoration: underline; }}
    .meta {{ color: var(--muted); font-size: 0.82rem; }}
  </style>
</head>
<body>
  <div class="container">
    <header>
      <div>
        <h1>SMA1440 Bot — US Stocks Scanner</h1>
        <div class="subtitle">SMA 1440-720-55-20 + Fib 1.618 + Liquidity (LQ) + Demand &amp; Supply (200) | TF: {_esc(config.get('timeframe', '1h'))} | MTF: {_esc(config.get('mtf_timeframe', '1d'))}</div>
      </div>
      <div class="meta">Last Scan: {_esc(last_scan)}</div>
    </header>

    <div class="grid">
      <div class="kpi"><div class="kpi-label">Account Equity</div><div class="kpi-val">${equity:,.2f}</div></div>
      <div class="kpi"><div class="kpi-label">Entry Signals</div><div class="kpi-val">{len(signals)}</div></div>
      <div class="kpi"><div class="kpi-label">Zone Alerts</div><div class="kpi-val">{len(alerts)}</div></div>
      <div class="kpi"><div class="kpi-label">Active Positions</div><div class="kpi-val">{len(active)}</div></div>
      <div class="kpi"><div class="kpi-label">Unrealized PnL</div><div class="kpi-val {'pos' if unrealized_total >= 0 else 'neg'}">${unrealized_total:+.2f}</div></div>
      <div class="kpi"><div class="kpi-label">Realized PnL / R</div><div class="kpi-val {'pos' if total_pnl >= 0 else 'neg'}">${total_pnl:+.2f} ({total_r:+.2f}R)</div></div>
      <div class="kpi"><div class="kpi-label">Win Rate ({total_trades})</div><div class="kpi-val">{win_rate:.1f}%</div></div>
    </div>

    <div class="section">
      <h2>🎯 Latest Entry Signals (Fib 161.8% / SMA 1440 &amp; 720)</h2>
      <table>
        <thead><tr><th>Ticker</th><th>Dir</th><th>Source</th><th>Entry</th><th>SL (Swing)</th><th>TP (SMA20)</th><th>R:R</th><th>Bar Time</th><th>Chart</th></tr></thead>
        <tbody>{''.join(signal_rows) if signal_rows else empty_row(9, 'No entry signals on the latest scan')}</tbody>
      </table>
    </div>

    <div class="section">
      <h2>📡 SMA / MTF Alert Radar</h2>
      <table>
        <thead><tr><th>Ticker</th><th>Close</th><th>SMA 200</th><th>SMA 720</th><th>SMA 1440</th><th>Alerts</th></tr></thead>
        <tbody>{''.join(alert_rows) if alert_rows else empty_row(6, 'No SMA / MTF proximity alerts')}</tbody>
      </table>
    </div>

    <div class="section">
      <h2>💼 Active Paper Positions</h2>
      <table>
        <thead><tr><th>Ticker</th><th>Dir</th><th>Source</th><th>Shares</th><th>Entry</th><th>Last</th><th>SL</th><th>TP</th><th>Unrealized</th></tr></thead>
        <tbody>{''.join(active_rows) if active_rows else empty_row(9, 'No active positions')}</tbody>
      </table>
    </div>

    <div class="section">
      <h2>📜 Trade History (Last 50)</h2>
      <table>
        <thead><tr><th>Ticker</th><th>Dir</th><th>Entry Date</th><th>Exit Date</th><th>Entry</th><th>Exit</th><th>Reason</th><th>Realized PnL</th></tr></thead>
        <tbody>{''.join(history_rows) if history_rows else empty_row(8, 'No closed trades yet')}</tbody>
      </table>
    </div>
  </div>
</body>
</html>
"""
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html_doc)
    return output_path
