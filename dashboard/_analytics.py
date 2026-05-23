"""Dashboard analytics: charts, signal history, movers, pattern detection."""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from dashboard._constants import (
    OB, SIG_COLOR, CATEGORIES, CATEGORY_WEIGHTS, KNOWN_STUBS,
    COMPOSITE_EXCLUDED, SIG_PTS,
)
from dashboard._html import _html, _rgba, section_label, get_signal
from dashboard._compute import (
    _compute_score_history, _compute_category_scores, _compute_streaks,
    _compute_osint_market_divergence,
)

# ── Signal history heatmap ────────────────────────────────────────────────────
def render_signal_history(all_df) -> None:
    st.markdown(section_label("SIGNAL HISTORY — ALL METRICS ACROSS ALL SCAN DATES"), unsafe_allow_html=True)
    pivot = (
        all_df.pivot_table(index="Metric", columns="Date", values="Signal", aggfunc="first")
        .fillna("N/A")
    )
    dates   = sorted(pivot.columns)
    metrics = list(pivot.index)
    num_map = {"RED": 3, "AMBER": 2, "GREEN": 1, "N/A": 0}
    z    = [[num_map.get(pivot.loc[m, d], 0) for d in dates] for m in metrics]
    text = [[pivot.loc[m, d] for d in dates] for m in metrics]
    colorscale = [
        [0.00, OB["na_bg"]], [0.25, OB["na_bg"]],
        [0.26, OB["green_bg"]], [0.50, OB["green"]],
        [0.51, OB["amber_bg"]], [0.75, OB["amber"]],
        [0.76, OB["red_bg"]], [1.00, OB["red"]],
    ]
    fig = go.Figure(go.Heatmap(
        z=z, x=[str(d) for d in dates], y=metrics,
        text=text, texttemplate="%{text}",
        colorscale=colorscale, zmin=0, zmax=3,
        showscale=False, xgap=1, ygap=1,
        hovertemplate="<b>%{y}</b><br>%{x}<br>%{text}<extra></extra>",
    ))
    fig.update_layout(
        paper_bgcolor=OB["bg_panel"], plot_bgcolor=OB["bg_panel"],
        font=dict(family="Roboto Mono, monospace", color=OB["text_dim"], size=9),
        margin=dict(l=250, r=20, t=10, b=60),
        height=max(300, len(metrics) * 18),
        xaxis=dict(tickangle=-45, tickfont=dict(size=9), linecolor=OB["border"], showgrid=False),
        yaxis=dict(tickfont=dict(size=9), autorange="reversed", linecolor=OB["border"], showgrid=False),
    )
    st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})


# ── Time series ───────────────────────────────────────────────────────────────
def render_timeseries(all_df) -> None:
    st.markdown(section_label("METRIC TIME SERIES"), unsafe_allow_html=True)
    metrics  = sorted(all_df["Metric"].unique())
    selected = st.selectbox("Metric", metrics, key="ts_select", label_visibility="collapsed")
    sub = all_df[all_df["Metric"] == selected].copy().sort_values("Date")
    sub["Value"] = pd.to_numeric(sub["Details"].str.extract(r"([-\d\.]+)")[0], errors="coerce")
    sub = sub.dropna(subset=["Value"])
    if sub.empty:
        st.markdown(
            f'<div style="color:{OB["text_dim"]};font-family:Roboto Mono,monospace;'
            f'font-size:11px;padding:16px;">NO NUMERIC DATA</div>', unsafe_allow_html=True)
        return
    pt_colors = [SIG_COLOR.get(s, OB["na"]) for s in sub["Signal"]]
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=sub["Date"].astype(str), y=sub["Value"],
        mode="lines+markers",
        line=dict(color=OB["accent"], width=1.5),
        marker=dict(size=8, color=pt_colors, line=dict(width=1.5, color=OB["bg_panel"])),
        hovertemplate="<b>%{x}</b><br>%{y}<extra></extra>",
    ))
    fig.update_layout(
        paper_bgcolor=OB["bg_panel"], plot_bgcolor=OB["bg_surface"],
        font=dict(family="Roboto Mono, monospace", color=OB["text_dim"], size=10),
        margin=dict(l=50, r=20, t=28, b=40), height=260, showlegend=False,
        title=dict(text=(selected or "").upper(), x=0.01, xanchor="left",
                   font=dict(size=10, color=OB["text_label"])),
        xaxis=dict(showgrid=True, gridcolor=OB["border"], gridwidth=0.4,
                   zeroline=False, linecolor=OB["border"], tickangle=-30),
        yaxis=dict(showgrid=True, gridcolor=OB["border"], gridwidth=0.4,
                   zeroline=False, linecolor=OB["border"]),
    )
    st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})


