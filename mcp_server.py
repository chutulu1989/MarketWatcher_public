#!/usr/bin/env python3
"""
MarketWatcher MCP server
Exposes marketwatcher.db to Claude Code so Claude can query and reason about
historical market stress data directly during any conversation.

Tools
-----
list_metrics          — discover all tracked metric names
get_latest_snapshot   — most recent day's readings sorted RED→AMBER→GREEN
get_metric_history    — time-series for any one metric
get_stress_periods    — find dates where N+ metrics fired RED simultaneously
compare_snapshots     — diff two dates to see what changed
get_signal_trend      — is a metric improving or deteriorating over a window
query_db              — read-only SQL escape hatch for ad-hoc questions
"""

import json
import re
import sqlite3
from pathlib import Path

from mcp.server.fastmcp import FastMCP

DB_PATH = Path(__file__).parent / "marketwatcher.db"

mcp = FastMCP(
    "marketwatcher",
    instructions=(
        "MarketWatcher gives you access to a daily SQLite database of market-stress "
        "metrics (rates, credit, liquidity, vol, carry) going back to when the user "
        "started running market_dashboard.py. Use list_metrics first to discover what "
        "is available, then dig into history or cross-metric comparisons."
    ),
)

_SIGNAL_RANK = {"RED": 3, "AMBER": 2, "GREEN": 1, "N/A": 0}


def _con() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA query_only=ON")
    return con


# ---------- Tools ----------

@mcp.tool()
def list_metrics() -> str:
    """List every metric name tracked in the database, with its unit and data source."""
    with _con() as con:
        rows = con.execute(
            "SELECT name, unit, description FROM metrics ORDER BY name"
        ).fetchall()
    if not rows:
        return "Database is empty — run market_dashboard.py first."
    return json.dumps([dict(r) for r in rows], indent=2)


@mcp.tool()
def get_latest_snapshot() -> str:
    """
    Return the most recent daily market snapshot.
    Metrics are sorted RED → AMBER → GREEN so the highest-stress items appear first.
    """
    with _con() as con:
        run = con.execute(
            "SELECT run_id, run_date FROM runs ORDER BY run_date DESC LIMIT 1"
        ).fetchone()
        if not run:
            return "No snapshots found. Run market_dashboard.py to populate the database."
        rows = con.execute(
            """
            SELECT m.name, o.signal, o.value_num, o.details, m.unit, m.description
            FROM observations o
            JOIN metrics m USING (metric_id)
            WHERE o.run_id = ?
            ORDER BY
                CASE o.signal WHEN 'RED' THEN 0 WHEN 'AMBER' THEN 1
                               WHEN 'GREEN' THEN 2 ELSE 3 END,
                m.name
            """,
            (run["run_id"],),
        ).fetchall()
        red    = sum(1 for r in rows if r["signal"] == "RED")
        amber  = sum(1 for r in rows if r["signal"] == "AMBER")
        green  = sum(1 for r in rows if r["signal"] == "GREEN")
    return json.dumps(
        {
            "date": run["run_date"],
            "summary": {"RED": red, "AMBER": amber, "GREEN": green},
            "metrics": [dict(r) for r in rows],
        },
        indent=2,
    )


@mcp.tool()
def get_metric_history(metric_name: str, days: int = 60) -> str:
    """
    Return the full time-series for one metric.

    Args:
        metric_name: Exact metric name — use list_metrics() to browse available names.
        days:        How many calendar days back to retrieve (default 60).
    """
    with _con() as con:
        rows = con.execute(
            """
            SELECT r.run_date, o.signal, o.value_num, o.details
            FROM observations o
            JOIN runs r USING (run_id)
            JOIN metrics m USING (metric_id)
            WHERE m.name = ?
              AND r.run_date >= date('now', ? || ' days')
            ORDER BY r.run_date ASC
            """,
            (metric_name, f"-{days}"),
        ).fetchall()
    if not rows:
        return (
            f"No history found for '{metric_name}' in the last {days} days. "
            "Use list_metrics() to verify the exact name."
        )
    return json.dumps(
        {"metric": metric_name, "days": days, "observations": [dict(r) for r in rows]},
        indent=2,
    )


@mcp.tool()
def get_stress_periods(min_reds: int = 3) -> str:
    """
    Find dates where multiple metrics fired RED simultaneously — likely stress events.
    Returns dates ranked by number of RED metrics descending.

    Args:
        min_reds: Minimum simultaneous RED metrics to qualify (default 3).
    """
    with _con() as con:
        rows = con.execute(
            """
            SELECT r.run_date,
                   COUNT(*) FILTER (WHERE o.signal = 'RED')   AS reds,
                   COUNT(*) FILTER (WHERE o.signal = 'AMBER') AS ambers,
                   COUNT(*) FILTER (WHERE o.signal = 'GREEN') AS greens,
                   GROUP_CONCAT(
                       CASE WHEN o.signal = 'RED' THEN m.name END, ' | '
                   ) AS red_metrics
            FROM observations o
            JOIN runs r USING (run_id)
            JOIN metrics m USING (metric_id)
            GROUP BY r.run_id, r.run_date
            HAVING reds >= ?
            ORDER BY reds DESC, r.run_date DESC
            """,
            (min_reds,),
        ).fetchall()
    if not rows:
        return f"No dates with {min_reds}+ simultaneous RED metrics found."
    return json.dumps([dict(r) for r in rows], indent=2)


