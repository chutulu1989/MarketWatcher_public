"""
tools/backfill_signal_outcomes.py

One-time script: recomputes every historical signal_outcomes.composite_score
using the correct factor-weighted formula from dashboard/_compute.py.

The old orchestrator used a simple count-based formula:
    (n_red * 100 + n_amber * 45) / n_total
which (a) ignored category weights and (b) counted N/A metrics in the
denominator, suppressing the score during data outages.

This script reads all historical observations per run_date, reconstructs the
metric→signal lookup, calls compute_weighted_score(), and upserts the corrected
composite_score back into signal_outcomes (leaving spy_5d_return and
outcome_tagged untouched).

Usage:
    cd c:\\Users\\chutu\\VbCode\\MarketWatcher
    python tools/backfill_signal_outcomes.py
    python tools/backfill_signal_outcomes.py --dry-run
    python tools/backfill_signal_outcomes.py --verbose
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from db import DB_PATH, db_connect, db_init
from dashboard._compute import compute_weighted_score
import pandas as pd


def _fetch_all_run_snapshots(con) -> dict[str, dict[str, str]]:
    """Return {run_date_str: {metric_name: signal}} for every run in the DB."""
    rows = con.execute("""
        SELECT r.run_date, m.name, o.signal
        FROM observations o
        JOIN runs r    ON o.run_id    = r.run_id
        JOIN metrics m ON o.metric_id = m.metric_id
        ORDER BY r.run_date
    """).fetchall()

    snapshots: dict[str, dict[str, str]] = {}
    for run_date, metric_name, signal in rows:
        date_str = str(run_date)
        snapshots.setdefault(date_str, {})[metric_name] = signal
    return snapshots


def _old_score(lookup: dict[str, str]) -> int:
    """Reproduce the old count-based formula for comparison output."""
    n_red   = sum(1 for s in lookup.values() if s == "RED")
    n_amber = sum(1 for s in lookup.values() if s == "AMBER")
    n_total = len(lookup)
    return int((n_red * 100 + n_amber * 45) / max(n_total, 1))


def backfill(dry_run: bool = False, verbose: bool = False) -> None:
    db_init()

    with db_connect() as con:
        snapshots = _fetch_all_run_snapshots(con)

        if not snapshots:
            print("No historical observations found. Nothing to backfill.")
            return

        print(f"Found {len(snapshots)} run dates to reprocess.")

        rows_updated = 0
        total_delta  = 0

        for date_str, lookup in sorted(snapshots.items()):
            df = pd.DataFrame(
                [(m, s) for m, s in lookup.items()],
                columns=["Metric", "Signal"],
            )
            new_score = compute_weighted_score(df, lookup)
            old_score = _old_score(lookup)
            delta = new_score - old_score

            if verbose:
                n_valid = sum(1 for s in lookup.values() if s != "N/A")
                n_total = len(lookup)
                print(
                    f"  {date_str}: old={old_score:3d}  new={new_score:3d}"
                    f"  Δ={delta:+4d}  coverage={n_valid}/{n_total}"
                )

            if not dry_run:
                con.execute("""
                    INSERT INTO signal_outcomes (run_date, composite_score, n_red, n_amber)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(run_date) DO UPDATE SET
                        composite_score = excluded.composite_score,
                        n_red           = excluded.n_red,
                        n_amber         = excluded.n_amber
                """, (
                    date_str,
                    new_score,
                    sum(1 for s in lookup.values() if s == "RED"),
                    sum(1 for s in lookup.values() if s == "AMBER"),
                ))

            rows_updated += 1
            total_delta  += abs(delta)

        if not dry_run:
            con.commit()
            print(f"✅ Backfill complete: {rows_updated} rows updated, "
                  f"avg |Δ|={total_delta / max(rows_updated, 1):.1f} pts.")
        else:
            print(f"[dry-run] Would update {rows_updated} rows, "
                  f"avg |Δ|={total_delta / max(rows_updated, 1):.1f} pts.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Backfill signal_outcomes with correct composite scores.")
    parser.add_argument("--dry-run", action="store_true", help="Show what would change without writing.")
    parser.add_argument("--verbose", action="store_true", help="Print per-date old/new scores.")
    args = parser.parse_args()
    backfill(dry_run=args.dry_run, verbose=args.verbose)
