"""Round-trip tests for DB helpers. Uses tmp_db fixture from conftest.py."""
import datetime as dt
import pytest

import market_dashboard as md
from market_dashboard import (
    db_connect,
    db_get_or_create_run,
    db_get_metric_id,
    db_save_observation,
    _log_fetch_error,
)


class TestDbInit:
    def test_tables_created(self, tmp_db):
        with db_connect() as con:
            tables = {
                row[0]
                for row in con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
        assert {"runs", "metrics", "observations", "fetch_errors"} <= tables


class TestRunCreation:
    def test_creates_run(self, tmp_db):
        today = dt.date.today()
        with db_connect() as con:
            run_id = db_get_or_create_run(con, today)
            con.commit()
        assert isinstance(run_id, int) and run_id > 0

    def test_idempotent(self, tmp_db):
        today = dt.date.today()
        with db_connect() as con:
            r1 = db_get_or_create_run(con, today)
            r2 = db_get_or_create_run(con, today)
            con.commit()
        assert r1 == r2


class TestMetricId:
    def test_creates_metric(self, tmp_db):
        with db_connect() as con:
            mid = db_get_metric_id(con, "Test Metric", "bps", "A test metric")
            con.commit()
        assert isinstance(mid, int) and mid > 0

    def test_idempotent(self, tmp_db):
        with db_connect() as con:
            m1 = db_get_metric_id(con, "My Metric")
            m2 = db_get_metric_id(con, "My Metric")
            con.commit()
        assert m1 == m2


class TestSaveObservation:
    def test_round_trip(self, tmp_db):
        with db_connect() as con:
            run_id = db_get_or_create_run(con, dt.date.today())
            db_save_observation(
                con, run_id, "VIX", "RED", "VIX 32.5 (elevated)"
            )
            con.commit()
            row = con.execute(
                """SELECT o.signal, o.value_num, o.details
                   FROM observations o
                   JOIN metrics m ON o.metric_id = m.metric_id
                   WHERE m.name = 'VIX'"""
            ).fetchone()
        assert row is not None
        assert row[0] == "RED"
        assert row[1] == pytest.approx(32.5)
        assert "32.5" in row[2]

    def test_upsert_updates_existing(self, tmp_db):
        with db_connect() as con:
            run_id = db_get_or_create_run(con, dt.date.today())
            db_save_observation(con, run_id, "MOVE", "GREEN", "MOVE 90.0")
            db_save_observation(con, run_id, "MOVE", "RED",   "MOVE 160.0")
            con.commit()
            row = con.execute(
                """SELECT o.signal FROM observations o
                   JOIN metrics m ON o.metric_id = m.metric_id
                   WHERE m.name = 'MOVE'"""
            ).fetchone()
        assert row[0] == "RED"

    def test_no_numeric_stored_as_text(self, tmp_db):
        with db_connect() as con:
            run_id = db_get_or_create_run(con, dt.date.today())
            db_save_observation(con, run_id, "CFTC COT", "N/A", "CFTC data unavailable")
            con.commit()
            row = con.execute(
                """SELECT o.value_num, o.value_text FROM observations o
                   JOIN metrics m ON o.metric_id = m.metric_id
                   WHERE m.name = 'CFTC COT'"""
            ).fetchone()
        assert row[0] is None
        assert "unavailable" in row[1]

    def test_is_stale_flag(self, tmp_db):
        with db_connect() as con:
            run_id = db_get_or_create_run(con, dt.date.today())
            db_save_observation(
                con, run_id, "COT 10Y", "AMBER", "10Y spec net -100k (z=-1.5)",
                is_stale=True
            )
            con.commit()
            row = con.execute(
                """SELECT o.is_stale FROM observations o
                   JOIN metrics m ON o.metric_id = m.metric_id
                   WHERE m.name = 'COT 10Y'"""
            ).fetchone()
        assert row[0] == 1


class TestFetchErrors:
    def test_log_fetch_error_inserts(self, tmp_db):
        exc = ValueError("connection timeout")
        _log_fetch_error("FRED:SOFR", exc)
        with db_connect() as con:
            rows = con.execute(
                "SELECT source, error_msg FROM fetch_errors WHERE source='FRED:SOFR'"
            ).fetchall()
        assert len(rows) == 1
        assert "connection timeout" in rows[0][1]

    def test_log_fetch_error_truncates_long_message(self, tmp_db):
        long_msg = "x" * 600
        _log_fetch_error("TEST:source", ValueError(long_msg))
        with db_connect() as con:
            row = con.execute(
                "SELECT error_msg FROM fetch_errors WHERE source='TEST:source'"
            ).fetchone()
        assert len(row[0]) <= 500

    def test_log_fetch_error_never_raises(self, tmp_db, monkeypatch):
        """_log_fetch_error must silently eat errors even when DB is broken."""
        import db
        monkeypatch.setattr(md, "DB_PATH", "/nonexistent/path/db.sqlite3")
        monkeypatch.setattr(db, "DB_PATH", "/nonexistent/path/db.sqlite3")
        # Should not raise
        _log_fetch_error("BROKEN:source", RuntimeError("boom"))
