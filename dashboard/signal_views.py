"""
MarketWatcher — additional analytics views (self-contained, no circular imports).

Each render_* function is called from dashboard/app.py via _NAV_DISPATCH.
Data is passed in as parameters — no st.cache_data here; caching lives in app.py.
"""
from __future__ import annotations

import datetime as dt
import os
import sqlite3
from pathlib import Path
from collections import defaultdict

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st

# ── Paths ────────────────────────────────────────────────────────────────────
_MODULE_ROOT = Path(__file__).parent.parent
_DB_PATH     = str(_MODULE_ROOT / "marketwatcher.db")

# ── Color tokens (mirrors app.py OB dict) ────────────────────────────────────
_OB = {
    "bg_app":     "#060d18",
    "bg_panel":   "#091522",
    "bg_surface": "#0d1e30",
    "bg_raised":  "#112338",
    "border":     "#162f4a",
    "border_hi":  "#214666",
    "text":       "#c8dced",
    "text_dim":   "#4e7294",
    "text_label": "#7aa0bc",
    "accent":     "#0e9bbf",
    "phosphor":   "#00ff88",
    "green":      "#00c97d",
    "amber":      "#ffb800",
    "red":        "#ff3520",
    "na":         "#354e63",
}

_SIG_COLOR = {"GREEN": _OB["green"], "AMBER": _OB["amber"], "RED": _OB["red"], "N/A": _OB["na"]}
_SIG_RANK  = {"RED": 3, "AMBER": 2, "GREEN": 1, "N/A": 0}
_SIG_PTS   = {"RED": 100, "AMBER": 45, "GREEN": 0, "N/A": 0}
_SIG_NUM   = {"N/A": 0, "GREEN": 1, "AMBER": 2, "RED": 3}

# Signal tape heatmap colorscale: 0=N/A(navy), 1=GREEN, 2=AMBER, 3=RED
_TAPE_COLORSCALE = [
    [0.00, "#1a2a3a"], [0.32, "#1a2a3a"],
    [0.33, "#00c97d"], [0.65, "#00c97d"],
    [0.66, "#ffb800"], [0.98, "#ffb800"],
    [1.00, "#ff3520"],
]

# ── FOMC dates and key macro events ──────────────────────────────────────────
FOMC_DATES = [
    "2024-01-31", "2024-03-20", "2024-05-01", "2024-06-12",
    "2024-07-31", "2024-09-18", "2024-11-07", "2024-12-18",
    "2025-01-29", "2025-03-19", "2025-05-07", "2025-06-18",
    "2025-07-30", "2025-09-17", "2025-10-29", "2025-12-17",
    "2026-01-28", "2026-03-18", "2026-04-29", "2026-06-17",
]
KEY_EVENTS = [
    {"date": "2020-03-23", "label": "COVID low",        "color": "#ff3b3b"},
    {"date": "2021-01-27", "label": "GME squeeze",      "color": "#c084fc"},
    {"date": "2022-03-16", "label": "First rate hike",  "color": "#ffb700"},
    {"date": "2022-06-16", "label": "3s10s inv",        "color": "#ff3b3b"},
    {"date": "2023-03-10", "label": "SVB collapse",     "color": "#ff3b3b"},
    {"date": "2024-08-05", "label": "Yen carry unwind", "color": "#ff3b3b"},
    {"date": "2025-04-02", "label": "Tariff shock",     "color": "#ff3b3b"},
]

# ── Shared helpers ────────────────────────────────────────────────────────────
def _section(title: str) -> str:
    return (
        f"<div style='font-family:\"Roboto Mono\",monospace;"
        f"color:{_OB['text_label']};font-size:11px;letter-spacing:2px;"
        f"border-bottom:1px solid {_OB['border']};padding-bottom:4px;"
        f"margin-bottom:12px;'>{title}</div>"
    )


def _plot_cfg() -> dict:
    return dict(
        displayModeBar=False,
        scrollZoom=False,
    )


def _dark_layout(**kwargs) -> dict:
    base = dict(
        paper_bgcolor=_OB["bg_panel"],
        plot_bgcolor=_OB["bg_surface"],
        font=dict(family="Roboto Mono, monospace", color=_OB["text"], size=11),
        margin=dict(l=8, r=8, t=30, b=8),
        xaxis=dict(
            gridcolor=_OB["border"],
            zeroline=False,
            showgrid=True,
        ),
        yaxis=dict(
            gridcolor=_OB["border"],
            zeroline=False,
            showgrid=True,
        ),
    )
    base.update(kwargs)
    return base


def _score_history_series(all_df, categories: dict, category_weights: dict,
                           known_stubs: frozenset) -> tuple[list, list]:
    """Return (dates, scores) from all_df using factor-weighted scoring."""
    dates, scores = [], []
    for date, grp in all_df.groupby("Date"):
        lk = dict(zip(grp["Metric"], grp["Signal"]))
        total_w = total_s = 0.0
        for cat, metrics in categories.items():
            w = category_weights.get(cat, 1.0)
            for m in metrics:
                if m in known_stubs:
                    continue
                total_w += w
                total_s += w * _SIG_PTS.get(lk.get(m, "N/A"), 0)
        dates.append(date)
        scores.append(int(total_s / max(total_w, 1)))
    return dates, scores


# ─────────────────────────────────────────────────────────────────────────────
# 1.  SIGNAL TAPE
# ─────────────────────────────────────────────────────────────────────────────
def render_signal_tape(all_df: pd.DataFrame, categories: dict) -> None:
    """Plotly heatmap: dates × metrics, colored by signal level."""
    st.markdown(_section("SIGNAL TAPE — HISTORICAL SIGNAL MATRIX"), unsafe_allow_html=True)

    if all_df.empty:
        st.info("No data available.")
        return

    all_dates = sorted(all_df["Date"].unique())
    all_cats  = list(categories.keys())

    # ── Filters ───────────────────────────────────────────────────────────────
    col_f1, col_f2, col_f3 = st.columns([2, 2, 1])
    with col_f1:
        n_days = st.slider("Days to show", 30, len(all_dates), min(365, len(all_dates)),
                           key="_sv_tape_days")
    with col_f2:
        sel_cats = st.multiselect("Categories", all_cats, default=all_cats,
                                  key="_sv_tape_cats")
    with col_f3:
        sort_by = st.selectbox("Sort metrics by", ["Worst first", "Streak", "Alpha"],
                               key="_sv_tape_sort")

    dates_window = all_dates[-n_days:]
    df_w = all_df[all_df["Date"].isin(dates_window)].copy()

    # Flatten metric list for selected categories
    metrics_ordered: list[str] = []
    for cat in sel_cats:
        metrics_ordered.extend(categories.get(cat, []))

    if not metrics_ordered:
        st.warning("No metrics for selected categories.")
        return

    # Build pivot: rows = metrics, cols = dates
    pivot = df_w.pivot_table(index="Metric", columns="Date", values="Signal", aggfunc="first")
    pivot = pivot.reindex(index=metrics_ordered, columns=dates_window)

    # Sort
    def _worst_score(row):
        return -sum(_SIG_RANK.get(v, 0) for v in row if pd.notna(v))

    def _streak(row):
        vals = [v for v in reversed(list(row)) if pd.notna(v)]
        if not vals or vals[0] in ("GREEN", "N/A"):
            return 0
        count = 0
        sig   = vals[0]
        for v in vals:
            if v == sig:
                count += 1
            else:
                break
        return -count

    if sort_by == "Worst first":
        order = sorted(metrics_ordered, key=lambda m: _worst_score(pivot.loc[m]) if m in pivot.index else 0)
    elif sort_by == "Streak":
        order = sorted(metrics_ordered, key=lambda m: _streak(pivot.loc[m]) if m in pivot.index else 0)
    else:
        order = sorted(metrics_ordered)

    pivot = pivot.reindex(index=order)

    # Map signals to numeric for colorscale
    z = pivot.applymap(lambda v: _SIG_NUM.get(v, 0) if pd.notna(v) else 0).values.tolist()
    y_labels = list(pivot.index)
    x_labels = [str(d) for d in pivot.columns]

    # Custom hover text
    text = [[str(pivot.iloc[r, c]) if pd.notna(pivot.iloc[r, c]) else "N/A"
             for c in range(len(x_labels))]
            for r in range(len(y_labels))]

    h = max(300, len(y_labels) * 18)

    fig = go.Figure(go.Heatmap(
        z=z,
        x=x_labels,
        y=y_labels,
        text=text,
        texttemplate=None,
        hovertemplate="<b>%{y}</b><br>%{x}<br>Signal: %{text}<extra></extra>",
        colorscale=_TAPE_COLORSCALE,
        zmin=0, zmax=3,
        showscale=False,
        xgap=1, ygap=1,
    ))
    fig.update_layout(
        **_dark_layout(
            height=h,
            xaxis=dict(tickangle=-45, gridcolor=_OB["border"], zeroline=False, showgrid=False),
            yaxis=dict(gridcolor=_OB["border"], zeroline=False, showgrid=False,
                       autorange="reversed", tickfont=dict(size=9)),
            margin=dict(l=180, r=8, t=30, b=60),
        )
    )

    st.plotly_chart(fig, use_container_width=True, config=_plot_cfg())

    # Legend
    st.markdown(
        f"<div style='font-family:\"Roboto Mono\",monospace;font-size:10px;"
        f"color:{_OB['text_dim']};margin-top:4px;'>"
        f"<span style='color:{_OB['na']};'>■</span> N/A &nbsp; "
        f"<span style='color:{_OB['green']};'>■</span> GREEN &nbsp; "
        f"<span style='color:{_OB['amber']};'>■</span> AMBER &nbsp; "
        f"<span style='color:{_OB['red']};'>■</span> RED"
        f"</div>",
        unsafe_allow_html=True,
    )


