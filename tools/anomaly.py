#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/anomaly.py — ML-lite anomaly detector for MarketWatcher metrics.

Reads the last N days of numeric observations from the DB, computes a
rolling z-score for each metric, and flags |z| > 2 as anomalous.

Optionally builds a co-movement graph (NetworkX) to surface which metrics
tend to spike together — useful for regime identification.

Usage:
    py tools/anomaly.py                      # last 90 days, z>2 threshold
    py tools/anomaly.py --days 60 --z 2.5   # custom window / threshold
    py tools/anomaly.py --graph              # also emit co-movement graph JSON
    py tools/anomaly.py --quiet              # suppress table, write JSON only
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from db import DB_PATH, _today

REPORT_DIR = ROOT / "reports"
REPORT_DIR.mkdir(exist_ok=True)


# ── data loading ──────────────────────────────────────────────────────────────

def load_metric_history(db_path: str, days: int) -> dict[str, list[tuple[date, float]]]:
    """
    Return {metric_name: [(run_date, value_num), ...]} for the last `days` runs,
    excluding rows where value_num IS NULL.
    """
    cutoff = (_today() - timedelta(days=days)).isoformat()
    try:
        con = sqlite3.connect(db_path)
        con.row_factory = sqlite3.Row
        rows = con.execute("""
            SELECT m.name AS metric, r.run_date, o.value_num
            FROM observations o
            JOIN metrics m ON m.metric_id = o.metric_id
            JOIN runs    r ON r.run_id    = o.run_id
            WHERE o.value_num IS NOT NULL
              AND r.run_date  >= ?
            ORDER BY m.name, r.run_date
        """, (cutoff,)).fetchall()
        con.close()
    except Exception as exc:
        print(f"[anomaly] DB read failed: {exc}", file=sys.stderr)
        return {}

    history: dict[str, list[tuple[date, float]]] = {}
    for row in rows:
        history.setdefault(row["metric"], []).append(
            (date.fromisoformat(row["run_date"]), float(row["value_num"]))
        )
    return history


# ── z-score computation ───────────────────────────────────────────────────────

def compute_anomalies(
    history: dict[str, list[tuple[date, float]]],
    z_threshold: float,
    min_observations: int = 5,
) -> list[dict]:
    """
    For each metric with enough history, z-score the latest value against
    the window. Returns list of anomaly dicts sorted by |z| descending.
    """
    results = []
    for metric, series in history.items():
        if len(series) < min_observations:
            continue
        values  = np.array([v for _, v in series], dtype=float)
        latest_date, latest_val = series[-1]
        mu  = float(np.mean(values[:-1]))   # exclude latest from baseline
        sd  = float(np.std(values[:-1], ddof=1)) if len(values) > 2 else 0.0
        if sd < 1e-9:
            continue
        z = (latest_val - mu) / sd
        results.append({
            "metric":       metric,
            "latest_date":  latest_date.isoformat(),
            "latest_value": round(latest_val, 4),
            "mean":         round(mu, 4),
            "std":          round(sd, 4),
            "z_score":      round(z, 3),
            "n_obs":        len(series),
            "flagged":      abs(z) >= z_threshold,
            "direction":    "HIGH" if z > 0 else "LOW",
        })

    results.sort(key=lambda r: abs(r["z_score"]), reverse=True)
    return results


# ── co-movement graph (optional) ──────────────────────────────────────────────

def build_cograph(
    history: dict[str, list[tuple[date, float]]],
    correlation_threshold: float = 0.7,
) -> dict:
    """
    Compute pairwise Pearson correlations over the aligned date series.
    Returns adjacency list suitable for JSON export (and NetworkX if available).
    """
    # align all series to common dates
    date_sets = {m: {d for d, _ in s} for m, s in history.items()}
    common_dates = sorted(set.intersection(*date_sets.values()) if date_sets else set())
    if len(common_dates) < 10:
        return {"error": "insufficient_common_dates", "edges": []}

    matrix: dict[str, np.ndarray] = {}
    for metric, series in history.items():
        lookup = {d: v for d, v in series}
        vec    = np.array([lookup[d] for d in common_dates], dtype=float)
        if np.std(vec) > 1e-9:
            matrix[metric] = vec

    metrics = list(matrix.keys())
    edges   = []
    for i in range(len(metrics)):
        for j in range(i + 1, len(metrics)):
            a, b = metrics[i], metrics[j]
            r = float(np.corrcoef(matrix[a], matrix[b])[0, 1])
            if abs(r) >= correlation_threshold:
                edges.append({"source": a, "target": b, "r": round(r, 3)})

    # try enriching with NetworkX centrality
    graph_meta: dict = {"nodes": metrics, "edges": edges, "n_dates": len(common_dates)}
    try:
        import networkx as nx  # type: ignore[import]
        G = nx.Graph()
        G.add_nodes_from(metrics)
        for e in edges:
            G.add_edge(e["source"], e["target"], weight=abs(e["r"]))
        centrality = nx.betweenness_centrality(G, weight="weight")
        graph_meta["centrality"] = {
            k: round(v, 4) for k, v in
            sorted(centrality.items(), key=lambda x: x[1], reverse=True)[:20]
        }
    except ImportError:
        pass

    return graph_meta


# ── output ────────────────────────────────────────────────────────────────────

def _print_table(anomalies: list[dict], z_threshold: float) -> None:
    flagged = [a for a in anomalies if a["flagged"]]
    if not flagged:
        print(f"No metrics exceeded |z| ≥ {z_threshold}.")
        return
    print(f"\n{'Metric':<45} {'Date':<12} {'Value':>10} {'Mean':>10} {'Std':>8} {'Z':>7}  Dir")
    print("─" * 100)
    for a in flagged:
        print(
            f"{a['metric']:<45} {a['latest_date']:<12} "
            f"{a['latest_value']:>10.3f} {a['mean']:>10.3f} {a['std']:>8.3f} "
            f"{a['z_score']:>7.2f}  {a['direction']}"
        )
    print(f"\n{len(flagged)} anomalous metric(s) of {len(anomalies)} with sufficient history.")


def run(
    db_path: str = DB_PATH,
    days: int = 90,
    z_threshold: float = 2.0,
    include_graph: bool = False,
    quiet: bool = False,
) -> dict:
    history   = load_metric_history(db_path, days)
    anomalies = compute_anomalies(history, z_threshold)

    output: dict = {
        "generated":   _today().isoformat(),
        "window_days": days,
        "z_threshold": z_threshold,
        "anomalies":   anomalies,
    }

    if include_graph:
        output["cograph"] = build_cograph(history)

    if not quiet:
        _print_table(anomalies, z_threshold)

    out_path = REPORT_DIR / f"{_today().isoformat()}_anomaly.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2)
    print(f"\n[anomaly] Report written: {out_path}")
    return output


# ── CLI ───────────────────────────────────────────────────────────────────────

def _cli() -> None:
    ap = argparse.ArgumentParser(description="MarketWatcher anomaly detector")
    ap.add_argument("--days",  type=int,   default=90,  help="rolling window in days (default: 90)")
    ap.add_argument("--z",     type=float, default=2.0, help="z-score threshold (default: 2.0)")
    ap.add_argument("--graph", action="store_true",     help="include co-movement graph in output")
    ap.add_argument("--quiet", action="store_true",     help="suppress table output")
    ap.add_argument("--db",    default=DB_PATH,         help="path to market.db")
    args = ap.parse_args()
    run(db_path=args.db, days=args.days, z_threshold=args.z,
        include_graph=args.graph, quiet=args.quiet)


if __name__ == "__main__":
    _cli()