# ── Analytics sub-renderers (called inside render_analytics column contexts) ──

def _chart_score_history(all_df: pd.DataFrame) -> None:
    st.markdown(
        f'<div style="font-family:Roboto Mono,monospace;font-size:8.5px;font-weight:700;'
        f'color:{OB["text_label"]};letter-spacing:.12em;margin:10px 0 4px;">'
        f'COMPOSITE STRESS SCORE — HISTORY</div>', unsafe_allow_html=True)
    score_hist = _compute_score_history(all_df)
    if not score_hist:
        st.markdown(
            f'<div style="color:{OB["text_dim"]};font-size:11px;'
            f'font-family:Roboto Mono,monospace;padding:12px;">'
            f'NO HISTORY — RUN MULTIPLE SCANS TO POPULATE</div>', unsafe_allow_html=True)
        return
    dates_sorted = sorted(score_hist.keys())
    scores = [score_hist[d] for d in dates_sorted]
    pt_colors = [OB["red"] if s >= 55 else OB["amber"] if s >= 10 else OB["green"] for s in scores]
    fig = go.Figure()
    fig.add_hrect(y0=55, y1=100, fillcolor=OB["red"],   opacity=0.08, line_width=0)
    fig.add_hrect(y0=30, y1=55,  fillcolor=OB["amber"], opacity=0.07, line_width=0)
    fig.add_hrect(y0=10, y1=30,  fillcolor=OB["amber"], opacity=0.04, line_width=0)
    fig.add_hrect(y0=0,  y1=10,  fillcolor=OB["green"], opacity=0.06, line_width=0)
    for y, label, col in [(55, "CRITICAL", OB["red"]), (30, "ELEVATED", OB["amber"]),
                           (10, "MODERATE", OB["amber"])]:
        fig.add_hline(y=y, line_dash="dot", line_color=col, line_width=0.7,
                      annotation_text=label, annotation_position="right",
                      annotation_font=dict(size=8, color=col))
    fig.add_trace(go.Scatter(
        x=[str(d) for d in dates_sorted], y=scores, mode="lines+markers",
        line=dict(color=OB["accent"], width=2),
        marker=dict(size=7, color=pt_colors, line=dict(width=1, color=OB["bg_panel"])),
        hovertemplate="<b>%{x}</b><br>Score: %{y}<extra></extra>",
    ))
    fig.update_layout(
        paper_bgcolor=OB["bg_panel"], plot_bgcolor=OB["bg_surface"],
        font=dict(family="Roboto Mono, monospace", color=OB["text_dim"], size=10),
        margin=dict(l=40, r=90, t=10, b=40), height=220, showlegend=False,
        yaxis=dict(range=[0, 100], showgrid=True, gridcolor=OB["border"],
                   gridwidth=0.4, zeroline=False),
        xaxis=dict(showgrid=False, zeroline=False, tickangle=-30),
    )
    st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})


def _chart_category_radar(latest_df: pd.DataFrame) -> None:
    st.markdown(
        f'<div style="font-family:Roboto Mono,monospace;font-size:8.5px;font-weight:700;'
        f'color:{OB["text_label"]};letter-spacing:.12em;margin:10px 0 4px;">'
        f'CATEGORY STRESS RADAR</div>', unsafe_allow_html=True)
    cat_scores = _compute_category_scores(latest_df)
    cats = list(cat_scores.keys())
    vals = [cat_scores[c] for c in cats]
    fig2 = go.Figure()
    fig2.add_trace(go.Scatterpolar(
        r=vals + [vals[0]], theta=cats + [cats[0]],
        fill="toself", fillcolor=_rgba(OB["red"], 0.13),
        line=dict(color=OB["accent"], width=1.5),
        hovertemplate="<b>%{theta}</b><br>Score: %{r}<extra></extra>",
    ))
    fig2.update_layout(
        paper_bgcolor=OB["bg_panel"],
        polar=dict(
            bgcolor=OB["bg_surface"],
            radialaxis=dict(visible=True, range=[0, 100], tickfont=dict(size=7),
                            gridcolor=OB["border"], linecolor=OB["border"]),
            angularaxis=dict(tickfont=dict(size=7.5), linecolor=OB["border"],
                             gridcolor=OB["border"]),
        ),
        font=dict(family="Roboto Mono, monospace", color=OB["text_label"], size=8),
        margin=dict(l=20, r=20, t=20, b=20), height=320, showlegend=False,
    )
    st.plotly_chart(fig2, use_container_width=True, config={"displayModeBar": False})