# ─────────────────────────────────────────────────────────────────────────────
# 2.  ALERT LOG
# ─────────────────────────────────────────────────────────────────────────────
def render_alert_log(all_df: pd.DataFrame, categories: dict) -> None:
    """Change journal: every signal transition, newest first."""
    st.markdown(_section("ALERT LOG — SIGNAL CHANGE JOURNAL"), unsafe_allow_html=True)

    if all_df.empty:
        st.info("No data available.")
        return

    all_cats = list(categories.keys())
    all_dates = sorted(all_df["Date"].unique())

    col_f1, col_f2, col_f3, col_f4 = st.columns([2, 2, 1, 1])
    with col_f1:
        n_days = st.slider("Lookback days", 30, len(all_dates), min(180, len(all_dates)),
                           key="_sv_alert_days")
    with col_f2:
        sel_cats = st.multiselect("Categories", all_cats, default=all_cats,
                                  key="_sv_alert_cats")
    with col_f3:
        direction = st.selectbox("Direction", ["All", "Deteriorating ↑", "Improving ↓"],
                                 key="_sv_alert_dir")
    with col_f4:
        sig_filter = st.selectbox("To signal", ["All", "RED", "AMBER", "GREEN", "N/A"],
                                  key="_sv_alert_sig")

    dates_window = all_dates[-n_days:]
    metrics_in_scope: set[str] = set()
    for cat in sel_cats:
        metrics_in_scope.update(categories.get(cat, []))

    df_w = all_df[all_df["Metric"].isin(metrics_in_scope)].copy()
    df_w = df_w.sort_values("Date")

    # Build metric → category lookup
    m_to_cat: dict[str, str] = {}
    for cat, metrics in categories.items():
        for m in metrics:
            m_to_cat[m] = cat

    changes: list[dict] = []
    prev: dict[str, str] = {}

    for date, grp in df_w.groupby("Date"):
        day_sigs = dict(zip(grp["Metric"], grp["Signal"]))
        for metric, sig in day_sigs.items():
            if metric in prev and prev[metric] != sig and date in dates_window:
                old = prev[metric]
                rank_delta = _SIG_RANK.get(sig, 0) - _SIG_RANK.get(old, 0)
                if rank_delta > 0:
                    arrow = "↑"
                elif rank_delta < 0:
                    arrow = "↓"
                else:
                    arrow = "→"
                changes.append({
                    "Date":     date,
                    "Category": m_to_cat.get(metric, "—"),
                    "Metric":   metric,
                    "From":     old,
                    "To":       sig,
                    "Direction": arrow,
                })
            prev[metric] = sig

    changes.sort(key=lambda x: x["Date"], reverse=True)

    # Apply filters
    if direction == "Deteriorating ↑":
        changes = [c for c in changes if c["Direction"] == "↑"]
    elif direction == "Improving ↓":
        changes = [c for c in changes if c["Direction"] == "↓"]
    if sig_filter != "All":
        changes = [c for c in changes if c["To"] == sig_filter]

    st.caption(f"{len(changes)} signal transitions in window")

    if not changes:
        st.info("No transitions match filters.")
        return

    rows_html = ""
    for c in changes[:300]:
        to_col  = _SIG_COLOR.get(c["To"], _OB["na"])
        frm_col = _SIG_COLOR.get(c["From"], _OB["na"])
        dir_col = _OB["red"] if c["Direction"] == "↑" else (_OB["green"] if c["Direction"] == "↓" else _OB["text_dim"])
        rows_html += (
            f"<tr>"
            f"<td style='padding:3px 8px;color:{_OB['text_dim']};'>{c['Date']}</td>"
            f"<td style='padding:3px 8px;color:{_OB['text_label']};font-size:9px;'>{c['Category']}</td>"
            f"<td style='padding:3px 8px;color:{_OB['text']};'>{c['Metric']}</td>"
            f"<td style='padding:3px 8px;color:{frm_col};font-weight:bold;'>{c['From']}</td>"
            f"<td style='padding:3px 8px;color:{dir_col};font-weight:bold;font-size:14px;'>{c['Direction']}</td>"
            f"<td style='padding:3px 8px;color:{to_col};font-weight:bold;'>{c['To']}</td>"
            f"</tr>"
        )

    html = (
        f"<div style='overflow-y:auto;max-height:520px;'>"
        f"<table style='width:100%;border-collapse:collapse;"
        f"font-family:\"Roboto Mono\",monospace;font-size:11px;'>"
        f"<thead><tr style='color:{_OB['text_label']};border-bottom:1px solid {_OB['border']};'>"
        f"<th style='text-align:left;padding:4px 8px;'>DATE</th>"
        f"<th style='text-align:left;padding:4px 8px;'>CATEGORY</th>"
        f"<th style='text-align:left;padding:4px 8px;'>METRIC</th>"
        f"<th style='text-align:left;padding:4px 8px;'>FROM</th>"
        f"<th style='text-align:left;padding:4px 8px;'>DIR</th>"
        f"<th style='text-align:left;padding:4px 8px;'>TO</th>"
        f"</tr></thead>"
        f"<tbody>{rows_html}</tbody></table></div>"
    )
    st.markdown(html, unsafe_allow_html=True)


