"""
Threshold consistency tests.

Two concerns:
1. thresholds.yaml loads cleanly and has required structure.
2. config-wired scorers (move, bank_reserves, auction) agree with yaml values.
3. Signal.__post_init__ rejects invalid level strings.
"""
import pytest
from db import Signal
from thresholds import THRESHOLDS, _t
from scorers import score_move, score_bank_reserves, score_auction


# ── thresholds.yaml loads and has required keys ───────────────────────────────

class TestYamlStructure:
    REQUIRED_METRICS = [
        "move", "bank_reserves", "rrp", "hy_oas", "nfci", "stlfsi",
        "baa_10y", "sofr_effr_spread", "cot", "auction_btc", "auction_indirect",
        "btc_funding_ann_bps", "edgar_going_concern",
    ]

    def test_yaml_loaded(self):
        assert len(THRESHOLDS) > 0, "thresholds.yaml failed to load"

    @pytest.mark.parametrize("metric", REQUIRED_METRICS)
    def test_required_metric_present(self, metric):
        assert metric in THRESHOLDS, f"thresholds.yaml missing metric: {metric}"

    def test_move_has_both_levels(self):
        assert "red_above" in THRESHOLDS["move"]
        assert "amber_above" in THRESHOLDS["move"]

    def test_bank_reserves_has_both_levels(self):
        assert "red_below_usd" in THRESHOLDS["bank_reserves"]
        assert "amber_below_usd" in THRESHOLDS["bank_reserves"]

    def test_red_stricter_than_amber_move(self):
        assert THRESHOLDS["move"]["red_above"] > THRESHOLDS["move"]["amber_above"]

    def test_red_stricter_than_amber_bank_reserves(self):
        assert THRESHOLDS["bank_reserves"]["red_below_usd"] < THRESHOLDS["bank_reserves"]["amber_below_usd"]

    def test_auction_btc_all_tenors(self):
        btc = THRESHOLDS["auction_btc"]
        for tenor in ("2Y", "10Y", "30Y"):
            assert tenor in btc, f"auction_btc missing tenor {tenor}"
            assert "floor" in btc[tenor]

    def test_auction_indirect_all_tenors(self):
        ind = THRESHOLDS["auction_indirect"]
        for tenor in ("2Y", "10Y", "30Y"):
            assert tenor in ind, f"auction_indirect missing tenor {tenor}"

    def test_cot_has_z_thresholds(self):
        cot = THRESHOLDS["cot"]
        assert cot["red_z"] > cot["amber_z"]


# ── config-wired scorers agree with yaml values ───────────────────────────────

class TestConfigWiredScorers:
    """Verify that scorers respects yaml overrides correctly."""

    def test_move_red_threshold_from_yaml(self):
        red_t = _t("move", "red_above", 130)
        assert score_move(red_t + 1).level == "RED"
        assert score_move(red_t - 1).level != "RED"

    def test_move_amber_threshold_from_yaml(self):
        amber_t = _t("move", "amber_above", 110)
        red_t   = _t("move", "red_above", 130)
        mid = (amber_t + red_t) / 2
        assert score_move(mid).level == "AMBER"

    def test_bank_reserves_red_threshold_from_yaml(self):
        red_t = _t("bank_reserves", "red_below_usd", 3.0e12)
        assert score_bank_reserves(red_t - 1).level == "RED"
        assert score_bank_reserves(red_t + 1).level != "RED"

    def test_bank_reserves_amber_threshold_from_yaml(self):
        amber_t = _t("bank_reserves", "amber_below_usd", 3.5e12)
        red_t   = _t("bank_reserves", "red_below_usd", 3.0e12)
        mid = (amber_t + red_t) / 2
        assert score_bank_reserves(mid).level == "AMBER"

    def test_auction_btc_10y_red(self):
        floor = _t("auction_btc", "10Y", {}).get("floor", 2.4)
        margin = _t("auction_btc", "10Y", {}).get("red_margin", 0.3)
        sig = score_auction("10Y", floor - margin - 0.01, 70.0)
        assert sig.level == "RED"

    def test_auction_btc_10y_amber(self):
        floor = _t("auction_btc", "10Y", {}).get("floor", 2.4)
        sig = score_auction("10Y", floor - 0.01, 70.0)
        assert sig.level == "AMBER"

    def test_auction_btc_10y_green(self):
        floor = _t("auction_btc", "10Y", {}).get("floor", 2.4)
        sig = score_auction("10Y", floor + 0.1, 70.0)
        assert sig.level == "GREEN"


# ── Signal validator ──────────────────────────────────────────────────────────

class TestSignalValidator:
    def test_valid_green(self):
        sig = Signal("GREEN", "all good")
        assert sig.level == "GREEN"

    def test_valid_amber(self):
        assert Signal("AMBER", "watch").level == "AMBER"

    def test_valid_red(self):
        assert Signal("RED", "alert").level == "RED"

    def test_valid_na(self):
        assert Signal("N/A", "unavailable").level == "N/A"

    def test_invalid_level_raises(self):
        with pytest.raises(ValueError, match="Signal.level"):
            Signal("ORANGE", "bad")

    def test_empty_level_raises(self):
        with pytest.raises(ValueError):
            Signal("", "empty")

    def test_lowercase_raises(self):
        with pytest.raises(ValueError):
            Signal("red", "lowercase")

    def test_detail_can_be_empty_string(self):
        sig = Signal("GREEN", "")
        assert sig.detail == ""
