"""Gameshire War Room: warroom panel, DFV alert, bingo board renderer."""
import os
import json
import datetime as dt
from datetime import datetime

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from dotenv import load_dotenv
load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"))

from dashboard._constants import OB, SIG_COLOR, SIG_BG
from dashboard._html import _html, section_label
from dashboard._bingo import (
    BINGO_SQUARES, BINGO_GRID, _run_bingo_auto_checks,
    _load_bingo_triggers, _save_bingo_triggers,
)

_APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_GME_WARROOM_ENABLED = os.getenv("ENABLE_GME_WARROOM", "0").strip().lower() in ("1", "true", "yes")
_gwr = None  # type: ignore[assignment]
try:
    if _GME_WARROOM_ENABLED:
        from dashboard import gme_warroom as _gwr  # type: ignore[assignment]
        _GWR_AVAILABLE = True
    else:
        _GWR_AVAILABLE = False
except Exception:
    _GWR_AVAILABLE = False

# ── Gameshire War Room ────────────────────────────────────────────────────────
@st.cache_data(ttl=1800, show_spinner=False)
def _cached_run_warroom():
    if not _GWR_AVAILABLE or _gwr is None:
        return None
    return _gwr.run_warroom()


@st.cache_data(ttl=300, show_spinner=False)   # re-check every 5 min
def _cached_dfv_alert():
    if not _GWR_AVAILABLE or _gwr is None:
        return []
    return _gwr.get_dfv_new_posts(hours=48)


def render_dfv_alert() -> None:
    """
    Show a persistent top-of-page alert banner when @TheRoaringKitty has
    posted within the last 48 hours. Also fires a st.toast on each page load.
    """
    posts = _cached_dfv_alert()
    if not posts:
        return

    n      = len(posts)
    latest = posts[0]
    text   = latest["text"][:160] + ("…" if len(latest["text"]) > 160 else "")
    vader  = latest.get("vader")
    sentiment = (
        f'<span style="color:{OB["green"]};">BULLISH {vader:+.2f}</span>'   if vader is not None and vader >  0.2 else
        f'<span style="color:{OB["red"]};">BEARISH {vader:+.2f}</span>'    if vader is not None and vader < -0.2 else
        f'<span style="color:{OB["text_dim"]};">NEUTRAL</span>'
    )

    st.markdown(_html(f"""
<div class="dfv-alert">
  <div style="display:flex;align-items:center;gap:12px;margin-bottom:6px;">
    <span style="font-size:18px;">🎮</span>
    <span style="font-size:13px;font-weight:700;color:#c084fc;letter-spacing:.15em;">
      ROARINGKITTY ALERT
    </span>
    <span style="font-size:10px;color:{OB['text_dim']};letter-spacing:.1em;">
      {n} POST{'S' if n > 1 else ''} IN LAST 48H
    </span>
    <span style="font-size:10px;letter-spacing:.08em;">{sentiment}</span>
  </div>
  <div style="font-size:11px;color:{OB['text']};letter-spacing:.04em;
              border-left:3px solid #9333ea;padding-left:10px;
              white-space:pre-wrap;word-break:break-word;">
    {text if text.strip() else '[media / image post — no text]'}
  </div>
  <div style="font-size:9px;color:{OB['text_dim']};margin-top:6px;letter-spacing:.08em;">
    POSTED: {latest['posted_at']}
  </div>
</div>"""), unsafe_allow_html=True)

    # Toast fires once per page load — grabs attention immediately
    st.toast(
        f"🎮 RoaringKitty posted {n}x in 48h — check War Room",
        icon="🚨",
    )


def _wr_signal_row(metric: str, sig) -> str:
    """Render one signal row in the war room panels."""
    lvl    = getattr(sig, "level",  "N/A")
    detail = getattr(sig, "detail", "")
    col    = SIG_COLOR.get(lvl, OB["na"])
    bg     = SIG_BG.get(lvl,   OB["na_bg"])
    badge  = (f'<span style="background:{bg};color:{col};'
              f'font-size:9px;padding:1px 5px;border-radius:2px;'
              f'letter-spacing:.1em;font-weight:700;">{lvl}</span>')
    return (
        f'<div style="display:flex;align-items:baseline;gap:8px;'
        f'padding:3px 0;border-bottom:1px solid {OB["border"]};">'
        f'  <span style="font-size:10px;color:{OB["text_label"]};'
        f'  min-width:200px;letter-spacing:.05em;">{metric}</span>'
        f'  {badge}'
        f'  <span style="font-size:10px;color:{OB["text_dim"]};'
        f'  letter-spacing:.04em;">{detail}</span>'
        f'</div>'
    )