# ─────────────────────────────────────────────────────────────────────────────
# 3.  STRESS EPISODES
# ─────────────────────────────────────────────────────────────────────────────
def render_stress_episodes(all_df: pd.DataFrame, categories: dict,
                           category_weights: dict, known_stubs: frozenset) -> None:
    """Detect elevated-stress episodes and render score history with overlays + episode cards."""
    st.markdown(_section("STRESS EPISODES — ELEVATED REGIME DETECTION"), unsafe_allow_html=True)

    if all_df.empty:
        st.info("No data available.")
        return

    col_t1, col_t2 = st.columns(2)
    with col_t1:
        threshold = st.slider("Score threshold (episode entry)", 10, 60, 20,
                              key="_sv_ep_thresh")
    with col_t2:
        min_scans = st.slider("Min consecutive scans to qualify", 2, 10, 3,
                              key="_sv_ep_min")

    dates, scores = _score_history_series(all_df, categories, category_weights, known_stubs)
    if not dates:
        st.info("Insufficient data.")
        return

    # Detect episodes
    episodes: list[dict] = []
    in_ep = False
    ep_start = ep_end = None
    ep_scores: list[int] = []

    for d, s in zip(dates, scores):
        if s >= threshold:
            if not in_ep:
                in_ep    = True
                ep_start = d
                ep_scores = []
            ep_end = d
            ep_scores.append(s)
        else:
            if in_ep and len(ep_scores) >= min_scans:
                episodes.append({"start": ep_start, "end": ep_end,
                                  "peak": max(ep_scores), "scans": len(ep_scores),
                                  "mean": int(sum(ep_scores) / len(ep_scores))})
            in_ep = False
            ep_scores = []
    if in_ep and len(ep_scores) >= min_scans:
        episodes.append({"start": ep_start, "end": ep_end,
                          "peak": max(ep_scores), "scans": len(ep_scores),
                          "mean": int(sum(ep_scores) / len(ep_scores))})

    # Score history chart with episode vrects
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=[str(d) for d in dates],
        y=scores,
        mode="lines",
        line=dict(color=_OB["accent"], width=1.5),
        name="Stress score",
        hovertemplate="%{x}: %{y}<extra></extra>",
    ))
    fig.add_hline(y=threshold, line_dash="dot",
                  line_color=_OB["amber"], line_width=1,
                  annotation_text=f"Episode threshold ({threshold})",
                  annotation_font_color=_OB["amber"],
                  annotation_position="bottom right")

    for ep in episodes:
        fig.add_vrect(
            x0=str(ep["start"]), x1=str(ep["end"]),
            fillcolor="rgba(255,53,32,0.08)", line_width=0,
        )

    fig.update_layout(
        **_dark_layout(
            height=280,
            showlegend=False,
            yaxis=dict(title="Stress score", gridcolor=_OB["border"],
                       zeroline=False, range=[0, 105]),
            xaxis=dict(gridcolor=_OB["border"], zeroline=False),
            margin=dict(l=40, r=8, t=30, b=30),
        )
    )
    st.plotly_chart(fig, use_container_width=True, config=_plot_cfg())

    # Episode count
    st.caption(f"{len(episodes)} episodes detected ≥ {threshold} score for ≥ {min_scans} scans")

    if not episodes:
        st.info("No episodes detected with current thresholds.")
        return

    # Episode cards — newest first
    for ep in reversed(episodes):
        dur_days = (ep["end"] - ep["start"]).days + 1
        peak_color = _OB["red"] if ep["peak"] >= 55 else (_OB["amber"] if ep["peak"] >= 30 else _OB["green"])

        # Find category drivers during episode
        ep_df = all_df[(all_df["Date"] >= ep["start"]) & (all_df["Date"] <= ep["end"])]
        cat_reds: dict[str, int] = defaultdict(int)
        for cat, metrics in categories.items():
            for m in metrics:
                if m in known_stubs:
                    continue
                n_red = (ep_df[ep_df["Metric"] == m]["Signal"] == "RED").sum()
                cat_reds[cat] += n_red
        top_cats = sorted(cat_reds.items(), key=lambda x: -x[1])[:4]
        drivers_html = " &nbsp;".join(
            f"<span style='color:{_OB['text_label']};font-size:9px;'>{cat}</span>"
            f"<span style='color:{_OB['red']};font-size:9px;'>({n})</span>"
            for cat, n in top_cats if n > 0
        )

        bg_p  = _OB['bg_panel']
        bdr   = _OB['border']
        t_lbl = _OB['text_label']
        t_dim = _OB['text_dim']
        st.markdown(
            f"<div style='background:{bg_p};border:1px solid {bdr};"
            f"border-left:3px solid {peak_color};padding:10px 14px;margin-bottom:8px;"
            f"font-family:\"Roboto Mono\",monospace;'>"
            f"<span style='color:{t_lbl};font-size:10px;'>"
            f"{ep['start']} → {ep['end']}"
            f"</span>"
            f"<span style='color:{t_dim};font-size:9px;margin-left:12px;'>"
            f"{dur_days}d / {ep['scans']} scans</span>"
            f"<div style='margin-top:4px;'>"
            f"<span style='color:{peak_color};font-size:13px;font-weight:bold;'>PEAK {ep['peak']}</span>"
            f"<span style='color:{t_dim};font-size:11px;margin-left:10px;'>avg {ep['mean']}</span>"
            f"</div>"
            f"<div style='margin-top:6px;'>{drivers_html}</div>"
            f"</div>",
            unsafe_allow_html=True,
        )


# ─────────────────────────────────────────────────────────────────────────────
# 4.  TWEET × PRICE
# ─────────────────────────────────────────────────────────────────────────────
def render_tweet_price() -> None:
    """GME price + tweet activity chart with author markers."""
    st.markdown(_section("TWEET × PRICE — KEY ACCOUNT ACTIVITY VS GME"), unsafe_allow_html=True)

    # Load tweets from DB
    if not os.path.exists(_DB_PATH):
        st.info("Database not found.")
        return

    try:
        con = sqlite3.connect(_DB_PATH, timeout=10)
        tweets = pd.read_sql_query(
            """
            SELECT author, posted_at, text AS tweet_text, vader_score
            FROM tweet_watch
            ORDER BY posted_at
            """,
            con,
        )
        con.close()
    except Exception as e:
        st.warning(f"Could not load tweet data: {e}")
        return

    if tweets.empty:
        st.info("No tweets in database.")
        return

    tweets["tweet_date"] = pd.to_datetime(tweets["posted_at"]).dt.date

    # Date range filter
    min_d = tweets["tweet_date"].min()
    max_d = tweets["tweet_date"].max()

    col_f1, col_f2 = st.columns(2)
    with col_f1:
        start_d = st.date_input("From", value=min_d, min_value=min_d, max_value=max_d,
                                key="_sv_twp_start")
    with col_f2:
        end_d = st.date_input("To", value=max_d, min_value=min_d, max_value=max_d,
                              key="_sv_twp_end")

    tweets_w = tweets[(tweets["tweet_date"] >= start_d) & (tweets["tweet_date"] <= end_d)]

    # Try yfinance for GME price
    price_df = pd.DataFrame()
    try:
        import yfinance as yf  # type: ignore[import]
        raw = yf.download(
            "GME",
            start=str(start_d - dt.timedelta(days=5)),
            end=str(end_d + dt.timedelta(days=1)),
            progress=False,
            auto_adjust=True,
        )
        if not raw.empty:
            raw = raw.reset_index()
            raw.columns = [c[0] if isinstance(c, tuple) else c for c in raw.columns]
            raw["Date"] = pd.to_datetime(raw["Date"]).dt.date
            price_df = raw[["Date", "Close", "Volume"]].dropna()
    except Exception:
        pass

    # Author colors/symbols
    author_style: dict[str, dict] = {
        "TheRoaringKitty": {"color": "#c084fc", "symbol": "star"},
        "ryancohen":        {"color": "#0e9bbf", "symbol": "diamond"},
        "michaeljburry":    {"color": "#ffb800", "symbol": "triangle-up"},
    }
    default_style = {"color": "#ffffff", "symbol": "circle"}

    has_price = not price_df.empty

    if has_price:
        fig = make_subplots(
            rows=2, cols=1, shared_xaxes=True,
            row_heights=[0.65, 0.35],
            vertical_spacing=0.04,
        )
    else:
        fig = make_subplots(rows=1, cols=1)

    price_row = 1

    if has_price:
        fig.add_trace(
            go.Scatter(
                x=[str(d) for d in price_df["Date"]],
                y=price_df["Close"].tolist(),
                mode="lines",
                line=dict(color=_OB["phosphor"], width=1.5),
                name="GME close",
                hovertemplate="GME: $%{y:.2f}<br>%{x}<extra></extra>",
            ),
            row=1, col=1,
        )
        fig.add_trace(
            go.Bar(
                x=[str(d) for d in price_df["Date"]],
                y=price_df["Volume"].tolist(),
                marker_color=_OB["border_hi"] if not hasattr(_OB, "border_hi") else "#214666",
                name="Volume",
                hovertemplate="Vol: %{y:,.0f}<br>%{x}<extra></extra>",
            ),
            row=2, col=1,
        )
        price_row = 1

    # Tweet markers per author
    for author in tweets_w["author"].unique():
        style = author_style.get(author, default_style)
        sub   = tweets_w[tweets_w["author"] == author].copy()
        # Snap tweets to price if available, else use 0
        if has_price:
            price_lk = dict(zip(price_df["Date"], price_df["Close"]))
            y_vals = [price_lk.get(d, None) for d in sub["tweet_date"]]
        else:
            y_vals = [1] * len(sub)

        hover_texts = [
            f"{author}<br>{d}<br>{str(t)[:120]}"
            for d, t in zip(sub["tweet_date"], sub["tweet_text"])
        ]
        fig.add_trace(
            go.Scatter(
                x=[str(d) for d in sub["tweet_date"]],
                y=y_vals,
                mode="markers",
                marker=dict(
                    color=style["color"],
                    symbol=style["symbol"],
                    size=10,
                    line=dict(width=1, color="#ffffff"),
                ),
                name=author,
                text=hover_texts,
                hovertemplate="%{text}<extra></extra>",
            ),
            row=price_row, col=1,
        )

    layout_kwargs: dict = dict(
        height=420 if has_price else 250,
        legend=dict(orientation="h", y=1.05, x=0),
        hovermode="x unified",
        margin=dict(l=40, r=8, t=40, b=30),
    )
    if has_price:
        layout_kwargs["yaxis"]  = dict(title="GME $", gridcolor=_OB["border"], zeroline=False)
        layout_kwargs["yaxis2"] = dict(title="Volume", gridcolor=_OB["border"], zeroline=False)
        layout_kwargs["xaxis2"] = dict(gridcolor=_OB["border"], zeroline=False)

    fig.update_layout(**_dark_layout(**layout_kwargs))
    fig.update_layout(paper_bgcolor=_OB["bg_panel"], plot_bgcolor=_OB["bg_surface"])

    st.plotly_chart(fig, use_container_width=True, config=_plot_cfg())

    # Tweet table below
    st.markdown(_section("TWEET DETAIL"), unsafe_allow_html=True)
    for _, row in tweets_w.sort_values("tweet_date", ascending=False).iterrows():
        style  = author_style.get(row["author"], default_style)
        sent   = row.get("vader_score")
        sent_s = f"{sent:+.2f}" if pd.notna(sent) and sent != "" else "n/a"
        s_col  = style['color']
        bg_p   = _OB['bg_panel']
        t_dim  = _OB['text_dim']
        t_txt  = _OB['text']
        st.markdown(
            f"<div style='font-family:\"Roboto Mono\",monospace;font-size:10px;"
            f"border-left:3px solid {s_col};"
            f"background:{bg_p};padding:6px 10px;margin-bottom:4px;'>"
            f"<span style='color:{s_col};font-weight:bold;'>@{row['author']}</span>"
            f"<span style='color:{t_dim};margin-left:10px;'>{row['tweet_date']}</span>"
            f"<span style='color:{t_dim};margin-left:10px;'>sentiment {sent_s}</span>"
            f"<div style='color:{t_txt};margin-top:4px;'>{row['tweet_text']}</div>"
            f"</div>",
            unsafe_allow_html=True,
        )


