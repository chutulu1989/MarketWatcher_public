#!/usr/bin/env python3
"""
MarketWatcher — Signal Backtest Harness (BT-1 through BT-5)

BT-1  Weighted composite score quintiles vs SPY 5-day forward returns
BT-2  Auction tail RED lead-time vs forward equity stress
BT-3  COT positioning RED lead/lag at 5d / 10d / 20d / 30d windows
BT-4  SOFR-EFFR / BGCR / TGCR early-warning vs VIX spikes
BT-5  SOFR-EFFR threshold calibration (optimal RED/AMBER breakpoints)

Usage:
    py tools/backtest.py                         # all sections, 5d window
    py tools/backtest.py --section composite     # BT-1 only
    py tools/backtest.py --section auction       # BT-2 only
    py tools/backtest.py --section cot           # BT-3 only
    py tools/backtest.py --section sofr          # BT-4 only
    py tools/backtest.py --section threshold     # BT-5 only
    py tools/backtest.py --window 10 --since 2023-01-01
    py tools/backtest.py --tag-outcomes          # write SPY returns to DB

Output:
    Console: correlation tables, quintile stats, lead-time matrices
    File:    reports/backtest_YYYYMMDD.json
"""
from __future__ import annotations

import sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]

import argparse
import datetime as dt
import json
import os
import sqlite3
from pathlib import Path
from statistics import correlation, mean, stdev, median
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from db import DB_PATH, fmt_usd

# ── Constants ─────────────────────────────────────────────────────────────────

SIGNAL_SCORE = {"RED": 3, "AMBER": 1, "GREEN": 0, "N/A": 0}

# Metrics used per sub-analysis (names must match exactly what market_dashboard.py writes)
_AUCTION_METRICS = {
    "Auction health: 2Y", "Auction health: 10Y", "Auction health: 30Y",
    "Auction tail (2Y/10Y/30Y)", "UST repo fails", "OTR/OFTR 10Y spread",
}
_COT_METRICS = {
    "COT: 10Y Treasury spec net", "COT: JPY spec net", "COT: S&P 500 spec net",
    "COT: Gold spec net", "COT: EUR spec net",
}
_SOFR_METRICS = {
    "SOFR – EFFR spread",    # en-dash with spaces
    "SOFR–BGCR spread",      # en-dash no spaces
    "BGCR–TGCR spread",      # en-dash no spaces
    "SOFR daily volume",
    "FRA-OIS proxy (SOFR90-EFFR)",
}
_SOFR_EFFR_METRIC = "SOFR – EFFR spread"  # exact name for BT-5


# ── Database helpers ──────────────────────────────────────────────────────────

def load_signal_outcomes(since: str | None = None) -> list[dict]:
    """Pull weighted composite scores from signal_outcomes table."""
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    q = "SELECT run_date, composite_score, n_red, n_amber, spy_5d_return FROM signal_outcomes"
    params: tuple = ()
    if since:
        q += " WHERE run_date >= ?"
        params = (since,)
    q += " ORDER BY run_date"
    rows = con.execute(q, params).fetchall()
    con.close()
    return [dict(r) for r in rows]


def load_observations(since: str | None = None,
                      metrics: set[str] | None = None) -> list[dict]:
    """Return observations joined with run_date and metric_name."""
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    base = """
        SELECT r.run_date, m.name AS metric, o.signal, o.value_num
        FROM observations o
        JOIN runs r    ON o.run_id    = r.run_id
        JOIN metrics m ON o.metric_id = m.metric_id
    """
    conds, params = [], []
    if since:
        conds.append("r.run_date >= ?")
        params.append(since)
    if metrics:
        ph = ",".join("?" * len(metrics))
        conds.append(f"m.name IN ({ph})")
        params.extend(sorted(metrics))
    if conds:
        base += " WHERE " + " AND ".join(conds)
    base += " ORDER BY r.run_date"
    rows = con.execute(base, params).fetchall()
    con.close()
    return [dict(r) for r in rows]


def tag_spy_outcomes(forward_5d: dict[str, float | None]) -> int:
    """Write SPY 5d forward returns into signal_outcomes. Returns rows updated."""
    updated = 0
    con = sqlite3.connect(DB_PATH)
    for run_date, ret in forward_5d.items():
        if ret is None:
            continue
        cur = con.execute(
            "UPDATE signal_outcomes SET spy_5d_return=?, outcome_tagged=1 "
            "WHERE run_date=? AND outcome_tagged=0",
            (round(ret, 4), run_date),
        )
        updated += cur.rowcount
    con.commit()
    con.close()
    return updated


# ── Market data helpers ───────────────────────────────────────────────────────