def _chart_score_attribution(latest_df: pd.DataFrame) -> None:
    st.markdown(
        f'<div style="font-family:Roboto Mono,monospace;font-size:8.5px;font-weight:700;'
        f'color:{OB["text_label"]};letter-spacing:.12em;margin:10px 0 4px;">'
        f'SCORE ATTRIBUTION BY CATEGORY</div>', unsafe_allow_html=True)
    lk = dict(zip(latest_df["Metric"], latest_df["Signal"]))
    contrib = {}
    for cat, metrics in CATEGORIES.items():
        w = CATEGORY_WEIGHTS.get(cat, 1.0)
        cnt = pts = 0
        for m in metrics:
            if m not in KNOWN_STUBS:
                cnt += 1
                pts += SIG_PTS.get(lk.get(m, "N/A"), 0)
        contrib[cat] = round((pts / max(cnt, 1)) * w / 100, 2)
    sorted_cats = sorted(contrib, key=lambda k: contrib.get(k) or 0, reverse=True)
    bar_vals = [contrib[c] for c in sorted_cats]
    bar_colors = [OB["red"] if v >= 55 else OB["amber"] if v >= 25 else OB["green"] for v in bar_vals]
    fig3 = go.Figure(go.Bar(
        x=bar_vals, y=sorted_cats, orientation="h",
        marker_color=bar_colors,
        text=[f"{v:.2f}" for v in bar_vals], textposition="outside",
        textfont=dict(size=8, color=OB["text_dim"]),
        hovertemplate="<b>%{y}</b><br>Contribution: %{x:.2f}<extra></extra>",
    ))
    fig3.update_layout(
        paper_bgcolor=OB["bg_panel"], plot_bgcolor=OB["bg_surface"],
        font=dict(family="Roboto Mono, monospace", color=OB["text_dim"], size=8),
        margin=dict(l=10, r=50, t=10, b=10), height=320, showlegend=False,
        xaxis=dict(showgrid=True, gridcolor=OB["border"], gridwidth=0.4, zeroline=True,
                   zerolinecolor=OB["border"]),
        yaxis=dict(showgrid=False, zeroline=False, tickfont=dict(size=7.5)),
    )
    st.plotly_chart(fig3, use_container_width=True, config={"displayModeBar": False})


def _render_osint_divergence_panel(latest_df: pd.DataFrame) -> None:
    div_list, market_avg, osint_avg = _compute_osint_market_divergence(latest_df)
    divergence_score = osint_avg - market_avg
    if divergence_score >= 0.8:
        div_label, div_col = "OSINT LEADS MARKET — LEADING INDICATOR ACTIVE", OB["red"]
    elif divergence_score >= 0.4:
        div_label, div_col = "MILD DIVERGENCE — MONITOR", OB["amber"]
    elif divergence_score <= -0.8:
        div_label, div_col = "MARKET LEADS OSINT — POSSIBLE LAG", OB["amber"]
    else:
        div_label, div_col = "ALIGNED", OB["green"]
    st.markdown(_html(f"""
<div style="background:{OB['bg_panel']};border:1px solid {div_col}44;border-left:3px solid {div_col};
            padding:10px 14px;margin:12px 0 4px;">
  <span style="font-family:Roboto Mono,monospace;font-size:9px;font-weight:700;
               color:{OB['text']};letter-spacing:.12em;">OSINT / MARKET DIVERGENCE: </span>
  <span style="font-family:Roboto Mono,monospace;font-size:9px;font-weight:700;
               color:{div_col};">{div_label}</span>
  <span style="font-family:Roboto Mono,monospace;font-size:8px;color:{OB['text_dim']};margin-left:14px;">
    market rank avg: {market_avg:.2f} &nbsp;|&nbsp; osint rank avg: {osint_avg:.2f}</span>
</div>"""), unsafe_allow_html=True)
    if div_list:
        items_html = "".join(
            f'<span style="font-family:Roboto Mono,monospace;font-size:8px;'
            f'color:{SIG_COLOR.get(sig, OB["na"])};margin-right:16px;">◈ {m}</span>'
            for m, sig in div_list[:12]
        )
        st.markdown(_html(f'<div style="padding:5px 0 2px;">{items_html}</div>'), unsafe_allow_html=True)
    else:
        st.markdown(
            f'<div style="font-family:Roboto Mono,monospace;font-size:8.5px;'
            f'color:{OB["text_dim"]};padding:5px 0 2px;">NO SIGNIFICANT OSINT/MARKET DIVERGENCE DETECTED</div>',
            unsafe_allow_html=True)


