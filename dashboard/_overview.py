"""Dashboard overview: ticker, topbar, header, category grid."""
import re
import subprocess
import sys
import os
import datetime as dt
from datetime import datetime, timezone

import pandas as pd
import streamlit as st

from dashboard._constants import (
    OB, SIG_COLOR, CATEGORIES, KNOWN_STUBS, COMPOSITE_EXCLUDED, SCORE_THRESHOLDS,
)
from dashboard._html import _html, badge, dot, corners, section_label, get_signal, worst
from dashboard._compute import get_staleness_label

_APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

try:
    from db import scrub_secrets as _scrub_secrets_db
except Exception:
    def _scrub_secrets_db(msg: str) -> str:  # type: ignore[misc]
        return msg

# ── Scrolling alert ticker ────────────────────────────────────────────────────
def render_ticker(latest_df) -> None:
    alerts = latest_df[latest_df["Signal"].isin(["RED", "AMBER"])].copy()
    if alerts.empty:
        return
    alerts["_rank"] = alerts["Signal"].map({"RED": 0, "AMBER": 1})
    alerts = alerts.sort_values("_rank")
    items = []
    for _, row in alerts.iterrows():
        c   = SIG_COLOR[row["Signal"]]
        det = str(row.get("Details", ""))[:60]
        items.append(
            f'<span style="color:{c};margin:0 28px;white-space:nowrap;">'
            f'◈ {row["Metric"]}: {det}</span>'
        )
    content = "".join(items) * 2   # duplicate for seamless loop
    st.markdown(
        f'<div class="mw-ticker-wrap"><div class="mw-ticker-inner">{content}</div></div>',
        unsafe_allow_html=True,
    )


# ── System topbar ─────────────────────────────────────────────────────────────
def render_topbar(latest_date) -> None:
    utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%MZ")
    ts  = str(latest_date) if latest_date else "—"
    st.markdown(_html(f"""
<div style="background:{OB['bg_panel']};border-bottom:1px solid {OB['border']};
            padding:4px 20px;display:flex;justify-content:space-between;align-items:center;
            font-family:Roboto Mono,monospace;font-size:9px;color:{OB['text_dim']};
            letter-spacing:.12em;margin:0 -1.6rem 0 -1.6rem;">
  <span style="color:{OB['phosphor']};font-weight:700;">⬡ MKT-STRESS-MON v2.1</span>
  <span>SYS: <span style="color:{OB['green']};">NOMINAL</span>
    &nbsp;|&nbsp; DATA: <span style="color:{OB['text']};">{ts}</span>
    &nbsp;|&nbsp; {utc}
    &nbsp;|&nbsp; <span style="color:{OB['amber']};">CLASSIFICATION: UNCLASSIFIED</span>
  </span>
</div>"""), unsafe_allow_html=True)


# ── Systemic convergence alert ────────────────────────────────────────────────
_SYSTEMIC_CATS = ("FUNDING PLUMBING", "CREDIT / SPREADS", "RATES / YIELD CURVE", "VOLATILITY / TAIL")

def _check_category_na_alarms(lookup: dict, threshold: float = 0.60) -> list[str]:
    """Return list of category names where >threshold fraction of metrics are N/A."""
    alarms = []
    for cat, metrics in CATEGORIES.items():
        eligible = [m for m in metrics if m not in KNOWN_STUBS and m not in COMPOSITE_EXCLUDED]
        if not eligible:
            continue
        n_na = sum(1 for m in eligible if lookup.get(m, "N/A") == "N/A")
        if n_na / len(eligible) > threshold:
            alarms.append(f"{cat} ({n_na}/{len(eligible)} N/A)")
    return alarms


def _render_category_na_alarms(alarms: list[str]) -> None:
    cats = " · ".join(alarms)
    st.markdown(
        f'<div style="background:#ff880022;border:1.5px solid #ffb800;border-radius:6px;'
        f'padding:8px 16px;margin:4px 0;font-family:Roboto Mono,monospace;font-size:11px;'
        f'color:#ffb800;letter-spacing:.06em;">'
        f'⚠ DATA OUTAGE: {cats}</div>',
        unsafe_allow_html=True,
    )


def _check_systemic_convergence(lookup: dict) -> str | None:
    """Return alert string when ≥3 of the 4 core stress categories are RED."""
    red_cats = []
    for cat in _SYSTEMIC_CATS:
        metrics = CATEGORIES.get(cat, [])
        sigs = [lookup.get(m, "N/A") for m in metrics]
        if sigs.count("RED") >= 1:
            red_cats.append(cat)
    if len(red_cats) >= 3:
        labels = " · ".join(c.split(" /")[0] for c in red_cats)
        return f"SYSTEMIC STRESS: multi-category RED simultaneously — {labels}"
    return None


