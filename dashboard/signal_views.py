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