def _chart_signal_distribution(all_df: pd.DataFrame) -> None:
    st.markdown(
        f'<div style="font-family:Roboto Mono,monospace;font-size:8.5px;font-weight:700;'
        f'color:{OB["text_label"]};letter-spacing:.12em;margin-bottom:4px;">'
        f'SIGNAL DISTRIBUTION OVER TIME</div>', unsafe_allow_html=True)
    if all_df.empty:
        st.markdown(
            f'<div style="color:{OB["text_dim"]};font-size:11px;font-family:Roboto Mono,monospace;'
            f'padding:12px;">NO HISTORY DATA YET</div>', unsafe_allow_html=True)
        return
    dist = all_df.groupby(["Date", "Signal"]).size().reset_index(name="Count")
    dates_u = sorted(dist["Date"].unique())
    def _sig_counts(sig):
        row = dist[dist["Signal"] == sig].set_index("Date")["Count"]
        return [int(row.get(d, 0)) for d in dates_u]
    fig_d = go.Figure()
    for sig, col in [("GREEN", OB["green"]), ("AMBER", OB["amber"]), ("RED", OB["red"])]:
        fig_d.add_trace(go.Bar(
            x=[str(d) for d in dates_u], y=_sig_counts(sig),
            name=sig, marker_color=col,
            hovertemplate=f"<b>%{{x}}</b><br>{sig}: %{{y}}<extra></extra>",
        ))
    fig_d.update_layout(
        barmode="stack",
        paper_bgcolor=OB["bg_panel"], plot_bgcolor=OB["bg_surface"],
        font=dict(family="Roboto Mono, monospace", color=OB["text_dim"], size=9),
        margin=dict(l=30, r=10, t=10, b=40), height=240,
        legend=dict(orientation="h", x=0, y=1.08, font=dict(size=8, color=OB["text_label"])),
        xaxis=dict(showgrid=False, zeroline=False, tickangle=-30),
        yaxis=dict(showgrid=True, gridcolor=OB["border"], gridwidth=0.4, zeroline=False),
    )
    st.plotly_chart(fig_d, use_container_width=True, config={"displayModeBar": False})


def _render_category_trend_table(all_df: pd.DataFrame, latest_df: pd.DataFrame) -> None:
    st.markdown(
        f'<div style="font-family:Roboto Mono,monospace;font-size:8.5px;font-weight:700;'
        f'color:{OB["text_label"]};letter-spacing:.12em;margin-bottom:4px;">'
        f'CATEGORY TREND (vs PRIOR SCAN)</div>', unsafe_allow_html=True)
    dates_all = sorted(all_df["Date"].unique())
    cat_scores_now = _compute_category_scores(latest_df)
    cat_scores_prior = _compute_category_scores(all_df[all_df["Date"] == dates_all[-2]]) if len(dates_all) >= 2 else {}
    rows_delta = ""
    for cat in CATEGORIES:
        now_s   = cat_scores_now.get(cat, 0)
        prior_s = cat_scores_prior.get(cat, 0)
        delta_v = now_s - prior_s
        if delta_v > 5:
            delta_str = f'<span style="color:{OB["red"]};">+{delta_v}</span>'
        elif delta_v < -5:
            delta_str = f'<span style="color:{OB["green"]};">{delta_v}</span>'
        else:
            delta_str = f'<span style="color:{OB["text_dim"]};">{delta_v:+d}</span>'
        bar_c = OB["red"] if now_s >= 55 else OB["amber"] if now_s >= 25 else OB["green"]
        bar_w = max(now_s, 2)
        rows_delta += (
            f'<tr>'
            f'<td style="font-family:Roboto Mono,monospace;font-size:8px;color:{OB["text_label"]};'
            f'padding:3px 6px;white-space:nowrap;">{cat}</td>'
            f'<td style="padding:3px 6px;min-width:80px;">'
            f'<div style="background:{bar_c}33;border-radius:1px;height:6px;'
            f'width:{bar_w}%;max-width:100%;"></div></td>'
            f'<td style="font-family:Roboto Mono,monospace;font-size:8px;color:{bar_c};'
            f'padding:3px 6px;text-align:right;">{now_s}</td>'
            f'<td style="font-family:Roboto Mono,monospace;font-size:8px;'
            f'padding:3px 6px;text-align:right;">{delta_str}</td>'
            f'</tr>'
        )
    th_s = (f'style="font-family:Roboto Mono,monospace;font-size:7.5px;color:{OB["text_dim"]};'
            f'letter-spacing:.14em;padding:3px 6px;background:{OB["bg_surface"]};'
            f'border-bottom:1px solid {OB["border"]};text-align:left;"')
    st.markdown(_html(f"""
<div style="background:{OB['bg_panel']};border:1px solid {OB['border']};
            overflow:auto;max-height:240px;">
  <table style="width:100%;border-collapse:collapse;">
    <thead><tr>
      <th {th_s}>CATEGORY</th><th {th_s}></th>
      <th {th_s} style="text-align:right;">SCORE</th>
      <th {th_s} style="text-align:right;">Δ</th>
    </tr></thead>
    <tbody>{rows_delta}</tbody>
  </table>
</div>"""), unsafe_allow_html=True)


