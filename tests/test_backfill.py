"""Smoke tests for tools/historical_backfill.py.

Runs in --dry-run mode against a tmp_db so no data is written and no
real HTTP calls are made. Validates that the module imports cleanly,
that write_to_db dry-run path works, and that the CLI exits 0.
"""
from __future__ import annotations

import datetime as dt
import importlib
import sys
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent


# ── import sanity ──────────────────────────────────────────────────

class TestBackfillImport:
    def test_imports_without_error(self):
        """The module must be importable with no network or DB side-effects."""
        if "tools.historical_backfill" in sys.modules:
            sys.modules.pop("tools.historical_backfill")
        sys.path.insert(0, str(ROOT))
        # Import by path — 'tools' is not a package, use importlib
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "historical_backfill", ROOT / "tools" / "historical_backfill.py"
        )
        mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
        spec.loader.exec_module(mod)  # type: ignore[union-attr]
        assert hasattr(mod, "write_to_db")
        assert hasattr(mod, "main")


# ── write_to_db dry-run ────────────────────────────────────────────

class TestWriteToDbDryRun:
    def test_dry_run_returns_count_no_write(self, tmp_db, monkeypatch):
        """dry_run=True must return the count without touching the DB."""
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "historical_backfill", ROOT / "tools" / "historical_backfill.py"
        )
        mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
        # Patch DB_PATH in db before module executes
        import db as _db
        monkeypatch.setattr(_db, "DB_PATH", str(tmp_db))
        spec.loader.exec_module(mod)  # type: ignore[union-attr]

        today = dt.date.today().isoformat()
        yesterday = (dt.date.today() - dt.timedelta(days=1)).isoformat()
        fake_data = {
            yesterday: [("MOVE (Treasury volatility)", "GREEN", 90.0, "MOVE 90.0", "FRED")],
            today:     [("MOVE (Treasury volatility)", "AMBER", 120.0, "MOVE 120.0", "FRED")],
        }
        result = mod.write_to_db(fake_data, force=False, dry_run=True)
        assert result == 2

        # Nothing should have been written
        import db
        with db.db_connect() as con:
            count = con.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
        assert count == 0

    def test_dry_run_empty_data(self, tmp_db):
        """write_to_db with empty data must return 0."""
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "historical_backfill", ROOT / "tools" / "historical_backfill.py"
        )
        mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
        spec.loader.exec_module(mod)  # type: ignore[union-attr]
        assert mod.write_to_db({}, dry_run=True) == 0


# ── CLI smoke test ─────────────────────────────────────────────────

class TestBackfillCli:
    def test_dry_run_cli_exits_zero(self, monkeypatch, tmp_path):
        """CLI --dry-run must exit 0 even with no API keys set."""
        env = {
            "FRED_API_KEY": "",
            "PYTHONPATH": str(ROOT),
            "MARKETWATCHER_DB": str(tmp_path / "cli_test.db"),
        }
        import os
        full_env = {**os.environ, **env}
        # Narrow 2-day window so CFTC/Yahoo fetches are attempted but skipped gracefully
        start = (dt.date.today() - dt.timedelta(days=2)).isoformat()
        result = subprocess.run(
            [sys.executable, str(ROOT / "tools" / "historical_backfill.py"),
             "--start", start, "--dry-run",
             "--no-fred", "--no-yahoo", "--no-cftc", "--no-altme", "--no-defi"],
            capture_output=True, text=True, cwd=str(ROOT), env=full_env, timeout=30,
        )
        assert result.returncode == 0, f"CLI failed:\n{result.stderr}"
