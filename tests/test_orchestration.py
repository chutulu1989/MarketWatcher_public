"""
Integration smoke tests for market_dashboard._run() orchestration.

Verifies that:
  - _run() executes to completion with all network calls mocked to null stubs
  - Every get_*/score_* pair is wired without KeyError or NameError on null inputs
  - Observations are persisted correctly to the SQLite DB
  - The lock mechanism works correctly
"""
from __future__ import annotations
import os
import sys
import json
import sqlite3

import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import market_dashboard as md


# ── Null stubs for dict-returning get_* functions ─────────────────────────────
# Scalar-returning functions can all safely return None (scorers return N/A).
# Dict-returning functions need the exact keys that _run() accesses directly.

_DICT_STUBS: dict = {
    "get_rrp_total_and_counterparties": lambda: {
        "rrp_total": None, "rrp_counterparties": None,
        "rrp_1d_delta": None, "rrp_wow_pct": None,
    },
    "get_vix_futures_m1_m2":      lambda: {"m1": None, "m2": None, "fallback": False},
    "get_intraday_moves_tlt_tnx": lambda: {"tlt_pct": None, "tnx_bps": None},
    "get_microstructure_flags":   lambda: {"odd_closes": None, "dark_pool_premium": None, "notes": "stub"},
    "get_vix_front_end":          lambda: {"vix9d": None, "vix_spot": None, "vix1d": None},
    "get_gold":                   lambda: {"price": None, "pct_chg": None},
    "get_em_fx_daily_pct":        lambda: {"usdtry": None, "usdbrl": None},
    "get_equity_breadth":         lambda: {
        "rsp_spy_ratio": None, "rsp_spy_1m_pct": None, "iwm_spy_1m_pct": None,
    },
    "get_cot_positioning":         lambda: {},
    "get_treasury_auction_health": lambda: {},
    "get_credit_cliff_metrics":    lambda: {
        "bbb_oas": None, "b_oas": None, "ccc_oas": None, "ci_tightening": None,
    },
    "get_initial_claims": lambda: {"icsa": None, "ic4wma": None},
    "get_sofr_bgcr_tgcr": lambda: {"sofr": None, "bgcr": None, "tgcr": None},
    "get_google_trends":  lambda: {},
    "get_edgar_going_concern": lambda: {
        "count_30d": None, "avg_12m": None, "count_prior_year": None,
    },
    "get_twitter_watch_posts": lambda: {
        "new_24h": 0, "vader_compound": None, "latest_author": None,
    },
    "get_insider_cluster_count": lambda: {"cluster_count": None, "companies": []},
    "get_eia_grid_demand": lambda: {"yoy_pct": None, "note": "EIA_API_KEY not set"},
    "get_financial_news_sentiment": lambda: {
        "n_headlines": 0, "compound": 0.0, "top_bearish": [], "top_bullish": [],
    },
    "get_edgar_auditor_surge": lambda: {
        "entity_count": None, "entity_count_prior": None,
        "new_entities": [], "top_new": [],
    },
    "get_congressional_trading_clusters": lambda: {
        "cluster_count": None, "top_tickers": [], "sell_dominated": False, "raw_count": 0,
    },
    "get_auction_tail_bps":  lambda: {"2Y": None, "10Y": None, "30Y": None},
    "get_finra_short_ratio": lambda: {"ratio": None, "date": None},
    "get_bank_stress_proxy": lambda: {"iv_rv_ratio": None, "deposit_wow_pct": None},
    "get_gme_ftd":           lambda: {},
}


@pytest.fixture()
def null_run(monkeypatch, tmp_db, tmp_path):
    """
    Patch every get_* in market_dashboard to null stubs and redirect file I/O
    to tmp_path so _run() can be called without any real network or disk access.
    """
    data_dir   = tmp_path / "data"
    report_dir = tmp_path / "reports"
    data_dir.mkdir(exist_ok=True)
    report_dir.mkdir(exist_ok=True)

    monkeypatch.setattr(md, "DATA_DIR",   str(data_dir))
    monkeypatch.setattr(md, "REPORT_DIR", str(report_dir))
    monkeypatch.setattr(md, "ROOT",       str(tmp_path))

    for name, stub in _DICT_STUBS.items():
        if hasattr(md, name):
            monkeypatch.setattr(md, name, stub)

    for name in list(vars(md)):
        if name.startswith("get_") and callable(getattr(md, name)) and name not in _DICT_STUBS:
            monkeypatch.setattr(md, name, lambda: None)

    return md


# ── Smoke tests ───────────────────────────────────────────────────────────────