def _render_systemic_alert(msg: str) -> None:
    st.markdown(
        f'<div style="background:#ff000022;border:1.5px solid #ff4444;border-radius:6px;'
        f'padding:10px 16px;margin:8px 0;font-family:Roboto Mono,monospace;font-size:12px;'
        f'font-weight:700;color:#ff4444;letter-spacing:.05em;animation:pulse 1.5s infinite;">'
        f'⚠ {msg}</div>',
        unsafe_allow_html=True,
    )


# ── Header ────────────────────────────────────────────────────────────────────
def render_header(
    latest_date: dt.date | None,
    counts: dict[str, int],
    composite: str,
    weighted_score: int | None = None,
    n_valid: int | None = None,
    n_total: int | None = None,
) -> None:
    red_n   = counts.get("RED",   0)
    amber_n = counts.get("AMBER", 0)
    green_n = counts.get("GREEN", 0)
    na_n    = counts.get("N/A",   0)
    total   = red_n + amber_n + green_n
    score   = weighted_score if weighted_score is not None else int((red_n * 100 + amber_n * 45) / max(total, 1))
    bar_c   = next(OB[col] for thr, _, col in SCORE_THRESHOLDS if score >= thr)
    cc      = SIG_COLOR.get(composite, OB["na"])
    ts      = latest_date.strftime("%Y-%m-%d") if latest_date else "—"
    dot_h   = dot(composite, 18)
    cors    = corners(cc)

    td = OB["text_dim"]
    counts_html = ""
    for lv, n in [("RED", red_n), ("AMBER", amber_n), ("GREEN", green_n), ("N/A", na_n)]:
        c = SIG_COLOR[lv]
        counts_html += (
            f'<div style="text-align:center;padding:0 4px;">'
            f'<div style="font-family:Roboto Mono,monospace;font-size:28px;font-weight:700;'
            f'color:{c};line-height:1;text-shadow:0 0 12px {c}60;">{n}</div>'
            f'<div style="font-family:Roboto Mono,monospace;font-size:8px;'
            f'color:{td};letter-spacing:.18em;margin-top:4px;">{lv}</div>'
            f'</div>'
        )

    st.markdown(_html(f"""
<div style="position:relative;background:{OB['bg_panel']};border:1px solid {OB['border']};
            border-top:3px solid {cc};padding:16px 24px 14px;margin:12px 0 10px;
            display:flex;align-items:center;justify-content:space-between;gap:32px;">
  {cors}
  <div style="flex:1;min-width:0;">
    <div style="font-family:Roboto Mono,monospace;font-size:8.5px;color:{OB['text_dim']};
                letter-spacing:.22em;margin-bottom:8px;">THREAT ASSESSMENT SYSTEM // MARKET STRESS MONITOR</div>
    <div style="display:flex;align-items:center;gap:12px;">
      {dot_h}
      <span style="font-family:Roboto Mono,monospace;font-size:26px;font-weight:700;
                   color:{cc};letter-spacing:.04em;text-shadow:0 0 16px {cc}50;">{composite}</span>
      <div>
        <div style="font-family:Roboto Mono,monospace;font-size:9px;color:{OB['text_dim']};letter-spacing:.14em;">COMPOSITE THREAT LEVEL</div>
        <div style="font-family:Roboto Mono,monospace;font-size:8px;color:{OB['text_dim']};letter-spacing:.1em;">LAST SCAN: {ts}</div>
      </div>
    </div>
  </div>
  <div style="display:flex;gap:4px;align-items:flex-end;border-left:1px solid {OB['border']};
              border-right:1px solid {OB['border']};padding:0 28px;">{counts_html}</div>
  <div style="min-width:200px;">
    <div style="display:flex;justify-content:space-between;margin-bottom:6px;">
      <span style="font-family:Roboto Mono,monospace;font-size:8px;color:{OB['text_dim']};letter-spacing:.16em;">STRESS INDEX</span>
      <span style="font-family:Roboto Mono,monospace;font-size:8px;color:{OB['text_dim']};">{score:02d} / 100</span>
    </div>
    <div style="background:{OB['bg_app']};height:8px;border:1px solid {OB['border']};">
      <div style="width:{score}%;height:100%;background:{bar_c};box-shadow:0 0 12px {bar_c}80;"></div>
    </div>
    <div style="display:flex;justify-content:space-between;margin-top:8px;">
      <span style="font-family:Roboto Mono,monospace;font-size:8px;color:{OB['green']};">▌ NOMINAL</span>
      <span style="font-family:Roboto Mono,monospace;font-size:8px;color:{OB['amber']};">▌ ELEVATED</span>
      <span style="font-family:Roboto Mono,monospace;font-size:8px;color:{OB['red']};">▌ CRITICAL</span>
    </div>
    {f'<div style="font-family:Roboto Mono,monospace;font-size:7px;color:{OB["amber"]};letter-spacing:.12em;margin-top:4px;">⚠ {n_valid}/{n_total} METRICS</div>' if n_valid is not None and n_total is not None and n_valid < n_total else ''}
  </div>
</div>"""), unsafe_allow_html=True)


