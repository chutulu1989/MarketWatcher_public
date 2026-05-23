"""SITREP panel: render_analysis, confidence, calibration."""
import os
import sqlite3
import datetime as dt
from datetime import date, datetime

import pandas as pd
import streamlit as st

from dashboard._constants import (
    OB, SIG_COLOR, SIG_BG, SIG_RANK, CATEGORIES, SCORE_THRESHOLDS,
)
from dashboard._html import _html, badge, dot, corners, section_label, get_signal, worst
from dashboard._analytics import _detect_patterns

_APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DB_PATH  = os.path.join(_APP_ROOT, "marketwatcher.db")

try:
    from scorers import score_joint_conditions as _score_joint_conditions
except Exception:
    def _score_joint_conditions(lookup):  # type: ignore[misc]
        return []

# ── Analysis (SITREP) ─────────────────────────────────────────────────────────
def render_analysis(latest_df, counts, deltas: dict | None = None, weighted_score=None) -> None:
    deltas = deltas or {}
    lookup  = dict(zip(latest_df["Metric"], latest_df["Signal"]))
    details = dict(zip(latest_df["Metric"], latest_df["Details"]))

    red_metrics   = [m for m, s in lookup.items() if s == "RED"]
    amber_metrics = [m for m, s in lookup.items() if s == "AMBER"]

    cat_worst = {cat: worst([get_signal(m, lookup) for m in metrics])
                 for cat, metrics in CATEGORIES.items()}

    red_cats   = [c for c, s in cat_worst.items() if s == "RED"]
    amber_cats = [c for c, s in cat_worst.items() if s == "AMBER"]
    green_cats = [c for c, s in cat_worst.items() if s == "GREEN"]

    red_n   = counts.get("RED",   0)
    amber_n = counts.get("AMBER", 0)
    total   = red_n + amber_n + counts.get("GREEN", 0)
    score   = weighted_score if weighted_score is not None else int((red_n * 100 + amber_n * 45) / max(total, 1))

    threat_lvl, threat_col = next(
        (lbl, OB[col]) for thr, lbl, col in SCORE_THRESHOLDS if score >= thr
    )

    patterns = _detect_patterns(lookup, red_metrics, amber_metrics)
    composites = _score_joint_conditions(lookup)

    # ── Render ────────────────────────────────────────────────────────────────
    st.markdown(section_label("SITREP — SITUATION REPORT"), unsafe_allow_html=True)

    # Threat level banner
    cors       = corners(threat_col)
    _cal_html  = _outcome_calibration_html(score)
    st.markdown(_html(f"""
<div style="position:relative;background:{OB['bg_panel']};border:1px solid {threat_col}50;
            border-left:4px solid {threat_col};padding:12px 20px;margin-bottom:12px;">
  {cors}
  <div style="font-family:Roboto Mono,monospace;font-size:8px;color:{OB['text_dim']};
              letter-spacing:.2em;margin-bottom:6px;">COMPOSITE THREAT LEVEL</div>
  <div style="font-family:Roboto Mono,monospace;font-size:22px;font-weight:700;
              color:{threat_col};letter-spacing:.08em;text-shadow:0 0 14px {threat_col}60;">
    {dot(("RED" if score>=55 else "AMBER" if score>=10 else "GREEN"), 14)}&nbsp;&nbsp;{threat_lvl}
  </div>
  <div style="font-family:Roboto Mono,monospace;font-size:9px;color:{OB['text_dim']};margin-top:6px;">
    STRESS INDEX {score}/100 &nbsp;|&nbsp; {red_n} CRITICAL &nbsp;|&nbsp; {amber_n} CAUTION &nbsp;|&nbsp; {len(red_cats)} SECTORS IN ALERT
  </div>
  {_cal_html}
</div>"""), unsafe_allow_html=True)

    # Composite joint-condition signals
    if composites:
        st.markdown(section_label("COMPOSITE SIGNALS"), unsafe_allow_html=True)
        for cs in composites:
            cs_col = OB["red"] if cs.level == "RED" else OB["amber"]
            cs_bg  = OB["red_bg"] if cs.level == "RED" else OB["amber_bg"]
            cs_cors = corners(cs_col)
            # Extract pattern name (everything before the first colon)
            _parts = cs.detail.split(":", 1)
            _cs_name  = _parts[0].strip()
            _cs_body  = _parts[1].strip() if len(_parts) > 1 else cs.detail
            st.markdown(_html(f"""
<div style="position:relative;background:{cs_bg};border:1px solid {cs_col}40;
            border-left:3px solid {cs_col};padding:9px 14px;margin-bottom:7px;">
  {cs_cors}
  <div style="font-family:Roboto Mono,monospace;font-size:9px;font-weight:700;
              color:{cs_col};letter-spacing:.15em;margin-bottom:4px;">
    {dot(cs.level, 8)}&nbsp;&nbsp;{_cs_name}
  </div>
  <div style="font-family:Roboto Mono,monospace;font-size:10.5px;color:{OB['text_label']};
              line-height:1.5;">{_cs_body}</div>
</div>"""), unsafe_allow_html=True)

    # Pattern alerts
    if patterns:
        st.markdown(section_label("IDENTIFIED PATTERNS"), unsafe_allow_html=True)
        for pname, pcol, pdesc in patterns:
            pcors = corners(pcol)
            st.markdown(_html(f"""
<div style="position:relative;background:{OB['bg_panel']};border:1px solid {pcol}40;
            border-left:3px solid {pcol};padding:10px 14px;margin-bottom:8px;">
  {pcors}
  <div style="font-family:Roboto Mono,monospace;font-size:9.5px;font-weight:700;
              color:{pcol};letter-spacing:.12em;margin-bottom:5px;">▶ {pname}</div>
  <div style="font-family:Roboto Mono,monospace;font-size:10.5px;color:{OB['text_label']};
              line-height:1.55;">{pdesc}</div>
</div>"""), unsafe_allow_html=True)

    # Sector threat matrix
    st.markdown(section_label("SECTOR THREAT MATRIX"), unsafe_allow_html=True)
    rows_html = ""
    for cat, sig in sorted(cat_worst.items(), key=lambda x: -SIG_RANK.get(x[1], 0)):
        c   = SIG_COLOR.get(sig, OB["na"])
        bg  = f"{SIG_BG.get(sig, OB['na_bg'])}44"
        mets = CATEGORIES[cat]
        red_c   = sum(1 for m in mets if get_signal(m, lookup) == "RED")
        amb_c   = sum(1 for m in mets if get_signal(m, lookup) == "AMBER")
        sub_str = ""
        if red_c:  sub_str += f'<span style="color:{OB["red"]};">{red_c}R</span> '
        if amb_c:  sub_str += f'<span style="color:{OB["amber"]};">{amb_c}A</span>'
        rows_html += (
            f'<tr style="background:{bg};border-bottom:1px solid {OB["border"]}22;">'
            f'<td style="padding:5px 12px;font-family:Roboto Mono,monospace;font-size:10px;'
            f'color:{OB["text"]};letter-spacing:.08em;white-space:nowrap;">{cat}</td>'
            f'<td style="padding:5px 8px;">{dot(sig,9)}</td>'
            f'<td style="padding:5px 8px;">{badge(sig, small=False)}</td>'
            f'<td style="padding:5px 12px;font-family:Roboto Mono,monospace;font-size:10px;'
            f'color:{OB["text_dim"]};">{sub_str if sub_str else "—"}</td>'
            f'</tr>'
        )
    th = (f'style="padding:5px 12px;font-family:Roboto Mono,monospace;font-size:8px;'
          f'color:{OB["text_dim"]};letter-spacing:.16em;background:{OB["bg_surface"]};'
          f'border-bottom:1px solid {OB["border"]};text-align:left;"')
    st.markdown(_html(f"""
<div style="background:{OB['bg_panel']};border:1px solid {OB['border']};overflow:auto;">
  <table style="width:100%;border-collapse:collapse;">
    <thead><tr>
      <th {th}>SECTOR</th><th {th}></th><th {th}>SIGNAL</th><th {th}>ALERTS</th>
    </tr></thead>
    <tbody>{rows_html}</tbody>
  </table>
</div>"""), unsafe_allow_html=True)

    # Critical alerts
    if red_metrics:
        st.markdown(section_label(f"CRITICAL ALERTS — {len(red_metrics)} ACTIVE"), unsafe_allow_html=True)
        for m in red_metrics:
            det  = details.get(m, "")
            rc   = corners(OB["red"])
            dtag = ""
            if deltas.get(m) == "↑":
                dtag = (f'<span style="font-family:Roboto Mono,monospace;font-size:8px;'
                        f'font-weight:700;color:{OB["amber"]};letter-spacing:.1em;'
                        f'margin-left:8px;border:1px solid {OB["amber"]}60;'
                        f'padding:1px 5px;">⚠ DETERIORATING</span>')
            st.markdown(_html(f"""
<div style="position:relative;background:{OB['red_bg']};border:1px solid {OB['red']}40;
            border-left:3px solid {OB['red']};padding:8px 14px;margin-bottom:6px;">
  {rc}
  <div style="display:flex;align-items:center;gap:6px;">
    <span style="font-family:Roboto Mono,monospace;font-size:10px;font-weight:700;
                 color:{OB['red']};letter-spacing:.1em;">{m}</span>{dtag}
  </div>
  <div style="font-family:Roboto Mono,monospace;font-size:10.5px;color:{OB['text_label']};
              margin-top:3px;">{det}</div>
</div>"""), unsafe_allow_html=True)

    # Caution flags
    if amber_metrics:
        st.markdown(section_label(f"CAUTION FLAGS — {len(amber_metrics)} ACTIVE"), unsafe_allow_html=True)
        for m in amber_metrics:
            det = details.get(m, "")
            ac = corners(OB["amber"])
            st.markdown(_html(f"""
<div style="position:relative;background:{OB['amber_bg']};border:1px solid {OB['amber']}35;
            border-left:3px solid {OB['amber']};padding:7px 14px;margin-bottom:5px;">
  {ac}
  <div style="font-family:Roboto Mono,monospace;font-size:10px;font-weight:700;
              color:{OB['amber']};letter-spacing:.1em;">{m}</div>
  <div style="font-family:Roboto Mono,monospace;font-size:10px;color:{OB['text_label']};
              margin-top:3px;">{det}</div>
</div>"""), unsafe_allow_html=True)

    # ── Confidence rating ─────────────────────────────────────────────────────
    conf_level, conf_col, conf_notes = _compute_sitrep_confidence()
    st.markdown(section_label("SITREP CONFIDENCE"), unsafe_allow_html=True)
    conf_desc = {"HIGH": "All primary sources reporting. Signal fidelity: high.",
                 "MEDIUM": "Some sources degraded. Cross-check key signals manually.",
                 "LOW": "Multiple collection failures. Signals may be stale or missing."}
    _amber = OB["amber"]
    _notes_html = "".join(
        f'<div style="font-family:Roboto Mono,monospace;font-size:9px;color:{_amber};margin-top:3px;">⚠ {n}</div>'
        for n in conf_notes
    )
    st.markdown(_html(f"""
<div style="background:{OB['bg_panel']};border:1px solid {conf_col}50;
            border-left:4px solid {conf_col};padding:10px 16px;margin-bottom:8px;">
  <span style="font-family:Roboto Mono,monospace;font-size:13px;font-weight:700;
               color:{conf_col};letter-spacing:.1em;">{conf_level}</span>
  <span style="font-family:Roboto Mono,monospace;font-size:10px;color:{OB['text_dim']};
               margin-left:12px;">{conf_desc.get(conf_level,'')}</span>
  {_notes_html}
</div>"""), unsafe_allow_html=True)

    # ── SITREP text export ────────────────────────────────────────────────────
    st.markdown(section_label("EXPORT SITREP"), unsafe_allow_html=True)
    today_str = str(date.today())
    active_patterns_txt = "\n".join(
        f"  [{label}] {desc[:120]}" for label, _, desc in patterns
    ) if patterns else "  None detected."
    composites_txt = "\n".join(
        f"  [{cs.level}] {cs.detail[:120]}" for cs in composites
    ) if composites else "  None active."
    red_txt   = "\n".join(f"  RED   {m}: {details.get(m,'')[:80]}" for m in red_metrics)   or "  None"
    amber_txt = "\n".join(f"  AMBER {m}: {details.get(m,'')[:80]}" for m in amber_metrics) or "  None"
    cat_summary = "\n".join(
        f"  {cat:<26} {cat_worst.get(cat,'N/A')}"
        for cat in CATEGORIES
    )
    sitrep_text = f"""MARKETWATCHER SITREP — {today_str}
{'='*60}
THREAT LEVEL : {threat_lvl}
STRESS SCORE : {score}/100
RED SIGNALS  : {red_n}
AMBER SIGNALS: {amber_n}

COMPOSITE SIGNALS:
{composites_txt}

ACTIVE PATTERNS:
{active_patterns_txt}

CATEGORY STATUS:
{cat_summary}

CRITICAL ALERTS:
{red_txt}

CAUTION FLAGS:
{amber_txt}

CONFIDENCE: {conf_level}
{'='*60}
Generated by MarketWatcher | {today_str}
"""
    st.text_area("Copy SITREP text below:", value=sitrep_text, height=260, key="sitrep_export")


