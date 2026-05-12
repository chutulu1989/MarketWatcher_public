"""Tests for pure helper functions — no network, no DB."""
import math
import pandas as pd
import pytest

import market_dashboard as md
from market_dashboard import (
    bps,
    fmt_usd,
    extract_first_number,
    last_value,
    last_two_values,
    _safe_float,
    _z_score,
    max_level,
)


# ── bps ────────────────────────────────────────────────────────────────────────
class TestBps:
    def test_positive(self):
        assert bps(0.01) == pytest.approx(100.0)

    def test_zero(self):
        assert bps(0.0) == 0.0

    def test_negative(self):
        assert bps(-0.005) == pytest.approx(-50.0)


# ── fmt_usd ───────────────────────────────────────────────────────────────────
class TestFmtUsd:
    def test_none(self):
        assert fmt_usd(None) == "n/a"

    def test_nan(self):
        assert fmt_usd(float("nan")) == "n/a"

    def test_inf(self):
        assert fmt_usd(float("inf")) == "n/a"

    def test_trillions(self):
        assert fmt_usd(3.2e12) == "$3.20T"

    def test_billions(self):
        assert fmt_usd(4.5e9) == "$4.5B"

    def test_millions(self):
        assert fmt_usd(2.1e6) == "$2.1M"

    def test_small(self):
        result = fmt_usd(42.0)
        assert "$42" in result

    def test_negative_billions(self):
        result = fmt_usd(-1.5e9)
        assert "-" in result and "B" in result


# ── extract_first_number ──────────────────────────────────────────────────────
class TestExtractFirstNumber:
    def test_plain_int(self):
        assert extract_first_number("42") == pytest.approx(42.0)

    def test_decimal(self):
        assert extract_first_number("3.14") == pytest.approx(3.14)

    def test_negative(self):
        assert extract_first_number("-7.5") == pytest.approx(-7.5)

    def test_embedded(self):
        assert extract_first_number("SOFR spread 12.3 bps") == pytest.approx(12.3)

    def test_none_input(self):
        assert extract_first_number(None) is None

    def test_no_number(self):
        assert extract_first_number("unavailable") is None

    def test_empty_string(self):
        assert extract_first_number("") is None


# ── last_value / last_two_values ──────────────────────────────────────────────
class TestLastValue:
    def test_normal(self):
        s = pd.Series([1.0, 2.0, 3.0])
        assert last_value(s) == pytest.approx(3.0)

    def test_with_nans(self):
        s = pd.Series([1.0, float("nan"), 2.5])
        assert last_value(s) == pytest.approx(2.5)

    def test_empty(self):
        assert last_value(pd.Series([], dtype=float)) is None

    def test_none(self):
        assert last_value(None) is None


class TestLastTwoValues:
    def test_normal(self):
        s = pd.Series([1.0, 2.0, 3.0])
        latest, prev = last_two_values(s)
        assert latest == pytest.approx(3.0)
        assert prev == pytest.approx(2.0)

    def test_too_short(self):
        s = pd.Series([1.0])
        assert last_two_values(s) == (None, None)

    def test_none(self):
        assert last_two_values(None) == (None, None)


# ── _safe_float ───────────────────────────────────────────────────────────────
class TestSafeFloat:
    def test_numeric_string(self):
        assert _safe_float("3.14") == pytest.approx(3.14)

    def test_int(self):
        assert _safe_float(5) == pytest.approx(5.0)

    def test_none(self):
        assert _safe_float(None) is None

    def test_empty_string(self):
        assert _safe_float("") is None

    def test_non_numeric(self):
        assert _safe_float("abc") is None


# ── _z_score ──────────────────────────────────────────────────────────────────
class TestZScore:
    def test_basic(self):
        history = [1.0, 2.0, 3.0, 4.0, 5.0]
        z = _z_score(5.0, history)
        assert z is not None
        assert z > 0  # 5.0 is above mean

    def test_below_mean(self):
        history = [1.0, 2.0, 3.0, 4.0, 5.0]
        z = _z_score(1.0, history)
        assert z is not None
        assert z < 0

    def test_too_few_points(self):
        assert _z_score(5.0, [1.0, 2.0, 3.0]) is None

    def test_zero_std(self):
        history = [5.0, 5.0, 5.0, 5.0]
        z = _z_score(5.0, history)
        assert z == pytest.approx(0.0)


# ── max_level ─────────────────────────────────────────────────────────────────
class TestMaxLevel:
    def test_red_beats_amber(self):
        assert max_level("RED", "AMBER") == "RED"

    def test_amber_beats_green(self):
        assert max_level("GREEN", "AMBER") == "AMBER"

    def test_na_is_lowest(self):
        assert max_level("N/A", "GREEN") == "GREEN"

    def test_equal_returns_same(self):
        assert max_level("AMBER", "AMBER") == "AMBER"

    def test_red_beats_na(self):
        assert max_level("N/A", "RED") == "RED"