# ─────────────────────────────────────────────────────────────────────────────
# 5.  MACRO CALENDAR
# ─────────────────────────────────────────────────────────────────────────────
def render_macro_calendar(all_df: pd.DataFrame, categories: dict,
                          category_weights: dict, known_stubs: frozenset) -> None:
    """Stress score history with FOMC vlines and key event markers."""
    st.markdown(_section("MACRO CALENDAR — STRESS SCORE VS FOMC & KEY EVENTS"), unsafe_allow_html=True)

    if all_df.empty:
        st.info("No data available.")
        return

    dates, scores = _score_history_series(all_df, categories, category_weights, known_stubs)
    if not dates:
        st.info("Insufficient data.")
        return

    all_dates = sorted(all_df["Date"].unique())
    col_f1, col_f2, col_f3 = st.columns([2, 1, 1])
    with col_f1:
        n_days = st.slider("Days to show", 90, len(all_dates), min(730, len(all_dates)),
                           key="_sv_cal_days")
    with col_f2:
        show_fomc = st.checkbox("Show FOMC dates", value=True, key="_sv_cal_fomc")
    with col_f3:
        show_events = st.checkbox("Show key events", value=True, key="_sv_cal_ev")

    dates_w = all_dates[-n_days:]
    pairs   = [(d, s) for d, s in zip(dates, scores) if d in set(dates_w)]
    if not pairs:
        st.info("No data in selected range.")
        return

    x = [str(d) for d, _ in pairs]
    y = [s for _, s in pairs]

    fig = go.Figure()

    # FOMC vertical lines
    if show_fomc:
        for fd in FOMC_DATES:
            fd_d = dt.date.fromisoformat(fd)
            if dates_w and dates_w[0] <= fd_d <= dates_w[-1]:
                fig.add_vline(
                    x=fd,
                    line_dash="dot",
                    line_color=_OB["border_hi"] if "border_hi" in _OB else "#214666",
                    line_width=1,
                )

    # Key events
    if show_events:
        for ev in KEY_EVENTS:
            ev_d = dt.date.fromisoformat(ev["date"])
            if dates_w and dates_w[0] <= ev_d <= dates_w[-1]:
                fig.add_vline(
                    x=ev["date"],
                    line_dash="dash",
                    line_color=ev["color"],
                    line_width=1.5,
                )
                fig.add_annotation(
                    x=ev["date"],
                    y=105,
                    text=ev["label"],
                    showarrow=False,
                    font=dict(size=8, color=ev["color"]),
                    textangle=-60,
                    yanchor="bottom",
                    xanchor="left",
                )

    # Threshold bands
    for thresh, label, col_key in [(55, "CRITICAL", "red"), (30, "ELEVATED", "amber"), (10, "MODERATE", "amber")]:
        fig.add_hline(
            y=thresh, line_dash="dot",
            line_color=_OB[col_key], line_width=1,
            annotation_text=label,
            annotation_font_color=_OB[col_key],
            annotation_position="bottom right",
        )

    # Score line
    fig.add_trace(go.Scatter(
        x=x, y=y,
        mode="lines",
        fill="tozeroy",
        fillcolor="rgba(14,155,191,0.07)",
        line=dict(color=_OB["accent"], width=2),
        name="Stress score",
        hovertemplate="%{x}: %{y}<extra></extra>",
    ))

    fig.update_layout(
        **_dark_layout(
            height=380,
            showlegend=False,
            yaxis=dict(title="Score", range=[0, 115], gridcolor=_OB["border"], zeroline=False),
            xaxis=dict(gridcolor=_OB["border"], zeroline=False),
            margin=dict(l=40, r=8, t=50, b=30),
        )
    )
    st.plotly_chart(fig, use_container_width=True, config=_plot_cfg())

    # FOMC legend note
    if show_fomc or show_events:
        st.markdown(
            f"<div style='font-family:\"Roboto Mono\",monospace;font-size:10px;"
            f"color:{_OB['text_dim']};'>"
            + (f"<span style='color:#214666;'>│</span> FOMC meeting &nbsp; " if show_fomc else "")
            + " &nbsp; ".join(
                f"<span style='color:{ev['color']};'>│</span> {ev['label']}"
                for ev in KEY_EVENTS
                if show_events
            )
            + "</div>",
            unsafe_allow_html=True,
        )

    # Upcoming FOMC table
    st.markdown(_section("UPCOMING FOMC DATES"), unsafe_allow_html=True)
    today = dt.date.today()
    upcoming = [fd for fd in FOMC_DATES if dt.date.fromisoformat(fd) >= today][:6]
    cols = st.columns(len(upcoming)) if upcoming else []
    bg_r  = _OB['bg_raised']
    bdr   = _OB['border']
    acc   = _OB['accent']
    t_dim = _OB['text_dim']
    for col, fd in zip(cols, upcoming):
        days_out = (dt.date.fromisoformat(fd) - today).days
        with col:
            st.markdown(
                f"<div style='text-align:center;font-family:\"Roboto Mono\",monospace;"
                f"background:{bg_r};padding:8px;border:1px solid {bdr};'>"
                f"<div style='color:{acc};font-size:12px;'>{fd}</div>"
                f"<div style='color:{t_dim};font-size:10px;'>T-{days_out}d</div>"
                f"</div>",
                unsafe_allow_html=True,
            )


