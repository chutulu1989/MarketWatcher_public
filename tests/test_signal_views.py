"""
Unit tests for dashboard/signal_views.py pure logic functions.

The render_* functions require a live Streamlit session and cannot be tested here.
We test the helper functions that contain business logic and are pure (no I/O).
"""
from __future__ import annotations
import sys
import os
import datetime as dt

import pandas as pd
import pytest

# Add project root to path so signal_views can resolve its own imports
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "dashboard"))

from dashboard.signal_views import (
    _score_history_series,
    _SIG_RANK,
    _SIG_PTS,
    _SIG_NUM,
)


# ── Fixtures ──────────────────────────────────────────────────────────────────
CATS = {
    "FUNDING": ["metric_a", "metric_b"],
    "CREDIT":  ["metric_c"],
}

WEIGHTS = {"FUNDING": 3.0, "CREDIT": 2.0}

STUBS: frozenset = frozenset()


def _make_df(rows: list[dict]) -> pd.DataFrame:
    """Build a minimal all_df from row dicts with Date, Metric, Signal."""
    df = pd.DataFrame(rows)
    df["Date"] = pd.to_datetime(df["Date"]).dt.date
    return df


# ── _SIG_* constants ──────────────────────────────────────────────────────────
class TestSigConstants:
    def test_rank_ordering(self):
        assert _SIG_RANK["RED"] > _SIG_RANK["AMBER"] > _SIG_RANK["GREEN"] > _SIG_RANK["N/A"]

    def test_pts_red_highest(self):
        assert _SIG_PTS["RED"] > _SIG_PTS["AMBER"] > _SIG_PTS["GREEN"]
        assert _SIG_PTS["N/A"] == 0

    def test_num_ordering(self):
        assert _SIG_NUM["RED"] > _SIG_NUM["AMBER"] > _SIG_NUM["GREEN"] > _SIG_NUM["N/A"]

    def test_pts_green_zero(self):
        assert _SIG_PTS["GREEN"] == 0

    def test_pts_red_max(self):
        assert _SIG_PTS["RED"] == 100


