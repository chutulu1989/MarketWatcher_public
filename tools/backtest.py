#!/usr/bin/env python3
"""
MarketWatcher — Signal Backtest Harness

Answers: "Do our stress signals have predictive value?"

For each trading day in history, computes:
  - Composite stress score (0-100, RED-weighted)
  - Forward SPY return (5d, 10d, 30d)
  - Correlation between stress and drawdowns

Usage:
    py tools/backtest.py
    py tools/backtest.py --window 30 --top-metrics 10
    py tools/backtest.py --since 2022-01-01

Output:
    - Console: correlation table + top predictive metrics
    - File:    reports/backtest_YYYYMMDD.json
"""
from __future__ import annotations
import sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
import argparse
import datetime as dt
import json
import os
import sqlite3
import sys
from pathlib import Path
from statistics import correlation, mean, stdev

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from db import DB_PATH, fmt_usd

SIGNAL_SCORE = {"RED": 3, "AMBER": 1, "GREEN": 0, "N/A": 0}


def load_observations(since: str | None = None) -> list[dict]:
    """Return all observations joined with run_date and metric_name."""
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    if since:
        rows = con.execute(
            """
            SELECT r.run_date, m.name AS metric, o.signal, o.value_num
            FROM observations o
            JOIN runs r    ON o.run_id    = r.run_id
            JOIN metrics m ON o.metric_id = m.metric_id
            WHERE r.run_date >= ?
            ORDER BY r.run_date
            """,
            (since,),
        ).fetchall()
    else:
        rows = con.execute(
            """
            SELECT r.run_date, m.name AS metric, o.signal, o.value_num
            FROM observations o
            JOIN runs r    ON o.run_id    = r.run_id
            JOIN metrics m ON o.metric_id = m.metric_id
            ORDER BY r.run_date
            """,
        ).fetchall()
    con.close()
    return [dict(r) for r in rows]


def build_daily_scores(rows: list[dict]) -> dict[str, dict]:
    """
    Returns {date_str: {"composite": int, "red_count": int, "metrics": {name: signal}}}.
    Composite is sum of SIGNAL_SCORE values across all metrics for that day.
    """
    days: dict[str, dict] = {}
    for r in rows:
        d = r["run_date"]
        if d not in days:
            days[d] = {"composite": 0, "red_count": 0, "amber_count": 0, "metrics": {}}
        score = SIGNAL_SCORE.get(r["signal"], 0)
        days[d]["composite"]   += score
        days[d]["metrics"][r["metric"]] = r["signal"]
        if r["signal"] == "RED":
            days[d]["red_count"] += 1
        elif r["signal"] == "AMBER":
            days[d]["amber_count"] += 1
    return days


def load_spy_returns(since: str | None = None) -> dict[str, float]:
    """
    Pull SPY daily % returns from yfinance. Returns {date_str: pct_change}.
    Falls back to empty dict if yfinance is unavailable.
    """
    try:
        import yfinance as yf
        start = since or "2020-01-01"
        hist  = yf.Ticker("SPY").history(start=start, auto_adjust=True)
        if hist.empty:
            return {}
        pct = hist["Close"].pct_change().dropna() * 100
        idx = pct.index
        if hasattr(idx, "tz") and idx.tz is not None:
            idx = idx.tz_convert("UTC").tz_localize(None)
        return {d.strftime("%Y-%m-%d"): float(v) for d, v in zip(idx, pct)}
    except Exception as e:
        print(f"[WARN] SPY fetch failed ({e}); per-metric analysis will be skipped.")
        return {}


def compute_forward_returns(
    spy_daily: dict[str, float],
    window: int = 20,
) -> dict[str, float | None]:
    """
    For each date, compute the cumulative log-return over the next `window` business days.
    Returns {date: forward_return_pct | None}.
    """
    dates = sorted(spy_daily)
    result: dict[str, float | None] = {}
    for i, d in enumerate(dates):
        future = dates[i + 1 : i + 1 + window]
        if len(future) < window // 2:
            result[d] = None
        else:
            cum = 1.0
            for fd in future:
                pct = spy_daily.get(fd)
                if pct is not None:
                    cum *= 1 + pct / 100
            result[d] = (cum - 1) * 100
    return result


