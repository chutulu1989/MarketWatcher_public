"""
Integration smoke tests for market_dashboard._run() orchestration.

_run() is executed ONCE at module scope via the _run_once fixture — not per-test.
All smoke / DB / composite tests read from those shared outputs.  This keeps
disk I/O minimal so Windows Defender doesn't accumulate enough file-scan events
to send SIGINT to the pytest process.
"""
from __future__ import annotations
import io
import os
import sys
import json
import sqlite3
import contextlib

import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import market_dashboard as md


def _build_null_F() -> dict:
    """Build a null fetch result covering every key in _FETCH_PLAN."""
    from _mw_meta import _FETCH_PLAN
    null_F = {key: None for key, _ in _FETCH_PLAN}
    null_F.update({
        "rrp":          {"rrp_total": None, "rrp_counterparties": None,
                         "rrp_1d_delta": None, "rrp_wow_pct": None},
        "vix_futures":  {"m1": None, "m2": None, "fallback": False},
        "intraday":     {"tlt_pct": None, "tnx_bps": None},
        "micro":        {"odd_closes": None, "dark_pool_premium": None, "notes": "stub"},
        "vix_fe":       {"vix9d": None, "vix_spot": None, "vix1d": None},
        "gold":         {"price": None, "pct_chg": None},
        "em_fx":        {"usdtry": None, "usdbrl": None},
        "breadth":      {"rsp_spy_ratio": None, "rsp_spy_1m_pct": None,
                         "iwm_spy_1m_pct": None},
        "cot":          {},
        "auctions":     {},
        "cliff":        {"bbb_oas": None, "b_oas": None, "ccc_oas": None,
                         "ci_tightening": None},
        "claims":       {"icsa": None, "ic4wma": None},
        "sofr_bgcr":    {"sofr": None, "bgcr": None, "tgcr": None},
        "gtrends":      {},
        "edgar_gc":     {"count_30d": None, "avg_12m": None, "count_prior_year": None},
        "insider":      {"cluster_count": None, "companies": []},
        "eia_grid":     {"yoy_pct": None, "note": "stub"},
        "news_sent":    {"n_headlines": 0, "compound": 0.0,
                         "top_bearish": [], "top_bullish": []},
        "edgar_aud":    {"entity_count": None, "entity_count_prior": None,
                         "new_entities": [], "top_new": []},
        "congress":     {"cluster_count": None, "top_tickers": [],
                         "sell_dominated": False, "raw_count": 0},
        "auction_tail": {"2Y": None, "10Y": None, "30Y": None},
        "finra_short":  {"ratio": None, "date": None},
        "bank_stress":  {"iv_rv_ratio": None, "deposit_wow_pct": None},
        "bee":          {"loss_count": None, "year": None, "note": "stub"},
        "underwear":    {"yoy_pct": None, "note": "stub"},
    })
    return null_F


@pytest.fixture(scope="module")
def _run_once(tmp_path_factory):
    """
    Calls _run() exactly ONCE for the whole test module.

    Uses pytest.MonkeyPatch() (not the function-scoped monkeypatch fixture) so
    patches persist across all tests in this module without per-test overhead.
    stdout is redirected to a StringIO during _run() to suppress the 80-line
    markdown report — avoids terminal I/O that would trigger Windows Defender.
    """
    import db

    mp   = pytest.MonkeyPatch()
    base = tmp_path_factory.mktemp("orch")
    data_dir   = base / "data"
    report_dir = base / "reports"
    data_dir.mkdir()
    report_dir.mkdir()

    db_file = base / "test_mw.db"
    mp.setattr(md, "DB_PATH",    str(db_file))
    mp.setattr(db, "DB_PATH",    str(db_file))
    md.db_init()

    mp.setattr(md, "DATA_DIR",   str(data_dir))
    mp.setattr(md, "REPORT_DIR", str(report_dir))
    mp.setattr(md, "ROOT",       str(base))
    mp.setattr(md, "parallel_fetch", lambda: (_build_null_F(), set()))

    with contextlib.redirect_stdout(io.StringIO()):
        md._run()

    yield {"base": base, "data_dir": data_dir,
           "report_dir": report_dir, "db_file": db_file}

    mp.undo()