def _wr_category_panel(title: str, score: int, signals: dict) -> None:
    """Render one War Room category: score bar + signal rows."""
    score_color = OB["green"] if score < 25 else (OB["amber"] if score < 50 else OB["red"])
    st.markdown(_html(f"""
<div style="background:{OB['bg_panel']};border:1px solid {OB['border']};
            border-radius:4px;padding:12px 16px;margin-bottom:10px;">
  <div style="display:flex;justify-content:space-between;align-items:center;
              margin-bottom:8px;">
    <span style="font-family:Roboto Mono,monospace;font-size:11px;font-weight:700;
                 color:{OB['accent_hi']};letter-spacing:.15em;">{title}</span>
    <span style="font-family:Roboto Mono,monospace;font-size:18px;font-weight:700;
                 color:{score_color};">{score}<span style="font-size:10px;
                 color:{OB['text_dim']};">/100</span></span>
  </div>
  <div style="background:{OB['border']};border-radius:2px;height:4px;
              margin-bottom:10px;">
    <div style="background:{score_color};width:{score}%;height:4px;
                border-radius:2px;"></div>
  </div>
  {''.join(_wr_signal_row(m, s) for m, s in signals.items())}
</div>"""), unsafe_allow_html=True)


def _render_bingo_subtab() -> None:
    st.info("Bingo card data unavailable — War Room fetch failed or module missing.")