def signal_correlation(
    daily_scores: dict[str, dict],
    forward_returns: dict[str, float | None],
) -> dict[str, float]:
    """
    Pearson correlation between composite stress score and forward returns
    for various forward windows.
    """
    paired_comp: list[float] = []
    paired_ret:  list[float] = []
    for d, score_data in sorted(daily_scores.items()):
        fwd = forward_returns.get(d)
        if fwd is not None:
            paired_comp.append(float(score_data["composite"]))
            paired_ret.append(fwd)
    if len(paired_comp) < 10:
        return {"n": len(paired_comp), "corr": None, "note": "insufficient data"}
    try:
        corr = correlation(paired_comp, paired_ret)
    except Exception:
        corr = None
    return {
        "n": len(paired_comp),
        "corr": round(corr, 4) if corr is not None else None,
        "interpretation": _interpret_corr(corr),
    }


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


def per_metric_analysis(
    daily_scores: dict[str, dict],
    forward_returns: dict[str, float | None],
    top_n: int = 10,
) -> list[dict]:
    """
    For each metric, compute: RED hit rate, avg forward return when RED vs not RED.
    Returns list sorted by return differential (RED predicts worse returns first).
    """
    metric_names: set[str] = set()
    for d in daily_scores.values():
        metric_names.update(d["metrics"].keys())

    results = []
    for metric in metric_names:
        red_returns:   list[float] = []
        other_returns: list[float] = []
        for d, score_data in sorted(daily_scores.items()):
            fwd = forward_returns.get(d)
            if fwd is None:
                continue
            sig = score_data["metrics"].get(metric)
            if sig == "RED":
                red_returns.append(fwd)
            elif sig in ("AMBER", "GREEN"):
                other_returns.append(fwd)

        if len(red_returns) < 5 or len(other_returns) < 5:
            continue

        avg_red   = mean(red_returns)
        avg_other = mean(other_returns)
        diff      = avg_red - avg_other
        red_pct   = len(red_returns) / (len(red_returns) + len(other_returns)) * 100
        results.append({
            "metric":      metric,
            "red_days":    len(red_returns),
            "red_hit_pct": round(red_pct, 1),
            "avg_fwd_when_red":   round(avg_red,   2),
            "avg_fwd_when_other": round(avg_other, 2),
            "differential":       round(diff, 2),
        })

    results.sort(key=lambda x: x["differential"])
    return results[:top_n]


def stress_regime_table(daily_scores: dict[str, dict]) -> list[dict]:
    """Identify consecutive RED-dominated periods (stress regimes)."""
    dates = sorted(daily_scores)
    regimes = []
    in_regime = False
    start = None
    RED_THRESHOLD = 5  # red_count > this = stress regime

    for d in dates:
        is_stress = daily_scores[d]["red_count"] >= RED_THRESHOLD
        if is_stress and not in_regime:
            in_regime = True
            start = d
        elif not is_stress and in_regime:
            in_regime = False
            regimes.append({
                "start": start,
                "end":   d,
                "peak_red": max(
                    daily_scores[dd]["red_count"]
                    for dd in dates
                    if start <= dd <= d
                ),
            })
    if in_regime and start:
        regimes.append({
            "start": start,
            "end":   dates[-1],
            "peak_red": max(daily_scores[dd]["red_count"] for dd in dates if dd >= start),
        })
    return regimes


def print_section(title: str) -> None:
    print(f"\n{'='*60}")
    print(f"  {title}")
    print('='*60)


