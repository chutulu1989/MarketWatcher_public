"""
_mw_fetch.py — Run-lock and parallel fetch infrastructure for market_dashboard.py.

Extracts the lock helpers and _parallel_fetch() so market_dashboard.py
stays a thin orchestrator.  Imports fetchers by module ref so monkeypatching
in tests continues to work (function name lookup happens at call time).
"""
from __future__ import annotations

import concurrent.futures as _cf
import datetime as dt
import json as _json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Tuple

import fetchers
from db import db_connect, _today, _log_fetch_error
from _mw_meta import _FETCH_PLAN, _FETCH_CADENCE, _CADENCE_SCALAR_FALLBACK

_unknown_fetchers = [fn for _, fn in _FETCH_PLAN if not hasattr(fetchers, fn)]
if _unknown_fetchers:
    raise ImportError(
        f"_FETCH_PLAN references unknown fetcher functions: {_unknown_fetchers}"
    )

# ─────────────────────────── Lock ─────────────────────────────────

_LOCK_PATH = Path(os.path.dirname(os.path.abspath(__file__))) / ".run.lock"


def _pid_alive(pid: int) -> bool:
    """Return True if PID is still an active OS process."""
    try:
        os.kill(pid, 0)   # signal 0 = existence check, no actual signal
        return True
    except (OSError, ProcessLookupError):
        return False


def _acquire_lock() -> bool:
    try:
        fd = os.open(str(_LOCK_PATH), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(fd, "w") as f:
            f.write(str(os.getpid()))
        return True
    except FileExistsError:
        try:
            lock_pid_str = _LOCK_PATH.read_text().strip()
            lock_pid     = int(lock_pid_str) if lock_pid_str.isdigit() else 0
            age          = dt.datetime.now() - dt.datetime.fromtimestamp(_LOCK_PATH.stat().st_mtime)
            if lock_pid and _pid_alive(lock_pid) and age.total_seconds() < 3600:
                print(f"[WARN] Another run is active (PID {lock_pid}, age {age.seconds}s). Aborting.")
                return False
            # PID is dead or lock is very old — stale lock, clear and retry
            print(f"[INFO] Clearing stale lock (PID {lock_pid} dead, age {int(age.total_seconds())}s).")
            _LOCK_PATH.unlink(missing_ok=True)
            return _acquire_lock()
        except Exception as exc:
            print(f"[WARN] Lock check failed: {exc}")
            return False


def _release_lock() -> None:
    _LOCK_PATH.unlink(missing_ok=True)


# ─────────────────────────── Cadence helpers ──────────────────────

_FETCH_TS_PATH = Path(os.path.dirname(os.path.abspath(__file__))) / ".fetch_timestamps.json"


def _load_fetch_ts() -> Dict[str, str]:
    try:
        return _json.loads(_FETCH_TS_PATH.read_text(encoding="utf-8")) if _FETCH_TS_PATH.exists() else {}
    except Exception:
        return {}


def _save_fetch_ts(ts: Dict[str, str]) -> None:
    try:
        _FETCH_TS_PATH.write_text(_json.dumps(ts, indent=2), encoding="utf-8")
    except Exception:
        pass


def _db_latest_scalar(metric_name: str) -> "float | None":
    """Return the most recent value_num for metric_name from the observations table."""
    try:
        with db_connect() as _c:
            row = _c.execute(
                "SELECT o.value_num FROM observations o "
                "JOIN metrics m ON o.metric_id = m.metric_id "
                "JOIN runs r ON o.run_id = r.run_id "
                "WHERE m.name = ? ORDER BY r.run_date DESC LIMIT 1",
                (metric_name,),
            ).fetchone()
        return float(row[0]) if row and row[0] is not None else None
    except Exception:
        return None


# ─────────────────────────── Parallel fetch ───────────────────────

_FETCH_WORKERS = int(os.environ.get("FETCH_WORKERS", "20"))


def parallel_fetch() -> Tuple[Dict[str, Any], "set[str]"]:
    """Run all get_* functions concurrently via fetchers module.

    Returns (F, stale_from_cadence) where stale_from_cadence is the set of
    metric names that used a DB fallback value instead of a live fetch.
    Functions are resolved by name from the fetchers module at call time so
    monkeypatching in tests continues to work.
    """
    ts        = _load_fetch_ts()
    today     = _today()
    today_iso = today.isoformat()

    active_plan: list[tuple[str, str]] = []
    skipped_keys: list[str] = []

    for key, fn_name in _FETCH_PLAN:
        cadence = _FETCH_CADENCE.get(key, 0)
        if cadence > 0 and (last_iso := ts.get(key)):
            if (today - dt.date.fromisoformat(last_iso)).days < cadence:
                skipped_keys.append(key)
                continue
        active_plan.append((key, fn_name))

    F: Dict[str, Any] = {}
    with _cf.ThreadPoolExecutor(max_workers=_FETCH_WORKERS, thread_name_prefix="mw_fetch") as ex:
        futs = {ex.submit(getattr(fetchers, fn_name)): key for key, fn_name in active_plan}
        for fut in _cf.as_completed(futs):
            key = futs[fut]
            try:
                result = fut.result()
                F[key] = result
                if result is not None:
                    ts[key] = today_iso
            except Exception as exc:
                print(f"[fetch] {key} failed: {exc}")
                F[key] = None

    # Inject DB fallback for scalar within-cadence keys; others stay None
    stale_from_cadence: set[str] = set()
    for key in skipped_keys:
        metric = _CADENCE_SCALAR_FALLBACK.get(key)
        if metric:
            F[key] = _db_latest_scalar(metric)
            if F[key] is not None:
                stale_from_cadence.add(metric)
        else:
            F[key] = None

    if skipped_keys:
        print(f"[fetch] {len(skipped_keys)} key(s) within cadence "
              f"({len(stale_from_cadence)} DB fallback): {', '.join(sorted(skipped_keys))}")

    _save_fetch_ts(ts)
    return F, stale_from_cadence
