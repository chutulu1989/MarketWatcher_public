"""
dashboard/_compute.py — pure analytics/compute functions.

No Streamlit imports. Depends on _constants and _html only.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Tuple

import pandas as pd

from dashboard._constants import (
    CATEGORIES, CATEGORY_WEIGHTS, COMPOSITE_EXCLUDED,
    KNOWN_STUBS, METRIC_STALENESS, SIG_PTS, SIG_RANK,
)
from dashboard._html import get_signal


def get_signal_deltas(frames: dict) -> dict:
    """Compare latest run to prior run. Returns {metric: '→'|'↑'|'↓'}."""
    dates = sorted(frames.keys())
    if len(dates) < 2:
        return {}
    latest = dict(zip(frames[dates[-1]]["Metric"], frames[dates[-1]]["Signal"]))
    prior  = dict(zip(frames[dates[-2]]["Metric"], frames[dates[-2]]["Signal"]))
    rank   = SIG_RANK
    deltas = {}
    for m in latest:
        r_now  = rank.get(latest.get(m, "N/A"), 0)
        r_prev = rank.get(prior.get(m, "N/A"), 0)
        if r_now > r_prev:
            deltas[m] = "↑"   # deteriorating
        elif r_now < r_prev:
            deltas[m] = "↓"   # improving
        else:
            deltas[m] = "→"
    return deltas


def _compute_score_history(all_df: pd.DataFrame) -> dict:
    """Return {date: weighted_score_int} for every scan date in all_df.
    N/A metrics are excluded from the denominator so data outages don't suppress the score."""
    sig_pts = SIG_PTS
    result = {}
    for date, grp in all_df.groupby("Date"):
        lk = dict(zip(grp["Metric"], grp["Signal"]))
        total_w = total_s = 0.0
        for cat, metrics in CATEGORIES.items():
            w = CATEGORY_WEIGHTS.get(cat, 1.0)
            if w == 0.0:
                continue
            for m in metrics:
                if m in KNOWN_STUBS or m in COMPOSITE_EXCLUDED:
                    continue
                sig = lk.get(m, "N/A")
                if sig == "N/A":
                    continue
                total_w += w
                total_s += w * sig_pts.get(sig, 0)
        result[date] = int(total_s / max(total_w, 1))
    return result


def _compute_category_scores(latest_df: pd.DataFrame) -> dict:
    """Return {cat: 0-100 score} for latest scan. N/A metrics excluded from denominator."""
    sig_pts = SIG_PTS
    lk = dict(zip(latest_df["Metric"], latest_df["Signal"]))
    result = {}
    for cat, metrics in CATEGORIES.items():
        pts = cnt = 0
        for m in metrics:
            if m in KNOWN_STUBS or m in COMPOSITE_EXCLUDED:
                continue
            sig = lk.get(m, "N/A")
            if sig == "N/A":
                continue
            pts += sig_pts.get(sig, 0)
            cnt += 1
        result[cat] = int(pts / max(cnt, 1))
    return result


def _compute_streaks(all_df: pd.DataFrame) -> dict:
    """Return {metric: consecutive_scan_count} for current signal streak (RED/AMBER only)."""
    dates = sorted(all_df["Date"].unique())
    if not dates:
        return {}
    streaks = {}
    for m in all_df["Metric"].unique():
        sub = all_df[all_df["Metric"] == m].sort_values("Date")
        sig_by_date = dict(zip(sub["Date"], sub["Signal"]))
        current_sig = sig_by_date.get(dates[-1])
        if current_sig not in ("RED", "AMBER"):
            streaks[m] = 0
            continue
        count = 0
        for d in reversed(dates):
            if sig_by_date.get(d) == current_sig:
                count += 1
            else:
                break
        streaks[m] = count
    return streaks


def _compute_osint_market_divergence(
    latest_df: pd.DataFrame,
) -> tuple[list[tuple[str, str]], float, float]:
    """Compare OSINT/alt signals vs. core market signals.
    Returns (divergences_list, market_avg_rank, osint_avg_rank)."""
    lk = dict(zip(latest_df["Metric"], latest_df["Signal"]))
    rank = SIG_RANK
    market_cats = {"FUNDING PLUMBING", "CREDIT / SPREADS", "RATES / YIELD CURVE",
                   "VOLATILITY / TAIL", "JPY / CARRY", "EQUITY BREADTH"}
    osint_cats  = {"OSINT / ALT DATA", "ADVANCED", "CONTEXT SIGNALS"}

    def cat_avg(cats):
        scores = [rank.get(lk.get(m, "N/A"), 0)
                  for cat in cats for m in CATEGORIES.get(cat, [])
                  if m not in KNOWN_STUBS]
        return sum(scores) / max(len(scores), 1)

    market_avg = cat_avg(market_cats)
    osint_avg  = cat_avg(osint_cats)
    divergences = [
        (m, sig)
        for cat in osint_cats
        for m in CATEGORIES.get(cat, [])
        if m not in KNOWN_STUBS
        for sig in [lk.get(m, "N/A")]
        if sig in ("RED", "AMBER") and rank[sig] > market_avg
    ]
    return divergences, market_avg, osint_avg


def compute_weighted_score(latest_df: pd.DataFrame, lookup: dict) -> int:
    """Factor-weighted composite stress score (0–100). N/A metrics excluded from denominator."""
    sig_pts = SIG_PTS
    total_w = 0.0
    total_s = 0.0
    for cat, metrics in CATEGORIES.items():
        w = CATEGORY_WEIGHTS.get(cat, 1.0)
        if w == 0.0:
            continue
        for m in metrics:
            if m in KNOWN_STUBS or m in COMPOSITE_EXCLUDED:
                continue
            sig = get_signal(m, lookup)
            if sig == "N/A":
                continue
            total_w += w
            total_s += w * sig_pts.get(sig, 0)
    return int(total_s / max(total_w, 1))


def compute_score_with_coverage(lookup: dict) -> Tuple[int, int, int]:
    """Return (weighted_score, n_valid, n_total_eligible).

    n_valid: metrics that contributed to the score (non-N/A, non-stub, non-excluded).
    n_total_eligible: all metrics that would contribute if data were available.
    Use for displaying 'Score: 34 | 62/78 metrics'.
    """
    sig_pts = SIG_PTS
    total_w = 0.0
    total_s = 0.0
    n_valid = 0
    n_total = 0
    for cat, metrics in CATEGORIES.items():
        w = CATEGORY_WEIGHTS.get(cat, 1.0)
        if w == 0.0:
            continue
        for m in metrics:
            if m in KNOWN_STUBS or m in COMPOSITE_EXCLUDED:
                continue
            n_total += 1
            sig = get_signal(m, lookup)
            if sig == "N/A":
                continue
            n_valid += 1
            total_w += w
            total_s += w * sig_pts.get(sig, 0)
    return int(total_s / max(total_w, 1)), n_valid, n_total


def get_staleness_label(metric: str, fetched_at) -> str:
    max_age = METRIC_STALENESS.get(metric)
    if max_age is None or not fetched_at:
        return ""
    try:
        ts = datetime.fromisoformat(str(fetched_at).replace("Z", "+00:00"))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        age_days = (datetime.now(timezone.utc) - ts).days
        if age_days >= 1:
            return f"{age_days}d"
    except Exception:
        pass
    return ""
