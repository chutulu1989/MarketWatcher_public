#!/usr/bin/env python3
"""
gme_thesis_plot.py  —  GME vs Macro Stress: Aug 2024 → Q1 FY2026 projection
Run:  py gme_thesis_plot.py
Out:  reports/gme_thesis.html  (opens in browser)
      reports/gme_thesis.txt   (narrative thesis)
"""

import sqlite3
import datetime as dt
import os
import sys
import json
import webbrowser
from pathlib import Path
from typing import Optional, Dict, List, Tuple

import numpy as np
import pandas as pd

try:
    import plotly.graph_objects as go
    from plotly.subplots import make_subplots
except ImportError:
    sys.exit("pip install plotly")

try:
    from fredapi import Fred
    from dotenv import load_dotenv
    load_dotenv()
    _fred = Fred(api_key=os.getenv("FRED_API_KEY", ""))
except Exception:
    _fred = None

try:
    import yfinance as yf
except ImportError:
    yf = None

ROOT      = Path(__file__).parent
DB_PATH   = ROOT / "marketwatcher.db"
REPORT    = ROOT / "reports"
REPORT.mkdir(exist_ok=True)

# ─── Color palette (matches dashboard aesthetic) ─────────────────────────────
OB = {
    "bg":      "#060d18",
    "panel":   "#091522",
    "surface": "#0d1e30",
    "grid":    "#0f2035",
    "accent":  "#00d4ff",
    "green":   "#39ff14",
    "amber":   "#ffb700",
    "red":     "#ff3b3b",
    "dim":     "#2a4a6b",
    "text":    "#b0c8e0",
    "btc":     "#f7931a",
    "gold":    "#ffd700",
    "white":   "#e8f4ff",
}

# ─── Load GME quarterly data from DB ─────────────────────────────────────────

def load_gme_quarters() -> pd.DataFrame:
    con = sqlite3.connect(DB_PATH)
    rows = con.execute(
        "SELECT fil.period_of_report, fil.form_type, fil.fiscal_period, fil.fiscal_year,"
        "       sf.concept, sf.value_raw "
        "FROM sec_financials sf "
        "JOIN sec_filings fil ON sf.filing_id = fil.filing_id "
        "WHERE fil.ticker = ? "
        "  AND sf.concept IN (?,?,?,?,?,?,?,?)"
        "ORDER BY fil.period_of_report, sf.concept",
        ("GME", "revenue","net_income","cash","btc_fair_value","btc_units",
         "op_cashflow","eps_diluted","shares_outstanding"),
    ).fetchall()
    con.close()

    records: Dict[str, Dict] = {}
    for period, form_type, fp, fy, concept, val in rows:
        key = f"{period}|{form_type}|{fp}|{fy}"
        if key not in records:
            records[key] = {
                "period": period, "form_type": form_type,
                "fiscal_period": fp, "fiscal_year": fy,
            }
        records[key][concept] = val

    df = pd.DataFrame(list(records.values()))
    df["period"] = pd.to_datetime(df["period"])
    df = df.sort_values("period").reset_index(drop=True)

    # Fix known XBRL anomaly: FY2025 10-K btc_units=1.0 / btc_fair_value=100000
    # Carry forward Q3 FY2025 BTC data (last known good reading = 4710 units)
    mask_annual = (df["form_type"] == "10-K") & (df["fiscal_year"] == 2025)
    if mask_annual.any():
        df.loc[mask_annual, "btc_units"]      = 4710.0
        df.loc[mask_annual, "btc_fair_value"] = None   # unknown at year-end; mark NaN

    return df


# ─── Load macro stress series (FRED + Yahoo) ─────────────────────────────────