def main() -> None:
    parser = argparse.ArgumentParser(description="MarketWatcher signal backtest")
    parser.add_argument("--since",       default=None, help="Start date YYYY-MM-DD")
    parser.add_argument("--window",      type=int, default=20, help="Forward return window (business days)")
    parser.add_argument("--top-metrics", type=int, default=12, help="Number of top predictive metrics to show")
    args = parser.parse_args()

    print(f"MarketWatcher Backtest — window={args.window}d, since={args.since or 'all'}")
    print(f"DB: {DB_PATH}")

    rows = load_observations(since=args.since)
    if not rows:
        print("No observations found in DB. Run market_dashboard.py first.")
        sys.exit(1)

    daily_scores   = build_daily_scores(rows)
    spy_daily      = load_spy_returns(since=args.since)
    forward_returns = compute_forward_returns(spy_daily, window=args.window)

    dates = sorted(daily_scores)
    print(f"\nDays in DB: {len(dates)}  ({dates[0]} to {dates[-1]})")
    print(f"SPY daily returns available: {len(spy_daily)} days")

    # ── Overall correlation ───────────────────────────────────────────────────
    print_section("COMPOSITE STRESS vs FORWARD SPY RETURNS")
    corr_data = signal_correlation(daily_scores, forward_returns)
    print(f"  N = {corr_data['n']} paired observations")
    if corr_data.get("corr") is not None:
        print(f"  Pearson r = {corr_data['corr']:+.4f}")
        print(f"  Interpretation: {corr_data['interpretation']}")
    else:
        print(f"  {corr_data.get('note', 'unable to compute')}")

    # ── Stress regime summary ─────────────────────────────────────────────────
    print_section("STRESS REGIMES (≥5 RED metrics)")
    regimes = stress_regime_table(daily_scores)
    if regimes:
        for r in regimes:
            print(f"  {r['start']} → {r['end']}  (peak RED: {r['peak_red']})")
    else:
        print("  No stress regimes identified with current threshold.")

    # ── Top predictive metrics ────────────────────────────────────────────────
    if spy_daily:
        print_section(f"TOP {args.top_metrics} PREDICTIVE METRICS (RED → worst forward returns)")
        top = per_metric_analysis(daily_scores, forward_returns, top_n=args.top_metrics)
        if top:
            print(f"  {'Metric':<45} {'RED days':>8} {'Avg RED':>8} {'Avg other':>10} {'Diff':>8}")
            print(f"  {'-'*45} {'-'*8} {'-'*8} {'-'*10} {'-'*8}")
            for m in top:
                print(
                    f"  {m['metric']:<45} {m['red_days']:>8} "
                    f"{m['avg_fwd_when_red']:>+8.2f}% {m['avg_fwd_when_other']:>+10.2f}% "
                    f"{m['differential']:>+8.2f}%"
                )
        else:
            print("  Insufficient RED occurrences per metric to rank.")

    # ── Current snapshot ──────────────────────────────────────────────────────
    print_section("CURRENT SIGNAL SNAPSHOT (latest run)")
    latest = dates[-1]
    ld = daily_scores[latest]
    print(f"  Date: {latest}")
    print(f"  Composite score: {ld['composite']}  (RED={ld['red_count']}, AMBER={ld['amber_count']})")
    red_metrics = [m for m, s in ld["metrics"].items() if s == "RED"]
    if red_metrics:
        print(f"  RED metrics ({len(red_metrics)}):")
        for m in sorted(red_metrics):
            print(f"    • {m}")

    # ── Score distribution ────────────────────────────────────────────────────
    print_section("COMPOSITE SCORE DISTRIBUTION (all history)")
    composites = [d["composite"] for d in daily_scores.values()]
    if len(composites) >= 4:
        composites_sorted = sorted(composites)
        n = len(composites_sorted)
        print(f"  Min:    {composites_sorted[0]}")
        print(f"  P25:    {composites_sorted[n//4]}")
        print(f"  Median: {composites_sorted[n//2]}")
        print(f"  P75:    {composites_sorted[3*n//4]}")
        print(f"  P90:    {composites_sorted[int(n*0.9)]}")
        print(f"  Max:    {composites_sorted[-1]}")
        print(f"  Mean:   {mean(composites):.1f}")
        print(f"  StdDev: {stdev(composites):.1f}")

    # ── Save report ───────────────────────────────────────────────────────────
    # Hoist distribution vars so the JSON block can always reference them safely.
    composites_sorted = sorted(composites)
    n = len(composites_sorted)

    report_dir = ROOT / "reports"
    report_dir.mkdir(exist_ok=True)
    datestamp  = dt.date.today().strftime("%Y%m%d")
    out_path   = report_dir / f"{datestamp}_backtest.json"
    report = {
        "generated_at":  dt.datetime.now(dt.timezone.utc).isoformat(),
        "window_days":   args.window,
        "since":         args.since,
        "date_range":    {"start": dates[0], "end": dates[-1]},
        "days_analyzed": len(dates),
        "correlation":   corr_data,
        "stress_regimes": regimes,
        "top_predictive_metrics": top if spy_daily else [],
        "latest_snapshot": {
            "date":      latest,
            "composite": ld["composite"],
            "red_count": ld["red_count"],
            "red_metrics": sorted(red_metrics),
        },
        "score_distribution": {
            "min":    composites_sorted[0]         if len(composites) >= 4 else None,
            "p25":    composites_sorted[n//4]      if len(composites) >= 4 else None,
            "median": composites_sorted[n//2]      if len(composites) >= 4 else None,
            "p75":    composites_sorted[3*n//4]    if len(composites) >= 4 else None,
            "p90":    composites_sorted[int(n*0.9)] if len(composites) >= 4 else None,
            "max":    composites_sorted[-1]         if len(composites) >= 4 else None,
            "mean":   round(mean(composites), 2)   if composites else None,
        },
    }
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\nFull report saved: {out_path}")


if __name__ == "__main__":
    main()