# ── Smoke tests ───────────────────────────────────────────────────────────────

class TestRunSmoke:
    def test_run_completes(self, _run_once):
        """_run() must have completed without raising; the fixture proves it."""

    def test_run_produces_csv(self, _run_once):
        """A CSV snapshot file is written to DATA_DIR."""
        csvs = list(_run_once["data_dir"].glob("*_market_snapshot.csv"))
        assert len(csvs) == 1

    def test_run_produces_markdown(self, _run_once):
        """A markdown report is written to REPORT_DIR."""
        mds = list(_run_once["report_dir"].glob("*_market_report.md"))
        assert len(mds) == 1

    def test_run_produces_run_log(self, _run_once):
        """A JSON run log is written to ROOT/logs/."""
        logs = list((_run_once["base"] / "logs").glob("*_run.json"))
        assert len(logs) == 1
        with open(logs[0]) as f:
            data = json.load(f)
        assert "run_date" in data
        assert "metrics_total" in data
        assert data["metrics_total"] > 0

    def test_csv_has_correct_columns(self, _run_once):
        """CSV output has exactly the expected columns."""
        csv = next(_run_once["data_dir"].glob("*_market_snapshot.csv"))
        df  = pd.read_csv(csv)
        assert list(df.columns) == ["Metric", "Signal", "Details"]

    def test_all_signals_valid(self, _run_once):
        """Every row in the CSV has a valid signal level."""
        csv = next(_run_once["data_dir"].glob("*_market_snapshot.csv"))
        df  = pd.read_csv(csv, keep_default_na=False)
        valid = {"RED", "AMBER", "GREEN", "N/A"}
        bad   = df[~df["Signal"].isin(valid)]
        assert bad.empty, (
            f"Invalid signal levels: "
            f"{list(bad[['Metric','Signal']].itertuples(index=False))}"
        )

    def test_no_empty_metric_names(self, _run_once):
        """No metric row has an empty or NaN name."""
        csv = next(_run_once["data_dir"].glob("*_market_snapshot.csv"))
        df  = pd.read_csv(csv)
        assert df["Metric"].notna().all()
        assert (df["Metric"].str.strip() != "").all()

    def test_metric_count_is_substantial(self, _run_once):
        """_run() should produce at least 60 metrics."""
        csv = next(_run_once["data_dir"].glob("*_market_snapshot.csv"))
        df  = pd.read_csv(csv)
        assert len(df) >= 60, f"Expected ≥60 metrics, got {len(df)}"

    def test_no_duplicate_metric_names(self, _run_once):
        """Each metric name appears exactly once in the output."""
        csv   = next(_run_once["data_dir"].glob("*_market_snapshot.csv"))
        df    = pd.read_csv(csv)
        dupes = df[df.duplicated(subset=["Metric"])]["Metric"].tolist()
        assert not dupes, f"Duplicate metric names: {dupes}"


# ── DB persistence tests ──────────────────────────────────────────────────────

class TestDbPersistence:
    def test_observations_saved(self, _run_once):
        """_run() persists at least one observation to the DB."""
        with sqlite3.connect(str(_run_once["db_file"])) as con:
            n = con.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
        assert n > 0

    def test_run_record_created(self, _run_once):
        """Exactly one run record is created in the runs table."""
        with sqlite3.connect(str(_run_once["db_file"])) as con:
            n = con.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
        assert n == 1

    def test_all_observations_have_metric(self, _run_once):
        """Every observation joins to a valid metric row (no orphaned observations)."""
        with sqlite3.connect(str(_run_once["db_file"])) as con:
            orphans = con.execute("""
                SELECT COUNT(*) FROM observations o
                WHERE NOT EXISTS (
                    SELECT 1 FROM metrics m WHERE m.metric_id = o.metric_id
                )
            """).fetchone()[0]
        assert orphans == 0

    def test_observation_count_matches_csv(self, _run_once):
        """DB observation count matches the CSV row count."""
        csv = next(_run_once["data_dir"].glob("*_market_snapshot.csv"))
        df  = pd.read_csv(csv)
        with sqlite3.connect(str(_run_once["db_file"])) as con:
            n = con.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
        assert n == len(df)

    def test_run_metadata_fields(self, _run_once):
        """The run record contains expected metadata columns."""
        with sqlite3.connect(str(_run_once["db_file"])) as con:
            row = con.execute(
                "SELECT run_date, created_at FROM runs LIMIT 1"
            ).fetchone()
        assert row is not None
        assert row[0] is not None