def _render_streak_leaderboard(streaks: dict, latest_df: pd.DataFrame) -> None:
    st.markdown(
        f'<div style="font-family:Roboto Mono,monospace;font-size:8.5px;font-weight:700;'
        f'color:{OB["text_label"]};letter-spacing:.12em;margin:14px 0 4px;">'
        f'LONGEST RUNNING ALERTS</div>', unsafe_allow_html=True)
    top_streaks = sorted(
        [(m, n) for m, n in streaks.items() if n >= 2],
        key=lambda x: x[1], reverse=True,
    )[:12]
    if top_streaks:
        lk = dict(zip(latest_df["Metric"], latest_df["Signal"]))
        pills = "".join(
            f'<span style="font-family:Roboto Mono,monospace;font-size:8px;'
            f'color:{SIG_COLOR.get(lk.get(m,"N/A"), OB["na"])};'
            f'border:1px solid {SIG_COLOR.get(lk.get(m,"N/A"), OB["na"])}55;'
            f'padding:3px 8px;margin:3px 4px 3px 0;display:inline-block;">'
            f'{m} <span style="opacity:0.65;">×{n}d</span></span>'
            for m, n in top_streaks
        )
        st.markdown(_html(f'<div style="padding:4px 0 8px;">{pills}</div>'), unsafe_allow_html=True)
    else:
        st.markdown(
            f'<div style="font-family:Roboto Mono,monospace;font-size:8.5px;'
            f'color:{OB["text_dim"]};padding:4px 0 8px;">NO PERSISTENT ALERTS — ALL SIGNALS GREEN OR SINGLE-SCAN</div>',
            unsafe_allow_html=True)


# ── Analytics panel ───────────────────────────────────────────────────────────
def render_analytics(all_df, latest_df) -> None:
    st.markdown(section_label("COMPOSITE ANALYTICS"), unsafe_allow_html=True)
    streaks = _compute_streaks(all_df)

    _chart_score_history(all_df)

    col1, col2 = st.columns(2)
    with col1:
        _chart_category_radar(latest_df)
    with col2:
        _chart_score_attribution(latest_df)

    _render_osint_divergence_panel(latest_df)

    st.markdown("<div style='margin-top:14px;'></div>", unsafe_allow_html=True)
    col_a, col_b = st.columns(2)
    with col_a:
        _chart_signal_distribution(all_df)
    with col_b:
        _render_category_trend_table(all_df, latest_df)

    _render_streak_leaderboard(streaks, latest_df)