# ─────────────────────────────────────────────────────────────────────────────
# 6.  CO-OCCURRENCE
# ─────────────────────────────────────────────────────────────────────────────
def render_cooccurrence(all_df: pd.DataFrame, categories: dict) -> None:
    """Category co-fire heatmap: how often do two categories both have RED metrics?"""
    st.markdown(_section("CO-OCCURRENCE — CATEGORY RED CO-FIRE MATRIX"), unsafe_allow_html=True)

    if all_df.empty:
        st.info("No data available.")
        return

    all_dates  = sorted(all_df["Date"].unique())
    all_cats   = list(categories.keys())

    col_f1, col_f2, col_f3 = st.columns([2, 1, 1])
    with col_f1:
        n_days = st.slider("Lookback days", 90, len(all_dates), min(365, len(all_dates)),
                           key="_sv_co_days")
    with col_f2:
        normalize = st.checkbox("Normalize (% of scans)", value=True, key="_sv_co_norm")
    with col_f3:
        min_reds = st.slider("Min RED metrics to flag a category", 1, 3, 1,
                             key="_sv_co_min")

    dates_w = set(all_dates[-n_days:])
    df_w    = all_df[all_df["Date"].isin(dates_w)].copy()
    total_scans = len(dates_w)

    # Per scan: which categories have ≥ min_reds RED metrics?
    cofire: dict[tuple[str, str], int] = defaultdict(int)
    diag:   dict[str, int]             = defaultdict(int)

    for date, grp in df_w.groupby("Date"):
        sig_lk = dict(zip(grp["Metric"], grp["Signal"]))
        hot_cats: list[str] = []
        for cat in all_cats:
            n_red = sum(1 for m in categories.get(cat, [])
                        if sig_lk.get(m, "N/A") == "RED")
            if n_red >= min_reds:
                hot_cats.append(cat)

        for i, ca in enumerate(hot_cats):
            diag[ca] += 1
            for cb in hot_cats[i + 1:]:
                cofire[(ca, cb)] += 1
                cofire[(cb, ca)] += 1

    # Build N×N matrix
    n = len(all_cats)
    z = []
    for ca in all_cats:
        row = []
        for cb in all_cats:
            if ca == cb:
                val = diag[ca]
            else:
                val = cofire[(ca, cb)]
            if normalize and total_scans:
                row.append(round(val / total_scans * 100, 1))
            else:
                row.append(val)
        z.append(row)

    short_names = [c.split(" / ")[0][:15] for c in all_cats]

    hover_unit = "%" if normalize else " scans"
    hover_texts = [
        [f"{all_cats[r]}<br>× {all_cats[c]}<br>{z[r][c]}{hover_unit}"
         for c in range(n)]
        for r in range(n)
    ]

    fig = go.Figure(go.Heatmap(
        z=z,
        x=short_names,
        y=short_names,
        text=hover_texts,
        hovertemplate="%{text}<extra></extra>",
        colorscale=[
            [0.0, _OB["bg_surface"]],
            [0.3, "#0e2540"],
            [0.6, "rgba(255,184,0,0.5)"],
            [1.0, _OB["red"]],
        ],
        showscale=True,
        colorbar=dict(
            title=dict(text="%" if normalize else "scans",
                       font=dict(size=9, color=_OB["text_dim"])),
            tickfont=dict(size=9, color=_OB["text_dim"]),
            bgcolor=_OB["bg_panel"],
        ),
        xgap=2, ygap=2,
    ))
    fig.update_layout(
        **_dark_layout(
            height=560,
            xaxis=dict(tickangle=-45, gridcolor=_OB["border"], zeroline=False,
                       showgrid=False, tickfont=dict(size=9)),
            yaxis=dict(gridcolor=_OB["border"], zeroline=False, showgrid=False,
                       autorange="reversed", tickfont=dict(size=9)),
            margin=dict(l=140, r=60, t=30, b=100),
        )
    )
    st.plotly_chart(fig, use_container_width=True, config=_plot_cfg())

    # Top pairs table
    st.markdown(_section("TOP CO-FIRING PAIRS"), unsafe_allow_html=True)
    pairs_sorted = sorted(
        ((cofire[(ca, cb)], ca, cb)
         for i, ca in enumerate(all_cats)
         for cb in all_cats[i + 1:]
         if cofire[(ca, cb)] > 0),
        reverse=True,
    )[:15]

    if not pairs_sorted:
        st.info("No co-firing pairs detected.")
        return

    rows_html = ""
    for count, ca, cb in pairs_sorted:
        pct = round(count / total_scans * 100, 1) if total_scans else 0
        bar_w = max(4, int(pct))
        rows_html += (
            f"<tr>"
            f"<td style='padding:3px 8px;color:{_OB['text_label']};'>{ca}</td>"
            f"<td style='padding:3px 8px;color:{_OB['text_dim']};'>×</td>"
            f"<td style='padding:3px 8px;color:{_OB['text_label']};'>{cb}</td>"
            f"<td style='padding:3px 8px;color:{_OB['amber']};font-weight:bold;'>{count}</td>"
            f"<td style='padding:3px 8px;'>"
            f"<div style='background:{_OB['amber']};width:{bar_w}%;height:6px;border-radius:2px;'></div>"
            f"</td>"
            f"<td style='padding:3px 8px;color:{_OB['text_dim']};'>{pct}%</td>"
            f"</tr>"
        )

    html = (
        f"<table style='width:100%;border-collapse:collapse;"
        f"font-family:\"Roboto Mono\",monospace;font-size:11px;'>"
        f"<thead><tr style='color:{_OB['text_label']};border-bottom:1px solid {_OB['border']};'>"
        f"<th style='text-align:left;padding:4px 8px;'>CAT A</th>"
        f"<th style='padding:4px 8px;'></th>"
        f"<th style='text-align:left;padding:4px 8px;'>CAT B</th>"
        f"<th style='text-align:left;padding:4px 8px;'>SCANS</th>"
        f"<th style='text-align:left;padding:4px 8px;'>FREQ</th>"
        f"<th style='text-align:left;padding:4px 8px;'>%</th>"
        f"</tr></thead>"
        f"<tbody>{rows_html}</tbody></table>"
    )
    st.markdown(html, unsafe_allow_html=True)


# ─────────────────────────────────────────────────────────────────────────────
# 7.  SCORE WATERFALL
# ─────────────────────────────────────────────────────────────────────────────
def render_score_waterfall(latest_df: pd.DataFrame, categories: dict,
                           category_weights: dict, known_stubs: frozenset) -> None:
    """Horizontal waterfall: per-category and per-metric contribution to composite score."""
    st.markdown(_section("SCORE WATERFALL — COMPOSITE SCORE DECOMPOSITION"), unsafe_allow_html=True)

    if latest_df.empty:
        st.info("No data available.")
        return

    lk = dict(zip(latest_df["Metric"], latest_df["Signal"]))

    # ── Category-level contributions ─────────────────────────────────────────
    cat_data: list[dict] = []
    total_w = total_s = 0.0
    for cat, metrics in categories.items():
        w   = category_weights.get(cat, 1.0)
        pts = cnt = 0
        for m in metrics:
            if m in known_stubs:
                continue
            p = _SIG_PTS.get(lk.get(m, "N/A"), 0)
            pts += p
            cnt += 1
            total_w += w
            total_s += w * p
        cat_score = int(pts / max(cnt, 1))
        contrib   = round(w * cat_score / 100, 2)
        cat_data.append({"cat": cat, "weight": w, "score": cat_score,
                         "contrib": contrib, "cnt": cnt})

    composite = int(total_s / max(total_w, 1))
    cat_data.sort(key=lambda x: -x["contrib"])

    def _bar_color(score: int) -> str:
        if score >= 55:
            return _OB["red"]
        if score >= 30:
            return _OB["amber"]
        if score >= 10:
            return "#7aa0bc"
        return _OB["na"]

    fig_cat = go.Figure(go.Bar(
        x=[d["contrib"] for d in cat_data],
        y=[d["cat"] for d in cat_data],
        orientation="h",
        marker_color=[_bar_color(d["score"]) for d in cat_data],
        text=[f"w={d['weight']}  score={d['score']}" for d in cat_data],
        textposition="outside",
        textfont=dict(size=9, color=_OB["text_dim"]),
        hovertemplate="<b>%{y}</b><br>Contribution: %{x:.2f}<extra></extra>",
    ))
    fig_cat.add_vline(x=composite / 100, line_dash="dot",
                      line_color=_OB["accent"], line_width=1.5,
                      annotation_text=f"composite {composite}",
                      annotation_font_color=_OB["accent"],
                      annotation_position="top right")
    fig_cat.update_layout(
        **_dark_layout(
            height=max(280, len(cat_data) * 26 + 60),
            xaxis=dict(title="Weighted contribution", gridcolor=_OB["border"],
                       zeroline=True, zerolinecolor="#214666"),
            yaxis=dict(gridcolor=_OB["border"], zeroline=False, autorange="reversed",
                       tickfont=dict(size=10)),
            margin=dict(l=180, r=80, t=30, b=30),
            showlegend=False,
        )
    )
    st.plotly_chart(fig_cat, use_container_width=True, config=_plot_cfg())

    # ── Metric-level breakdown for top 3 categories ──────────────────────────
    st.markdown(_section("METRIC BREAKDOWN — TOP CONTRIBUTING CATEGORIES"), unsafe_allow_html=True)
    top3 = [d["cat"] for d in cat_data[:3]]
    max_contrib = max((d["contrib"] for d in cat_data), default=1) or 1

    for cat in top3:
        metrics = categories.get(cat, [])
        w       = category_weights.get(cat, 1.0)
        n_m     = max(len([m for m in metrics if m not in known_stubs]), 1)
        m_rows: list[dict] = []
        for m in metrics:
            if m in known_stubs:
                continue
            sig  = lk.get(m, "N/A")
            pts  = _SIG_PTS.get(sig, 0)
            m_rows.append({"metric": m, "signal": sig, "pts": pts,
                           "contrib": round(w * pts / 100 / n_m, 3)})
        m_rows.sort(key=lambda x: -x["pts"])

        rows_html2 = ""
        for r in m_rows:
            sc    = _SIG_COLOR.get(r["signal"], _OB["na"])
            bar_w = max(2, int(r["contrib"] / max_contrib * 120))
            rows_html2 += (
                f"<tr>"
                f"<td style='padding:2px 8px;color:{_OB['text']};'>{r['metric']}</td>"
                f"<td style='padding:2px 8px;color:{sc};font-weight:bold;'>{r['signal']}</td>"
                f"<td style='padding:2px 8px;'>"
                f"<div style='background:{sc};width:{bar_w}px;height:5px;border-radius:2px;'></div>"
                f"</td>"
                f"<td style='padding:2px 8px;color:{_OB['text_dim']};'>{r['contrib']:.3f}</td>"
                f"</tr>"
            )
        bdr   = _OB['border']
        t_lbl = _OB['text_label']
        acc   = _OB['accent']
        st.markdown(
            f"<div style='margin-bottom:10px;'>"
            f"<div style='color:{acc};font-size:10px;letter-spacing:1px;"
            f"margin-bottom:4px;'>{cat} (w={w})</div>"
            f"<table style='width:100%;border-collapse:collapse;"
            f"font-family:\"Roboto Mono\",monospace;font-size:10px;'>"
            f"<thead><tr style='color:{t_lbl};border-bottom:1px solid {bdr};'>"
            f"<th style='text-align:left;padding:2px 8px;'>METRIC</th>"
            f"<th style='text-align:left;padding:2px 8px;'>SIGNAL</th>"
            f"<th style='padding:2px 8px;'>BAR</th>"
            f"<th style='text-align:left;padding:2px 8px;'>CONTRIB</th>"
            f"</tr></thead>"
            f"<tbody>{rows_html2}</tbody></table></div>",
            unsafe_allow_html=True,
        )


