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
    # CURIOSITIES
    "get_bee_colony_loss":   lambda: {"loss_count": None, "year": None, "note": "stub"},
    "get_underwear_index":   lambda: {"yoy_pct": None, "note": "stub"},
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


# ── Composite score formula tests ────────────────────────────────────────────

class TestCompositeScoreFormula:
    """Verify the orchestrator wires the weighted formula, not the old count-based one."""

    def test_signal_outcomes_row_created(self, null_run, tmp_db):
        """_run() must write a signal_outcomes row for the run date."""
        null_run._run()
        with sqlite3.connect(str(tmp_db)) as con:
            row = con.execute("SELECT composite_score FROM signal_outcomes").fetchone()
        assert row is not None

    def test_signal_outcomes_score_is_int_in_range(self, null_run, tmp_db):
        """composite_score must be an integer in [0, 100]."""
        null_run._run()
        with sqlite3.connect(str(tmp_db)) as con:
            score = con.execute(
                "SELECT composite_score FROM signal_outcomes"
            ).fetchone()[0]
        assert isinstance(score, int)
        assert 0 <= score <= 100

    def test_all_na_gives_zero_score(self, monkeypatch, tmp_db, tmp_path):
        """When every metric is N/A the composite score must be 0 (not NaN or ghost score)."""
        from dashboard._compute import compute_weighted_score
        from dashboard._constants import CATEGORIES, KNOWN_STUBS, COMPOSITE_EXCLUDED

        all_metrics = [
            m for metrics in CATEGORIES.values() for m in metrics
            if m not in KNOWN_STUBS and m not in COMPOSITE_EXCLUDED
        ]
        df = pd.DataFrame(
            [(m, "N/A") for m in all_metrics], columns=["Metric", "Signal"]
        )
        lookup = dict(zip(df["Metric"], df["Signal"]))
        score = compute_weighted_score(df, lookup)
        assert score == 0

    def test_na_excluded_from_denominator(self):
        """N/A metrics must NOT drag the score toward 0.

        Scenario: 1 RED metric + 99 N/A metrics.
        Old formula: (1*100 + 0*45) / 100 = 1  ← suppressed by N/A denominator.
        Correct formula: 100 (only 1 contributing metric, which is RED).
        """
        from dashboard._compute import compute_weighted_score
        from dashboard._constants import CATEGORIES, KNOWN_STUBS, COMPOSITE_EXCLUDED

        eligible = [
            m for metrics in CATEGORIES.values() for m in metrics
            if m not in KNOWN_STUBS and m not in COMPOSITE_EXCLUDED
        ]
        assert len(eligible) >= 2, "Need at least 2 eligible metrics for this test"

        # Make first eligible metric RED, everything else N/A
        lookup = {m: "N/A" for m in eligible}
        lookup[eligible[0]] = "RED"
        df = pd.DataFrame(list(lookup.items()), columns=["Metric", "Signal"])

        score = compute_weighted_score(df, lookup)
        # With N/A excluded from denominator, one RED metric → score = 100
        assert score == 100, (
            f"Expected 100 (only one non-N/A metric is RED), got {score}. "
            "N/A metrics are likely still counted in the denominator."
        )

    def test_weighted_score_exceeds_naive_count_score(self):
        """HIGH-WEIGHT RED metrics should score higher than LOW-WEIGHT RED metrics.

        Scenario: compare one RED in FUNDING PLUMBING (w=3.5) vs one RED in
        OSINT / ALT DATA (w=0.3). The weighted score for the high-weight RED must
        exceed the low-weight RED. This is robust regardless of total metric count
        because the 10x weight ratio survives integer rounding.
        """
        from dashboard._compute import compute_weighted_score
        from dashboard._constants import CATEGORIES, KNOWN_STUBS, COMPOSITE_EXCLUDED

        def _eligible(cat):
            return [m for m in CATEGORIES.get(cat, [])
                    if m not in KNOWN_STUBS and m not in COMPOSITE_EXCLUDED]

        funding_metrics = _eligible("FUNDING PLUMBING")
        osint_metrics   = _eligible("OSINT / ALT DATA")
        assert funding_metrics, "FUNDING PLUMBING must have eligible metrics"
        assert osint_metrics,   "OSINT / ALT DATA must have eligible metrics"

        all_eligible = [
            m for metrics in CATEGORIES.values() for m in metrics
            if m not in KNOWN_STUBS and m not in COMPOSITE_EXCLUDED
        ]

        # Score with one RED in high-weight category (FUNDING PLUMBING, w=3.0)
        lk_high = {m: "GREEN" for m in all_eligible}
        lk_high[funding_metrics[0]] = "RED"
        df_high = pd.DataFrame(list(lk_high.items()), columns=["Metric", "Signal"])
        score_high = compute_weighted_score(df_high, lk_high)

        # Score with one RED in low-weight category (OSINT / ALT DATA, w=0.3)
        lk_low = {m: "GREEN" for m in all_eligible}
        lk_low[osint_metrics[0]] = "RED"
        df_low = pd.DataFrame(list(lk_low.items()), columns=["Metric", "Signal"])
        score_low = compute_weighted_score(df_low, lk_low)

        assert score_high > score_low, (
            f"RED in FUNDING PLUMBING (score={score_high}) must exceed RED in "
            f"OSINT / ALT DATA (score={score_low}). Weight ratio is 3.0/0.3=10x."
        )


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
