"""
Shared pytest fixtures for MarketWatcher tests.

Key design decisions:
  - DB_PATH is monkeypatched to a tmp file so tests never touch the real DB.
  - Network calls are suppressed globally; individual tests can un-suppress as needed.
  - FRED/nasdaqdatalink instances are never created — avoids ImportError on missing key.
"""
import os
import sys
import sqlite3
import pytest

# Ensure the project root is importable
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

# Suppress network-sensitive env vars before any market_dashboard import
for _var in ("FRED_API_KEY", "QUANDL_API_KEY", "NDL_API_KEY",
             "EIA_API_KEY", "NASS_API_KEY"):
    os.environ.setdefault(_var, "")


@pytest.fixture(autouse=True)
def _no_real_network(monkeypatch):
    """Block accidental real HTTP calls in every test.

    Scorer tests are pure functions and need no HTTP at all.
    DB tests use SQLite in-process — also no HTTP.
    Tests that legitimately need HTTP must explicitly monkeypatch fetchers._session.get.

    Also blocks winotify so Windows notification dialogs never fire during test runs
    (they interfere with pytest's file-descriptor capture and cause SIGINT).
    """
    import sys
    import fetchers

    def _blocked(*args, **kwargs):
        raise RuntimeError(
            f"Blocked real HTTP call: {args[0]!r}. "
            "Monkeypatch fetchers._session.get in the test if you need a fake response."
        )

    monkeypatch.setattr(fetchers._session, "get", _blocked)
    monkeypatch.setattr(fetchers._session, "post", _blocked)
    fetchers._stale_metrics.clear()
    # Prevent winotify from loading — its COM calls corrupt pytest's FD capture
    monkeypatch.setitem(sys.modules, "winotify", None)


@pytest.fixture()
def tmp_db(monkeypatch, tmp_path):
    """Redirect DB_PATH to an isolated temp file; call db_init(); return the path."""
    import market_dashboard as md
    import db

    db_file = tmp_path / "test_mw.db"
    # Patch both namespaces: md.DB_PATH for backward compat; db.DB_PATH because
    # db_connect() closes over db's own module-level DB_PATH, not md's re-exported copy.
    monkeypatch.setattr(md, "DB_PATH", str(db_file))
    monkeypatch.setattr(db, "DB_PATH", str(db_file))

    md.db_init()

    return db_file