# ─────────────────────────────────────────────────────────────────────────────
# 8.  LEAD / LAG EXPLORER
# ─────────────────────────────────────────────────────────────────────────────
def render_lead_lag(all_df: pd.DataFrame, categories: dict) -> None:
    """Cross-correlation between two metric signal series across ±N day lag."""
    st.markdown(_section("LEAD / LAG EXPLORER — CROSS-CORRELATION BETWEEN METRICS"), unsafe_allow_html=True)

    if all_df.empty:
        st.info("No data available.")
        return

    all_metrics = sorted(all_df["Metric"].unique().tolist())

    col_a, col_b, col_lag = st.columns([3, 3, 1])
    with col_a:
        metric_a = st.selectbox("Metric A (potential leader)", all_metrics,
                                index=0, key="_sv_ll_a")
    with col_b:
        metric_b = st.selectbox("Metric B (potential follower)", all_metrics,
                                index=1, key="_sv_ll_b")
    with col_lag:
        max_lag = st.slider("Max lag (days)", 5, 60, 30, key="_sv_ll_lag")

    if metric_a == metric_b:
        st.warning("Select two different metrics.")
        return

    pivot = all_df[all_df["Metric"].isin([metric_a, metric_b])].pivot_table(
        index="Date", columns="Metric", values="Signal", aggfunc="first"
    )
    pivot = pivot.sort_index()

    if metric_a not in pivot.columns or metric_b not in pivot.columns:
        st.warning("Insufficient data for one or both metrics.")
        return

    sa = pivot[metric_a].map(lambda v: _SIG_RANK.get(v, 0) if pd.notna(v) else 0)
    sb = pivot[metric_b].map(lambda v: _SIG_RANK.get(v, 0) if pd.notna(v) else 0)

    lags  = list(range(-max_lag, max_lag + 1))
    corrs: list[float] = []
    n     = len(sa)
    sa_arr = sa.values.astype(float)
    sb_arr = sb.values.astype(float)
    sa_c   = sa_arr - sa_arr.mean()
    sb_c   = sb_arr - sb_arr.mean()
    sa_std = float(sa_c.std())
    sb_std = float(sb_c.std())

    for lag in lags:
        if sa_std < 1e-9 or sb_std < 1e-9:
            corrs.append(0.0)
            continue
        if lag >= 0:
            a_s = sa_c[lag:]
            b_s = sb_c[:n - lag] if lag > 0 else sb_c
        else:
            a_s = sa_c[:n + lag]
            b_s = sb_c[-lag:]
        if len(a_s) == 0:
            corrs.append(0.0)
        else:
            corrs.append(float((a_s * b_s).sum() / (sa_std * sb_std * len(a_s))))

    peak_idx  = max(range(len(corrs)), key=lambda i: abs(corrs[i]))
    peak_lag  = lags[peak_idx]
    peak_corr = corrs[peak_idx]

    bar_colors = [
        _OB["red"] if c > 0.3 else (_OB["amber"] if c > 0.1 else
        (_OB["green"] if c < -0.1 else _OB["na"]))
        for c in corrs
    ]

    fig = go.Figure()
    fig.add_bar(x=lags, y=corrs, marker_color=bar_colors,
                hovertemplate="Lag %{x}d: r=%{y:.3f}<extra></extra>")
    fig.add_hline(y=0, line_color=_OB["border"], line_width=1)
    fig.add_vline(x=0, line_dash="dot", line_color=_OB["text_dim"], line_width=1)
    if peak_lag != 0:
        fig.add_vline(x=peak_lag, line_dash="dash",
                      line_color=_OB["accent"], line_width=1.5,
                      annotation_text=f"peak lag={peak_lag}d r={peak_corr:.2f}",
                      annotation_font_color=_OB["accent"],
                      annotation_position="top right" if peak_lag > 0 else "top left")

    fig.update_layout(
        **_dark_layout(
            height=300,
            xaxis=dict(title="Lag (days) — positive = A leads B",
                       gridcolor=_OB["border"], zeroline=False),
            yaxis=dict(title="Correlation", gridcolor=_OB["border"],
                       zeroline=False, range=[-1.05, 1.05]),
            margin=dict(l=40, r=8, t=30, b=40),
            showlegend=False,
        )
    )
    st.plotly_chart(fig, use_container_width=True, config=_plot_cfg())

    if abs(peak_corr) < 0.1:
        interp, c_interp = "No meaningful correlation detected.", _OB["text_dim"]
    elif peak_lag > 0:
        interp = f"{metric_a} leads {metric_b} by ~{peak_lag}d  (r={peak_corr:.2f}) — A fires first."
        c_interp = _OB["amber"]
    elif peak_lag < 0:
        interp = f"{metric_b} leads {metric_a} by ~{abs(peak_lag)}d  (r={peak_corr:.2f}) — B fires first."
        c_interp = _OB["accent"]
    else:
        interp, c_interp = f"Metrics co-fire simultaneously (r={peak_corr:.2f}).", _OB["green"]

    st.markdown(
        f"<div style='font-family:\"Roboto Mono\",monospace;font-size:11px;"
        f"color:{c_interp};padding:8px 0;'>{interp}</div>",
        unsafe_allow_html=True,
    )

    st.markdown(_section("DATES WHEN BOTH METRICS WERE STRESSED"), unsafe_allow_html=True)
    both_stressed = pivot[
        (pivot[metric_a].isin(["AMBER", "RED"])) &
        (pivot[metric_b].isin(["AMBER", "RED"]))
    ].copy()

    if both_stressed.empty:
        st.caption("No dates with both metrics stressed.")
    else:
        st.caption(f"{len(both_stressed)} scan dates with both stressed")
        rows_h = ""
        for d, row in both_stressed.tail(50).sort_index(ascending=False).iterrows():
            ca = _SIG_COLOR.get(row[metric_a], _OB["na"])
            cb = _SIG_COLOR.get(row[metric_b], _OB["na"])
            rows_h += (
                f"<tr>"
                f"<td style='padding:2px 8px;color:{_OB['text_dim']};'>{d}</td>"
                f"<td style='padding:2px 8px;color:{ca};font-weight:bold;'>{row[metric_a]}</td>"
                f"<td style='padding:2px 8px;color:{cb};font-weight:bold;'>{row[metric_b]}</td>"
                f"</tr>"
            )
        bdr = _OB['border']
        t_lbl = _OB['text_label']
        st.markdown(
            f"<div style='overflow-y:auto;max-height:300px;'>"
            f"<table style='width:100%;border-collapse:collapse;"
            f"font-family:\"Roboto Mono\",monospace;font-size:10px;'>"
            f"<thead><tr style='color:{t_lbl};border-bottom:1px solid {bdr};'>"
            f"<th style='text-align:left;padding:2px 8px;'>DATE</th>"
            f"<th style='text-align:left;padding:2px 8px;'>{metric_a[:30]}</th>"
            f"<th style='text-align:left;padding:2px 8px;'>{metric_b[:30]}</th>"
            f"</tr></thead><tbody>{rows_h}</tbody></table></div>",
            unsafe_allow_html=True,
        )