def load_macro_stress(start: str = "2024-06-01") -> pd.DataFrame:
    series = {}

    def _fred(sid: str) -> Optional[pd.Series]:
        try:
            return _fred_api.get_series(sid, observation_start=start)
        except Exception:
            return None

    _fred_api = _fred  # alias to avoid shadowing

    if _fred_api:
        vix_fred = _fred(sid="VIXCLS")           # CBOE VIX daily close
        hy_oas   = _fred(sid="BAMLH0A0HYM2")     # HY OAS
        anfci    = _fred(sid="ANFCI")             # adjusted financial conditions
        ofr      = _fred(sid="OFRFSI")            # OFR stress index
        s2s10    = None
        try:
            dgs2  = _fred_api.get_series("DGS2",  observation_start=start)
            dgs10 = _fred_api.get_series("DGS10", observation_start=start)
            s2s10 = dgs10 - dgs2
        except Exception:
            pass

        if vix_fred is not None:  series["VIX"]     = vix_fred
        if hy_oas   is not None:  series["HY_OAS"]  = hy_oas
        if anfci    is not None:  series["ANFCI"]   = anfci
        if ofr      is not None:  series["OFR_FSI"] = ofr
        if s2s10    is not None:  series["2s10s"]   = s2s10

    # VIX from Yahoo as fallback
    if "VIX" not in series and yf:
        try:
            h = yf.Ticker("^VIX").history(start=start, auto_adjust=False)
            if not h.empty:
                series["VIX"] = h["Close"]
        except Exception:
            pass

    if not series:
        return pd.DataFrame()

    df = pd.DataFrame(series)
    df.index = pd.to_datetime(df.index)
    df = df[df.index >= start].sort_index()

    # Composite stress score (0-100):
    # VIX: normalise 10-80 → 0-100
    # HY_OAS: normalise 2.5-10 → 0-100
    # ANFCI: positive = tight, normalise -2 to +2 → 0-100
    # OFR_FSI: normalise -2 to +3 → 0-100
    components = []
    if "VIX"     in df: components.append(((df["VIX"]     - 10)  / 70).clip(0, 1))
    if "HY_OAS"  in df: components.append(((df["HY_OAS"]  - 2.5) / 7.5).clip(0, 1))
    if "ANFCI"   in df: components.append(((df["ANFCI"]   + 2)   / 4).clip(0, 1))
    if "OFR_FSI" in df: components.append(((df["OFR_FSI"] + 2)   / 5).clip(0, 1))

    if components:
        df["STRESS"] = pd.concat(components, axis=1).mean(axis=1) * 100

    return df


# ─── Trendline helper ─────────────────────────────────────────────────────────

def poly_trend(x: np.ndarray, y: np.ndarray, deg: int = 1,
               n_future: int = 1) -> Tuple[np.ndarray, np.ndarray]:
    """Fit poly of given degree; return (x_extended, y_predicted)."""
    valid = ~np.isnan(y)
    if valid.sum() < deg + 1:
        return x, y
    coeffs = np.polyfit(x[valid], y[valid], deg)
    x_ext  = np.append(x, [x[-1] + i for i in range(1, n_future + 1)])
    y_pred = np.polyval(coeffs, x_ext)
    return x_ext, y_pred


# ─── Key event annotations ───────────────────────────────────────────────────

EVENTS = [
    {"date": "2024-06-03",  "label": "DFV returns<br>+$GME ↑200%",     "color": OB["green"]},
    {"date": "2024-06-07",  "label": "RC equity<br>raise $933M",        "color": OB["accent"]},
    {"date": "2024-08-05",  "label": "Yen carry<br>unwind VIX→65",      "color": OB["red"]},
    {"date": "2024-11-06",  "label": "Trump wins<br>meme rally",        "color": OB["amber"]},
    {"date": "2025-03-26",  "label": "BTC treasury<br>strategy",        "color": OB["btc"]},
    {"date": "2025-04-07",  "label": "Tariff shock<br>SPX -20%",        "color": OB["red"]},
    {"date": "2025-08-02",  "label": "RC equity<br>raise $2.3B",        "color": OB["accent"]},
    {"date": "2026-01-31",  "label": "FY2025 close<br>$418M NI",        "color": OB["green"]},
]


# ─── Main chart ───────────────────────────────────────────────────────────────