# ── Composite score formula tests ────────────────────────────────────────────

class TestCompositeScoreFormula:
    """Verify the orchestrator wires the weighted formula, not the old count-based one."""

    def test_signal_outcomes_row_created(self, _run_once):
        """_run() must write a signal_outcomes row for the run date."""
        with sqlite3.connect(str(_run_once["db_file"])) as con:
            row = con.execute(
                "SELECT composite_score FROM signal_outcomes"
            ).fetchone()
        assert row is not None

    def test_signal_outcomes_score_is_int_in_range(self, _run_once):
        """composite_score must be an integer in [0, 100]."""
        with sqlite3.connect(str(_run_once["db_file"])) as con:
            score = con.execute(
                "SELECT composite_score FROM signal_outcomes"
            ).fetchone()[0]
        assert isinstance(score, int)
        assert 0 <= score <= 100

    def test_all_na_gives_zero_score(self):
        """When every metric is N/A the composite score must be 0."""
        from dashboard._compute import compute_weighted_score
        from dashboard._constants import CATEGORIES, KNOWN_STUBS, COMPOSITE_EXCLUDED

        all_metrics = [
            m for metrics in CATEGORIES.values() for m in metrics
            if m not in KNOWN_STUBS and m not in COMPOSITE_EXCLUDED
        ]
        df     = pd.DataFrame([(m, "N/A") for m in all_metrics],
                              columns=["Metric", "Signal"])
        lookup = dict(zip(df["Metric"], df["Signal"]))
        assert compute_weighted_score(df, lookup) == 0

    def test_na_excluded_from_denominator(self):
        """N/A metrics must NOT drag the score toward 0.

        Scenario: 1 RED metric + all others N/A.
        Correct formula: 100 (only 1 contributing metric, which is RED).
        """
        from dashboard._compute import compute_weighted_score
        from dashboard._constants import CATEGORIES, KNOWN_STUBS, COMPOSITE_EXCLUDED

        eligible = [
            m for metrics in CATEGORIES.values() for m in metrics
            if m not in KNOWN_STUBS and m not in COMPOSITE_EXCLUDED
        ]
        assert len(eligible) >= 2

        lookup = {m: "N/A" for m in eligible}
        lookup[eligible[0]] = "RED"
        df    = pd.DataFrame(list(lookup.items()), columns=["Metric", "Signal"])
        score = compute_weighted_score(df, lookup)
        assert score == 100, (
            f"Expected 100 (only one non-N/A metric is RED), got {score}. "
            "N/A metrics are likely still counted in the denominator."
        )

    def test_weighted_score_exceeds_naive_count_score(self):
        """HIGH-WEIGHT RED metrics should score higher than LOW-WEIGHT RED metrics."""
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

        lk_high = {m: "GREEN" for m in all_eligible}
        lk_high[funding_metrics[0]] = "RED"
        df_high    = pd.DataFrame(list(lk_high.items()), columns=["Metric", "Signal"])
        score_high = compute_weighted_score(df_high, lk_high)

        lk_low = {m: "GREEN" for m in all_eligible}
        lk_low[osint_metrics[0]] = "RED"
        df_low    = pd.DataFrame(list(lk_low.items()), columns=["Metric", "Signal"])
        score_low = compute_weighted_score(df_low, lk_low)

        assert score_high > score_low, (
            f"RED in FUNDING PLUMBING (score={score_high}) must exceed RED in "
            f"OSINT / ALT DATA (score={score_low}). Weight ratio is 3.0/0.3=10x."
        )


# ── Lock mechanism tests ──────────────────────────────────────────────────────
# Marked slow: these tests create a real .run.lock file and immediately read it
# back — the create→read sequence triggers Windows Defender's real-time scan,
# which delivers an un-ignorable CTRL_BREAK_EVENT that kills the pytest process.
# Run explicitly with:  py -m pytest tests/test_orchestration.py -m slow

@pytest.mark.slow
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

    def test_double_acquire_fails(self, tmp_path, monkeypatch):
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