# ── Refresh button row ────────────────────────────────────────────────────────
def render_refresh_bar(latest_date) -> None:
    col1, col2, col3 = st.columns([1, 5, 1])
    with col1:
        if st.button("⟳  REFRESH DATA", key="refresh_btn"):
            script = os.path.join(_APP_ROOT, "market_dashboard.py")
            with st.spinner("EXECUTING MARKET SCAN..."):
                result = subprocess.run(
                    [sys.executable, script],
                    capture_output=True, text=True,
                    cwd=_APP_ROOT,
                    timeout=300,
                )
            if result.returncode == 0:
                st.cache_data.clear()
                st.rerun()
            else:
                raw = result.stderr or result.stdout or "unknown error"
                err = re.sub(r"[^\x20-\x7E\n]", "", _scrub_secrets_db(raw))[:400]
                st.error(f"SCAN FAILED\n{err}")
    with col2:
        age = ""
        if latest_date:
            delta = (datetime.now().date() - latest_date).days
            age_color = OB["red"] if delta >= 2 else OB["amber"] if delta >= 1 else OB["green"]
            age = (
                f'<span style="font-family:Roboto Mono,monospace;font-size:9px;'
                f'color:{age_color};letter-spacing:.1em;">'
                f'DATA AGE: {delta}d &nbsp;|&nbsp; LAST SCAN: {latest_date}</span>'
            )
        st.markdown(age, unsafe_allow_html=True)