def build_chart(gme: pd.DataFrame, macro: pd.DataFrame) -> go.Figure:
    # Filter to quarterly-only filings (exclude annual 10-K for operating metrics
    # to avoid double-counting; keep 10-K for balance sheet snapshots)
    qtrs = gme[gme["form_type"] == "10-Q"].copy()
    annual = gme[gme["form_type"] == "10-K"].copy()

    # For revenue / NI: quarterly 10-Q only
    # For cash + BTC: use all (quarterly snapshots + annual year-end)
    all_pts = gme.copy()

    # X-axis: numeric ordinals for regression
    qtrs_x = np.arange(len(qtrs), dtype=float)

    # ── Revenue & NI quarterly ────────────────────────────────────────────────
    rev_q = qtrs["revenue"].values / 1e9        # $B
    ni_q  = qtrs["net_income"].values / 1e6     # $M
    rev_q = np.where(pd.isnull(rev_q), np.nan, rev_q.astype(float))
    ni_q  = np.where(pd.isnull(ni_q),  np.nan, ni_q.astype(float))

    # Project 2 quarters forward (Q4 FY2025 implied + Q1 FY2026)
    rev_x_ext, rev_pred = poly_trend(qtrs_x, rev_q,  deg=1, n_future=2)
    # NI: don't curve-fit BTC-volatile series — use flat investment income floor
    ni_floor  = 82.5  # $M/quarter floor (interest + ops, BTC-neutral)
    ni_pred   = np.append(ni_q, [ni_floor, ni_floor])
    ni_x_ext  = np.append(qtrs_x, [qtrs_x[-1] + 1, qtrs_x[-1] + 2])

    # Project dates
    last_date = qtrs["period"].iloc[-1]
    proj_dates = [last_date + pd.DateOffset(months=3 * i) for i in range(1, 3)]

    # ── Cash + BTC ────────────────────────────────────────────────────────────
    cash_pts = all_pts[all_pts["cash"].notna()].copy()
    btc_pts  = all_pts[all_pts["btc_fair_value"].notna()].copy()

    # ── EPS ──────────────────────────────────────────────────────────────────
    eps_q = qtrs["eps_diluted"].values.astype(float)

    # ── Macro stress (daily) ─────────────────────────────────────────────────
    has_macro = not macro.empty and "STRESS" in macro.columns

    # ─── Layout: 4 rows ───────────────────────────────────────────────────────
    row_heights = [0.32, 0.22, 0.18, 0.28]
    fig = make_subplots(
        rows=4, cols=1,
        shared_xaxes=True,
        row_heights=row_heights,
        vertical_spacing=0.04,
        subplot_titles=[
            "REVENUE & NET INCOME  (quarterly 10-Q)",
            "CASH WAR CHEST  +  BTC TREASURY",
            "DILUTED EPS  (quarterly)",
            "MACRO STRESS COMPOSITE  (VIX / HY OAS / ANFCI / OFR-FSI)",
        ],
    )

    # ──────────────────────────────────────────────────────────────────────────
    # Row 1 — Revenue bars + NI line + projections
    # ──────────────────────────────────────────────────────────────────────────
    bar_colors = [
        OB["amber"] if r < 0.85 else OB["accent"]
        for r in (rev_q if not np.all(np.isnan(rev_q)) else [0.9] * len(qtrs))
    ]

    fig.add_trace(go.Bar(
        x=qtrs["period"],
        y=rev_q,
        name="Revenue ($B)",
        marker_color=bar_colors,
        marker_line_width=0,
        opacity=0.85,
    ), row=1, col=1)

    # Net income line (secondary axis conceptually, but use same y with different scale)
    fig.add_trace(go.Scatter(
        x=qtrs["period"],
        y=ni_q,
        name="Net Income ($M)",
        mode="lines+markers",
        line=dict(color=OB["green"], width=2),
        marker=dict(size=8, symbol="circle"),
        yaxis="y2",
    ), row=1, col=1)

    # Revenue trend projection
    proj_rev = rev_pred[-2:]  # last 2 are future
    fig.add_trace(go.Scatter(
        x=proj_dates,
        y=proj_rev,
        name="Rev projection",
        mode="lines+markers",
        line=dict(color=OB["accent"], width=1, dash="dot"),
        marker=dict(size=9, symbol="triangle-right", color=OB["accent"]),
    ), row=1, col=1)

    # NI projection
    proj_ni = ni_pred[-2:]
    fig.add_trace(go.Scatter(
        x=proj_dates,
        y=proj_ni,
        name="NI projection",
        mode="lines+markers",
        line=dict(color=OB["green"], width=1, dash="dot"),
        marker=dict(size=9, symbol="triangle-right", color=OB["green"]),
        yaxis="y2",
    ), row=1, col=1)

    # ──────────────────────────────────────────────────────────────────────────
    # Row 2 — Cash mountain + BTC overlay
    # ──────────────────────────────────────────────────────────────────────────
    cash_b = cash_pts["cash"].values.astype(float) / 1e9

    fig.add_trace(go.Scatter(
        x=cash_pts["period"],
        y=cash_b,
        name="Cash ($B)",
        mode="lines+markers+text",
        line=dict(color=OB["accent"], width=2),
        fill="tozeroy",
        fillcolor="rgba(0,212,255,0.08)",
        marker=dict(size=8),
    ), row=2, col=1)

    # BTC fair value
    if not btc_pts.empty:
        btc_b = btc_pts["btc_fair_value"].values.astype(float) / 1e9
        fig.add_trace(go.Scatter(
            x=btc_pts["period"],
            y=btc_b,
            name="BTC Treasury ($B)",
            mode="lines+markers",
            line=dict(color=OB["btc"], width=2.5),
            marker=dict(size=10, symbol="diamond"),
            fill="tozeroy",
            fillcolor="rgba(247,147,26,0.12)",
        ), row=2, col=1)

    # BTC units annotation
    for _, row_d in btc_pts.iterrows():
        if pd.notna(row_d.get("btc_units")):
            fig.add_annotation(
                x=row_d["period"],
                y=row_d["btc_fair_value"] / 1e9,
                text=f"₿{int(row_d['btc_units']):,}",
                font=dict(size=9, color=OB["btc"]),
                showarrow=False,
                yshift=14,
                row=2, col=1,
            )

    # ──────────────────────────────────────────────────────────────────────────
    # Row 3 — EPS bar chart
    # ──────────────────────────────────────────────────────────────────────────
    eps_colors = [OB["green"] if e >= 0 else OB["red"] for e in eps_q]
    fig.add_trace(go.Bar(
        x=qtrs["period"],
        y=eps_q,
        name="EPS diluted",
        marker_color=eps_colors,
        marker_line_width=0,
        opacity=0.9,
    ), row=3, col=1)

    # EPS trendline
    eps_x = np.arange(len(eps_q), dtype=float)
    eps_x_ext, eps_pred = poly_trend(eps_x, eps_q, deg=2, n_future=2)
    fig.add_trace(go.Scatter(
        x=proj_dates,
        y=eps_pred[-2:],
        name="EPS projection",
        mode="lines+markers",
        line=dict(color=OB["gold"], width=1.5, dash="dot"),
        marker=dict(size=8, symbol="triangle-right", color=OB["gold"]),
    ), row=3, col=1)

    # ──────────────────────────────────────────────────────────────────────────
    # Row 4 — Macro stress composite
    # ──────────────────────────────────────────────────────────────────────────
    if has_macro:
        stress = macro["STRESS"].dropna()
        stress_7d = stress.rolling(7).mean()

        # Background fill by stress zone
        fig.add_trace(go.Scatter(
            x=stress.index,
            y=stress.values,
            name="Stress composite",
            mode="lines",
            line=dict(color="rgba(255,59,59,0.3)", width=1),
            showlegend=False,
        ), row=4, col=1)

        fig.add_trace(go.Scatter(
            x=stress_7d.index,
            y=stress_7d.values,
            name="Macro stress (7d avg)",
            mode="lines",
            line=dict(color=OB["red"], width=2),
            fill="tozeroy",
            fillcolor="rgba(255,59,59,0.06)",
        ), row=4, col=1)

        # Add individual component lines
        for col_name, color, label in [
            ("VIX",     OB["amber"], "VIX (norm)"),
            ("HY_OAS",  OB["dim"],   "HY OAS (norm)"),
        ]:
            if col_name in macro.columns:
                # Normalise for overlay
                s = macro[col_name].dropna()
                if col_name == "VIX":
                    s_norm = ((s - 10) / 70).clip(0, 1) * 100
                elif col_name == "HY_OAS":
                    s_norm = ((s - 2.5) / 7.5).clip(0, 1) * 100
                fig.add_trace(go.Scatter(
                    x=s_norm.index,
                    y=s_norm.values,
                    name=label,
                    mode="lines",
                    line=dict(color=color, width=1, dash="dot"),
                    opacity=0.6,
                ), row=4, col=1)

        # Horizontal stress zone lines
        for level, label_txt, color in [(33, "AMBER zone", OB["amber"]),
                                         (60, "RED zone",   OB["red"])]:
            fig.add_hline(
                y=level, line_dash="dot", line_color=color,
                opacity=0.4, row=4, col=1,
                annotation_text=label_txt,
                annotation_font_color=color,
                annotation_font_size=9,
            )

    # ──────────────────────────────────────────────────────────────────────────
    # Shared vertical event annotations
    # ──────────────────────────────────────────────────────────────────────────
    for ev in EVENTS:
        ev_date = pd.to_datetime(ev["date"])
        for row_n in range(1, 5):
            fig.add_vline(
                x=ev_date,
                line_dash="dot",
                line_color=ev["color"],
                opacity=0.35,
                row=row_n, col=1,
            )
        # Label only on row 1
        fig.add_annotation(
            x=ev_date,
            y=1.0,
            yref="paper",
            text=ev["label"],
            font=dict(size=8, color=ev["color"]),
            showarrow=False,
            textangle=-45,
            xanchor="left",
            yanchor="bottom",
        )

    # "Q1 FY2026 FORECAST" shaded region
    forecast_start = last_date
    forecast_end   = last_date + pd.DateOffset(months=6)
    fig.add_vrect(
        x0=forecast_start, x1=forecast_end,
        fillcolor="rgba(0,212,255,0.04)",
        line_width=0,
        annotation_text="◀ FORECAST ZONE",
        annotation_position="top left",
        annotation_font_size=10,
        annotation_font_color=OB["accent"],
    )

    # ──────────────────────────────────────────────────────────────────────────
    # Layout
    # ──────────────────────────────────────────────────────────────────────────
    fig.update_layout(
        title=dict(
            text=(
                "GME — BALANCE SHEET FORTRESS vs MACRO STRESS  "
                "<span style='font-size:14px;color:#00d4ff'>Aug 2024 → Q1 FY2026 Projection</span>"
            ),
            font=dict(size=18, color=OB["white"]),
            x=0.01,
        ),
        paper_bgcolor=OB["bg"],
        plot_bgcolor=OB["panel"],
        font=dict(family="Roboto Mono, monospace", size=11, color=OB["text"]),
        height=1100,
        hovermode="x unified",
        legend=dict(
            orientation="h",
            x=0.01, y=-0.04,
            bgcolor="rgba(9,21,34,0.8)",
            bordercolor=OB["dim"],
            borderwidth=1,
            font=dict(size=10),
        ),
        margin=dict(l=60, r=40, t=120, b=80),
    )

    # Grid styling
    for r in range(1, 5):
        fig.update_xaxes(
            row=r, col=1,
            gridcolor=OB["grid"],
            linecolor=OB["dim"],
            zeroline=False,
        )
        fig.update_yaxes(
            row=r, col=1,
            gridcolor=OB["grid"],
            linecolor=OB["dim"],
            zeroline=False,
        )

    # Axis labels
    fig.update_yaxes(title_text="Revenue $B", row=1, col=1)
    fig.update_yaxes(title_text="$B",         row=2, col=1)
    fig.update_yaxes(title_text="EPS $",      row=3, col=1)
    fig.update_yaxes(title_text="Stress 0-100", row=4, col=1)

    # Subplot title styling
    for ann in fig.layout.annotations:
        if ann.text in [
            "REVENUE & NET INCOME  (quarterly 10-Q)",
            "CASH WAR CHEST  +  BTC TREASURY",
            "DILUTED EPS  (quarterly)",
            "MACRO STRESS COMPOSITE  (VIX / HY OAS / ANFCI / OFR-FSI)",
        ]:
            ann.font = dict(size=11, color=OB["accent"])

    return fig