# ── Movers panel ─────────────────────────────────────────────────────────────
def render_movers(deltas: dict, latest_df) -> None:
    """Compact panel showing top deteriorating/improving metrics since last scan."""
    if not deltas:
        return
    lk = dict(zip(latest_df["Metric"], latest_df["Signal"]))
    det_lk = dict(zip(latest_df["Metric"], latest_df["Details"]))
    deteriorating = [m for m, d in deltas.items() if d == "↑" and lk.get(m) in ("RED", "AMBER")]
    improving     = [m for m, d in deltas.items() if d == "↓"]
    if not deteriorating and not improving:
        return

    def _pill(m, sig):
        c = SIG_COLOR.get(sig, OB["na"])
        short = (m[:28] + "…") if len(m) > 28 else m
        det = str(det_lk.get(m, ""))[:55]
        return (
            f'<div style="font-family:Roboto Mono,monospace;font-size:8px;'
            f'border-left:2px solid {c};padding:3px 8px;margin-bottom:4px;'
            f'background:{c}0d;" title="{det}">'
            f'<span style="color:{c};font-weight:700;">{short}</span>'
            f'<span style="color:{OB["text_dim"]};font-size:7.5px;margin-left:6px;">{det}</span>'
            f'</div>'
        )

    col1, col2 = st.columns(2)
    with col1:
        if deteriorating:
            st.markdown(
                f'<div style="font-family:Roboto Mono,monospace;font-size:8px;font-weight:700;'
                f'color:{OB["red"]};letter-spacing:.14em;margin:8px 0 4px;">'
                f'↑ DETERIORATING SINCE LAST SCAN ({len(deteriorating)})</div>',
                unsafe_allow_html=True)
            html = "".join(_pill(m, lk.get(m, "N/A")) for m in deteriorating[:6])
            st.markdown(_html(html), unsafe_allow_html=True)
    with col2:
        if improving:
            st.markdown(
                f'<div style="font-family:Roboto Mono,monospace;font-size:8px;font-weight:700;'
                f'color:{OB["green"]};letter-spacing:.14em;margin:8px 0 4px;">'
                f'↓ IMPROVING SINCE LAST SCAN ({len(improving)})</div>',
                unsafe_allow_html=True)
            html = "".join(_pill(m, lk.get(m, "N/A")) for m in improving[:6])
            st.markdown(_html(html), unsafe_allow_html=True)