def render_gameshire_warroom() -> None:
    """
    Full Gameshire / GME War Room tab with 8 sub-tabs:
    M&A · Plumbing · Options · Technical · Social · Macro · Perfect Storm · Bingo
    """
    st.markdown(_html(f"""
<div style="font-family:Roboto Mono,monospace;color:{OB['accent_hi']};
            font-size:20px;font-weight:700;letter-spacing:3px;
            padding-bottom:8px;">
  GAMESHIRE WAR ROOM
</div>
<div style="font-family:Roboto Mono,monospace;color:{OB['text_dim']};
            font-size:9px;letter-spacing:.15em;margin-bottom:12px;">
  GAMESTOP THESIS MONITORING — MULTI-SIGNAL COMPOSITE ENGINE
</div>"""), unsafe_allow_html=True)

    if not _GWR_AVAILABLE:
        if not _GME_WARROOM_ENABLED:
            st.info("Gameshire War Room is disabled. Set `ENABLE_GME_WARROOM=1` in `.env` to enable.")
        else:
            st.warning("gme_warroom module not available — check import error above.")
        _render_bingo_subtab()
        return

    col_refresh, col_spacer = st.columns([1, 8])
    with col_refresh:
        if st.button("↺ Refresh", key="wr_refresh", help="Clear cache and re-fetch all War Room data"):
            _cached_run_warroom.clear()
            st.rerun()

    with st.spinner("Fetching War Room data…"):
        wr = _cached_run_warroom()

    if wr is None:
        st.error("War Room data fetch failed.")
        _render_bingo_subtab()
        return

    storm = wr["storm"]
    as_of = wr.get("as_of", "")

    # Perfect Storm banner at top
    s_color = storm["color"]
    s_idx   = storm["index"]
    s_zone  = storm["zone"]
    st.markdown(_html(f"""
<div style="background:{OB['bg_panel']};border:2px solid {s_color};
            border-radius:6px;padding:14px 20px;margin-bottom:14px;
            display:flex;align-items:center;gap:24px;">
  <div>
    <div style="font-family:Roboto Mono,monospace;font-size:9px;
                color:{OB['text_dim']};letter-spacing:.15em;margin-bottom:2px;">
      PERFECT STORM INDEX
    </div>
    <div style="font-family:Roboto Mono,monospace;font-size:42px;
                font-weight:700;color:{s_color};line-height:1;">{s_idx}</div>
    <div style="font-family:Roboto Mono,monospace;font-size:13px;
                font-weight:700;color:{s_color};letter-spacing:.2em;">{s_zone}</div>
  </div>
  <div style="flex:1;">
    {''.join(
        f'<div style="display:flex;align-items:center;gap:8px;margin-bottom:4px;">'
        f'  <span style="font-family:Roboto Mono,monospace;font-size:9px;'
        f'  color:{OB["text_dim"]};width:130px;letter-spacing:.08em;">{k}</span>'
        f'  <div style="flex:1;background:{OB["border"]};height:6px;border-radius:2px;">'
        f'    <div style="background:{OB["amber"] if v >= 25 else OB["green"]};'
        f'    width:{v}%;height:6px;border-radius:2px;"></div></div>'
        f'  <span style="font-family:Roboto Mono,monospace;font-size:9px;'
        f'  color:{OB["text_label"]};width:30px;">{v}</span>'
        f'</div>'
        for k, v in storm["component_scores"].items()
    )}
  </div>
  <div style="font-family:Roboto Mono,monospace;font-size:9px;
              color:{OB['text_dim']};letter-spacing:.08em;align-self:flex-end;">
    AS OF {as_of}
  </div>
</div>"""), unsafe_allow_html=True)

    # Sub-tabs
    wt1, wt2, wt3, wt4, wt5, wt6, wt7 = st.tabs([
        "  M&A / NAV  ",
        "  PLUMBING  ",
        "  OPTIONS  ",
        "  TECHNICAL  ",
        "  SOCIAL  ",
        "  MACRO  ",
        "  BINGO  ",
    ])

    with wt1:
        _wr_category_panel("M&A / NAV TRACKER",
                           wr["ma"]["score"], wr["ma"]["signals"])
        st.markdown(_html(f"""
<div style="font-family:Roboto Mono,monospace;font-size:9px;color:{OB['text_dim']};
            letter-spacing:.08em;margin-top:6px;">
  SC 13D = activist accumulation signal. NAV = (cash + BTC treasury) / shares.
  eBay cross-filing watch — potential M&amp;A proxy.
</div>"""), unsafe_allow_html=True)

    with wt2:
        _wr_category_panel("MARKET PLUMBING",
                           wr["plumbing"]["score"], wr["plumbing"]["signals"])
        ftd_hist = wr["plumbing"].get("ftd_hist")
        if ftd_hist is not None and not ftd_hist.empty and "quantity" in ftd_hist.columns:
            st.markdown(section_label("GME FTD 90-DAY HISTORY"), unsafe_allow_html=True)
            fig = go.Figure(go.Bar(
                x=ftd_hist["settle_date"],
                y=ftd_hist["quantity"],
                marker_color=OB["accent"],
                name="FTD qty",
            ))
            fig.update_layout(
                height=160, margin=dict(l=0, r=0, t=0, b=0),
                paper_bgcolor=OB["bg_panel"], plot_bgcolor=OB["bg_panel"],
                font=dict(family="Roboto Mono", size=9, color=OB["text_dim"]),
                xaxis=dict(gridcolor=OB["border"], showgrid=False),
                yaxis=dict(gridcolor=OB["border"]),
            )
            st.plotly_chart(fig, use_container_width=True)

    with wt3:
        _wr_category_panel("OPTIONS PRESSURE",
                           wr["options"]["score"], wr["options"]["signals"])
        chains = wr["options"].get("chains", [])
        spot   = wr["options"].get("spot")
        if chains and spot:
            exp_str, _, calls, puts = chains[0]
            st.markdown(section_label(f"OPTIONS OI — NEAREST EXPIRY ({exp_str})"),
                        unsafe_allow_html=True)
            call_oi = calls[["strike", "openInterest"]].copy().rename(
                columns={"openInterest": "Call OI"})
            put_oi  = puts[["strike",  "openInterest"]].copy().rename(
                columns={"openInterest": "Put OI"})
            merged  = call_oi.merge(put_oi, on="strike", how="outer").fillna(0)
            merged  = merged[(merged["strike"] > spot * 0.7) &
                             (merged["strike"] < spot * 1.5)]
            if not merged.empty:
                fig = go.Figure()
                fig.add_trace(go.Bar(x=merged["strike"], y=merged["Call OI"],
                                     name="Calls", marker_color=OB["green"]))
                fig.add_trace(go.Bar(x=merged["strike"], y=-merged["Put OI"],
                                     name="Puts",  marker_color=OB["red"]))
                fig.add_vline(x=spot, line_dash="dot",
                              line_color=OB["accent_hi"], line_width=1)
                fig.update_layout(
                    height=200, barmode="overlay",
                    margin=dict(l=0, r=0, t=0, b=0),
                    paper_bgcolor=OB["bg_panel"], plot_bgcolor=OB["bg_panel"],
                    font=dict(family="Roboto Mono", size=9, color=OB["text_dim"]),
                    legend=dict(bgcolor="rgba(0,0,0,0)", font=dict(size=9)),
                    xaxis=dict(gridcolor=OB["border"]),
                    yaxis=dict(gridcolor=OB["border"]),
                )
                st.plotly_chart(fig, use_container_width=True)

    with wt4:
        _wr_category_panel("TECHNICAL STRUCTURE",
                           wr["technical"]["score"], wr["technical"]["signals"])
        df_tech = wr["technical"].get("df")
        if df_tech is not None and not df_tech.empty:
            st.markdown(section_label("GME PRICE — 6 MONTHS"), unsafe_allow_html=True)
            close = df_tech["Close"].astype(float)
            ma20  = close.rolling(20).mean()
            ma50  = close.rolling(50).mean()
            fig   = go.Figure()
            fig.add_trace(go.Scatter(x=df_tech.index, y=close,
                                     name="Price", line=dict(color=OB["text"], width=1.5)))
            fig.add_trace(go.Scatter(x=df_tech.index, y=ma20,
                                     name="20MA",  line=dict(color=OB["amber"],  width=1, dash="dot")))
            fig.add_trace(go.Scatter(x=df_tech.index, y=ma50,
                                     name="50MA",  line=dict(color=OB["accent"], width=1, dash="dot")))
            fig.update_layout(
                height=200, margin=dict(l=0, r=0, t=0, b=0),
                paper_bgcolor=OB["bg_panel"], plot_bgcolor=OB["bg_panel"],
                font=dict(family="Roboto Mono", size=9, color=OB["text_dim"]),
                legend=dict(bgcolor="rgba(0,0,0,0)", font=dict(size=9)),
                xaxis=dict(gridcolor=OB["border"], showgrid=False),
                yaxis=dict(gridcolor=OB["border"]),
            )
            st.plotly_chart(fig, use_container_width=True)

    with wt5:
        _wr_category_panel("SOCIAL SENTIMENT",
                           wr["social"]["score"], wr["social"]["signals"])
        hist = _gwr.db_load_history("social", "Superstonk subscribers", days=30) if _gwr is not None else pd.DataFrame()
        if not hist.empty and "value_num" in hist.columns:
            st.markdown(section_label("SUPERSTONK SUBSCRIBERS — 30D"), unsafe_allow_html=True)
            fig = go.Figure(go.Scatter(
                x=hist["snap_date"], y=hist["value_num"],
                fill="tozeroy", line=dict(color=OB["accent"], width=1.5),
            ))
            fig.update_layout(
                height=120, margin=dict(l=0, r=0, t=0, b=0),
                paper_bgcolor=OB["bg_panel"], plot_bgcolor=OB["bg_panel"],
                font=dict(family="Roboto Mono", size=9, color=OB["text_dim"]),
                xaxis=dict(gridcolor=OB["border"], showgrid=False),
                yaxis=dict(gridcolor=OB["border"]),
            )
            st.plotly_chart(fig, use_container_width=True)

    with wt6:
        _wr_category_panel("MACRO OVERLAY",
                           wr["macro"]["score"], wr["macro"]["signals"])
        st.markdown(_html(f"""
<div style="font-family:Roboto Mono,monospace;font-size:9px;color:{OB['text_dim']};
            letter-spacing:.08em;margin-top:6px;">
  Macro signals sourced from observations table (market_dashboard.py run).
  Run the data fetcher to refresh: <code>python market_dashboard.py</code>
</div>"""), unsafe_allow_html=True)

    with wt7:
        render_gameshire_bingo()