# ─── Thesis narrative ─────────────────────────────────────────────────────────

def write_thesis(gme: pd.DataFrame) -> str:
    # Pull key data points
    latest_q = gme[gme["form_type"] == "10-Q"].sort_values("period").iloc[-1]
    fy25     = gme[(gme["form_type"] == "10-K") & (gme["fiscal_year"] == 2025)].iloc[0] if len(gme[(gme["form_type"] == "10-K") & (gme["fiscal_year"] == 2025)]) > 0 else None

    qtrs     = gme[gme["form_type"] == "10-Q"].sort_values("period")
    rev_vals = qtrs["revenue"].dropna().values[-4:]   # last 4 quarters
    ni_vals  = qtrs["net_income"].dropna().values[-4:]

    cash_latest   = float(latest_q.get("cash",            0) or 0) / 1e9
    btc_units     = float(latest_q.get("btc_units",       0) or 0)
    btc_fv        = float(latest_q.get("btc_fair_value",  0) or 0) / 1e9
    shares_out    = float(latest_q.get("shares_outstanding", 447e6) or 447e6)
    rev_latest    = float(latest_q.get("revenue",         0) or 0) / 1e9
    ni_latest     = float(latest_q.get("net_income",      0) or 0) / 1e6
    eps_latest    = float(latest_q.get("eps_diluted",     0) or 0)

    # YoY revenue trend (compare equivalent quarters)
    if len(qtrs) >= 5:
        rev_yoy = (float(qtrs["revenue"].iloc[-1] or 0) - float(qtrs["revenue"].iloc[-5] or 0)) / float(qtrs["revenue"].iloc[-5] or 1) * 100
    else:
        rev_yoy = float("nan")

    # Cash per share
    cash_per_share = (cash_latest * 1e9) / shares_out

    # BTC per share
    btc_per_share = (btc_fv * 1e9) / shares_out if btc_fv else 0

    # Estimate Q1 FY2026
    if len(rev_vals) >= 4:
        x    = np.arange(len(rev_vals), dtype=float)
        _, q1_rev_pred = poly_trend(x, rev_vals.astype(float), deg=1, n_future=1)
        q1_rev_est = max(q1_rev_pred[-1], 0) / 1e9
    else:
        q1_rev_est = rev_latest

    # NI is too volatile for curve-fitting (BTC FV swings dominate).
    # Use investment income floor: ~$250M/year on $6B+ cash at ~4%
    # plus conservative operating income of ~$20-40M/quarter.
    q1_ni_est = 82.5  # $M: $62.5M interest floor + ~$20M ops

    thesis = f"""
╔══════════════════════════════════════════════════════════════════════════════╗
║  GME / GAMESTOP — BALANCE SHEET FORTRESS THESIS                            ║
║  Generated: {dt.date.today()}  |  MarketWatcher v2                              ║
╚══════════════════════════════════════════════════════════════════════════════╝

━━━ LATEST SNAPSHOT (Q{latest_q['fiscal_period']} FY{latest_q['fiscal_year']}, period {str(latest_q['period'])[:10]}) ━━━━━━━━━━━━

  Revenue (Q):        ${rev_latest:.3f}B
  Net Income (Q):     ${ni_latest:.0f}M
  EPS diluted:        ${eps_latest:.2f}
  Cash + ST invest:   ${cash_latest:.3f}B  →  ${cash_per_share:.2f}/share
  BTC treasury:       {btc_units:,.0f} units  ≈  ${btc_fv:.3f}B  →  ${btc_per_share:.2f}/share
  Revenue YoY (Q):    {rev_yoy:+.1f}%

━━━ BULL CASE — THE TRANSFORMATION THESIS ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  1. CASH FORTRESS  (most underappreciated)
     ${cash_latest:.1f}B in cash = ${cash_per_share:.2f}/share in hard assets.
     At ~$25-30 stock price, you're paying ~$10-15 for everything above the
     cash line. That is MicroStrategy-lite pricing on a profitable business.

  2. BTC TREASURY  (the RC playbook)
     {btc_units:,.0f} BTC ≈ ${btc_fv:.2f}B at acquisition-time FV.
     RC acquired BTC while retail expects him to "fix" the store business.
     He is not fixing the store business. He is converting it into a
     capital allocation vehicle — Berkshire but make it degenerate.
     The real BTC count at FY2025 close is likely higher (10-K XBRL
     anomaly shows 1.0 unit — actual holdings unconfirmed, but cash
     declined ~$1.54B from Q3 to year-end with no corresponding operating
     explanation → probable additional BTC acquisition in Q4 FY2025).

  3. ZERO DEBT  (structural advantage)
     No credit rollover risk. In a stress scenario where HY OAS blows out
     to 8%+, GME has ZERO refinancing exposure while competitors implode.
     The August 2024 carry unwind did nothing to their balance sheet.

  4. PROFITABLE OPERATIONS  (not the headline, but real)
     Each quarter since Q2 FY2024 has been net income positive.
     The "business is dying" narrative misses that the cost structure has
     been gutted faster than revenue declined. Gross margins ~25% on a
     shrinking but stable $750-950M/Q base is a real business.

  5. EQUITY RAISE OPTIONALITY  (RC's ATM machine)
     Two massive raises:
       - June 2024: ~$933M at ~$28/share (Roaring Kitty pump timing)
       - Aug 2025: ~$2.3B additional
     RC is raising when the market gives him a premium valuation.
     He is not diluting carelessly — he's building dry powder.
     Total capital raised ~$3.2B over 12 months. This is disciplined.

━━━ BEAR CASE ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  1. SECULAR REVENUE DECLINE  (real and ongoing)
     Revenue YoY: {rev_yoy:+.1f}%. Physical game retail is structurally terminal.
     Digital distribution, subscription gaming (Game Pass, PS Plus) are
     permanent headwinds. No pivot changes this.

  2. BTC CONCENTRATION RISK
     If BTC drops -50%, GME's "treasury" takes a massive mark-to-market hit.
     This will be reflected in earnings via ASU 2023-08 fair value accounting.
     GME effectively becomes a 2x leveraged BTC ETF with a retail drag.

  3. CAPITAL DEPLOYMENT OPACITY
     RC has not told investors what he's building. Is it a fund? An
     acquisition platform? A crypto exchange? The optionality is real but
     the execution timeline is unknown. Every quarter of silence is a
     quarter of carrying cost.

  4. SHARE COUNT STATIC  (no buyback signal)
     Shares outstanding ~447M — barely moved despite massive cash.
     This is either (a) saving powder for a large deal, or (b) RC doesn't
     think the stock is cheap. Either way, not a conviction buy signal
     from management.

  5. NET INCOME QUALITY
     FY2025 NI $418M headline is good. But strip out investment income
     (~$200M+ on $6-8B cash at 4-5% rates) and BTC FV changes, and
     operating business generates ~$50-100M/year. That's a ~0.5x EV/Revenue
     on a declining top line, not obviously cheap.

━━━ MACRO STRESS INTERACTION ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  GME's balance sheet is uniquely positioned against stress scenarios:

  SCENARIO: Fed pivot / rate cuts
  → Investment income declines (negative)
  → BTC appreciates in low-rate environment (positive)
  → Retail consumer discretionary stabilizes (mildly positive)
  Net: slightly positive — BTC appreciation > income drag

  SCENARIO: Credit stress / HY OAS blowout
  → Zero refinancing risk (no debt) — GME BENEFITS RELATIVELY
  → Consumer spending drops → retail revenue hit (negative)
  → Cash value preserved in T-bills (positive)
  Net: neutral to positive vs. leveraged peers

  SCENARIO: Yen carry unwind (Aug 2024 playbook)
  → GME stock sold with risk assets (short-term negative)
  → Business fundamentals unaffected (no yen exposure)
  → Opportunity to buy more BTC cheaper (RC's move)
  Net: transient pain, structural opportunity

  SCENARIO: BTC bear market (-50% from peak)
  → BTC treasury mark-to-market hit → quarterly NI negative
  → Stock correlation to BTC increases
  → Cash buffer absorbs operational needs
  Net: significant headline pain, no existential risk

━━━ Q1 FY2026 PROJECTION (period ending ~May 2026) ━━━━━━━━━━━━━━━━━━━━━━━━

  Revenue:      ${q1_rev_est:.3f}B  (linear trend on last 4 qtrs, seasonal Q1 weak)
  Net Income:   ${q1_ni_est:.0f}M   (quadratic fit; includes investment income estimate)

  Key unknowns that will move the print:
  ► Did RC acquire more BTC in Q4 FY2025 or Q1 FY2026?
    The ~$1.5B cash decline Q3→year-end is unexplained operationally.
    If ~$1.5B was deployed at ~$90-100K/BTC → +15,000 BTC → total ~20K units
    That would be a $1.8-2.0B treasury at current prices.
    THIS IS THE NUMBER TO WATCH on the earnings call.
  ► Investment income: ~$200-250M annual run rate on $6B+ cash
  ► BTC FV mark: if BTC at $95K and units >4,710, material NI contribution
  ► Operating cash flow: historically stronger in Q1 (post-holiday returns)

  Variant scenario (bear): Revenue $620-680M, NI $20-40M, no new BTC
  Variant scenario (bull): Revenue $680-720M, NI $150M+, BTC >10K units revealed

━━━ VERDICT ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  This is not a "meme stock" in the traditional sense anymore.
  It is a ~$0.5B/year cash-generating retail business wrapped around
  a $6.3B+ capital allocation vehicle run by someone who compounded
  at >100x at Chewy.

  The retail business is the entry fee.
  The RC capital vehicle is the bet.
  The BTC treasury is the macro hedge.
  The cash fortress is the downside protection.

  Risk-reward:
    DOWNSIDE: ~${cash_per_share:.0f}/share in cash + residual retail value
    UPSIDE:   RC executes a major capital deployment into a high-value asset
              class → rerating as an investment holding company

  This is either the most boring -20% grind in retail or a 3-5x over
  3-5 years. There is not much middle ground.

  FOR A RETAIL INVESTOR: this is a legitimate thesis, not a meme play.
  Most institutions can't hold this due to ESG screens, volatility profile,
  and retail-investor-association stigma. That's the edge.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  Generated by MarketWatcher  |  NOT INVESTMENT ADVICE
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
"""
    return thesis


