"""
MarketWatcher — OpenBridge military-grade stress dashboard
Run: streamlit run dashboard_app.py
"""
import email.utils
import re
import glob
import json
import sqlite3
import subprocess
import sys
import os
import time
import datetime as dt
from datetime import date, datetime, timezone

import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st
from dotenv import load_dotenv
load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"))

try:
    from dashboard import signal_views as _sv
except Exception:
    _sv = None  # type: ignore[assignment]

# ── Page config ───────────────────────────────────────────────────────────────
st.set_page_config(
    page_title="MKT-STRESS-MON",
    page_icon="⬡",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ── Paths ─────────────────────────────────────────────────────────────────────
_APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DB_PATH  = os.path.join(_APP_ROOT, "marketwatcher.db")

if _APP_ROOT not in sys.path:
    sys.path.insert(0, _APP_ROOT)

from dashboard._constants import (
    OB, SIG_COLOR, SIG_BG, SIG_RANK, SIG_PTS, SCORE_THRESHOLDS,
    CATEGORIES, KNOWN_STUBS, COMPOSITE_EXCLUDED, CATEGORY_WEIGHTS,
    METRIC_STALENESS,
)
from dashboard._html import (
    _html, _rgba, badge, dot, corners, section_label, _hrule,
    get_signal, worst,
)
from dashboard._compute import (
    get_signal_deltas, _compute_score_history, _compute_category_scores,
    _compute_streaks, _compute_osint_market_divergence,
    compute_weighted_score, compute_score_with_coverage, get_staleness_label,
)
from dashboard._css   import inject_css
from dashboard._boot  import render_boot_sequence, _build_boot_checks, _run_pytest_module
from dashboard._clock import (
    _NYSE_HOLIDAYS, _third_friday, _calendar_flags,
    _next_trading_day, _market_clock_html,
)
from dashboard._data  import load_data, _load_sec_entities

# Session B: domain logic modules
from dashboard._overview import (
    render_ticker, render_topbar, render_header, render_refresh_bar,
    render_category_grid, _check_category_na_alarms, _render_category_na_alarms,
    _check_systemic_convergence, _render_systemic_alert,
)
from dashboard._analytics import (
    render_analytics, render_movers, render_signal_history, render_timeseries,
)
from dashboard._sitrep      import render_analysis
from dashboard._gme_panels  import (
    render_gme_panel, render_gme_financials, render_sec_filings, render_table,
)
from dashboard._warroom_view import render_dfv_alert, render_gameshire_warroom
from dashboard._osint_view   import render_osint_config

# CSS->_css.py | Boot->_boot.py | Clock->_clock.py | Data->_data.py
# Overview->_overview.py | Analytics->_analytics.py | Sitrep->_sitrep.py
# GME->_gme_panels.py | Bingo->_bingo.py | Warroom->_warroom_view.py | OSINT->_osint_view.py

# ── Sidebar navigation ─────────────────────────────────────────────────────────
_NAV_SECTIONS = [
    "DASHBOARD",
    "SITREP / ANALYSIS",
    "ANALYTICS",
    "INTEL",
    "SYSTEM",
    "GAMESHIRE WAR ROOM",
]


def _render_sidebar(composite: str, w_score: int, counts: dict, latest_date) -> str:
    """Render sidebar threat panel + navigation. Returns selected section name."""
    # Sidebar is kept permanently visible via CSS in inject_css() — no runtime key needed.
    cc  = SIG_COLOR.get(composite, OB["na"])
    ts  = str(latest_date) if latest_date else "—"
    red_n   = counts.get("RED",   0)
    amber_n = counts.get("AMBER", 0)
    green_n = counts.get("GREEN", 0)
    dot_html = dot(composite, 14)

    with st.sidebar:
        st.markdown(_html(f"""
<div style="font-family:'Roboto Mono',monospace;background:{OB['bg_panel']};
            padding:14px 12px 10px;margin:-1rem -1rem 0;">
  <div style="font-size:8px;color:{OB['text_dim']};letter-spacing:.22em;
              margin-bottom:10px;">◈ MKT-STRESS-MON v2.1</div>
  <div style="display:flex;align-items:center;gap:10px;
              padding:10px 0;border-top:1px solid {OB['border']};
              border-bottom:1px solid {OB['border']};">
    {dot_html}
    <div>
      <div style="font-size:20px;font-weight:700;color:{cc};
                  letter-spacing:.04em;line-height:1.1;">{composite}</div>
      <div style="font-size:8px;color:{OB['text_dim']};letter-spacing:.1em;">
        SCORE: {w_score}/100</div>
    </div>
  </div>
  <div style="display:flex;justify-content:space-between;
              padding:8px 0;font-size:10px;
              border-bottom:1px solid {OB['border']};">
    <span style="color:{OB['red']};">RED: {red_n}</span>
    <span style="color:{OB['amber']};">AMBER: {amber_n}</span>
    <span style="color:{OB['green']};">GREEN: {green_n}</span>
  </div>
  <div style="font-size:8px;color:{OB['text_dim']};letter-spacing:.1em;
              padding:6px 0 10px;">SCAN: {ts}</div>
</div>"""), unsafe_allow_html=True)

        active = st.radio(
            "NAVIGATION",
            _NAV_SECTIONS,
            key="_mw_nav",
            label_visibility="collapsed",
        )

        st.markdown(_market_clock_html(), unsafe_allow_html=True)

    return active  # type: ignore[return-value]


# ── Consolidated hub renderers ────────────────────────────────────────────────
def _render_analytics_hub(all_df, latest_df) -> None:
    _sv_err = f'<div style="font-family:Roboto Mono,monospace;font-size:11px;color:{OB["text_dim"]};padding:24px;">signal_views module not available</div>'

    tabs = st.tabs([
        "OVERVIEW", "SCORE WATERFALL", "STRESS EPISODES",
        "SIGNAL HISTORY", "TIME SERIES", "CO-OCCURRENCE",
        "LEAD / LAG", "MACRO CALENDAR", "SIGNAL TAPE",
        "ALERT LOG", "METRIC DRILL-DOWN",
    ])
    with tabs[0]:
        render_analytics(all_df, latest_df)
    with tabs[1]:
        if _sv is not None: _sv.render_score_waterfall(latest_df, CATEGORIES, CATEGORY_WEIGHTS, KNOWN_STUBS)
        else: st.markdown(_html(_sv_err), unsafe_allow_html=True)
    with tabs[2]:
        if _sv is not None: _sv.render_stress_episodes(all_df, CATEGORIES, CATEGORY_WEIGHTS, KNOWN_STUBS)
        else: st.markdown(_html(_sv_err), unsafe_allow_html=True)
    with tabs[3]:
        render_signal_history(all_df)
    with tabs[4]:
        render_timeseries(all_df)
    with tabs[5]:
        if _sv is not None: _sv.render_cooccurrence(all_df, CATEGORIES)
        else: st.markdown(_html(_sv_err), unsafe_allow_html=True)
    with tabs[6]:
        if _sv is not None: _sv.render_lead_lag(all_df, CATEGORIES)
        else: st.markdown(_html(_sv_err), unsafe_allow_html=True)
    with tabs[7]:
        if _sv is not None: _sv.render_macro_calendar(all_df, CATEGORIES, CATEGORY_WEIGHTS, KNOWN_STUBS)
        else: st.markdown(_html(_sv_err), unsafe_allow_html=True)
    with tabs[8]:
        if _sv is not None: _sv.render_signal_tape(all_df, CATEGORIES)
        else: st.markdown(_html(_sv_err), unsafe_allow_html=True)
    with tabs[9]:
        if _sv is not None: _sv.render_alert_log(all_df, CATEGORIES)
        else: st.markdown(_html(_sv_err), unsafe_allow_html=True)
    with tabs[10]:
        if _sv is not None: _sv.render_metric_drilldown(all_df)
        else: st.markdown(_html(_sv_err), unsafe_allow_html=True)


def _render_intel_hub() -> None:
    tabs = st.tabs(["SEC FILINGS", "TWEET × PRICE"])
    with tabs[0]:
        render_sec_filings()
    with tabs[1]:
        if _sv is not None: _sv.render_tweet_price()
        else: st.info("signal_views not available")


def _render_system_hub(latest_df) -> None:
    tabs = st.tabs(["DATA HEALTH", "OSINT CONFIG", "FULL TABLE"])
    with tabs[0]:
        if _sv is not None: _sv.render_data_health()
        else: st.info("signal_views not available")
    with tabs[1]:
        render_osint_config()
    with tabs[2]:
        render_table(latest_df)


# ── Dashboard tab (default overview) ─────────────────────────────────────────
def _render_dashboard_tab(latest_df, deltas, streaks) -> None:
    """Renders the full signal grid, GME panel, and movers — DASHBOARD tab only."""
    render_category_grid(latest_df, deltas, streaks)
    render_gme_panel()
    render_movers(deltas, latest_df)
    st.markdown(_hrule(), unsafe_allow_html=True)


# ── Main ──────────────────────────────────────────────────────────────────────
def main() -> None:
    inject_css()
    render_boot_sequence()   # no-op after first open of the day

    all_df, frames = load_data()

    if all_df.empty:
        db_exists = os.path.exists(_DB_PATH)
        bg  = OB.get("bg_panel", "#0d1117")
        brd = OB.get("border",   "#1e2d3d")
        grn = OB.get("green",    "#00c97d")
        amb = OB.get("amber",    "#ffb800")
        txt = OB.get("text_dim", "#5a7a9a")
        st.markdown(_html(f"""
<div style="font-family:'Roboto Mono',monospace;background:{bg};border:1px solid {brd};
            border-radius:8px;padding:32px 36px;max-width:680px;margin:48px auto;">
  <div style="font-size:11px;color:{amb};letter-spacing:.2em;margin-bottom:8px;">
    {"FIRST RUN — NO DATABASE FOUND" if not db_exists else "NO SCAN DATA — DATABASE EMPTY"}</div>
  <div style="font-size:20px;font-weight:700;color:#e0e8f0;margin-bottom:24px;">
    MarketWatcher needs a data scan to start.</div>
  <div style="color:{txt};font-size:12px;line-height:1.9;">
    <div style="color:{grn};margin-bottom:4px;">Step 1 — Configure your API keys</div>
    Copy <code style="color:{amb};">.env.example</code> to <code style="color:{amb};">.env</code>
    and add at minimum <code style="color:{amb};">FRED_API_KEY</code>
    and <code style="color:{amb};">APP_USER_AGENT</code>.<br><br>
    <div style="color:{grn};margin-bottom:4px;">Step 2 — Run the data scanner</div>
    Open a terminal in the project root and run:<br>
    <code style="color:#c0d8f0;background:#0a1520;padding:4px 8px;border-radius:4px;
                 display:inline-block;margin:4px 0;">python market_dashboard.py</code><br><br>
    <div style="color:{grn};margin-bottom:4px;">Step 3 — Reload this dashboard</div>
    Press <kbd style="color:{amb};">F5</kbd> or click the reload button above.
    The dashboard will populate automatically once the scan completes.<br><br>
    <div style="color:{txt};font-size:10px;">
      Tip: schedule nightly scans via Task Scheduler (Windows) or cron (Linux/WSL)
      to keep signals fresh.</div>
  </div>
</div>"""), unsafe_allow_html=True)
        return

    latest_date = max(frames.keys())
    latest_df   = frames[latest_date].copy()
    counts      = latest_df["Signal"].value_counts().to_dict()

    red_n, amber_n = counts.get("RED", 0), counts.get("AMBER", 0)
    if red_n >= 3:                    composite = "RED"
    elif red_n >= 1 or amber_n >= 5: composite = "AMBER"
    else:                             composite = "GREEN"

    deltas              = get_signal_deltas(frames)
    lookup              = dict(zip(latest_df["Metric"], latest_df["Signal"]))
    w_score, n_valid, n_total = compute_score_with_coverage(lookup)
    streaks             = _compute_streaks(all_df)

    # Sidebar nav — sets active section, renders threat panel
    active = _render_sidebar(composite, w_score, counts, latest_date)

    # ── Persistent header (all tabs) ──────────────────────────────────────────
    render_topbar(latest_date)
    render_ticker(latest_df)
    render_header(latest_date, counts, composite, w_score, n_valid, n_total)
    render_dfv_alert()
    systemic_alert = _check_systemic_convergence(lookup)
    if systemic_alert:
        _render_systemic_alert(systemic_alert)
    na_alarms = _check_category_na_alarms(lookup)
    if na_alarms:
        _render_category_na_alarms(na_alarms)
    render_refresh_bar(latest_date)
    st.markdown(_hrule(), unsafe_allow_html=True)

    # ── Tab-dispatched content ─────────────────────────────────────────────────
    _NAV_DISPATCH = {
        "DASHBOARD":          lambda: _render_dashboard_tab(latest_df, deltas, streaks),
        "SITREP / ANALYSIS":  lambda: render_analysis(latest_df, counts, deltas, w_score),
        "ANALYTICS":          lambda: _render_analytics_hub(all_df, latest_df),
        "INTEL":              lambda: _render_intel_hub(),
        "SYSTEM":             lambda: _render_system_hub(latest_df),
        "GAMESHIRE WAR ROOM": lambda: render_gameshire_warroom(),
    }
    try:
        _NAV_DISPATCH.get(active or "DASHBOARD", lambda: None)()
    except Exception as _tab_exc:
        import traceback as _tb
        bg = OB.get("bg_panel", "#0d1117")
        rd = OB.get("red", "#ff3520")
        st.markdown(
            f'<div style="background:{bg};border:1px solid {rd};border-radius:6px;'
            f'padding:18px;font-family:monospace;">'
            f'<span style="color:{rd};font-weight:700;">TAB ERROR — {active}</span><br>'
            f'<span style="color:#ccc;font-size:12px;">{_tab_exc}</span></div>',
            unsafe_allow_html=True,
        )
        with st.expander("Traceback"):
            st.code(_tb.format_exc(), language="python")


if __name__ == "__main__":
    main()