def load_price_series(ticker: str, since: str | None = None) -> dict[str, float]:
    """Fetch daily close prices from yfinance. Returns {date_str: close}."""
    try:
        import yfinance as yf
        start = since or "2020-01-01"
        hist  = yf.Ticker(ticker).history(start=start, auto_adjust=True)
        if hist.empty:
            return {}
        idx = hist.index
        if hasattr(idx, "tz") and idx.tz is not None:
            idx = idx.tz_convert("UTC").tz_localize(None)
        return {d.strftime("%Y-%m-%d"): float(v) for d, v in zip(idx, hist["Close"])}
    except Exception as e:
        print(f"[WARN] {ticker} fetch failed: {e}")
        return {}


def spy_daily_returns(since: str | None = None) -> dict[str, float]:
    """Pull SPY daily pct returns. Returns {date_str: pct_change}."""
    prices = load_price_series("SPY", since=since)
    if not prices:
        return {}
    dates = sorted(prices)
    return {
        dates[i]: (prices[dates[i]] / prices[dates[i - 1]] - 1) * 100
        for i in range(1, len(dates))
    }


def compute_forward_returns(
    spy_daily: dict[str, float],
    window: int = 5,
) -> dict[str, float | None]:
    """Cumulative return over the next `window` trading days."""
    dates = sorted(spy_daily)
    result: dict[str, float | None] = {}
    for i, d in enumerate(dates):
        future = dates[i + 1 : i + 1 + window]
        if len(future) < max(1, window // 2):
            result[d] = None
        else:
            cum = 1.0
            for fd in future:
                pct = spy_daily.get(fd)
                if pct is not None:
                    cum *= 1 + pct / 100
            result[d] = (cum - 1) * 100
    return result


# ── BT-1: Weighted composite quintile analysis ────────────────────────────────

def bt1_composite_vs_spy(
    outcomes: list[dict],
    forward_5d: dict[str, float | None],
    window: int,
) -> dict:
    """
    Quintile analysis of weighted composite_score vs SPY forward returns.
    Q1 = lowest stress quintile, Q5 = highest stress quintile.
    """
    pairs: list[tuple[int, float]] = []
    for o in outcomes:
        ret = forward_5d.get(o["run_date"]) or o.get("spy_5d_return")
        if ret is not None:
            pairs.append((int(o["composite_score"]), float(ret)))

    result: dict = {"n_pairs": len(pairs), "window_days": window}

    if len(pairs) < 10:
        result["note"] = f"Only {len(pairs)} paired obs — run historical_backfill.py first"
        return result

    pairs.sort(key=lambda x: x[0])
    n = len(pairs)
    q_size = n // 5

    quintiles = []
    for q in range(5):
        lo = q * q_size
        hi = (q + 1) * q_size if q < 4 else n
        chunk = pairs[lo:hi]
        scores = [x[0] for x in chunk]
        rets   = [x[1] for x in chunk]
        neg2   = sum(1 for r in rets if r < -2.0) / len(rets) * 100
        pos2   = sum(1 for r in rets if r > +2.0) / len(rets) * 100
        quintiles.append({
            "quintile":       q + 1,
            "n":              len(chunk),
            "score_range":    (min(scores), max(scores)),
            "avg_fwd_ret":    round(mean(rets), 2),
            "pct_days_neg2":  round(neg2, 1),
            "pct_days_pos2":  round(pos2, 1),
        })
    result["quintiles"] = quintiles

    scores_v = [x[0] for x in pairs]
    rets_v   = [x[1] for x in pairs]
    try:
        r = correlation(scores_v, rets_v)
        result["pearson_r"] = round(r, 4)
        result["interpretation"] = _interpret_corr(r)
    except Exception:
        result["pearson_r"] = None

    # Information coefficient: fraction of high-stress (Q5) days where SPY fell
    q5_rets = [x[1] for x in pairs[n - q_size :]]
    q1_rets = [x[1] for x in pairs[:q_size]]
    result["q5_vs_q1_spread"] = round(mean(q5_rets) - mean(q1_rets), 2)
    result["q5_neg_rate_pct"] = round(sum(1 for r in q5_rets if r < 0) / len(q5_rets) * 100, 1)
    result["q1_pos_rate_pct"] = round(sum(1 for r in q1_rets if r > 0) / len(q1_rets) * 100, 1)

    return result


def _interpret_corr(corr: float | None) -> str:
    if corr is None:
        return "insufficient data"
    if corr < -0.3:
        return "STRONG NEGATIVE — high stress predicts lower returns (signal works)"
    if corr < -0.15:
        return "MODERATE NEGATIVE — directionally correct"
    if corr < 0.0:
        return "WEAK NEGATIVE — mild directional signal"
    if corr < 0.15:
        return "NEAR ZERO — no predictive value"
    return "POSITIVE — high stress predicts higher returns (counter-intuitive)"


# ── BT-2: Auction tail RED lead-time ─────────────────────────────────────────

def bt2_auction_lead_time(
    obs: list[dict],
    forward_5d: dict[str, float | None],
    vix_daily: dict[str, float],
    window: int,
) -> dict:
    """
    For each auction-metric RED day: avg SPY forward return vs non-RED baseline.
    Also: median days to VIX > 25 after a RED auction signal.
    """
    result: dict = {}
    by_metric: dict[str, dict] = {}

    red_dates: set[str] = set()
    for row in obs:
        m = row["metric"]
        if m not in _AUCTION_METRICS:
            continue
        if m not in by_metric:
            by_metric[m] = {"red_rets": [], "other_rets": [], "red_dates": []}
        fwd = forward_5d.get(row["run_date"])
        if fwd is None:
            continue
        if row["signal"] == "RED":
            by_metric[m]["red_rets"].append(fwd)
            by_metric[m]["red_dates"].append(row["run_date"])
            red_dates.add(row["run_date"])
        elif row["signal"] in ("GREEN", "AMBER"):
            by_metric[m]["other_rets"].append(fwd)

    for m, d in by_metric.items():
        if len(d["red_rets"]) < 3:
            result[m] = {"note": f"Only {len(d['red_rets'])} RED obs — insufficient"}
            continue
        avg_red   = mean(d["red_rets"])
        if d["other_rets"]:
            avg_other = mean(d["other_rets"])
            diff = avg_red - avg_other
        else:
            avg_other = None
            diff = None
        result[m] = {
            "red_days":           len(d["red_rets"]),
            "avg_fwd_when_red":   round(avg_red, 2),
            "avg_fwd_when_other": round(avg_other, 2) if avg_other is not None else None,
            "differential":       round(diff, 2) if diff is not None else None,
        }

    # VIX lead-time
    if vix_daily and red_dates:
        vix_dates = sorted(vix_daily)
        lags: list[int] = []
        for rd in sorted(red_dates):
            future = [d for d in vix_dates if d > rd]
            for fd in future[:60]:
                if vix_daily[fd] >= 25.0:
                    lag = len([d for d in vix_dates if rd <= d < fd])
                    lags.append(lag)
                    break
        if lags:
            result["vix25_lead_time"] = {
                "median_days": int(median(lags)),
                "min_days":    min(lags),
                "max_days":    max(lags),
                "n_events":    len(lags),
            }

    if not result:
        result["note"] = "No auction metrics found in DB. Run scanner first."
    return result


# ── BT-3: COT positioning lead/lag ───────────────────────────────────────────

def bt3_cot_lead_lag(
    obs: list[dict],
    spy_daily: dict[str, float],
    windows: list[int] = (5, 10, 20, 30),
) -> dict:
    """
    For each COT metric: Pearson r between RED signal and SPY forward return
    at 5d / 10d / 20d / 30d windows. Finds the optimal predictive lag.
    """
    result: dict = {}
    spy_dates = sorted(spy_daily)

    def _fwd(start_date: str, w: int) -> float | None:
        future = [d for d in spy_dates if d > start_date][:w]
        if len(future) < max(1, w // 2):
            return None
        cum = 1.0
        for fd in future:
            pct = spy_daily.get(fd)
            if pct is not None:
                cum *= 1 + pct / 100
        return (cum - 1) * 100

    by_metric: dict[str, list[tuple[str, str]]] = {}
    for row in obs:
        m = row["metric"]
        if m not in _COT_METRICS:
            continue
        if m not in by_metric:
            by_metric[m] = []
        by_metric[m].append((row["run_date"], row["signal"]))

    for m, rows in by_metric.items():
        metric_result: dict = {}
        for w in windows:
            scores = [SIGNAL_SCORE.get(sig, 0) for _, sig in rows]
            rets   = [_fwd(d, w) for d, _ in rows]
            paired = [(s, r) for s, r in zip(scores, rets) if r is not None]
            if len(paired) < 8:
                metric_result[f"{w}d_r"] = None
                continue
            sv, rv = zip(*paired)
            try:
                r = correlation(list(sv), list(rv))
                metric_result[f"{w}d_r"] = round(r, 4)
            except Exception:
                metric_result[f"{w}d_r"] = None

        # Optimal lag: window with most-negative r
        best_w, best_r = None, 0.0
        for w in windows:
            r = metric_result.get(f"{w}d_r")
            if r is not None and r < best_r:
                best_r, best_w = r, w
        metric_result["optimal_lag_days"] = best_w
        metric_result["optimal_lag_r"]    = round(best_r, 4) if best_w else None
        result[m] = metric_result

    if not result:
        result["note"] = "No COT metrics found in DB. Run scanner or backfill first."
    return result


# ── BT-4: SOFR / BGCR / TGCR vs VIX early warning ───────────────────────────

def bt4_sofr_vs_vix(
    obs: list[dict],
    vix_daily: dict[str, float],
    spy_daily: dict[str, float],
) -> dict:
    """
    For funding-stress RED days (SOFR-EFFR, BGCR/TGCR), measure:
    - Avg VIX on RED day
    - Avg VIX 5d / 10d later
    - Fraction of RED days where VIX is already > 20 (coincident)
    - Fraction of RED days that PRECEDE VIX > 25 within 20 trading days
    """
    result: dict = {}
    vix_dates = sorted(vix_daily)

    by_metric: dict[str, dict] = {}
    for row in obs:
        m = row["metric"]
        if m not in _SOFR_METRICS:
            continue
        if m not in by_metric:
            by_metric[m] = {"red_days": [], "other_days": []}
        if row["signal"] == "RED":
            by_metric[m]["red_days"].append(row["run_date"])
        elif row["signal"] in ("GREEN", "AMBER"):
            by_metric[m]["other_days"].append(row["run_date"])

    for m, d in by_metric.items():
        if len(d["red_days"]) < 3:
            result[m] = {"note": f"Only {len(d['red_days'])} RED obs"}
            continue

        vix_on_red   = [vix_daily[dd] for dd in d["red_days"] if dd in vix_daily]
        vix_on_other = [vix_daily[dd] for dd in d["other_days"] if dd in vix_daily]

        # Forward VIX at 5d and 10d windows
        def _fwd_vix(start: str, w: int) -> float | None:
            future = [dd for dd in vix_dates if dd > start][:w]
            vals = [vix_daily[dd] for dd in future if dd in vix_daily]
            return mean(vals) if vals else None

        fwd5  = [_fwd_vix(dd, 5)  for dd in d["red_days"]]
        fwd10 = [_fwd_vix(dd, 10) for dd in d["red_days"]]
        fwd5_v  = [v for v in fwd5  if v is not None]
        fwd10_v = [v for v in fwd10 if v is not None]

        # Precede-VIX25 rate
        precede25 = 0
        for dd in d["red_days"]:
            future = [x for x in vix_dates if x > dd][:20]
            if any(vix_daily.get(fd, 0) >= 25.0 for fd in future):
                precede25 += 1
        precede25_rate = precede25 / len(d["red_days"]) * 100

        entry: dict = {
            "red_days":            len(d["red_days"]),
            "avg_vix_on_red":      round(mean(vix_on_red), 1)   if vix_on_red   else None,
            "avg_vix_when_other":  round(mean(vix_on_other), 1) if vix_on_other else None,
            "avg_vix_5d_fwd":      round(mean(fwd5_v), 1)       if fwd5_v       else None,
            "avg_vix_10d_fwd":     round(mean(fwd10_v), 1)      if fwd10_v      else None,
            "pct_coincident_vix20": round(sum(1 for v in vix_on_red if v >= 20) / max(1, len(vix_on_red)) * 100, 1),
            "pct_precede_vix25_20d": round(precede25_rate, 1),
        }
        result[m] = entry

    if not result:
        result["note"] = "No SOFR/BGCR/TGCR metrics in DB. Run scanner first."
    return result


# ── BT-5: SOFR-EFFR threshold calibration ────────────────────────────────────

def bt5_threshold_calibration(
    obs: list[dict],
    spy_daily: dict[str, float],
) -> dict:
    """
    Sweep RED threshold for SOFR-EFFR spread (bps) from 5 to 25bps.
    For each candidate threshold: compute Information Coefficient (IC) =
    fraction of threshold-cross days where SPY falls next 5d.
    Current thresholds: RED > 10bps, AMBER > 5bps.
    """
    result: dict = {
        "metric":             "SOFR-EFFR spread",
        "current_red_bps":    10,
        "current_amber_bps":  5,
    }

    # Pull value_num for SOFR – EFFR spread
    vals = [
        (row["run_date"], row["value_num"])
        for row in obs
        if row["metric"] == _SOFR_EFFR_METRIC and row["value_num"] is not None
    ]
    if len(vals) < 15:
        result["note"] = f"Only {len(vals)} observations with value_num — insufficient for calibration"
        return result

    spy_dates = sorted(spy_daily)

    def _spy5d(start: str) -> float | None:
        future = [d for d in spy_dates if d > start][:5]
        if len(future) < 3:
            return None
        cum = 1.0
        for fd in future:
            pct = spy_daily.get(fd)
            if pct is not None:
                cum *= 1 + pct / 100
        return (cum - 1) * 100

    paired = [(v, _spy5d(d)) for d, v in vals]
    paired = [(v, r) for v, r in paired if r is not None]

    if len(paired) < 10:
        result["note"] = f"Only {len(paired)} paired (value, spy5d) obs — insufficient"
        return result

    # Distribution summary
    all_vals = [v for v, _ in paired]
    all_vals.sort()
    n = len(all_vals)
    result["value_distribution"] = {
        "n":      n,
        "min":    round(min(all_vals), 2),
        "p25":    round(all_vals[n // 4], 2),
        "median": round(all_vals[n // 2], 2),
        "p75":    round(all_vals[3 * n // 4], 2),
        "max":    round(max(all_vals), 2),
        "mean":   round(mean(all_vals), 2),
        "unit":   "basis points",
    }

    # Threshold sweep
    sweep = []
    for thresh_bps in range(2, 30):
        above = [(v, r) for v, r in paired if v >= thresh_bps]
        below = [(v, r) for v, r in paired if v < thresh_bps]
        if len(above) < 3 or len(below) < 3:
            continue
        ic = sum(1 for _, r in above if r < 0) / len(above)
        baseline = sum(1 for _, r in below if r < 0) / len(below)
        sweep.append({
            "threshold_bps":  thresh_bps,
            "n_above":        len(above),
            "ic":             round(ic * 100, 1),
            "baseline_ic":    round(baseline * 100, 1),
            "ic_lift":        round((ic - baseline) * 100, 1),
        })

    if sweep:
        best = max(sweep, key=lambda x: x["ic_lift"])
        result["optimal_red_threshold_bps"] = best["threshold_bps"]
        result["optimal_ic_lift_pct"]       = best["ic_lift"]
        result["threshold_sweep"]           = sweep

    return result


# ── Legacy: per-metric analysis (backward-compat) ─────────────────────────────

def per_metric_analysis(
    obs: list[dict],
    forward_5d: dict[str, float | None],
    top_n: int = 12,
) -> list[dict]:
    by_metric: dict[str, dict] = {}
    for row in obs:
        m = row["metric"]
        if m not in by_metric:
            by_metric[m] = {"red_rets": [], "other_rets": []}
        fwd = forward_5d.get(row["run_date"])
        if fwd is None:
            continue
        if row["signal"] == "RED":
            by_metric[m]["red_rets"].append(fwd)
        elif row["signal"] in ("AMBER", "GREEN"):
            by_metric[m]["other_rets"].append(fwd)

    results = []
    for m, d in by_metric.items():
        if len(d["red_rets"]) < 5 or len(d["other_rets"]) < 5:
            continue
        avg_red   = mean(d["red_rets"])
        avg_other = mean(d["other_rets"])
        diff      = avg_red - avg_other
        red_pct   = len(d["red_rets"]) / (len(d["red_rets"]) + len(d["other_rets"])) * 100
        results.append({
            "metric":            m,
            "red_days":          len(d["red_rets"]),
            "red_hit_pct":       round(red_pct, 1),
            "avg_fwd_when_red":  round(avg_red,   2),
            "avg_fwd_when_other":round(avg_other, 2),
            "differential":      round(diff, 2),
        })
    results.sort(key=lambda x: x["differential"])
    return results[:top_n]


# ── Stress regime detector ────────────────────────────────────────────────────

def stress_regime_table(outcomes: list[dict], red_threshold: int = 5) -> list[dict]:
    regimes, in_regime, start = [], False, None
    for o in outcomes:
        d = o["run_date"]
        is_stress = o["n_red"] >= red_threshold
        if is_stress and not in_regime:
            in_regime, start = True, d
        elif not is_stress and in_regime:
            in_regime = False
            regimes.append({"start": start, "end": d,
                             "peak_red": max(x["n_red"] for x in outcomes
                                             if start <= x["run_date"] <= d)})
    if in_regime and start:
        regimes.append({"start": start, "end": outcomes[-1]["run_date"],
                        "peak_red": max(x["n_red"] for x in outcomes
                                        if x["run_date"] >= start)})
    return regimes


# ── Print helpers ─────────────────────────────────────────────────────────────

def hdr(title: str) -> None:
    print(f"\n{'='*64}")
    print(f"  {title}")
    print("=" * 64)


def _pct(v: float | None, width: int = 7) -> str:
    if v is None:
        return " " * width + "N/A"
    return f"{v:+{width}.2f}%"


# ── Main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description="MarketWatcher backtest harness")
    parser.add_argument("--since",        default=None,  help="Start date YYYY-MM-DD")
    parser.add_argument("--window",       type=int, default=5, help="Forward-return window (trading days)")
    parser.add_argument("--top-metrics",  type=int, default=12, help="Top predictive metrics to show")
    parser.add_argument("--section",      default="all",
                        choices=["all","composite","auction","cot","sofr","threshold"],
                        help="Which backtest section to run")
    parser.add_argument("--tag-outcomes", action="store_true",
                        help="Write SPY forward returns back to signal_outcomes table")
    args = parser.parse_args()

    run_all = args.section == "all"

    print(f"MarketWatcher Backtest  window={args.window}d  since={args.since or 'all'}")
    print(f"DB: {DB_PATH}")

    # ── Load data ─────────────────────────────────────────────────────────────
    outcomes = load_signal_outcomes(since=args.since)
    if not outcomes:
        print("\nNo signal_outcomes rows found. Run market_dashboard.py first.")
        sys.exit(1)

    all_obs = load_observations(since=args.since)
    if not all_obs:
        print("\nNo observations found. Run market_dashboard.py first.")
        sys.exit(1)

    spy_ret   = spy_daily_returns(since=args.since)
    fwd_5d    = compute_forward_returns(spy_ret, window=args.window)

    dates = [o["run_date"] for o in outcomes]
    print(f"\nDays in signal_outcomes: {len(dates)}  ({dates[0]} → {dates[-1]})")
    print(f"Observations total:      {len(all_obs)}")
    print(f"SPY daily returns:       {len(spy_ret)} days")

    if args.tag_outcomes and spy_ret:
        n_tagged = tag_spy_outcomes(fwd_5d)
        print(f"Tagged {n_tagged} signal_outcomes rows with SPY {args.window}d returns.")

    # VIX for BT-2 / BT-4
    vix_daily: dict[str, float] = {}
    if run_all or args.section in ("auction", "sofr"):
        vix_prices = load_price_series("^VIX", since=args.since)
        vix_daily  = vix_prices  # VIX "close" = daily settlement

    # ── BT-1: Weighted composite quintile analysis ────────────────────────────
    if run_all or args.section == "composite":
        hdr("BT-1  WEIGHTED COMPOSITE SCORE vs SPY FORWARD RETURNS")
        bt1 = bt1_composite_vs_spy(outcomes, fwd_5d, args.window)

        if "note" in bt1:
            print(f"  {bt1['note']}")
        else:
            print(f"  Paired observations: {bt1['n_pairs']}")
            if bt1.get("pearson_r") is not None:
                print(f"  Pearson r (score vs {args.window}d return): {bt1['pearson_r']:+.4f}")
                print(f"  Interpretation: {bt1['interpretation']}")
            print(f"\n  Quintile breakdown ({args.window}d forward SPY return):")
            print(f"  {'Q':>2}  {'Score range':>14}  {'N':>4}  {'Avg fwd':>8}  {'<-2%':>6}  {'>+2%':>6}")
            print(f"  {'-'*2}  {'-'*14}  {'-'*4}  {'-'*8}  {'-'*6}  {'-'*6}")
            for q in bt1["quintiles"]:
                lo, hi = q["score_range"]
                print(f"  Q{q['quintile']}  {lo:>5} – {hi:<7}   {q['n']:>4}  "
                      f"{_pct(q['avg_fwd_ret']):>8}  {q['pct_days_neg2']:>5.1f}%  {q['pct_days_pos2']:>5.1f}%")
            print(f"\n  Q5 vs Q1 return spread: {bt1.get('q5_vs_q1_spread', 'N/A'):+.2f}%")
            print(f"  Q5 negative-return rate: {bt1.get('q5_neg_rate_pct', 'N/A'):.1f}%")
            print(f"  Q1 positive-return rate: {bt1.get('q1_pos_rate_pct', 'N/A'):.1f}%")

        # Top predictive metrics
        if spy_ret:
            hdr(f"  TOP {args.top_metrics} PREDICTIVE METRICS (RED → worst {args.window}d returns)")
            top = per_metric_analysis(all_obs, fwd_5d, top_n=args.top_metrics)
            if top:
                print(f"  {'Metric':<46} {'RED d':>5} {'RedAvg':>7} {'OtherAvg':>9} {'Diff':>7}")
                print(f"  {'-'*46} {'-'*5} {'-'*7} {'-'*9} {'-'*7}")
                for m in top:
                    print(f"  {m['metric']:<46} {m['red_days']:>5} "
                          f"{m['avg_fwd_when_red']:>+7.2f}% {m['avg_fwd_when_other']:>+9.2f}% "
                          f"{m['differential']:>+7.2f}%")
            else:
                print("  Insufficient RED occurrences per metric.")
        else:
            print("  [SPY unavailable — per-metric ranking skipped]")

    # ── BT-2: Auction tail lead-time ──────────────────────────────────────────
    if run_all or args.section == "auction":
        hdr("BT-2  AUCTION TAIL RED SIGNALS vs FORWARD EQUITY STRESS")
        auction_obs = [r for r in all_obs if r["metric"] in _AUCTION_METRICS]
        if not auction_obs:
            print("  No auction-tail metrics in DB yet. Run scanner or backfill.")
        else:
            bt2 = bt2_auction_lead_time(auction_obs, fwd_5d, vix_daily, args.window)
            for metric, d in bt2.items():
                if metric == "vix25_lead_time":
                    lt = d
                    print(f"\n  VIX≥25 lead time after any auction RED signal:")
                    print(f"    Median: {lt['median_days']}d  Min: {lt['min_days']}d  "
                          f"Max: {lt['max_days']}d  Events: {lt['n_events']}")
                    continue
                if "note" in d:
                    print(f"\n  {metric}: {d['note']}")
                    continue
                print(f"\n  {metric}:")
                print(f"    RED days:         {d['red_days']}")
                print(f"    Avg fwd (RED):   {_pct(d['avg_fwd_when_red']).strip()}")
                print(f"    Avg fwd (other): {_pct(d['avg_fwd_when_other']).strip()}")
                if d.get("differential") is not None:
                    print(f"    Differential:   {d['differential']:+.2f}%")

    # ── BT-3: COT lead/lag ────────────────────────────────────────────────────
    if run_all or args.section == "cot":
        hdr("BT-3  COT POSITIONING RED LEAD/LAG vs SPY")
        cot_obs = [r for r in all_obs if r["metric"] in _COT_METRICS]
        if not cot_obs:
            print("  No COT metrics in DB yet. Run scanner or historical_backfill.py.")
        else:
            bt3 = bt3_cot_lead_lag(cot_obs, spy_ret)
            if "note" in bt3:
                print(f"  {bt3['note']}")
            else:
                print(f"  {'Metric':<32}  {'5d r':>7}  {'10d r':>7}  {'20d r':>7}  {'30d r':>7}  Best lag")
                print(f"  {'-'*32}  {'-'*7}  {'-'*7}  {'-'*7}  {'-'*7}  {'-'*8}")
                for m, d in bt3.items():
                    def _rf(k: str) -> str:
                        v = d.get(k)
                        return f"{v:+.4f}" if v is not None else "   N/A "
                    best = d.get("optimal_lag_days")
                    best_str = f"{best}d" if best else "N/A"
                    print(f"  {m:<32}  {_rf('5d_r')}  {_rf('10d_r')}  {_rf('20d_r')}  {_rf('30d_r')}  {best_str}")

    # ── BT-4: SOFR vs VIX ────────────────────────────────────────────────────
    if run_all or args.section == "sofr":
        hdr("BT-4  SOFR / BGCR / TGCR RED SIGNALS vs VIX STRESS")
        if not vix_daily:
            print("  VIX data unavailable — yfinance required.")
        else:
            sofr_obs = [r for r in all_obs if r["metric"] in _SOFR_METRICS]
            if not sofr_obs:
                print("  No SOFR/BGCR/TGCR metrics in DB. Run scanner first.")
            else:
                bt4 = bt4_sofr_vs_vix(sofr_obs, vix_daily, spy_ret)
                if "note" in bt4:
                    print(f"  {bt4['note']}")
                else:
                    for m, d in bt4.items():
                        if "note" in d:
                            print(f"\n  {m}: {d['note']}")
                            continue
                        print(f"\n  {m}  (RED days: {d['red_days']})")
                        print(f"    Avg VIX on RED day:      {d.get('avg_vix_on_red', 'N/A')}")
                        print(f"    Avg VIX when other:      {d.get('avg_vix_when_other', 'N/A')}")
                        print(f"    Avg VIX 5d forward:      {d.get('avg_vix_5d_fwd', 'N/A')}")
                        print(f"    Avg VIX 10d forward:     {d.get('avg_vix_10d_fwd', 'N/A')}")
                        print(f"    Coincident VIX≥20:       {d.get('pct_coincident_vix20', 'N/A')}%")
                        print(f"    Precede VIX≥25 (20d):    {d.get('pct_precede_vix25_20d', 'N/A')}%")

    # ── BT-5: SOFR-EFFR threshold calibration ────────────────────────────────
    if run_all or args.section == "threshold":
        hdr("BT-5  SOFR-EFFR THRESHOLD CALIBRATION")
        bt5 = bt5_threshold_calibration(all_obs, spy_ret)
        if "note" in bt5:
            print(f"  {bt5['note']}")
        else:
            dist = bt5.get("value_distribution", {})
            print(f"  SOFR-EFFR spread distribution ({dist.get('n', '?')} obs):")
            print(f"    Min: {dist.get('min', '?')}bps  P25: {dist.get('p25', '?')}bps  "
                  f"Median: {dist.get('median', '?')}bps  P75: {dist.get('p75', '?')}bps  "
                  f"Max: {dist.get('max', '?')}bps")
            print(f"\n  Current thresholds: RED >{bt5['current_red_bps']}bps  AMBER >{bt5['current_amber_bps']}bps")

            opt = bt5.get("optimal_red_threshold_bps")
            if opt is not None:
                print(f"\n  Optimal RED threshold: {opt}bps  (IC lift: +{bt5['optimal_ic_lift_pct']:.1f}%)")

            sweep = bt5.get("threshold_sweep", [])
            if sweep:
                print(f"\n  Threshold sweep (IC = % of cross-days where SPY fell {args.window}d later):")
                print(f"  {'Thresh':>6}  {'N above':>7}  {'IC%':>6}  {'Baseline%':>10}  {'Lift%':>6}")
                print(f"  {'-'*6}  {'-'*7}  {'-'*6}  {'-'*10}  {'-'*6}")
                for s in sweep:
                    marker = " ◄ current RED" if s["threshold_bps"] == bt5["current_red_bps"] else \
                             " ◄ OPTIMAL"    if s["threshold_bps"] == opt else ""
                    print(f"  {s['threshold_bps']:>6}bps  {s['n_above']:>7}  {s['ic']:>5.1f}%  "
                          f"{s['baseline_ic']:>9.1f}%  {s['ic_lift']:>+5.1f}%{marker}")

    # ── Stress regime summary ─────────────────────────────────────────────────
    hdr("STRESS REGIMES (≥5 RED metrics)")
    regimes = stress_regime_table(outcomes)
    if regimes:
        for r in regimes:
            print(f"  {r['start']} → {r['end']}  (peak RED: {r['peak_red']})")
    else:
        print("  No stress regimes identified (need ≥5 simultaneous RED metrics).")

    # ── Current snapshot ──────────────────────────────────────────────────────
    hdr("CURRENT SIGNAL SNAPSHOT (latest run)")
    latest = outcomes[-1]
    print(f"  Date:            {latest['run_date']}")
    print(f"  Composite score: {latest['composite_score']}  (RED={latest['n_red']}, AMBER={latest['n_amber']})")
    latest_obs = {r["metric"]: r["signal"] for r in all_obs if r["run_date"] == latest["run_date"]}
    red_now = sorted(m for m, s in latest_obs.items() if s == "RED")
    if red_now:
        print(f"  RED metrics ({len(red_now)}):")
        for m in red_now:
            print(f"    • {m}")

    # ── Score distribution ────────────────────────────────────────────────────
    hdr("COMPOSITE SCORE DISTRIBUTION (all history)")
    composites = [o["composite_score"] for o in outcomes]
    if len(composites) >= 4:
        cs = sorted(composites)
        n  = len(cs)
        print(f"  N={n}  Min={cs[0]}  P25={cs[n//4]}  Median={cs[n//2]}  "
              f"P75={cs[3*n//4]}  P90={cs[int(n*0.9)]}  Max={cs[-1]}")
        print(f"  Mean={mean(composites):.1f}  StdDev={stdev(composites):.1f}")

    # ── Save report ───────────────────────────────────────────────────────────
    report_dir = ROOT / "reports"
    report_dir.mkdir(exist_ok=True)
    datestamp = dt.date.today().strftime("%Y%m%d")
    out_path  = report_dir / f"{datestamp}_backtest.json"

    cs = sorted(composites) if composites else []
    n  = len(cs)
    report = {
        "generated_at":   dt.datetime.now(dt.timezone.utc).isoformat(),
        "window_days":    args.window,
        "since":          args.since,
        "date_range":     {"start": dates[0], "end": dates[-1]},
        "days_analyzed":  len(dates),
        "observations":   len(all_obs),
        "bt1_composite":  bt1_composite_vs_spy(outcomes, fwd_5d, args.window) if (run_all or args.section == "composite") else {},
        "stress_regimes": regimes,
        "latest_snapshot": {
            "date":      latest["run_date"],
            "composite": latest["composite_score"],
            "n_red":     latest["n_red"],
            "red_metrics": red_now,
        },
        "score_distribution": {
            "min":    cs[0]          if n >= 4 else None,
            "p25":    cs[n // 4]    if n >= 4 else None,
            "median": cs[n // 2]    if n >= 4 else None,
            "p75":    cs[3*n // 4]  if n >= 4 else None,
            "p90":    cs[int(n*0.9)] if n >= 4 else None,
            "max":    cs[-1]         if n >= 4 else None,
            "mean":   round(mean(composites), 2) if composites else None,
        },
    }
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\nFull report saved: {out_path}")


if __name__ == "__main__":
    main()