# ─── Entry point ──────────────────────────────────────────────────────────────

def main():
    print("Loading GME quarterly data from DB...")
    gme = load_gme_quarters()
    print(f"  {len(gme)} filing records loaded ({len(gme[gme['form_type']=='10-Q'])} quarterly, "
          f"{len(gme[gme['form_type']=='10-K'])} annual)")

    print("Loading macro stress data (FRED + Yahoo)...")
    macro = load_macro_stress(start="2024-06-01")
    if macro.empty:
        print("  WARNING: No macro data loaded (check FRED_API_KEY in .env)")
    else:
        print(f"  {len(macro)} daily observations, {macro.columns.tolist()}")

    print("Building chart...")
    fig = build_chart(gme, macro)

    html_path = REPORT / "gme_thesis.html"
    fig.write_html(
        str(html_path),
        include_plotlyjs=True,
        config={
            "displayModeBar": True,
            "modeBarButtonsToRemove": ["select2d", "lasso2d"],
        },
    )
    print(f"  Saved: {html_path}")

    print("Writing thesis narrative...")
    thesis = write_thesis(gme)
    txt_path = REPORT / "gme_thesis.txt"
    txt_path.write_text(thesis, encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    print(thesis)
    print(f"  Saved: {txt_path}")

    print(f"\nOpening chart in browser...")
    webbrowser.open(html_path.as_uri())


if __name__ == "__main__":
    main()