@mcp.tool()
def compare_snapshots(date1: str, date2: str) -> str:
    """
    Compare two daily snapshots and show every metric that changed signal level.
    Useful for understanding what broke (or healed) between two dates.

    Args:
        date1: Earlier date in YYYY-MM-DD format.
        date2: Later date in YYYY-MM-DD format.
    """
    with _con() as con:
        def _snap(d: str) -> dict:
            rows = con.execute(
                """
                SELECT m.name, o.signal, o.value_num, o.details
                FROM observations o
                JOIN runs r USING (run_id)
                JOIN metrics m USING (metric_id)
                WHERE r.run_date = ?
                """,
                (d,),
            ).fetchall()
            return {r["name"]: dict(r) for r in rows}

        s1 = _snap(date1)
        s2 = _snap(date2)

    all_metrics = sorted(set(s1) | set(s2))
    changes, unchanged = [], []
    for name in all_metrics:
        a = s1.get(name, {})
        b = s2.get(name, {})
        sig_a = a.get("signal", "missing")
        sig_b = b.get("signal", "missing")
        entry = {
            "metric": name,
            f"{date1}": {"signal": sig_a, "details": a.get("details")},
            f"{date2}": {"signal": sig_b, "details": b.get("details")},
        }
        if sig_a != sig_b:
            # annotate direction
            rank_a = _SIGNAL_RANK.get(sig_a, 0)
            rank_b = _SIGNAL_RANK.get(sig_b, 0)
            entry["direction"] = "deteriorated" if rank_b > rank_a else "improved"
            changes.append(entry)
        else:
            unchanged.append(name)

    return json.dumps(
        {
            "date1": date1,
            "date2": date2,
            "changed_count": len(changes),
            "unchanged_count": len(unchanged),
            "changes": sorted(
                changes,
                key=lambda x: -_SIGNAL_RANK.get(x[date2]["signal"], 0),
            ),
            "unchanged_metrics": unchanged,
        },
        indent=2,
    )


@mcp.tool()
def get_signal_trend(metric_name: str, days: int = 30) -> str:
    """
    Summarise whether a metric is improving or deteriorating over a time window.
    Returns the full history plus a trend label.

    Args:
        metric_name: Exact metric name.
        days:        Lookback window in calendar days (default 30).
    """
    with _con() as con:
        rows = con.execute(
            """
            SELECT r.run_date, o.signal, o.value_num, o.details
            FROM observations o
            JOIN runs r USING (run_id)
            JOIN metrics m USING (metric_id)
            WHERE m.name = ?
              AND r.run_date >= date('now', ? || ' days')
            ORDER BY r.run_date ASC
            """,
            (metric_name, f"-{days}"),
        ).fetchall()
    if not rows:
        return f"No data for '{metric_name}' in the last {days} days."

    data = [dict(r) for r in rows]
    first_rank = _SIGNAL_RANK.get(data[0]["signal"], 0)
    last_rank  = _SIGNAL_RANK.get(data[-1]["signal"], 0)

    if last_rank > first_rank:
        trend = "deteriorating"
    elif last_rank < first_rank:
        trend = "improving"
    else:
        # same signal level — check numeric drift if available
        nums = [r["value_num"] for r in data if r["value_num"] is not None]
        if len(nums) >= 2:
            trend = "drifting higher" if nums[-1] > nums[0] else "drifting lower"
        else:
            trend = "stable"

    return json.dumps(
        {
            "metric": metric_name,
            "period_days": days,
            "data_points": len(data),
            "first": {"date": data[0]["run_date"], "signal": data[0]["signal"],
                      "details": data[0]["details"]},
            "latest": {"date": data[-1]["run_date"], "signal": data[-1]["signal"],
                       "details": data[-1]["details"]},
            "trend": trend,
            "history": data,
        },
        indent=2,
    )


@mcp.tool()
def query_db(sql: str) -> str:
    """
    Run a read-only SQL query against marketwatcher.db.
    Only SELECT statements are permitted.

    Schema
    ------
    runs(run_id, run_date, created_at)
    metrics(metric_id, name, unit, description)
    observations(run_id, metric_id, signal, value_num, value_text, details,
                 source, is_stale, created_at)

    Args:
        sql: A SELECT statement. Non-SELECT statements are rejected.
    """
    sql_stripped = sql.strip()
    if not re.match(r"(?i)^\s*select\b", sql_stripped):
        return "Only SELECT statements are permitted."
    try:
        with _con() as con:
            rows = con.execute(sql_stripped).fetchmany(500)
        return json.dumps([dict(r) for r in rows], indent=2, default=str)
    except sqlite3.Error as e:
        return f"SQL error: {e}"


if __name__ == "__main__":
    mcp.run()