class TestRunSmoke:
    def test_run_completes(self, null_run):
        """_run() must complete without raising any exception."""
        null_run._run()

    def test_run_produces_csv(self, null_run, tmp_path):
        """A CSV snapshot file is written to DATA_DIR."""
        null_run._run()
        csvs = list((tmp_path / "data").glob("*_market_snapshot.csv"))
        assert len(csvs) == 1

    def test_run_produces_markdown(self, null_run, tmp_path):
        """A markdown report is written to REPORT_DIR."""
        null_run._run()
        mds = list((tmp_path / "reports").glob("*_market_report.md"))
        assert len(mds) == 1

    def test_run_produces_run_log(self, null_run, tmp_path):
        """A JSON run log is written to ROOT/logs/."""
        null_run._run()
        logs = list((tmp_path / "logs").glob("*_run.json"))
        assert len(logs) == 1
        with open(logs[0]) as f:
            data = json.load(f)
        assert "run_date" in data
        assert "metrics_total" in data
        assert data["metrics_total"] > 0

    def test_csv_has_correct_columns(self, null_run, tmp_path):
        """CSV output has exactly the expected columns."""
        null_run._run()
        csv = next((tmp_path / "data").glob("*_market_snapshot.csv"))
        df = pd.read_csv(csv)
        assert list(df.columns) == ["Metric", "Signal", "Details"]

    def test_all_signals_valid(self, null_run, tmp_path):
        """Every row in the CSV has a valid signal level."""
        null_run._run()
        csv = next((tmp_path / "data").glob("*_market_snapshot.csv"))
        # keep_default_na=False prevents pandas treating "N/A" as float NaN
        df = pd.read_csv(csv, keep_default_na=False)
        valid = {"RED", "AMBER", "GREEN", "N/A"}
        bad = df[~df["Signal"].isin(valid)]
        assert bad.empty, f"Invalid signal levels: {list(bad[['Metric','Signal']].itertuples(index=False))}"

    def test_no_empty_metric_names(self, null_run, tmp_path):
        """No metric row has an empty or NaN name."""
        null_run._run()
        csv = next((tmp_path / "data").glob("*_market_snapshot.csv"))
        df = pd.read_csv(csv)
        assert df["Metric"].notna().all()
        assert (df["Metric"].str.strip() != "").all()

    def test_metric_count_is_substantial(self, null_run, tmp_path):
        """_run() should produce at least 60 metrics."""
        null_run._run()
        csv = next((tmp_path / "data").glob("*_market_snapshot.csv"))
        df = pd.read_csv(csv)
        assert len(df) >= 60, f"Expected ≥60 metrics, got {len(df)}"

    def test_no_duplicate_metric_names(self, null_run, tmp_path):
        """Each metric name appears exactly once in the output."""
        null_run._run()
        csv = next((tmp_path / "data").glob("*_market_snapshot.csv"))
        df = pd.read_csv(csv)
        dupes = df[df.duplicated(subset=["Metric"])]["Metric"].tolist()
        assert not dupes, f"Duplicate metric names: {dupes}"


# ── DB persistence tests ──────────────────────────────────────────────────────

class TestDbPersistence:
    def test_observations_saved(self, null_run, tmp_db):
        """_run() persists at least one observation to the DB."""
        null_run._run()
        with sqlite3.connect(str(tmp_db)) as con:
            n = con.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
        assert n > 0

    def test_run_record_created(self, null_run, tmp_db):
        """Exactly one run record is created in the runs table."""
        null_run._run()
        with sqlite3.connect(str(tmp_db)) as con:
            n = con.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
        assert n == 1

    def test_all_observations_have_metric(self, null_run, tmp_db):
        """Every observation joins to a valid metric row (no orphaned observations)."""
        null_run._run()
        with sqlite3.connect(str(tmp_db)) as con:
            orphans = con.execute("""
                SELECT COUNT(*) FROM observations o
                WHERE NOT EXISTS (
                    SELECT 1 FROM metrics m WHERE m.metric_id = o.metric_id
                )
            """).fetchone()[0]
        assert orphans == 0

    def test_observation_count_matches_csv(self, null_run, tmp_db, tmp_path):
        """DB observation count matches the CSV row count."""
        null_run._run()
        csv = next((tmp_path / "data").glob("*_market_snapshot.csv"))
        df = pd.read_csv(csv)
        with sqlite3.connect(str(tmp_db)) as con:
            n = con.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
        assert n == len(df)

    def test_run_metadata_fields(self, null_run, tmp_db):
        """The run record contains expected metadata columns."""
        null_run._run()
        with sqlite3.connect(str(tmp_db)) as con:
            row = con.execute(
                "SELECT run_date, created_at FROM runs LIMIT 1"
            ).fetchone()
        assert row is not None
        assert row[0] is not None   # run_date


# ── Lock mechanism tests ──────────────────────────────────────────────────────

class TestLockMechanism:
    def test_acquire_release_roundtrip(self, tmp_path, monkeypatch):
        """Acquire then release leaves no lock file."""
        import _mw_fetch
        lock = tmp_path / ".run.lock"
        monkeypatch.setattr(_mw_fetch, "_LOCK_PATH", lock)
        assert not lock.exists()
        assert md._acquire_lock()
        assert lock.exists()
        md._release_lock()
        assert not lock.exists()

    def test_double_acquire_fails(self, tmp_path, monkeypatch, capsys):
        """A second _acquire_lock() returns False when lock is already held."""
        import _mw_fetch
        lock = tmp_path / ".run.lock"
        monkeypatch.setattr(_mw_fetch, "_LOCK_PATH", lock)
        assert md._acquire_lock()
        try:
            result = md._acquire_lock()
            assert not result
        finally:
            md._release_lock()

    def test_lock_contains_pid(self, tmp_path, monkeypatch):
        """Lock file contains the current process PID."""
        import _mw_fetch
        lock = tmp_path / ".run.lock"
        monkeypatch.setattr(_mw_fetch, "_LOCK_PATH", lock)
        md._acquire_lock()
        try:
            pid = int(lock.read_text().strip())
            assert pid == os.getpid()
        finally:
            md._release_lock()