# ── Gameshire Bingo (standalone function — also called from warroom sub-tab) ─
_BINGO_CAT_COLOR = {
    "capital":        OB["accent"],
    "catalyst":       OB["green"],
    "macro":          OB["amber"],
    "meme":           "#c084fc",
    "transformation": "#f97316",
}
_BINGO_CAT_LABEL = {
    "capital":        "CAPITAL",
    "catalyst":       "CATALYST",
    "macro":          "MACRO",
    "meme":           "MEME",
    "transformation": "TRANSFORM",
}


def _bingo_render_catalyst_feed(
    triggered_squares: list,
    auto: dict,
    triggers_hist: dict,
) -> None:
    n_auto   = sum(1 for sq in triggered_squares if auto.get(sq[0], {}).get("triggered"))
    n_manual = len(triggered_squares) - n_auto
    if triggered_squares:
        st.markdown(
            f'<div style="font-family:Roboto Mono,monospace;color:{OB["accent"]};'
            f'font-size:11px;letter-spacing:2px;margin-bottom:8px;">'
            f'CATALYST TRACKER — {len(triggered_squares)} EVENT(S) CONFIRMED'
            f'<span style="color:{OB["text_dim"]};font-size:9px;margin-left:12px;">'
            f'{n_auto} auto-detected · {n_manual} manual</span></div>',
            unsafe_allow_html=True,
        )
        for sq_id, label, cat, note, auto_trackable in triggered_squares:
            is_auto    = auto.get(sq_id, {}).get("triggered", False)
            evidence   = auto[sq_id]["evidence"] if is_auto else "Manually confirmed"
            src        = auto[sq_id]["source"]   if is_auto else "manual"
            first_seen = triggers_hist.get(sq_id, {}).get("first_seen", "—")
            cat_color  = _BINGO_CAT_COLOR.get(cat, OB["text"])
            if is_auto:
                badge_html = (
                    f'<span style="background:{OB["green"]}22;color:{OB["green"]};'
                    f'border:1px solid {OB["green"]}55;font-size:8px;padding:1px 5px;'
                    f'border-radius:2px;letter-spacing:1px;margin-left:6px;">AUTO</span>'
                )
            else:
                badge_html = (
                    f'<span style="background:{OB["amber"]}22;color:{OB["amber"]};'
                    f'border:1px solid {OB["amber"]}55;font-size:8px;padding:1px 5px;'
                    f'border-radius:2px;letter-spacing:1px;margin-left:6px;">MANUAL</span>'
                )
            label_flat = label.replace("\n", " ")
            st.markdown(f"""
<div style="background:{OB['bg_surface']};border-left:3px solid {cat_color};
            padding:8px 12px;margin-bottom:6px;font-family:'Roboto Mono',monospace;
            border-radius:0 4px 4px 0;">
  <div style="display:flex;align-items:center;gap:4px;flex-wrap:wrap;">
    <span style="color:{OB['green']};font-weight:700;">✓</span>
    <span style="color:{OB['text']};font-size:11px;font-weight:600;">{label_flat}</span>
    {badge_html}
    <span style="color:{OB['text_dim']};font-size:9px;margin-left:auto;">first seen: {first_seen}</span>
  </div>
  <div style="color:{OB['text_dim']};font-size:10px;margin-top:4px;">{evidence}</div>
  <div style="color:{OB['text_dim']}88;font-size:9px;margin-top:2px;">src: {src}</div>
</div>""", unsafe_allow_html=True)
    else:
        st.markdown(f"""
<div style="background:{OB['bg_surface']};border:1px solid {OB['border']};
            padding:16px;font-family:'Roboto Mono',monospace;color:{OB['text_dim']};
            font-size:11px;text-align:center;margin-bottom:16px;">
  NO CATALYSTS CONFIRMED YET — AUTO-CHECKS RAN. WAITING FOR FIRST TRIGGER.
</div>""", unsafe_allow_html=True)