# ── Pattern detection (pure — no Streamlit calls) ────────────────────────────
def _detect_patterns(
    lookup: dict[str, str],
    red_metrics: list[str],
    amber_metrics: list[str],
) -> list[tuple[str, str, str]]:
    """Return list of (name, color, description) pattern tuples from the current signal state."""
    patterns: list[tuple[str, str, str]] = []

    # Carry unwind / carry stress
    usdjpy_sig        = get_signal("USD/JPY (carry proxy)", lookup)
    sofr_effr_sig     = get_signal("SOFR – EFFR spread", lookup)
    fed_bs_sig        = get_signal("Fed balance sheet WoW delta", lookup)
    liquidity_stress  = sofr_effr_sig in ("RED", "AMBER") or fed_bs_sig in ("RED", "AMBER")
    vix_c_red         = get_signal("VIX curve (M1 vs M2)", lookup) == "RED"
    curve_red         = get_signal("2s10s yield curve", lookup) == "RED"
    move_red_c        = get_signal("MOVE (Treasury volatility)", lookup) == "RED"
    carry_conds       = sum([vix_c_red, curve_red, move_red_c, liquidity_stress])
    jpy_amb           = any("JPY" in m or "JGB" in m for m in amber_metrics)
    if usdjpy_sig == "RED" and carry_conds >= 2:
        patterns.append(("CARRY UNWIND", OB["red"],
            "Active JPY carry unwind — USD/JPY below critical support (<140). "
            "Multi-factor confirmation: 2+ of {VIX RED, 2s10s RED, MOVE RED, liquidity stress}. "
            "Watch Nikkei for forced liquidation cascade. Cross-asset correlation risk elevated — "
            "EM equities and credit reprice sharply when JPY carry reverses."))
    elif jpy_amb:
        patterns.append(("CARRY STRESS", OB["amber"],
            "JGB / JPY stress accumulating. BOJ policy normalisation creating structural "
            "headwind for the global carry trade. Monitor USD/JPY 140 as tripwire."))

    # Breadth deterioration
    if any("breadth" in m.lower() for m in red_metrics):
        patterns.append(("BREADTH DETERIORATION", OB["red"],
            "Market leadership narrowing — equal-weight underperforming cap-weight. "
            "Historically precedes index-level corrections of 5–15% within 6 weeks. "
            "Watch ARKK/QQQ divergence as risk appetite proxy."))

    # Credit stress cluster
    credit_stress = sum(1 for m in red_metrics + amber_metrics
                        if any(x in m for x in ["OAS", "spread", "credit"]))
    if credit_stress >= 3:
        patterns.append(("CREDIT STRESS CLUSTER", OB["red"],
            f"{credit_stress} credit metrics in alert. HY/IG spread widening signals "
            "deteriorating issuer quality and/or risk-off positioning. "
            "Fallen-angel cliff (BBB OAS) warrants close monitoring."))
    elif credit_stress >= 1:
        patterns.append(("CREDIT CAUTION", OB["amber"],
            "Select credit spreads elevated. Not systemic yet, but widen further and "
            "funding markets will reprice. Watch CP-TBill spread for bank funding stress."))

    # Funding / reserve scarcity
    funding_stress = any(get_signal(m, lookup) in ("RED", "AMBER")
                         for m in CATEGORIES["FUNDING PLUMBING"])
    reserves_sig = get_signal("Bank reserves (WRESBAL)", lookup)
    if reserves_sig == "RED":
        patterns.append(("RESERVE SCARCITY", OB["red"],
            "Bank reserves below post-BTFP scarcity threshold (<$3.0T). "
            "Overnight funding markets vulnerable to rate spikes. SRF activation possible."))
    elif funding_stress:
        patterns.append(("FUNDING PRESSURE", OB["amber"],
            "Funding plumbing showing early-stage stress. SOFR-EFFR or RRP anomalies "
            "suggest balance-sheet constraints. Watch for repo rate spikes intraday."))

    # Vol / tail hedging
    if any(m in red_metrics for m in ["SPX skew slope", "VVIX (vol-of-VIX)", "SKEW (tail risk)"]):
        patterns.append(("VOL HEDGING DEMAND", OB["red"],
            "Tail hedging demand elevated — skew / VVIX at stress levels. "
            "Suggests institutional positioning for a large down-move. "
            "Options dealers may be short gamma; gaps and intraday moves will be amplified."))

    # BDI + withholding tax confluence
    bdi_sig = get_signal("Baltic Dry Index (BDI)", lookup)
    tax_sig = get_signal("Withheld tax receipts WoW%", lookup)
    if bdi_sig == "RED" and tax_sig in ("RED", "AMBER"):
        patterns.append(("GLOBAL DEMAND CONTRACTION", OB["red"],
            "Baltic Dry collapse + withholding tax weakness = simultaneous goods demand "
            "and employment income contraction. Historically precedes GDP recession "
            "confirmation by 1-2 quarters."))

    # Google Trends retail stress
    if get_signal("Google Trends stress signal", lookup) in ("RED", "AMBER"):
        patterns.append(("RETAIL STRESS SEARCH SPIKE", OB["amber"],
            "Google search interest for financial stress terms elevated vs 52-week baseline. "
            "SVB 2023: 'bank run' spiked 4 days before collapse. Monitor for institution-specific "
            "search clustering."))

    # BTC funding + VVIX leverage unwind
    if (get_signal("BTC perp funding rate", lookup) in ("RED", "AMBER") and
            get_signal("VVIX (vol-of-VIX)", lookup) in ("RED", "AMBER")):
        patterns.append(("LEVERAGE UNWIND SIGNAL", OB["amber"],
            "BTC perp funding anomaly + elevated VVIX = crowded leverage unwinding across "
            "risk assets simultaneously. Crypto perp funding historically leads equity vol "
            "spikes by 12-48 hours."))

    # EDGAR going concern + HY OAS
    if (get_signal("SEC going concern filings (30d)", lookup) in ("RED", "AMBER") and
            get_signal("HY OAS", lookup) in ("RED", "AMBER")):
        patterns.append(("CREDIT DETERIORATION BROADENING", OB["red"],
            "Going concern filings clustering simultaneously with HY spread widening = "
            "credit stress moving from market pricing into actual corporate distress. "
            "Fallen-angel and default cycle risk elevated."))

    # Withholding tax employment lead
    if tax_sig == "RED":
        patterns.append(("EMPLOYMENT INCOME CONTRACTION", OB["red"],
            "Withheld income/employment taxes running materially below prior period. "
            "This data leads official BLS payrolls by 2-3 weeks — potential negative "
            "payrolls surprise. Fed forward guidance may need repricing."))

    return patterns