# ── _score_history_series ─────────────────────────────────────────────────────
class TestScoreHistorySeries:
    def _base_rows(self, date="2026-05-01"):
        return [
            {"Date": date, "Metric": "metric_a", "Signal": "GREEN"},
            {"Date": date, "Metric": "metric_b", "Signal": "GREEN"},
            {"Date": date, "Metric": "metric_c", "Signal": "GREEN"},
        ]

    def test_returns_two_lists(self):
        df = _make_df(self._base_rows())
        dates, scores = _score_history_series(df, CATS, WEIGHTS, STUBS)
        assert isinstance(dates, list)
        assert isinstance(scores, list)
        assert len(dates) == len(scores) == 1

    def test_all_green_score_zero(self):
        df = _make_df(self._base_rows())
        _, scores = _score_history_series(df, CATS, WEIGHTS, STUBS)
        assert scores[0] == 0

    def test_all_red_score_100(self):
        rows = [
            {"Date": "2026-05-01", "Metric": "metric_a", "Signal": "RED"},
            {"Date": "2026-05-01", "Metric": "metric_b", "Signal": "RED"},
            {"Date": "2026-05-01", "Metric": "metric_c", "Signal": "RED"},
        ]
        df = _make_df(rows)
        _, scores = _score_history_series(df, CATS, WEIGHTS, STUBS)
        assert scores[0] == 100

    def test_single_red_partial_score(self):
        rows = [
            {"Date": "2026-05-01", "Metric": "metric_a", "Signal": "RED"},
            {"Date": "2026-05-01", "Metric": "metric_b", "Signal": "GREEN"},
            {"Date": "2026-05-01", "Metric": "metric_c", "Signal": "GREEN"},
        ]
        df = _make_df(rows)
        _, scores = _score_history_series(df, CATS, WEIGHTS, STUBS)
        # Only metric_a (weight 3) is RED; total_w = 3+3+2 = 8
        # total_s = 3 * 100 = 300; score = 300/8 = 37
        assert scores[0] == 37

    def test_stubs_excluded_from_weight(self):
        stubs = frozenset({"metric_a"})
        rows = [
            {"Date": "2026-05-01", "Metric": "metric_a", "Signal": "RED"},  # stub — skip
            {"Date": "2026-05-01", "Metric": "metric_b", "Signal": "GREEN"},
            {"Date": "2026-05-01", "Metric": "metric_c", "Signal": "GREEN"},
        ]
        df = _make_df(rows)
        _, scores = _score_history_series(df, CATS, WEIGHTS, stubs)
        # metric_a excluded: total_w = 3 + 2 = 5, total_s = 0 → score = 0
        assert scores[0] == 0

    def test_multiple_dates_sorted_in_order(self):
        rows = (
            [{"Date": "2026-05-01", "Metric": m, "Signal": "GREEN"} for m in ("metric_a", "metric_b", "metric_c")]
            + [{"Date": "2026-05-02", "Metric": m, "Signal": "RED"} for m in ("metric_a", "metric_b", "metric_c")]
        )
        df = _make_df(rows)
        dates, scores = _score_history_series(df, CATS, WEIGHTS, STUBS)
        assert len(dates) == 2
        assert scores[0] == 0    # green day
        assert scores[1] == 100  # red day

    def test_na_signals_score_zero(self):
        rows = [
            {"Date": "2026-05-01", "Metric": "metric_a", "Signal": "N/A"},
            {"Date": "2026-05-01", "Metric": "metric_b", "Signal": "N/A"},
            {"Date": "2026-05-01", "Metric": "metric_c", "Signal": "N/A"},
        ]
        df = _make_df(rows)
        _, scores = _score_history_series(df, CATS, WEIGHTS, STUBS)
        assert scores[0] == 0

    def test_empty_df_returns_empty_lists(self):
        df = pd.DataFrame(columns=["Date", "Metric", "Signal"])
        dates, scores = _score_history_series(df, CATS, WEIGHTS, STUBS)
        assert dates == []
        assert scores == []

    def test_unknown_metric_ignored_gracefully(self):
        rows = [
            {"Date": "2026-05-01", "Metric": "metric_a", "Signal": "GREEN"},
            {"Date": "2026-05-01", "Metric": "totally_unknown", "Signal": "RED"},
        ]
        df = _make_df(rows)
        # "totally_unknown" isn't in CATS, so it shouldn't affect the score
        dates, scores = _score_history_series(df, CATS, WEIGHTS, STUBS)
        assert len(dates) == 1  # one date group

    def test_category_weight_applied_correctly(self):
        # metric_c is in CREDIT (weight 2); metric_a is in FUNDING (weight 3)
        rows = [
            {"Date": "2026-05-01", "Metric": "metric_a", "Signal": "GREEN"},
            {"Date": "2026-05-01", "Metric": "metric_b", "Signal": "GREEN"},
            {"Date": "2026-05-01", "Metric": "metric_c", "Signal": "RED"},
        ]
        df = _make_df(rows)
        _, scores = _score_history_series(df, CATS, WEIGHTS, STUBS)
        # total_w = 3 + 3 + 2 = 8; total_s = 2 * 100 = 200; score = 200/8 = 25
        assert scores[0] == 25

    def test_amber_signal_uses_correct_pts(self):
        rows = [
            {"Date": "2026-05-01", "Metric": "metric_a", "Signal": "AMBER"},
            {"Date": "2026-05-01", "Metric": "metric_b", "Signal": "GREEN"},
            {"Date": "2026-05-01", "Metric": "metric_c", "Signal": "GREEN"},
        ]
        df = _make_df(rows)
        _, scores = _score_history_series(df, CATS, WEIGHTS, STUBS)
        # total_w = 8; total_s = 3 * 45 = 135; score = 135/8 = 16
        assert scores[0] == 16

    def test_score_is_integer(self):
        rows = self._base_rows()
        df = _make_df(rows)
        _, scores = _score_history_series(df, CATS, WEIGHTS, STUBS)
        assert isinstance(scores[0], int)

    def test_missing_category_weight_uses_default_one(self):
        cats_no_weight = {"ORPHAN": ["metric_a"]}
        weights_no_orphan: dict = {}
        rows = [{"Date": "2026-05-01", "Metric": "metric_a", "Signal": "RED"}]
        df = _make_df(rows)
        _, scores = _score_history_series(df, cats_no_weight, weights_no_orphan, STUBS)
        # weight defaults to 1.0; total_w = 1, total_s = 100 → score = 100
        assert scores[0] == 100