def _load_outcome_history() -> "pd.DataFrame":
    """Return tagged signal_outcomes rows for calibration display."""
    try:
        if not os.path.exists(_DB_PATH):
            return pd.DataFrame()
        con = sqlite3.connect(_DB_PATH)
        df = pd.read_sql_query(
            "SELECT run_date, composite_score, n_red, n_amber, spy_5d_return "
            "FROM signal_outcomes WHERE outcome_tagged=1 ORDER BY run_date",
            con,
        )
        con.close()
        return df
    except Exception:
        return pd.DataFrame()


def _outcome_calibration_html(score: int) -> str:
    """Return an HTML fragment with historical SPY-5d stats for the current score tier."""
    def _tier(s: int) -> str:
        if s >= 55: return "CRITICAL"
        if s >= 30: return "ELEVATED"
        if s >= 10: return "MODERATE"
        return "NOMINAL"

    df = _load_outcome_history()
    if df.empty or "spy_5d_return" not in df.columns:
        return ""

    df["tier"] = df["composite_score"].apply(_tier)
    cur_tier   = _tier(score)
    tier_df    = df[df["tier"] == cur_tier].dropna(subset=["spy_5d_return"])
    n = len(tier_df)
    if n < 3:
        return ""

    avg_ret  = tier_df["spy_5d_return"].mean()
    neg_pct  = int((tier_df["spy_5d_return"] < 0).mean() * 100)
    ret_col  = OB["red"] if avg_ret < -1 else OB["amber"] if avg_ret < 0 else OB["green"]
    return (
        f'<div style="font-family:Roboto Mono,monospace;font-size:8px;color:{OB["text_dim"]};'
        f'margin-top:7px;padding-top:6px;border-top:1px solid {OB["border"]}40;">'
        f'HISTORICAL PRECEDENT &mdash; {cur_tier} tier &nbsp;(n={n}):&nbsp;'
        f'avg SPY 5d <span style="color:{ret_col};font-weight:700;">{avg_ret:+.1f}%</span>'
        f'&nbsp;|&nbsp;{neg_pct}% negative</div>'
    )


