"""
MarketWatcher — database layer and shared utilities.

Importing this module has no side effects (no network calls, no HTTP session).
Anything that needs the DB (fetchers, tests) imports from here.
"""
from __future__ import annotations

import datetime as dt
import math
import os
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from statistics import mean, stdev as _stdev
from typing import Dict, List, Optional, Tuple

import pandas as pd

# ---------- Path helpers ----------
_ROOT   = os.path.dirname(os.path.abspath(__file__))
DB_PATH = str(Path(_ROOT) / "marketwatcher.db")

_today = dt.date.today   # callable alias — fresh date on every call

# ---------- Signal ----------
_VALID_LEVELS = frozenset({"GREEN", "AMBER", "RED", "N/A"})

@dataclass
class Signal:
    level:  str    # "GREEN" | "AMBER" | "RED" | "N/A"
    detail: str

    def __post_init__(self) -> None:
        if self.level not in _VALID_LEVELS:
            raise ValueError(f"Signal.level must be one of {_VALID_LEVELS}, got {self.level!r}")

_LEVEL_RANK: Dict[str, int] = {"GREEN": 1, "AMBER": 2, "RED": 3, "N/A": 0}

def max_level(a: str, b: str) -> str:
    return a if _LEVEL_RANK.get(a, 0) >= _LEVEL_RANK.get(b, 0) else b


@dataclass
class MetricValue:
    """Typed container for a single fetcher result, ready for DB persistence."""
    name:        str
    signal:      str              # "GREEN" | "AMBER" | "RED" | "N/A"
    detail:      str
    source:      Optional[str]  = None
    unit:        Optional[str]  = None
    description: Optional[str] = None
    is_stale:    bool           = False
    value_num:   Optional[float] = None

    def __post_init__(self) -> None:
        if self.signal not in _VALID_LEVELS:
            raise ValueError(f"MetricValue.signal must be one of {_VALID_LEVELS}, got {self.signal!r}")

# ---------- Numeric helpers ----------
_num_pat = re.compile(r"([-+]?\d+(\.\d+)?)")

def extract_first_number(s: str | None) -> float | None:
    if not s:
        return None
    m = _num_pat.search(s)
    return float(m.group(1)) if m else None

def bps(x: float) -> float:
    return x * 10000.0

def fmt_usd(x: Optional[float]) -> str:
    if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))):
        return "n/a"
    if abs(x) >= 1e12:
        return f"${x/1e12:,.2f}T"
    if abs(x) >= 1e9:
        return f"${x/1e9:,.1f}B"
    if abs(x) >= 1e6:
        return f"${x/1e6:,.1f}M"
    return f"${x:,.0f}"

def last_value(series: pd.Series) -> Optional[float]:
    if series is None or series.empty:
        return None
    return float(series.dropna().iloc[-1])

def last_two_values(series: pd.Series) -> Tuple[Optional[float], Optional[float]]:
    if series is None or series.dropna().shape[0] < 2:
        return None, None
    s = series.dropna()
    return float(s.iloc[-1]), float(s.iloc[-2])

def recent_days(n: int = 30) -> str:
    return (_today() - dt.timedelta(days=n)).isoformat()

def _safe_float(val) -> Optional[float]:
    try:
        return float(val) if val is not None and val != "" else None
    except (ValueError, TypeError):
        return None

def _z_score(val: float, history: List[float]) -> Optional[float]:
    if len(history) < 4:
        return None
    mu = mean(history)
    try:
        sd = _stdev(history)
    except Exception:
        return None
    if sd < 1e-6:
        return 0.0
    z = (val - mu) / sd
    return max(-30.0, min(30.0, z))

# ---------- Database ----------
def db_connect() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH, timeout=10)
    con.execute("PRAGMA foreign_keys=ON")
    return con