def _bingo_render_grid(
    auto: dict,
    checked: set,
    triggers_hist: dict,
    today_str: str,
) -> None:
    legend_html = (
        f'<div style="display:flex;gap:12px;flex-wrap:wrap;margin-bottom:14px;'
        f'font-family:Roboto Mono,monospace;font-size:10px;align-items:center;">'
    )
    for cat, color in _BINGO_CAT_COLOR.items():
        legend_html += (
            f'<span style="color:{color};border:1px solid {color};padding:2px 8px;'
            f'border-radius:3px;opacity:0.85;">{_BINGO_CAT_LABEL[cat]}</span>'
        )
    legend_html += (
        f'<span style="color:{OB["green"]};border:1px solid {OB["green"]}55;'
        f'padding:2px 8px;border-radius:3px;font-size:9px;">AUTO ✓</span>'
        f'<span style="color:{OB["amber"]};border:1px solid {OB["amber"]}55;'
        f'padding:2px 8px;border-radius:3px;font-size:9px;">MANUAL ✓</span>'
        f'</div>'
    )
    st.markdown(legend_html, unsafe_allow_html=True)

    for row_idx, row in enumerate(BINGO_GRID):
        cols = st.columns(5, gap="small")
        for col_idx, (sq_id, label, cat, note, auto_trackable) in enumerate(row):
            is_auto_triggered = auto.get(sq_id, {}).get("triggered", False)
            is_free           = sq_id == "FREE"
            is_manual_checked = sq_id in checked and not is_auto_triggered and not is_free
            cat_color         = _BINGO_CAT_COLOR.get(cat, OB["text"])

            if is_free:
                bg           = "rgba(192,132,252,0.15)"
                border       = "#c084fc"
                text_c       = "#c084fc"
                status_badge = f'<span style="font-size:8px;color:#c084fc;">✓ FREE</span>'
            elif is_auto_triggered:
                bg           = "rgba(0,201,125,0.12)"
                border       = OB["green"]
                text_c       = OB["green"]
                status_badge = (
                    f'<span style="background:{OB["green"]}22;color:{OB["green"]};'
                    f'border:1px solid {OB["green"]}55;font-size:8px;padding:1px 4px;'
                    f'border-radius:2px;">AUTO ✓</span>'
                )
            elif is_manual_checked:
                bg           = f"{OB['amber']}18"
                border       = OB["amber"]
                text_c       = OB["amber"]
                status_badge = (
                    f'<span style="background:{OB["amber"]}22;color:{OB["amber"]};'
                    f'border:1px solid {OB["amber"]}55;font-size:8px;padding:1px 4px;'
                    f'border-radius:2px;">MANUAL ✓</span>'
                )
            else:
                bg           = OB["bg_surface"]
                border       = OB["border"]
                text_c       = OB["text"]
                status_badge = ""

            with cols[col_idx]:
                label_html = label.replace("\n", "<br>")
                st.markdown(f"""
<div style="background:{bg};border:1px solid {border};border-radius:5px;
            padding:10px 8px 8px;min-height:90px;font-family:'Roboto Mono',monospace;">
  <div style="display:flex;justify-content:space-between;align-items:flex-start;
              margin-bottom:4px;">
    <div style="color:{cat_color};font-size:8px;letter-spacing:1px;opacity:0.8;">
      {_BINGO_CAT_LABEL.get(cat, '')}
    </div>
    <div>{status_badge}</div>
  </div>
  <div style="color:{text_c};font-size:10px;line-height:1.4;font-weight:600;">
    {label_html}
  </div>
</div>""", unsafe_allow_html=True)

                if is_free:
                    st.caption("auto-confirmed")
                elif not auto_trackable:
                    is_checked_now = sq_id in checked
                    btn_label = "✓ MARKED" if is_checked_now else "MARK"
                    btn_key   = f"bingo_{sq_id}_{row_idx}_{col_idx}"
                    if st.button(btn_label, key=btn_key, use_container_width=True):
                        if is_checked_now:
                            checked.discard(sq_id)
                        else:
                            checked.add(sq_id)
                            if sq_id not in triggers_hist:
                                triggers_hist[sq_id] = {
                                    "first_seen": today_str,
                                    "evidence":   "Manually confirmed",
                                    "source":     "manual",
                                }
                                _save_bingo_triggers(triggers_hist)
                        st.session_state["bingo_checked"] = checked
                        st.rerun()
                elif is_auto_triggered:
                    ev = auto[sq_id]["evidence"]
                    st.caption((ev[:58] + "…") if len(ev) > 58 else ev)
                else:
                    st.caption("auto: pending")