def _compute_sitrep_confidence() -> tuple[str, str, list[str]]:
    """Return (level, color, notes) based on source_reliability uptime in DB."""
    notes: list[str] = []
    try:
        if not os.path.exists(_DB_PATH):
            return "MEDIUM", OB["amber"], ["Database not found — uptime unknown"]
        con = sqlite3.connect(_DB_PATH)
        rows = con.execute(
            "SELECT source, fetch_ok, fetch_fail FROM source_reliability"
        ).fetchall()
        err_24h = con.execute(
            "SELECT COUNT(DISTINCT source) FROM fetch_errors "
            "WHERE created_at >= datetime('now','-1 day')"
        ).fetchone()[0]
        con.close()
        if not rows:
            return "MEDIUM", OB["amber"], ["No source reliability data yet"]
        low_uptime = []
        for r in rows:
            total = (r[1] or 0) + (r[2] or 0)
            if total > 0 and (r[1] or 0) / total < 0.70:
                low_uptime.append(r[0])
        if err_24h > 3:
            notes.append(f"{err_24h} sources unreachable in last 24h — see Collection Health tab")
        if low_uptime:
            sample = ", ".join(low_uptime[:3])
            notes.append(f"Sources below 70% uptime: {sample}{'…' if len(low_uptime) > 3 else ''}")
        if err_24h > 3 or len(low_uptime) > 3:
            return "LOW", OB["red"], notes
        if notes:
            return "MEDIUM", OB["amber"], notes
        return "HIGH", OB["green"], []
    except Exception as e:
        return "MEDIUM", OB["amber"], [f"Confidence check failed: {e}"]