# ── Category grid ─────────────────────────────────────────────────────────────
def render_category_grid(latest_df, deltas: dict | None = None, streaks: dict | None = None) -> None:
    deltas  = deltas or {}
    streaks = streaks or {}
    lookup         = dict(zip(latest_df["Metric"], latest_df["Signal"]))
    details_lookup = dict(zip(latest_df["Metric"], latest_df["Details"]))
    fetched_lookup = dict(zip(latest_df["Metric"], latest_df["FetchedAt"])) if "FetchedAt" in latest_df.columns else {}

    _CURIOSITIES_CAT = "CURIOSITIES"
    cols = st.columns(4)
    grid_idx = 0
    for cat, metrics in CATEGORIES.items():
        if cat == _CURIOSITIES_CAT:
            continue
        sigs = [get_signal(m, lookup) for m in metrics]
        w    = worst(sigs)
        bc   = SIG_COLOR.get(w, OB["na"])
        cors = corners(bc)

        rows = ""
        for m, sig in zip(metrics, sigs):
            short = (m[:26] + "…") if len(m) > 26 else m
            det   = details_lookup.get(m, "")

            if m in KNOWN_STUBS:
                rows += (
                    f'<div style="display:flex;justify-content:space-between;align-items:center;'
                    f'padding:3px 0;border-bottom:1px solid {OB["border"]}22;opacity:0.55;">'
                    f'<span style="font-family:Roboto Mono,monospace;font-size:8.5px;font-style:italic;'
                    f'color:{OB["text_label"]};overflow:hidden;white-space:nowrap;'
                    f'text-overflow:ellipsis;max-width:140px;">{short}</span>'
                    f'<span style="font-family:Roboto Mono,monospace;font-size:7px;font-weight:700;'
                    f'color:{OB["na"]};background:{OB["na_bg"]};padding:1px 4px;'
                    f'border:1px solid {OB["na"]}44;letter-spacing:.1em;">DATA-GAP</span>'
                    f'</div>'
                )
                continue

            if m in COMPOSITE_EXCLUDED:
                rows += (
                    f'<div style="display:flex;justify-content:space-between;align-items:center;'
                    f'padding:3px 0;border-bottom:1px solid {OB["border"]}22;opacity:0.75;"'
                    f' title="{det}">'
                    f'<span style="font-family:Roboto Mono,monospace;font-size:8.5px;font-style:italic;'
                    f'color:{OB["text_dim"]};overflow:hidden;white-space:nowrap;'
                    f'text-overflow:ellipsis;max-width:140px;">{short}</span>'
                    f'<span style="display:flex;align-items:center;gap:3px;">'
                    f'{badge(sig)}'
                    f'<span style="font-family:Roboto Mono,monospace;font-size:6.5px;'
                    f'color:{OB["text_dim"]};letter-spacing:.08em;opacity:0.7;">ctx</span>'
                    f'</span>'
                    f'</div>'
                )
                continue

            delta = deltas.get(m, "")
            if delta == "↑":
                delta_html = f'<span style="color:{OB["red"]};font-size:9px;font-weight:700;">&thinsp;↑</span>'
            elif delta == "↓":
                delta_html = f'<span style="color:{OB["green"]};font-size:9px;font-weight:700;">&thinsp;↓</span>'
            else:
                delta_html = ""
            stale_lbl = get_staleness_label(m, fetched_lookup.get(m))
            stale_html = (
                f'<span style="font-family:Roboto Mono,monospace;font-size:7px;'
                f'color:{OB["text_dim"]};opacity:0.6;margin-left:2px;">{stale_lbl}</span>'
                if stale_lbl else ""
            )
            streak_n = streaks.get(m, 0)
            streak_html = (
                f'<span style="font-family:Roboto Mono,monospace;font-size:7px;'
                f'color:{SIG_COLOR.get(sig, OB["na"])};opacity:0.7;margin-left:2px;">'
                f'×{streak_n}d</span>'
                if streak_n >= 2 else ""
            )
            rows += (
                f'<div style="display:flex;justify-content:space-between;align-items:center;'
                f'padding:3px 0;border-bottom:1px solid {OB["border"]}22;" title="{det}">'
                f'<span style="font-family:Roboto Mono,monospace;font-size:8.5px;'
                f'color:{OB["text_label"]};overflow:hidden;white-space:nowrap;'
                f'text-overflow:ellipsis;max-width:140px;">{short}</span>'
                f'<span style="display:flex;align-items:center;gap:2px;">'
                f'{badge(sig)}{delta_html}{streak_html}{stale_html}</span>'
                f'</div>'
            )

        with cols[grid_idx % 4]:
            st.markdown(_html(f"""
<div style="position:relative;background:{OB['bg_panel']};border:1px solid {bc}38;
            border-left:3px solid {bc};padding:10px 12px 8px;margin-bottom:10px;">
  {cors}
  <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:7px;">
    <span style="font-family:Roboto Mono,monospace;font-size:9px;font-weight:700;
                 color:{OB['text']};letter-spacing:.14em;">{cat}</span>
    <div style="display:flex;align-items:center;gap:5px;">{dot(w,8)}&nbsp;{badge(w)}</div>
  </div>
  {rows}
</div>"""), unsafe_allow_html=True)
        grid_idx += 1

    # ── CURIOSITIES expander — display-only, excluded from composite score ─────
    cur_metrics = CATEGORIES.get(_CURIOSITIES_CAT, [])
    if cur_metrics:
        cur_sigs = [get_signal(m, lookup) for m in cur_metrics]
        with st.expander("▶  CURIOSITIES — INFORMATIONAL ONLY (excluded from stress score)", expanded=False):
            cur_rows = ""
            for m, sig in zip(cur_metrics, cur_sigs):
                short  = (m[:28] + "…") if len(m) > 28 else m
                det    = details_lookup.get(m, "")
                cur_rows += (
                    f'<div style="display:flex;justify-content:space-between;align-items:center;'
                    f'padding:3px 0;border-bottom:1px solid {OB["border"]}22;opacity:0.80;"'
                    f' title="{det}">'
                    f'<span style="font-family:Roboto Mono,monospace;font-size:8.5px;font-style:italic;'
                    f'color:{OB["text_dim"]};overflow:hidden;white-space:nowrap;'
                    f'text-overflow:ellipsis;max-width:200px;">{short}</span>'
                    f'<span style="display:flex;align-items:center;gap:3px;">'
                    f'{badge(sig)}'
                    f'<span style="font-family:Roboto Mono,monospace;font-size:6.5px;'
                    f'color:{OB["text_dim"]};letter-spacing:.08em;opacity:0.7;">ctx</span>'
                    f'</span>'
                    f'</div>'
                )
            st.markdown(_html(f"""
<div style="background:{OB['bg_panel']};border:1px solid {OB['border']}55;
            border-left:3px solid {OB['na']};padding:10px 12px 8px;">
  {cur_rows}
</div>"""), unsafe_allow_html=True)