def _bingo_render_score_bar(checked: set) -> None:
    total_squares = 24
    n_checked = len(checked) - (1 if "FREE" in checked else 0)
    pct       = int(n_checked / total_squares * 100)
    bar_color = OB["green"] if pct >= 50 else OB["amber"] if pct >= 25 else OB["text_dim"]
    st.markdown(f"""
<div style="margin-top:20px;font-family:'Roboto Mono',monospace;">
  <div style="color:{OB['text_dim']};font-size:10px;letter-spacing:2px;margin-bottom:6px;">
    THESIS CONFIRMATION: {n_checked}/{total_squares} events ({pct}%)
    {'  ★ GAMESHIRE CONFIRMED ★' if pct >= 50 else '  — THESIS IN PROGRESS' if pct >= 25 else '  — WAITING FOR CATALYST'}
  </div>
  <div style="background:{OB['border']};border-radius:2px;height:6px;width:100%;">
    <div style="background:{bar_color};height:6px;width:{pct}%;border-radius:2px;
                transition:width 0.3s;"></div>
  </div>
  <div style="color:{OB['text_dim']};font-size:9px;margin-top:6px;">
    last auto-check: {datetime.today().strftime('%Y-%m-%d %H:%M')}
    · cache TTL 1h · manual marks persist across sessions
  </div>
</div>""", unsafe_allow_html=True)


