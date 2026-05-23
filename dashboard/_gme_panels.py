"""SEC EDGAR filings viewer and full metrics table."""
import os
import sqlite3

import pandas as pd
import streamlit as st

from dashboard._constants import OB, SIG_RANK, SIG_BG
from dashboard._html import _html, section_label, badge, corners
from dashboard._data import _load_sec_entities

_APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DB_PATH  = os.path.join(_APP_ROOT, "marketwatcher.db")

# ── SEC Filings registry ──────────────────────────────────────────────────────
def render_sec_filings() -> None:
    st.markdown(section_label("SEC EDGAR — ENTITY FILING REGISTRY"), unsafe_allow_html=True)
    st.markdown(_html(f"""
<div style="font-family:Roboto Mono,monospace;font-size:9px;color:{OB['text_dim']};
            letter-spacing:.1em;margin-bottom:14px;">
  EDGAR DATABASE ACCESS &nbsp;|&nbsp; REAL-TIME FILING MONITOR &nbsp;|&nbsp;
  LINKS OPEN SEC.GOV DIRECTLY
</div>"""), unsafe_allow_html=True)

    for ent in _load_sec_entities():
        cc = OB["accent"]
        cors_e = corners(cc)
        links_html = ""
        for label, url in ent["links"]:
            links_html += (
                f'<a href="{url}" target="_blank" style="'
                f'display:inline-block;margin-right:8px;margin-bottom:4px;'
                f'background:{OB["bg_surface"]};color:{OB["accent_hi"]};'
                f'border:1px solid {OB["border_hi"]};'
                f'padding:3px 10px;font-family:Roboto Mono,monospace;font-size:9.5px;'
                f'font-weight:700;letter-spacing:.08em;text-decoration:none;'
                f'transition:all .15s;"'
                f'onmouseover="this.style.background=\'{OB["border"]}\';this.style.borderColor=\'{OB["accent"]}\';"'
                f'onmouseout="this.style.background=\'{OB["bg_surface"]}\';this.style.borderColor=\'{OB["border_hi"]}\';"> '
                f'↗ {label}</a>'
            )
        st.markdown(_html(f"""
<div style="position:relative;background:{OB['bg_panel']};border:1px solid {OB['border']};
            border-left:3px solid {OB['accent']};padding:12px 16px;margin-bottom:10px;">
  {cors_e}
  <div style="display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:8px;">
    <div>
      <div style="font-family:Roboto Mono,monospace;font-size:8px;color:{OB['text_dim']};
                  letter-spacing:.18em;margin-bottom:3px;">{ent['callsign']}</div>
      <div style="font-family:Roboto Mono,monospace;font-size:14px;font-weight:700;
                  color:{OB['text']};letter-spacing:.04em;">{ent['name']}</div>
      <div style="font-family:Roboto Mono,monospace;font-size:9px;color:{OB['amber']};
                  letter-spacing:.1em;margin-top:2px;">{ent['role']}</div>
    </div>
    <div style="font-family:Roboto Mono,monospace;font-size:18px;font-weight:700;
                color:{OB['text_dim']};letter-spacing:.04em;">{ent['ticker']}</div>
  </div>
  <div style="font-family:Roboto Mono,monospace;font-size:9.5px;color:{OB['text_dim']};
              margin-bottom:10px;line-height:1.5;">{ent['note']}</div>
  <div>{links_html}</div>
</div>"""), unsafe_allow_html=True)

    # EDGAR live full-text search
    st.markdown(section_label("EDGAR FULL-TEXT SEARCH"), unsafe_allow_html=True)
    col_q, col_btn = st.columns([5, 1])
    with col_q:
        query = st.text_input(
            "EDGAR SEARCH", placeholder="e.g. 'going concern' or company name",
            label_visibility="collapsed", key="edgar_query",
        )
    with col_btn:
        search_clicked = st.button("↗ EDGAR", key="edgar_search_btn")
    if search_clicked and query.strip():
        safe_q = query.strip().replace(" ", "+")
        edgar_url = f"https://efts.sec.gov/LATEST/search-index?q=%22{safe_q}%22"
        st.markdown(
            f'<a href="{edgar_url}" target="_blank" style="font-family:Roboto Mono,monospace;'
            f'font-size:10px;color:{OB["phosphor"]};">↗ Open EDGAR: {query.strip()}</a>',
            unsafe_allow_html=True,
        )
    # Quick-launch stress term buttons
    stress_terms = [
        ("going concern", "going+concern"),
        ("covenant breach", "covenant+breach"),
        ("liquidity risk", "liquidity+risk"),
        ("bank run", "bank+run"),
        ("margin call", "margin+call"),
        ("short squeeze", "short+squeeze"),
    ]
    quick_links_html = "".join(
        f'<a href="https://efts.sec.gov/LATEST/search-index?q=%22{q}%22" target="_blank" '
        f'style="background:{OB["bg_surface"]};color:{OB["amber"]};border:1px solid {OB["border_hi"]};'
        f'padding:3px 10px;font-family:Roboto Mono,monospace;font-size:9.5px;font-weight:700;'
        f'letter-spacing:.06em;text-decoration:none;white-space:nowrap;">↗ {label}</a>'
        for label, q in stress_terms
    )
    st.markdown(_html(f"""
<div style="background:{OB['bg_panel']};border:1px solid {OB['border']};padding:10px 16px;margin-top:4px;">
  <div style="font-family:Roboto Mono,monospace;font-size:9px;color:{OB['text_dim']};
              letter-spacing:.12em;margin-bottom:8px;">STRESS TERM QUICK LAUNCH</div>
  <div style="display:flex;flex-wrap:wrap;gap:6px;">{quick_links_html}</div>
</div>"""), unsafe_allow_html=True)

    # Entity quick-links
    st.markdown(_html(f"""
<div style="background:{OB['bg_panel']};border:1px solid {OB['border']};padding:10px 16px;margin-top:4px;">
  <div style="font-family:Roboto Mono,monospace;font-size:9px;color:{OB['text_dim']};
              letter-spacing:.12em;margin-bottom:8px;">ENTITY QUICK LINKS — EFTS.SEC.GOV</div>
  <div style="display:flex;flex-wrap:wrap;gap:6px;">
    {"".join(
        f'<a href="https://efts.sec.gov/LATEST/search-index?q=%22{q}%22" target="_blank" '
        f'style="background:{OB["bg_surface"]};color:{OB["phosphor"]};border:1px solid {OB["border_hi"]};'
        f'padding:3px 10px;font-family:Roboto Mono,monospace;font-size:9.5px;font-weight:700;'
        f'letter-spacing:.06em;text-decoration:none;">↗ {label}</a>'
        for label, q in [
            ("Berkshire", "Berkshire+Hathaway"),
            ("BlackRock", "BlackRock"),
            ("Vanguard", "Vanguard+Group"),
            ("Citadel", "Citadel+Advisors"),
            ("Pershing Sq.", "Pershing+Square"),
            ("Icahn", "Icahn"),
        ]
    )}
  </div>
</div>"""), unsafe_allow_html=True)