# ─────────────────────────────────────────────────────────────────────────────
# 9.  DATA HEALTH
# ─────────────────────────────────────────────────────────────────────────────
def render_data_health() -> None:
    """Source reliability dashboard — fetch success/fail rates + stale metrics."""
    st.markdown(_section("DATA HEALTH — SOURCE RELIABILITY & STALENESS"), unsafe_allow_html=True)

    if not os.path.exists(_DB_PATH):
        st.info("Database not found.")
        return

    try:
        con = sqlite3.connect(_DB_PATH, timeout=10)
        rel = pd.read_sql_query(
            "SELECT source, fetch_ok, fetch_fail, last_ok_at, last_fail_at "
            "FROM source_reliability ORDER BY fetch_fail DESC",
            con,
        )
        stale = pd.read_sql_query(
            """
            SELECT m.name AS metric, o.is_stale
            FROM observations o
            JOIN metrics m ON m.metric_id = o.metric_id
            JOIN runs r ON r.run_id = o.run_id
            WHERE r.run_date = (SELECT MAX(run_date) FROM runs)
            """,
            con,
        )
        errs = pd.read_sql_query(
            "SELECT source, error_msg, created_at FROM fetch_errors "
            "ORDER BY created_at DESC LIMIT 100",
            con,
        )
        con.close()
    except Exception as e:
        st.warning(f"Could not load reliability data: {e}")
        return

    # ── Summary KPIs ──────────────────────────────────────────────────────────
    if not rel.empty:
        total_ok   = int(rel["fetch_ok"].sum())
        total_fail = int(rel["fetch_fail"].sum())
        total      = total_ok + total_fail
        ok_pct     = round(total_ok / max(total, 1) * 100, 1)
        n_stale    = int(stale["is_stale"].sum()) if not stale.empty else 0

        kc = st.columns(4)
        kpi_data = [
            ("TOTAL FETCHES",  f"{total:,}",      _OB["text"]),
            ("SUCCESS RATE",   f"{ok_pct}%",       _OB["green"] if ok_pct > 90 else _OB["amber"]),
            ("FAILED FETCHES", f"{total_fail:,}",  _OB["red"] if total_fail > 50 else _OB["amber"]),
            ("STALE METRICS",  str(n_stale),        _OB["amber"] if n_stale > 0 else _OB["green"]),
        ]
        bg_p = _OB['bg_panel']
        bdr  = _OB['border']
        t_dm = _OB['text_dim']
        for col, (label, val, color) in zip(kc, kpi_data):
            with col:
                st.markdown(
                    f"<div style='background:{bg_p};border:1px solid {bdr};"
                    f"padding:10px;text-align:center;font-family:\"Roboto Mono\",monospace;'>"
                    f"<div style='color:{t_dm};font-size:9px;letter-spacing:1px;'>{label}</div>"
                    f"<div style='color:{color};font-size:20px;font-weight:bold;margin-top:4px;'>{val}</div>"
                    f"</div>",
                    unsafe_allow_html=True,
                )

        st.markdown("<div style='margin-top:12px;'></div>", unsafe_allow_html=True)

        # ── Per-source reliability chart ──────────────────────────────────────
        st.markdown(_section("PER-SOURCE FETCH RELIABILITY"), unsafe_allow_html=True)
        rel["total"]  = rel["fetch_ok"] + rel["fetch_fail"]
        rel["ok_pct"] = (rel["fetch_ok"] / rel["total"].clip(lower=1) * 100).round(1)
        rel_s         = rel.sort_values("ok_pct")

        bar_colors_ok = [
            _OB["green"] if p >= 90 else (_OB["amber"] if p >= 70 else _OB["red"])
            for p in rel_s["ok_pct"]
        ]

        fig = go.Figure()
        fig.add_bar(name="OK",   x=rel_s["fetch_ok"].tolist(),   y=rel_s["source"].tolist(),
                    orientation="h", marker_color=bar_colors_ok,
                    hovertemplate="<b>%{y}</b><br>OK: %{x}<extra></extra>")
        fig.add_bar(name="FAIL", x=rel_s["fetch_fail"].tolist(), y=rel_s["source"].tolist(),
                    orientation="h", marker_color=_OB["red"],
                    hovertemplate="<b>%{y}</b><br>FAIL: %{x}<extra></extra>")
        fig.update_layout(
            **_dark_layout(
                barmode="stack",
                height=max(300, len(rel_s) * 20 + 60),
                xaxis=dict(title="Fetch count", gridcolor=_OB["border"], zeroline=False),
                yaxis=dict(gridcolor=_OB["border"], zeroline=False,
                           tickfont=dict(size=8)),
                margin=dict(l=200, r=8, t=30, b=30),
                legend=dict(orientation="h", y=1.05),
                showlegend=True,
            )
        )
        st.plotly_chart(fig, use_container_width=True, config=_plot_cfg())

        # ── Worst offenders table ─────────────────────────────────────────────
        st.markdown(_section("WORST OFFENDERS (HIGHEST FAIL COUNT)"), unsafe_allow_html=True)
        worst = rel[rel["fetch_fail"] > 0].sort_values("fetch_fail", ascending=False).head(15)
        if not worst.empty:
            rows_html_w = ""
            for _, r in worst.iterrows():
                pct     = round(r["fetch_ok"] / max(r["total"], 1) * 100, 1)
                pc      = _OB["red"] if pct < 70 else (_OB["amber"] if pct < 90 else _OB["green"])
                last_ok = str(r["last_ok_at"])[:16] if pd.notna(r["last_ok_at"]) else "never"
                rows_html_w += (
                    f"<tr>"
                    f"<td style='padding:3px 8px;color:{_OB['text']};'>{r['source']}</td>"
                    f"<td style='padding:3px 8px;color:{_OB['red']};'>{int(r['fetch_fail'])}</td>"
                    f"<td style='padding:3px 8px;color:{pc};'>{pct}%</td>"
                    f"<td style='padding:3px 8px;color:{_OB['text_dim']};'>{last_ok}</td>"
                    f"</tr>"
                )
            bdr2  = _OB['border']
            t_lbl = _OB['text_label']
            st.markdown(
                f"<table style='width:100%;border-collapse:collapse;"
                f"font-family:\"Roboto Mono\",monospace;font-size:10px;'>"
                f"<thead><tr style='color:{t_lbl};border-bottom:1px solid {bdr2};'>"
                f"<th style='text-align:left;padding:3px 8px;'>SOURCE</th>"
                f"<th style='text-align:left;padding:3px 8px;'>FAILS</th>"
                f"<th style='text-align:left;padding:3px 8px;'>OK%</th>"
                f"<th style='text-align:left;padding:3px 8px;'>LAST OK</th>"
                f"</tr></thead><tbody>{rows_html_w}</tbody></table>",
                unsafe_allow_html=True,
            )

    # ── Recent errors log ─────────────────────────────────────────────────────
    st.markdown(_section("RECENT FETCH ERRORS"), unsafe_allow_html=True)
    if errs.empty:
        st.caption("No errors on record.")
    else:
        st.caption(f"{len(errs)} most recent errors")
        rows_h = ""
        for _, r in errs.iterrows():
            ts  = str(r["created_at"])[:16]
            msg = str(r["error_msg"])[:120]
            rows_h += (
                f"<tr>"
                f"<td style='padding:2px 8px;color:{_OB['text_dim']};white-space:nowrap;'>{ts}</td>"
                f"<td style='padding:2px 8px;color:{_OB['amber']};'>{r['source']}</td>"
                f"<td style='padding:2px 8px;color:{_OB['text']};'>{msg}</td>"
                f"</tr>"
            )
        bdr3  = _OB['border']
        t_lbl = _OB['text_label']
        st.markdown(
            f"<div style='overflow-y:auto;max-height:320px;'>"
            f"<table style='width:100%;border-collapse:collapse;"
            f"font-family:\"Roboto Mono\",monospace;font-size:10px;'>"
            f"<thead><tr style='color:{t_lbl};border-bottom:1px solid {bdr3};'>"
            f"<th style='text-align:left;padding:2px 8px;'>TIME</th>"
            f"<th style='text-align:left;padding:2px 8px;'>SOURCE</th>"
            f"<th style='text-align:left;padding:2px 8px;'>ERROR</th>"
            f"</tr></thead><tbody>{rows_h}</tbody></table></div>",
            unsafe_allow_html=True,
        )

    # ── Stale metrics in latest run ───────────────────────────────────────────
    if not stale.empty and stale["is_stale"].sum() > 0:
        st.markdown(_section("STALE METRICS IN LATEST RUN"), unsafe_allow_html=True)
        stale_metrics = stale[stale["is_stale"] == 1]["metric"].tolist()
        bg_r = _OB['bg_raised']
        amb  = _OB['amber']
        st.markdown(
            " &nbsp; ".join(
                f"<span style='background:{bg_r};color:{amb};"
                f"font-family:\"Roboto Mono\",monospace;font-size:9px;"
                f"padding:2px 6px;border-radius:3px;'>{m}</span>"
                for m in stale_metrics
            ),
            unsafe_allow_html=True,
        )