def render_gameshire_bingo() -> None:
    """Gameshire Hathaway bingo board with auto-check catalyst tracker."""
    with st.spinner("Running auto-checks…"):
        auto = _run_bingo_auto_checks()

    triggers_hist = _load_bingo_triggers()
    today_str = datetime.today().strftime("%Y-%m-%d")
    hist_changed = False
    for sq_id, res in auto.items():
        if res["triggered"] and sq_id not in triggers_hist:
            triggers_hist[sq_id] = {
                "first_seen": today_str,
                "evidence":   res["evidence"],
                "source":     res["source"],
            }
            hist_changed = True
    if hist_changed:
        _save_bingo_triggers(triggers_hist)

    if "bingo_checked" not in st.session_state:
        st.session_state["bingo_checked"] = {"FREE"}
    checked: set = st.session_state["bingo_checked"]
    for sq_id, res in auto.items():
        if res["triggered"]:
            checked.add(sq_id)
    checked.add("FREE")
    st.session_state["bingo_checked"] = checked

    ids = [[sq[0] for sq in row] for row in BINGO_GRID]
    all_lines = (
        [ids[r] for r in range(5)] +
        [[ids[r][c] for r in range(5)] for c in range(5)] +
        [[ids[i][i] for i in range(5)]] +
        [[ids[i][4-i] for i in range(5)]]
    )
    bingo_lines = [ln for ln in all_lines if all(s in checked for s in ln)]
    bingo_count = len(bingo_lines)

    bingo_flash = (
        f'<div style="font-family:Roboto Mono,monospace;color:#c084fc;font-size:18px;'
        f'font-weight:700;margin-top:10px;letter-spacing:4px;">'
        f'🎯 B I N G O  ×{bingo_count}  —  THESIS CONFIRMED</div>'
    ) if bingo_count > 0 else ""

    st.markdown(f"""
<div style="background:{OB['bg_panel']};border:1px solid {OB['border_hi']};
            border-radius:6px;padding:20px 24px 12px;margin-bottom:16px;">
  <div style="font-family:'Roboto Mono',monospace;color:{OB['accent_hi']};
              font-size:22px;font-weight:700;letter-spacing:3px;">
    GAMESHIRE HATHAWAY BINGO
  </div>
  <div style="font-family:'Roboto Mono',monospace;color:{OB['text_dim']};
              font-size:11px;margin-top:4px;letter-spacing:1px;">
    RC TRANSFORMATION THESIS TRACKER  —  AUTO-CHECKS EVERY HOUR  —  MANUAL FLAGS FOR UNVERIFIABLE EVENTS
  </div>
  {bingo_flash}
</div>""", unsafe_allow_html=True)

    triggered_squares = [
        sq for row in BINGO_GRID for sq in row
        if sq[0] in checked and sq[0] != "FREE"
    ]
    _bingo_render_catalyst_feed(triggered_squares, auto, triggers_hist)
    _bingo_render_grid(auto, checked, triggers_hist, today_str)
    _bingo_render_score_bar(checked)