# ── Full table ────────────────────────────────────────────────────────────────
def render_table(latest_df) -> None:
    date_str = str(latest_df["Date"].iloc[0]) if not latest_df.empty else "—"
    st.markdown(section_label(f"ALL METRICS — {date_str}"), unsafe_allow_html=True)
    sorted_df = latest_df.sort_values("Signal", key=lambda x: x.map(lambda s: -SIG_RANK.get(s, 0)))
    rows = ""
    for _, row in sorted_df.iterrows():
        sig = row["Signal"]
        bgc = f"{SIG_BG.get(sig, OB['na_bg'])}55"
        rows += (
            f'<tr style="background:{bgc};border-bottom:1px solid {OB["border"]}22;">'
            f'<td style="padding:5px 10px;font-family:Roboto Mono,monospace;font-size:10px;'
            f'color:{OB["text"]};white-space:nowrap;">{row["Metric"]}</td>'
            f'<td style="padding:5px 8px;text-align:center;">{badge(sig, small=False)}</td>'
            f'<td style="padding:5px 10px;font-family:Roboto Mono,monospace;font-size:10px;'
            f'color:{OB["text_label"]};max-width:520px;overflow:hidden;white-space:nowrap;'
            f'text-overflow:ellipsis;" title="{row["Details"]}">{row["Details"]}</td>'
            f'</tr>'
        )
    th = (f'style="padding:5px 10px;font-family:Roboto Mono,monospace;font-size:8px;'
          f'color:{OB["text_dim"]};letter-spacing:.16em;text-align:left;'
          f'background:{OB["bg_surface"]};border-bottom:1px solid {OB["border"]};"')
    st.markdown(_html(f"""
<div style="background:{OB['bg_panel']};border:1px solid {OB['border']};
            overflow:auto;max-height:460px;">
  <table style="width:100%;border-collapse:collapse;">
    <thead><tr>
      <th {th}>METRIC</th><th {th} style="text-align:center;">SIG</th><th {th}>DETAILS</th>
    </tr></thead>
    <tbody>{rows}</tbody>
  </table>
</div>"""), unsafe_allow_html=True)