# ─────────────────────────────────────────────────────────────────────────────
# 10.  METRIC DRILL-DOWN
# ─────────────────────────────────────────────────────────────────────────────
def render_metric_drilldown(all_df: pd.DataFrame) -> None:
    """Single-metric deep dive: signal history, value series, z-score, details log."""
    st.markdown(_section("METRIC DRILL-DOWN — SINGLE METRIC DEEP DIVE"), unsafe_allow_html=True)

    if all_df.empty:
        st.info("No data available.")
        return

    all_metrics = sorted(all_df["Metric"].unique().tolist())
    metric = st.selectbox("Select metric", all_metrics, key="_sv_dd_metric")

    mdf = all_df[all_df["Metric"] == metric].sort_values("Date").copy()

    if mdf.empty:
        st.info("No data for this metric.")
        return

    dates      = [str(d) for d in mdf["Date"]]
    signals    = mdf["Signal"].tolist()
    values_num = mdf["value_num"].tolist() if "value_num" in mdf.columns else [None] * len(mdf)
    details    = mdf["Details"].tolist() if "Details" in mdf.columns else [None] * len(mdf)

    sig_nums = [_SIG_RANK.get(s, 0) for s in signals]

    # ── Signal history bar chart ──────────────────────────────────────────────
    st.markdown(_section(f"SIGNAL HISTORY — {metric}"), unsafe_allow_html=True)
    bar_colors = [_SIG_COLOR.get(s, _OB["na"]) for s in signals]
    fig_sig = go.Figure(go.Bar(
        x=dates, y=sig_nums,
        marker_color=bar_colors,
        text=signals,
        hovertemplate="<b>%{x}</b><br>Signal: %{text}<extra></extra>",
    ))
    fig_sig.update_layout(
        **_dark_layout(
            height=180,
            yaxis=dict(tickvals=[0, 1, 2, 3],
                       ticktext=["N/A", "GREEN", "AMBER", "RED"],
                       gridcolor=_OB["border"], zeroline=False, range=[-0.2, 3.5]),
            xaxis=dict(gridcolor=_OB["border"], zeroline=False),
            margin=dict(l=60, r=8, t=20, b=30),
            showlegend=False,
        )
    )
    st.plotly_chart(fig_sig, use_container_width=True, config=_plot_cfg())

    # ── Summary stats ────────────────────────────────────────────────────────
    from collections import Counter
    counts  = Counter(signals)
    total_n = len(signals)
    sc_cols = st.columns(4)
    bg_p  = _OB['bg_panel']
    bdr   = _OB['border']
    t_dm  = _OB['text_dim']
    for col, sig in zip(sc_cols, ["RED", "AMBER", "GREEN", "N/A"]):
        n   = counts.get(sig, 0)
        pct = round(n / max(total_n, 1) * 100, 1)
        clr = _SIG_COLOR.get(sig, _OB["na"])
        with col:
            st.markdown(
                f"<div style='text-align:center;font-family:\"Roboto Mono\",monospace;"
                f"background:{bg_p};border:1px solid {bdr};padding:8px;'>"
                f"<div style='color:{t_dm};font-size:9px;'>{sig}</div>"
                f"<div style='color:{clr};font-size:16px;font-weight:bold;'>{n}</div>"
                f"<div style='color:{t_dm};font-size:9px;'>{pct}%</div>"
                f"</div>",
                unsafe_allow_html=True,
            )

    # Current streak
    streak_sig = signals[-1] if signals else None
    streak_n   = 0
    for s in reversed(signals):
        if s == streak_sig:
            streak_n += 1
        else:
            break
    if streak_sig and streak_sig not in ("GREEN", "N/A"):
        streak_clr = _SIG_COLOR.get(streak_sig, _OB["na"])
        st.markdown(
            f"<div style='font-family:\"Roboto Mono\",monospace;font-size:11px;"
            f"color:{streak_clr};margin-top:8px;'>"
            f"Current streak: {streak_sig} for {streak_n} consecutive scan(s)</div>",
            unsafe_allow_html=True,
        )

    # ── Numeric value time series ────────────────────────────────────────────
    has_values = any(
        v is not None and not (isinstance(v, float) and pd.isna(v))
        for v in values_num
    )
    if has_values:
        st.markdown(_section("VALUE TIME SERIES"), unsafe_allow_html=True)
        v_dates = [d for d, v in zip(dates, values_num)
                   if v is not None and not (isinstance(v, float) and pd.isna(v))]
        v_vals  = [v for v in values_num
                   if v is not None and not (isinstance(v, float) and pd.isna(v))]

        fig_val = go.Figure(go.Scatter(
            x=v_dates, y=v_vals,
            mode="lines+markers",
            line=dict(color=_OB["accent"], width=1.5),
            marker=dict(size=4, color=_OB["accent"]),
            hovertemplate="%{x}: %{y:.4g}<extra></extra>",
        ))
        sig_map = dict(zip(dates, signals))
        for d in v_dates:
            s = sig_map.get(d, "N/A")
            if s in ("RED", "AMBER"):
                fig_val.add_vline(x=d, line_color=_SIG_COLOR.get(s, _OB["na"]),
                                  line_width=1, opacity=0.15)

        fig_val.update_layout(
            **_dark_layout(
                height=220,
                yaxis=dict(gridcolor=_OB["border"], zeroline=False),
                xaxis=dict(gridcolor=_OB["border"], zeroline=False),
                margin=dict(l=50, r=8, t=20, b=30),
                showlegend=False,
            )
        )
        st.plotly_chart(fig_val, use_container_width=True, config=_plot_cfg())

    # ── Details log ─────────────────────────────────────────────────────────
    st.markdown(_section("RAW DETAILS LOG (NEWEST FIRST)"), unsafe_allow_html=True)
    rows_h = ""
    for d, s, det in zip(reversed(dates), reversed(signals), reversed(details)):
        sc    = _SIG_COLOR.get(s, _OB["na"])
        det_s = str(det)[:160] if det else "—"
        rows_h += (
            f"<tr>"
            f"<td style='padding:2px 8px;color:{_OB['text_dim']};white-space:nowrap;'>{d}</td>"
            f"<td style='padding:2px 8px;color:{sc};font-weight:bold;'>{s}</td>"
            f"<td style='padding:2px 8px;color:{_OB['text']};'>{det_s}</td>"
            f"</tr>"
        )
    bdr2  = _OB['border']
    t_lbl = _OB['text_label']
    st.markdown(
        f"<div style='overflow-y:auto;max-height:400px;'>"
        f"<table style='width:100%;border-collapse:collapse;"
        f"font-family:\"Roboto Mono\",monospace;font-size:10px;'>"
        f"<thead><tr style='color:{t_lbl};border-bottom:1px solid {bdr2};'>"
        f"<th style='text-align:left;padding:2px 8px;'>DATE</th>"
        f"<th style='text-align:left;padding:2px 8px;'>SIGNAL</th>"
        f"<th style='text-align:left;padding:2px 8px;'>DETAILS</th>"
        f"</tr></thead><tbody>{rows_h}</tbody></table></div>",
        unsafe_allow_html=True,
    )