def db_init() -> None:
    schema = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS runs (
  run_id      INTEGER PRIMARY KEY AUTOINCREMENT,
  run_date    DATE NOT NULL UNIQUE,
  created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS metrics (
  metric_id   INTEGER PRIMARY KEY AUTOINCREMENT,
  name        TEXT NOT NULL UNIQUE,
  unit        TEXT,
  description TEXT
);

CREATE TABLE IF NOT EXISTS observations (
  run_id      INTEGER NOT NULL,
  metric_id   INTEGER NOT NULL,
  signal      TEXT CHECK(signal IN ('GREEN','AMBER','RED','N/A')) NOT NULL,
  value_num   REAL,
  value_text  TEXT,
  details     TEXT,
  source      TEXT,
  is_stale    INTEGER DEFAULT 0,
  created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (run_id, metric_id),
  FOREIGN KEY (run_id)    REFERENCES runs(run_id),
  FOREIGN KEY (metric_id) REFERENCES metrics(metric_id)
);

CREATE INDEX IF NOT EXISTS idx_obs_metric_date ON observations(metric_id, run_id);

CREATE TABLE IF NOT EXISTS cot_snapshots (
  snapshot_id  INTEGER PRIMARY KEY AUTOINCREMENT,
  report_date  DATE NOT NULL,
  contract     TEXT NOT NULL,
  net_spec     REAL NOT NULL,
  created_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(report_date, contract)
);
CREATE INDEX IF NOT EXISTS idx_cot_contract_date ON cot_snapshots(contract, report_date);

CREATE TABLE IF NOT EXISTS fetch_errors (
  error_id   INTEGER PRIMARY KEY AUTOINCREMENT,
  source     TEXT NOT NULL,
  error_msg  TEXT,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_err_source_time ON fetch_errors(source, created_at);

CREATE TABLE IF NOT EXISTS nitter_health (
  instance    TEXT PRIMARY KEY,
  last_ok_at  TIMESTAMP,
  fail_count  INTEGER DEFAULT 0,
  updated_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS source_reliability (
  source       TEXT PRIMARY KEY,
  fetch_ok     INTEGER DEFAULT 0,
  fetch_fail   INTEGER DEFAULT 0,
  last_ok_at   TIMESTAMP,
  last_fail_at TIMESTAMP
);

CREATE TABLE IF NOT EXISTS signal_outcomes (
  run_date         DATE NOT NULL PRIMARY KEY,
  composite_score  INTEGER NOT NULL DEFAULT 0,
  n_red            INTEGER NOT NULL DEFAULT 0,
  n_amber          INTEGER NOT NULL DEFAULT 0,
  spy_5d_return    REAL,
  outcome_tagged   INTEGER NOT NULL DEFAULT 0,
  created_at       TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_outcomes_tagged ON signal_outcomes(outcome_tagged, run_date);

CREATE TABLE IF NOT EXISTS schema_version (
  version     INTEGER NOT NULL,
  applied_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
INSERT OR IGNORE INTO schema_version (version) VALUES (1);
    """
    with db_connect() as con:
        con.executescript(schema)

def db_get_or_create_run(con: sqlite3.Connection, day: dt.date) -> int:
    con.execute("INSERT OR IGNORE INTO runs (run_date) VALUES (?)", (day.isoformat(),))
    row = con.execute("SELECT run_id FROM runs WHERE run_date=?", (day.isoformat(),)).fetchone()
    return row[0]

def db_get_metric_id(con: sqlite3.Connection, name: str,
                     unit: Optional[str] = None,
                     description: Optional[str] = None) -> int:
    con.execute(
        "INSERT OR IGNORE INTO metrics (name, unit, description) VALUES (?,?,?)",
        (name, unit, description),
    )
    return con.execute("SELECT metric_id FROM metrics WHERE name=?", (name,)).fetchone()[0]

def db_save_observation(con: sqlite3.Connection, run_id: int,
                        metric_name: str, signal: str, details: Optional[str],
                        source: Optional[str] = None, unit: Optional[str] = None,
                        description: Optional[str] = None,
                        is_stale: bool = False,
                        value_num: Optional[float] = None) -> None:
    metric_id = db_get_metric_id(con, metric_name, unit, description)
    val_num   = value_num if value_num is not None else extract_first_number(details)
    val_text  = details if val_num is None else None
    con.execute("""
        INSERT INTO observations (run_id, metric_id, signal, value_num, value_text, details, source, is_stale)
        VALUES (?,?,?,?,?,?,?,?)
        ON CONFLICT(run_id, metric_id) DO UPDATE SET
          signal=excluded.signal,
          value_num=excluded.value_num,
          value_text=excluded.value_text,
          details=excluded.details,
          source=excluded.source,
          is_stale=excluded.is_stale
    """, (run_id, metric_id, signal, val_num, val_text, details, source, int(bool(is_stale))))

def db_save_metric_value(con: sqlite3.Connection, run_id: int, mv: MetricValue) -> None:
    """Persist a MetricValue to the observations table."""
    db_save_observation(
        con, run_id, mv.name, mv.signal, mv.detail,
        source=mv.source, unit=mv.unit, description=mv.description,
        is_stale=mv.is_stale, value_num=mv.value_num,
    )


def db_finalize(con: sqlite3.Connection, run_id: int) -> None:
    con.commit()
    count = con.execute(
        "SELECT COUNT(*) FROM observations WHERE run_id=?", (run_id,)
    ).fetchone()[0]
    if count > 0:
        print(f"✅ Database update complete ({count} observations for run_id {run_id}).")
    else:
        print(f"⚠️ Database update failed or empty for run_id {run_id}.")

_API_KEY_PAT = re.compile(r"([a-f0-9]{32,}|[A-Za-z0-9_\-]{20,})")

def scrub_secrets(msg: str) -> str:
    """Replace embedded API keys / tokens in error messages with [REDACTED]."""
    env_vals = {v for k, v in os.environ.items()
                if any(kw in k for kw in ("KEY", "TOKEN", "SECRET", "PASS", "PASSWORD"))
                if len(v) >= 8}
    for val in env_vals:
        msg = msg.replace(val, "[REDACTED]")
    return msg

_scrub_secrets = scrub_secrets  # backward-compat alias

def _log_fetch_error(source: str, exc: Exception) -> None:
    """Record a fetch failure to fetch_errors + source_reliability. Never raises."""
    try:
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        msg = _scrub_secrets(str(exc))[:500]
        with db_connect() as _con:
            _con.execute(
                "INSERT INTO fetch_errors (source, error_msg) VALUES (?,?)",
                (source, msg),
            )
            _con.execute(
                "INSERT INTO source_reliability (source, fetch_fail, last_fail_at) VALUES (?,1,?) "
                "ON CONFLICT(source) DO UPDATE SET fetch_fail=fetch_fail+1, last_fail_at=excluded.last_fail_at",
                (source, now),
            )
    except Exception:
        pass

def _log_fetch_ok(source: str) -> None:
    """Record a successful fetch to source_reliability. Never raises."""
    try:
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        with db_connect() as _con:
            _con.execute(
                "INSERT INTO source_reliability (source, fetch_ok, last_ok_at) VALUES (?,1,?) "
                "ON CONFLICT(source) DO UPDATE SET fetch_ok=fetch_ok+1, last_ok_at=excluded.last_ok_at",
                (source, now),
            )
    except Exception:
        pass


def db_integrity_check(verbose: bool = False) -> bool:
    """
    Run SQLite PRAGMA integrity_check and foreign_key_check.
    Returns True if the database is clean; prints issues and returns False otherwise.
    Safe to call before every scan — SQLite runs it in O(N) with minimal I/O.
    """
    try:
        with db_connect() as con:
            ic = con.execute("PRAGMA integrity_check(10)").fetchall()
            fk = con.execute("PRAGMA foreign_key_check").fetchall()
        ok = (len(ic) == 1 and ic[0][0] == "ok") and not fk
        if ok:
            if verbose:
                print("[db] Integrity check passed.")
        else:
            print(f"[db] ⚠️ Integrity issues: integrity_check={ic}, fk_violations={len(fk)}")
        return ok
    except Exception as exc:
        print(f"[db] Integrity check error: {exc}")
        return False


def db_upsert_outcome(con: sqlite3.Connection, run_date: "dt.date",
                      composite_score: int, n_red: int, n_amber: int) -> None:
    """Insert or update the signal_outcomes row for run_date.
    spy_5d_return and outcome_tagged are left untouched if the row already exists
    and has been tagged — we only refresh the score/count fields.
    """
    con.execute("""
        INSERT INTO signal_outcomes (run_date, composite_score, n_red, n_amber)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(run_date) DO UPDATE SET
          composite_score = excluded.composite_score,
          n_red           = excluded.n_red,
          n_amber         = excluded.n_amber
    """, (run_date.isoformat(), composite_score, n_red, n_amber))
