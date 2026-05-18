"""
Tests for all pure scorer functions in scorers.py.

Every scorer is a pure function (no network, no DB) — zero mocking needed.
Pattern: RED boundary, AMBER boundary, GREEN case, N/A (None input) case.
"""
import pytest
from db import Signal
from scorers import (
    score_rrp,  # noqa: F401 (all used in test functions below)
    score_move,
    score_nfci,
    score_stlfsi,
    score_baa10y,
    score_usd_index,
    score_sofr_effr,
    score_srf,
    score_vix_curve,
    score_hy_oas,
    score_intraday_rates_moves,
    score_usdjpy,
    score_jp10y,
    score_us_jp_spread,
    score_tga,
    score_bank_reserves,
    score_obfr_effr,
    score_ig_oas,
    score_cp_ted,
    score_yield_curve,
    score_real_yield,
    score_breakeven,
    score_mortgage_spread,
    score_vvix,
    score_skew,
    score_vix_front_end,
    score_move_vix_ratio,
    score_gold,
    score_em_fx_stress,
    score_fed_bs_delta,
    score_rrp_wow,
    score_tga_wow,
    score_sofr90_ois_proxy,
    score_jgb_velocity,
    score_nikkei,
    score_eurjpy_carry,
    score_spy_pcr,
    score_primary_dealer_net,
    score_sofr_slope,
    score_fedwatch,
    score_cot,
    score_auction,
    score_ofr_fsi,
    score_anfci,
    score_initial_claims,
    score_vol_risk_premium,
    score_skew_slope,
    score_cip_proxy,
    score_wti,
    score_copper_gold,
    score_euro_hy,
    score_emb_lqd,
    score_bdi,
    score_cfpb,
    score_btc_funding,
    score_withholding,
    score_edgar_going_concern,
    score_finra_short_ratio,
    score_insider_clusters,
    score_fdic_failures,
    score_cnn_fear_greed,
    score_crypto_fear_greed,
    score_bee_colony,
)
from fetchers import score_cushing


# ── Helpers ───────────────────────────────────────────────────────────────────
def _is_red(sig: Signal) -> bool:
    return sig.level == "RED"

def _is_amber(sig: Signal) -> bool:
    return sig.level == "AMBER"

def _is_green(sig: Signal) -> bool:
    return sig.level == "GREEN"

def _is_na(sig: Signal) -> bool:
    return sig.level == "N/A"


# ── score_rrp ─────────────────────────────────────────────────────────────────
class TestScoreRrp:
    def test_red_both_conditions(self):
        assert _is_red(score_rrp(20e9, 8))       # total < $25B AND counterparties ≤ 10

    def test_amber_both_conditions_met(self):
        # AND logic: total < $75B *and* counterparties ≤ 15
        assert _is_amber(score_rrp(50e9, 12))

    def test_green_low_total_but_ok_counterparties(self):
        # Low total alone is not enough — counterparties above threshold → GREEN
        assert _is_green(score_rrp(50e9, 20))

    def test_green_low_counterparties_but_ok_total(self):
        # Low counterparties alone is not enough — total above threshold → GREEN
        assert _is_green(score_rrp(100e9, 14))

    def test_green(self):
        sig = score_rrp(200e9, 25)   # total > $75B, counterparties > 15
        assert _is_green(sig)

    def test_na_no_data(self):
        sig = score_rrp(None, None)
        assert _is_na(sig)

    def test_na_only_one_none(self):
        # When total given but counterparties unknown — should still score on total
        sig = score_rrp(50e9, None)
        assert sig.level in ("GREEN", "AMBER", "RED")


# ── score_move ────────────────────────────────────────────────────────────────
class TestScoreMove:
    def test_red(self):
        assert _is_red(score_move(155.0))

    def test_amber(self):
        assert _is_amber(score_move(125.0))

    def test_green(self):
        assert _is_green(score_move(90.0))

    def test_na(self):
        assert _is_na(score_move(None))


# ── score_nfci ────────────────────────────────────────────────────────────────
class TestScoreNfci:
    def test_red(self):
        assert _is_red(score_nfci(0.6))

    def test_amber(self):
        assert _is_amber(score_nfci(0.1))

    def test_green(self):
        assert _is_green(score_nfci(-0.3))

    def test_na(self):
        assert _is_na(score_nfci(None))


# ── score_stlfsi ──────────────────────────────────────────────────────────────
class TestScoreStlfsi:
    def test_red(self):
        assert _is_red(score_stlfsi(1.5))

    def test_amber(self):
        assert _is_amber(score_stlfsi(0.3))

    def test_green(self):
        assert _is_green(score_stlfsi(-0.5))

    def test_na(self):
        assert _is_na(score_stlfsi(None))


# ── score_baa10y ──────────────────────────────────────────────────────────────
class TestScoreBaa10y:
    def test_red(self):
        assert _is_red(score_baa10y(300.0))    # >250 bps

    def test_amber(self):
        assert _is_amber(score_baa10y(200.0))  # >150 bps

    def test_green(self):
        assert _is_green(score_baa10y(100.0))

    def test_na(self):
        assert _is_na(score_baa10y(None))


# ── score_usd_index ───────────────────────────────────────────────────────────
class TestScoreUsdIndex:
    def test_red(self):
        assert _is_red(score_usd_index(125.0))   # >120

    def test_amber(self):
        assert _is_amber(score_usd_index(115.0)) # >110

    def test_green(self):
        assert _is_green(score_usd_index(100.0))

    def test_na(self):
        assert _is_na(score_usd_index(None))


# ── score_sofr_effr ───────────────────────────────────────────────────────────
class TestScoreSofrEffr:
    def test_red(self):
        assert _is_red(score_sofr_effr(15.0))   # ≥10 bps

    def test_amber(self):
        assert _is_amber(score_sofr_effr(7.0))  # ≥5 bps

    def test_green(self):
        assert _is_green(score_sofr_effr(2.0))

    def test_na(self):
        assert _is_na(score_sofr_effr(None))


# ── score_srf ─────────────────────────────────────────────────────────────────
class TestScoreSrf:
    def test_red(self):
        assert _is_red(score_srf(6e9))   # >$5B

    def test_amber(self):
        assert _is_amber(score_srf(1.0)) # >$0

    def test_green(self):
        assert _is_green(score_srf(0.0))

    def test_na(self):
        assert _is_na(score_srf(None))


# ── score_vix_curve ───────────────────────────────────────────────────────────
class TestScoreVixCurve:
    def test_red_backwardation(self):
        sig = score_vix_curve(30.0, 25.0)
        assert _is_red(sig)

    def test_green_contango(self):
        sig = score_vix_curve(18.0, 22.0)
        assert _is_green(sig)

    def test_fallback_na(self):
        sig = score_vix_curve(None, None, fallback=True)
        assert _is_na(sig)


# ── score_hy_oas ──────────────────────────────────────────────────────────────
class TestScoreHyOas:
    def test_red(self):
        assert _is_red(score_hy_oas(5.0))   # ≥4.5%

    def test_amber(self):
        assert _is_amber(score_hy_oas(4.0)) # ≥3.5%

    def test_green(self):
        assert _is_green(score_hy_oas(3.0))

    def test_na(self):
        assert _is_na(score_hy_oas(None))


# ── score_intraday_rates_moves ────────────────────────────────────────────────
class TestScoreIntradayRatesMoves:
    def test_red_tnx_spike(self):
        assert _is_red(score_intraday_rates_moves(0.5, 25.0))  # |tnx_bps| ≥20

    def test_amber_tlt_move(self):
        assert _is_amber(score_intraday_rates_moves(2.5, 5.0)) # |tlt_pct| ≥2.0

    def test_green(self):
        assert _is_green(score_intraday_rates_moves(0.3, 5.0))

    def test_na(self):
        assert _is_na(score_intraday_rates_moves(None, None))


# ── score_usdjpy ──────────────────────────────────────────────────────────────
class TestScoreUsdjpy:
    def test_red_extreme_weak(self):
        sig = score_usdjpy(0.0, 165.0)   # spot > 160
        assert _is_red(sig)

    def test_red_extreme_strong(self):
        sig = score_usdjpy(0.0, 135.0)   # spot < 140
        assert _is_red(sig)

    def test_red_daily_move(self):
        sig = score_usdjpy(-2.5, 150.0)  # daily_pct ≤ -2.0
        assert _is_red(sig)

    def test_amber_spot(self):
        sig = score_usdjpy(0.0, 157.0)   # spot > 155
        assert _is_amber(sig)

    def test_green(self):
        sig = score_usdjpy(0.1, 150.0)
        assert _is_green(sig)

    def test_na(self):
        assert _is_na(score_usdjpy(None, None))


# ── score_jp10y ───────────────────────────────────────────────────────────────
class TestScoreJp10y:
    def test_red(self):
        assert _is_red(score_jp10y(2.6))   # ≥2.50%

    def test_amber(self):
        assert _is_amber(score_jp10y(2.1)) # ≥2.00%

    def test_green(self):
        assert _is_green(score_jp10y(0.8))

    def test_na(self):
        assert _is_na(score_jp10y(None))


# ── score_us_jp_spread ────────────────────────────────────────────────────────
class TestScoreUsJpSpread:
    def test_amber_tight(self):
        assert _is_amber(score_us_jp_spread(120.0))   # ≤150 bps

    def test_green(self):
        assert _is_green(score_us_jp_spread(200.0))

    def test_na(self):
        assert _is_na(score_us_jp_spread(None))


# ── score_tga ─────────────────────────────────────────────────────────────────
class TestScoreTga:
    def test_amber_low(self):
        assert _is_amber(score_tga(80e9))   # < $100B

    def test_amber_high(self):
        assert _is_amber(score_tga(900e9))  # > $800B

    def test_green(self):
        assert _is_green(score_tga(400e9))

    def test_na(self):
        assert _is_na(score_tga(None))


# ── score_bank_reserves ───────────────────────────────────────────────────────
class TestScoreBankReserves:
    def test_red(self):
        assert _is_red(score_bank_reserves(2.9e12))   # < $3.0T

    def test_amber(self):
        assert _is_amber(score_bank_reserves(3.2e12)) # < $3.5T

    def test_green(self):
        assert _is_green(score_bank_reserves(3.8e12))

    def test_na(self):
        assert _is_na(score_bank_reserves(None))


# ── score_obfr_effr ───────────────────────────────────────────────────────────
class TestScoreObfrEffr:
    def test_red(self):
        assert _is_red(score_obfr_effr(12.0))   # ≥10 bps

    def test_amber(self):
        assert _is_amber(score_obfr_effr(6.0))  # ≥5 bps

    def test_green(self):
        assert _is_green(score_obfr_effr(1.0))

    def test_na(self):
        assert _is_na(score_obfr_effr(None))


# ── score_ig_oas ──────────────────────────────────────────────────────────────
class TestScoreIgOas:
    def test_red(self):
        assert _is_red(score_ig_oas(2.5))   # ≥2.0%

    def test_amber(self):
        assert _is_amber(score_ig_oas(1.7)) # ≥1.5%

    def test_green(self):
        assert _is_green(score_ig_oas(1.0))

    def test_na(self):
        assert _is_na(score_ig_oas(None))


# ── score_cp_ted ──────────────────────────────────────────────────────────────
class TestScoreCpTed:
    def test_red(self):
        assert _is_red(score_cp_ted(60.0))   # ≥50 bps

    def test_amber(self):
        assert _is_amber(score_cp_ted(30.0)) # ≥20 bps

    def test_green(self):
        assert _is_green(score_cp_ted(10.0))

    def test_na(self):
        assert _is_na(score_cp_ted(None))


# ── score_yield_curve ─────────────────────────────────────────────────────────
class TestScoreYieldCurve:
    def test_red_deeply_inverted(self):
        sig = score_yield_curve(-80.0, "2s10s")
        assert _is_red(sig)

    def test_amber_slightly_inverted(self):
        sig = score_yield_curve(-20.0, "2s10s")
        assert _is_amber(sig)

    def test_amber_flat(self):
        sig = score_yield_curve(20.0, "2s10s")  # < 30 bps
        assert _is_amber(sig)

    def test_green(self):
        sig = score_yield_curve(100.0, "2s10s")
        assert _is_green(sig)

    def test_na(self):
        assert _is_na(score_yield_curve(None, "2s10s"))


# ── score_real_yield ──────────────────────────────────────────────────────────
class TestScoreRealYield:
    def test_red(self):
        assert _is_red(score_real_yield(3.5))   # ≥3.0%

    def test_amber(self):
        assert _is_amber(score_real_yield(2.7)) # ≥2.5%

    def test_green(self):
        assert _is_green(score_real_yield(1.5))

    def test_na(self):
        assert _is_na(score_real_yield(None))


# ── score_breakeven ───────────────────────────────────────────────────────────
class TestScoreBreakeven:
    def test_red_high(self):
        assert _is_red(score_breakeven(3.5))   # >3.0%

    def test_amber_elevated(self):
        assert _is_amber(score_breakeven(2.8)) # >2.75%

    def test_amber_low(self):
        assert _is_amber(score_breakeven(1.2)) # <1.5%

    def test_green(self):
        assert _is_green(score_breakeven(2.3))

    def test_na(self):
        assert _is_na(score_breakeven(None))


# ── score_mortgage_spread ─────────────────────────────────────────────────────
class TestScoreMortgageSpread:
    def test_red(self):
        assert _is_red(score_mortgage_spread(280.0))   # ≥250 bps

    def test_amber(self):
        assert _is_amber(score_mortgage_spread(220.0)) # ≥200 bps

    def test_green(self):
        assert _is_green(score_mortgage_spread(150.0))

    def test_na(self):
        assert _is_na(score_mortgage_spread(None))


# ── score_vvix ────────────────────────────────────────────────────────────────
class TestScoreVvix:
    def test_red(self):
        assert _is_red(score_vvix(135.0))   # ≥130

    def test_amber(self):
        assert _is_amber(score_vvix(115.0)) # ≥110

    def test_green(self):
        assert _is_green(score_vvix(80.0))

    def test_na(self):
        assert _is_na(score_vvix(None))


# ── score_skew ────────────────────────────────────────────────────────────────
class TestScoreSkew:
    def test_red(self):
        assert _is_red(score_skew(170.0))   # ≥165

    def test_amber(self):
        assert _is_amber(score_skew(150.0)) # ≥145

    def test_green(self):
        assert _is_green(score_skew(120.0))

    def test_na(self):
        assert _is_na(score_skew(None))


# ── score_vix_front_end ───────────────────────────────────────────────────────
class TestScoreVixFrontEnd:
    def test_red_1d_spike(self):
        sig = score_vix_front_end(18.0, 20.0, 23.0)  # vix1d > spot×1.1
        assert _is_red(sig)

    def test_red_9d_above_spot(self):
        sig = score_vix_front_end(22.0, 20.0, 18.0)  # vix9d > spot
        assert _is_red(sig)

    def test_amber_9d_near_spot(self):
        sig = score_vix_front_end(19.0, 20.0, 18.0)  # vix9d > spot×0.92
        assert _is_amber(sig)

    def test_green(self):
        sig = score_vix_front_end(16.0, 20.0, 18.0)
        assert _is_green(sig)

    def test_na(self):
        assert _is_na(score_vix_front_end(None, None, None))


# ── score_move_vix_ratio ──────────────────────────────────────────────────────
class TestScoreMoveVixRatio:
    def test_red_high_ratio(self):
        assert _is_red(score_move_vix_ratio(150.0, 15.0))  # ratio = 10 > 8

    def test_red_low_ratio(self):
        assert _is_red(score_move_vix_ratio(20.0, 20.0))   # ratio = 1 < 2

    def test_amber_elevated(self):
        assert _is_amber(score_move_vix_ratio(140.0, 20.0))  # ratio = 7 > 6

    def test_green(self):
        assert _is_green(score_move_vix_ratio(100.0, 25.0))  # ratio = 4

    def test_na(self):
        assert _is_na(score_move_vix_ratio(None, None))


# ── score_gold ────────────────────────────────────────────────────────────────
class TestScoreGold:
    def test_amber_price_with_yield(self):
        sig = score_gold(3200.0, 2.0, 0.5)   # price>3000 AND real_yield>1.5
        assert _is_amber(sig)

    def test_amber_large_daily_move(self):
        sig = score_gold(2800.0, 1.0, 2.5)   # |pct_chg| ≥ 2.0
        assert _is_amber(sig)

    def test_green(self):
        sig = score_gold(2800.0, 1.0, 0.5)
        assert _is_green(sig)

    def test_na(self):
        assert _is_na(score_gold(None, None, None))


# ── score_em_fx_stress ────────────────────────────────────────────────────────
class TestScoreEmFxStress:
    def test_red(self):
        assert _is_red(score_em_fx_stress(4.0, 0.5))   # TRY move > 3%

    def test_amber(self):
        assert _is_amber(score_em_fx_stress(2.5, 0.5)) # TRY move > 2%

    def test_green(self):
        assert _is_green(score_em_fx_stress(0.5, 0.5))

    def test_na(self):
        assert _is_na(score_em_fx_stress(None, None))


# ── score_fed_bs_delta ────────────────────────────────────────────────────────
class TestScoreFedBsDelta:
    def test_red_large_contraction(self):
        assert _is_red(score_fed_bs_delta(-250e9))   # < -$200B/wk

    def test_amber_mild_contraction(self):
        assert _is_amber(score_fed_bs_delta(-100e9)) # < -$50B/wk

    def test_amber_large_expansion(self):
        assert _is_amber(score_fed_bs_delta(150e9))  # > +$100B/wk

    def test_green(self):
        assert _is_green(score_fed_bs_delta(-10e9))

    def test_na(self):
        assert _is_na(score_fed_bs_delta(None))


# ── score_rrp_wow ─────────────────────────────────────────────────────────────
class TestScoreRrpWow:
    def test_red(self):
        assert _is_red(score_rrp_wow(-250e9))   # < -$200B

    def test_amber(self):
        assert _is_amber(score_rrp_wow(-150e9)) # < -$100B

    def test_green(self):
        assert _is_green(score_rrp_wow(-50e9))

    def test_na(self):
        assert _is_na(score_rrp_wow(None))


# ── score_tga_wow ─────────────────────────────────────────────────────────────
class TestScoreTgaWow:
    def test_amber_large_positive(self):
        assert _is_amber(score_tga_wow(150e9))   # |delta| > $100B

    def test_amber_large_negative(self):
        assert _is_amber(score_tga_wow(-150e9))

    def test_green(self):
        assert _is_green(score_tga_wow(50e9))

    def test_na(self):
        assert _is_na(score_tga_wow(None))


# ── score_sofr90_ois_proxy ────────────────────────────────────────────────────
class TestScoreSofr90OisProxy:
    def test_red(self):
        assert _is_red(score_sofr90_ois_proxy(50.0))   # ≥40 bps

    def test_amber(self):
        assert _is_amber(score_sofr90_ois_proxy(25.0)) # ≥20 bps

    def test_green(self):
        assert _is_green(score_sofr90_ois_proxy(10.0))

    def test_na(self):
        assert _is_na(score_sofr90_ois_proxy(None))


# ── score_jgb_velocity ────────────────────────────────────────────────────────
class TestScoreJgbVelocity:
    def test_red_rising(self):
        assert _is_red(score_jgb_velocity(35.0))    # >30

    def test_amber_rising(self):
        assert _is_amber(score_jgb_velocity(20.0))  # >15

    def test_amber_falling(self):
        assert _is_amber(score_jgb_velocity(-35.0)) # <-30

    def test_green(self):
        assert _is_green(score_jgb_velocity(5.0))

    def test_na(self):
        assert _is_na(score_jgb_velocity(None))


# ── score_nikkei ──────────────────────────────────────────────────────────────
class TestScoreNikkei:
    def test_red(self):
        assert _is_red(score_nikkei(-3.5))    # ≤-3.0%

    def test_amber_down(self):
        assert _is_amber(score_nikkei(-2.0))  # ≤-1.5%

    def test_amber_up(self):
        assert _is_amber(score_nikkei(2.5))   # ≥2.0%

    def test_green(self):
        assert _is_green(score_nikkei(0.5))

    def test_na(self):
        assert _is_na(score_nikkei(None))


# ── score_eurjpy_carry ────────────────────────────────────────────────────────
class TestScoreEurjpyCarry:
    def test_red(self):
        assert _is_red(score_eurjpy_carry(-2.0))    # ≤-1.5%

    def test_amber_yen_bid(self):
        assert _is_amber(score_eurjpy_carry(-1.0))  # ≤-0.7%

    def test_amber_yen_weak(self):
        assert _is_amber(score_eurjpy_carry(1.5))   # ≥1.0%

    def test_green(self):
        assert _is_green(score_eurjpy_carry(0.2))

    def test_na(self):
        assert _is_na(score_eurjpy_carry(None))


# ── score_spy_pcr ─────────────────────────────────────────────────────────────
class TestScoreSpyPcr:
    def test_red(self):
        assert _is_red(score_spy_pcr(2.5))     # >2.0

    def test_amber_high(self):
        assert _is_amber(score_spy_pcr(1.7))   # >1.5

    def test_amber_complacency(self):
        assert _is_amber(score_spy_pcr(0.3))   # <0.5

    def test_green(self):
        assert _is_green(score_spy_pcr(1.0))

    def test_na(self):
        assert _is_na(score_spy_pcr(None))


# ── score_primary_dealer_net ──────────────────────────────────────────────────
class TestScorePrimaryDealerNet:
    def test_red(self):
        assert _is_red(score_primary_dealer_net(-250_000.0))   # < -$200B

    def test_amber(self):
        assert _is_amber(score_primary_dealer_net(-150_000.0)) # < -$100B

    def test_green(self):
        assert _is_green(score_primary_dealer_net(50_000.0))

    def test_na(self):
        assert _is_na(score_primary_dealer_net(None))


# ── score_sofr_slope ──────────────────────────────────────────────────────────
class TestScoreSofrSlope:
    def test_red_emergency_cuts(self):
        assert _is_red(score_sofr_slope(-100.0))   # < -75 bps

    def test_amber_cuts(self):
        assert _is_amber(score_sofr_slope(-50.0))  # < -25 bps

    def test_amber_hikes(self):
        assert _is_amber(score_sofr_slope(30.0))   # > 25 bps

    def test_green(self):
        assert _is_green(score_sofr_slope(-10.0))

    def test_na(self):
        assert _is_na(score_sofr_slope(None))


# ── score_fedwatch ────────────────────────────────────────────────────────────
class TestScoreFedwatch:
    def test_red_panic_cuts(self):
        assert _is_red(score_fedwatch(-100.0))   # < -75 bps

    def test_amber(self):
        assert _is_amber(score_fedwatch(-50.0))  # < -25 bps

    def test_green(self):
        assert _is_green(score_fedwatch(-10.0))

    def test_na(self):
        assert _is_na(score_fedwatch(None))


# ── score_cot ─────────────────────────────────────────────────────────────────
class TestScoreCot:
    def test_red_10y_extreme_short(self):
        # 10Y stress_dir=-1: extreme SHORT = bond vigilante → RED
        sig = score_cot("10Y_Treas", -100_000.0, -2.5)
        assert _is_red(sig)

    def test_amber_10y_extreme_long(self):
        # Extreme LONG on 10Y is counter-stress direction → AMBER (flight-to-quality crowded)
        sig = score_cot("10Y_Treas", 100_000.0, 2.5)
        assert _is_amber(sig)

    def test_red_jpy_extreme_short(self):
        # JPY stress_dir=-1: extreme SHORT = carry crowded → unwind risk → RED
        sig = score_cot("JPY", -80_000.0, -2.1)
        assert _is_red(sig)

    def test_red_sp500_extreme_long(self):
        # S&P stress_dir=+1: extreme LONG = leveraged complacency → RED
        sig = score_cot("SP500", 200_000.0, 2.3)
        assert _is_red(sig)

    def test_amber_crowded(self):
        sig = score_cot("JPY", -50_000.0, -1.2)   # |z| ≥ 1.0 → AMBER
        assert _is_amber(sig)

    def test_green(self):
        sig = score_cot("SP500", 20_000.0, 0.3)
        assert _is_green(sig)

    def test_na(self):
        sig = score_cot("Gold", None, None)
        assert _is_na(sig)


# ── score_auction ─────────────────────────────────────────────────────────────
class TestScoreAuction:
    def test_red_poor_btc(self):
        sig = score_auction("10Y", 1.9, 65.0)   # btc < btc_min - 0.3 = 2.0
        assert _is_red(sig)

    def test_amber_weak_btc(self):
        sig = score_auction("10Y", 2.25, 65.0)  # btc < btc_min = 2.3
        assert _is_amber(sig)

    def test_green(self):
        sig = score_auction("10Y", 2.5, 70.0)
        assert _is_green(sig)

    def test_na_no_data(self):
        sig = score_auction("30Y", None, None)
        assert _is_na(sig)


# ── score_ofr_fsi ─────────────────────────────────────────────────────────────
class TestScoreOfrFsi:
    def test_red(self):
        assert _is_red(score_ofr_fsi(1.5))

    def test_amber(self):
        assert _is_amber(score_ofr_fsi(0.3))

    def test_green(self):
        assert _is_green(score_ofr_fsi(-0.5))

    def test_na(self):
        assert _is_na(score_ofr_fsi(None))


# ── score_anfci ───────────────────────────────────────────────────────────────
class TestScoreAnfci:
    def test_red(self):
        assert _is_red(score_anfci(0.7))

    def test_amber(self):
        assert _is_amber(score_anfci(0.1))

    def test_green(self):
        assert _is_green(score_anfci(-0.3))

    def test_na(self):
        assert _is_na(score_anfci(None))


# ── score_initial_claims ──────────────────────────────────────────────────────
class TestScoreInitialClaims:
    def test_red_weekly(self):
        sig = score_initial_claims(400_000, None)
        assert _is_red(sig)

    def test_amber_weekly(self):
        sig = score_initial_claims(300_000, None)
        assert _is_amber(sig)

    def test_green(self):
        sig = score_initial_claims(220_000, None)
        assert _is_green(sig)

    def test_na(self):
        assert _is_na(score_initial_claims(None, None))


# ── score_vol_risk_premium ────────────────────────────────────────────────────
class TestScoreVolRiskPremium:
    def test_red_cheap(self):
        assert _is_red(score_vol_risk_premium(0.5))   # < 1.0

    def test_red_expensive(self):
        assert _is_red(score_vol_risk_premium(3.5))   # > 3.0

    def test_amber(self):
        assert _is_amber(score_vol_risk_premium(2.5)) # > 2.0

    def test_green(self):
        assert _is_green(score_vol_risk_premium(1.5))

    def test_na(self):
        assert _is_na(score_vol_risk_premium(None))


# ── score_skew_slope ──────────────────────────────────────────────────────────
class TestScoreSkewSlope:
    def test_red(self):
        assert _is_red(score_skew_slope(18.0))   # > 15

    def test_amber(self):
        assert _is_amber(score_skew_slope(10.0)) # > 8

    def test_green(self):
        assert _is_green(score_skew_slope(5.0))

    def test_na(self):
        assert _is_na(score_skew_slope(None))


# ── score_cip_proxy ───────────────────────────────────────────────────────────
class TestScoreCipProxy:
    def test_red_dollar_shortage(self):
        assert _is_red(score_cip_proxy(-40.0))   # < -30

    def test_amber_mild(self):
        assert _is_amber(score_cip_proxy(-20.0)) # < -10

    def test_amber_excess_supply(self):
        assert _is_amber(score_cip_proxy(35.0))  # > 30

    def test_green(self):
        assert _is_green(score_cip_proxy(-5.0))

    def test_na(self):
        assert _is_na(score_cip_proxy(None))


# ── score_wti ─────────────────────────────────────────────────────────────────
class TestScoreWti:
    def test_red(self):
        assert _is_red(score_wti(-12.0))   # < -10%

    def test_amber_down(self):
        assert _is_amber(score_wti(-7.0))  # < -5%

    def test_amber_spike(self):
        assert _is_amber(score_wti(10.0))  # > 8%

    def test_green(self):
        assert _is_green(score_wti(2.0))

    def test_na(self):
        assert _is_na(score_wti(None))


# ── score_copper_gold ─────────────────────────────────────────────────────────
class TestScoreCopperGold:
    def test_red_collapse(self):
        sig = score_copper_gold(0.0020, -10.0)   # pct_1m < -8
        assert _is_red(sig)

    def test_amber_weak(self):
        sig = score_copper_gold(0.0020, -5.0)    # pct_1m < -4
        assert _is_amber(sig)

    def test_green(self):
        sig = score_copper_gold(0.0025, 2.0)
        assert _is_green(sig)

    def test_na_no_ratio(self):
        assert _is_na(score_copper_gold(None, None))


# ── score_euro_hy ─────────────────────────────────────────────────────────────
class TestScoreEuroHy:
    def test_red(self):
        assert _is_red(score_euro_hy(7.0))   # ≥6.0%

    def test_amber(self):
        assert _is_amber(score_euro_hy(5.0)) # ≥4.5%

    def test_green(self):
        assert _is_green(score_euro_hy(3.5))

    def test_na(self):
        assert _is_na(score_euro_hy(None))


# ── score_emb_lqd ─────────────────────────────────────────────────────────────
class TestScoreEmbLqd:
    def test_red(self):
        assert _is_red(score_emb_lqd(-6.0))   # < -5%

    def test_amber(self):
        assert _is_amber(score_emb_lqd(-3.0)) # < -2%

    def test_green(self):
        assert _is_green(score_emb_lqd(0.5))

    def test_na(self):
        assert _is_na(score_emb_lqd(None))


# ── score_bdi ─────────────────────────────────────────────────────────────────
class TestScoreBdi:
    def test_red_collapse(self):
        sig = score_bdi(10.0, -35.0)   # pct_1m < -30
        assert _is_red(sig)

    def test_amber_weak(self):
        sig = score_bdi(10.0, -20.0)   # pct_1m < -15
        assert _is_amber(sig)

    def test_amber_surge(self):
        sig = score_bdi(20.0, 45.0)    # pct_1m > 40
        assert _is_amber(sig)

    def test_green(self):
        sig = score_bdi(15.0, 5.0)
        assert _is_green(sig)

    def test_na_no_value(self):
        assert _is_na(score_bdi(None, None))


# ── score_cfpb ────────────────────────────────────────────────────────────────
class TestScoreCfpb:
    def test_red(self):
        assert _is_red(score_cfpb(110.0))   # > 100%

    def test_amber(self):
        assert _is_amber(score_cfpb(60.0))  # > 50%

    def test_green(self):
        assert _is_green(score_cfpb(10.0))

    def test_na(self):
        assert _is_na(score_cfpb(None))


# ── score_btc_funding ─────────────────────────────────────────────────────────
class TestScoreBtcFunding:
    def test_red_capitulation(self):
        assert _is_red(score_btc_funding(-2500.0))   # < -2000 bps

    def test_amber_capitulation(self):
        assert _is_amber(score_btc_funding(-1200.0)) # < -1000 bps

    def test_amber_euphoria(self):
        assert _is_amber(score_btc_funding(3500.0))  # > 3000 bps

    def test_green(self):
        assert _is_green(score_btc_funding(500.0))

    def test_na(self):
        assert _is_na(score_btc_funding(None))


# ── score_withholding ─────────────────────────────────────────────────────────
class TestScoreWithholding:
    def test_red(self):
        assert _is_red(score_withholding(-10.0))   # < -8%

    def test_amber(self):
        assert _is_amber(score_withholding(-5.0))  # < -4%

    def test_green(self):
        assert _is_green(score_withholding(2.0))

    def test_na(self):
        assert _is_na(score_withholding(None))


# ── score_edgar_going_concern ─────────────────────────────────────────────────
class TestScoreEdgarGoingConcern:
    def test_red_yoy(self):
        data = {"count_30d": 80, "avg_12m": 40.0, "count_prior_year": 40}
        sig = score_edgar_going_concern(data)  # yoy = 2.0 > 1.6
        assert _is_red(sig)

    def test_amber_yoy(self):
        data = {"count_30d": 55, "avg_12m": 40.0, "count_prior_year": 40}
        sig = score_edgar_going_concern(data)  # yoy = 1.375 > 1.3
        assert _is_amber(sig)

    def test_green_yoy(self):
        data = {"count_30d": 38, "avg_12m": 38.0, "count_prior_year": 38}
        sig = score_edgar_going_concern(data)  # yoy = 1.0
        assert _is_green(sig)

    def test_fallback_zscore_red(self):
        data = {"count_30d": 100, "avg_12m": 30.0, "count_prior_year": None}
        sig = score_edgar_going_concern(data)  # z >> 2.5 via sqrt approx
        assert _is_red(sig)

    def test_absolute_red_no_baseline(self):
        data = {"count_30d": 55, "avg_12m": None, "count_prior_year": None}
        sig = score_edgar_going_concern(data)  # > 50, no baseline
        assert _is_red(sig)

    def test_na_no_count(self):
        data = {"count_30d": None, "avg_12m": None, "count_prior_year": None}
        assert _is_na(score_edgar_going_concern(data))


# ── score_finra_short_ratio ───────────────────────────────────────────────────
class TestScoreFinraShortRatio:
    def test_red(self):
        sig = score_finra_short_ratio({"ratio": 0.62, "date": "2026-05-01"})
        assert _is_red(sig)   # pct ≥ 60.0

    def test_amber(self):
        sig = score_finra_short_ratio({"ratio": 0.54, "date": "2026-05-01"})
        assert _is_amber(sig) # pct ≥ 52.0

    def test_green(self):
        sig = score_finra_short_ratio({"ratio": 0.45, "date": "2026-05-01"})
        assert _is_green(sig)

    def test_na(self):
        assert _is_na(score_finra_short_ratio({"ratio": None}))


# ── score_insider_clusters ────────────────────────────────────────────────────
class TestScoreInsiderClusters:
    def test_red(self):
        sig = score_insider_clusters({"cluster_count": 5, "companies": ["A", "B", "C"]})
        assert _is_red(sig)   # ≥ 4

    def test_amber(self):
        sig = score_insider_clusters({"cluster_count": 2, "companies": ["A"]})
        assert _is_amber(sig) # ≥ 2

    def test_green(self):
        sig = score_insider_clusters({"cluster_count": 1, "companies": []})
        assert _is_green(sig)

    def test_na(self):
        assert _is_na(score_insider_clusters({"cluster_count": None}))


# ── score_fdic_failures ───────────────────────────────────────────────────────
class TestScoreFdicFailures:
    def test_red(self):
        assert _is_red(score_fdic_failures(10))   # > 7

    def test_amber(self):
        assert _is_amber(score_fdic_failures(5))  # > 3

    def test_green_background(self):
        assert _is_green(score_fdic_failures(2))

    def test_green_zero(self):
        assert _is_green(score_fdic_failures(0))

    def test_na(self):
        assert _is_na(score_fdic_failures(None))


# ── score_cnn_fear_greed ──────────────────────────────────────────────────────
class TestScoreCnnFearGreed:
    def test_red(self):
        assert _is_red(score_cnn_fear_greed(5.0))    # < 10

    def test_amber_fear(self):
        assert _is_amber(score_cnn_fear_greed(15.0)) # < 25

    def test_amber_greed(self):
        assert _is_amber(score_cnn_fear_greed(85.0)) # > 80

    def test_green(self):
        assert _is_green(score_cnn_fear_greed(50.0))

    def test_na(self):
        assert _is_na(score_cnn_fear_greed(None))


# ── score_crypto_fear_greed ───────────────────────────────────────────────────
class TestScoreCryptoFearGreed:
    def test_red(self):
        assert _is_red(score_crypto_fear_greed(5.0))    # < 10

    def test_amber_fear(self):
        assert _is_amber(score_crypto_fear_greed(15.0)) # < 20

    def test_amber_greed(self):
        assert _is_amber(score_crypto_fear_greed(90.0)) # > 85

    def test_green(self):
        assert _is_green(score_crypto_fear_greed(50.0))

    def test_na(self):
        assert _is_na(score_crypto_fear_greed(None))


# ── score_bee_colony ──────────────────────────────────────────────────────────
class TestScoreBeeColony:
    def test_red(self):
        sig = score_bee_colony({"loss_count": 1_800_000, "note": "1.8M colonies"})
        assert _is_red(sig)

    def test_amber(self):
        sig = score_bee_colony({"loss_count": 1_550_000, "note": "1.55M colonies"})
        assert _is_amber(sig)

    def test_green(self):
        sig = score_bee_colony({"loss_count": 1_200_000, "note": "1.2M colonies"})
        assert _is_green(sig)

    def test_na(self):
        sig = score_bee_colony({"loss_count": None, "note": "no data"})
        assert _is_na(sig)


# ── score_cushing ─────────────────────────────────────────────────────────────
class TestScoreCushing:
    def test_red_low(self):
        sig = score_cushing(20.0, None)   # < 25M bbl
        assert _is_red(sig)

    def test_amber_high(self):
        sig = score_cushing(70.0, None)   # > 65M bbl
        assert _is_amber(sig)

    def test_green(self):
        sig = score_cushing(40.0, 1.0)
        assert _is_green(sig)

    def test_na_no_eia_key(self, monkeypatch):
        import fetchers as ft
        monkeypatch.setattr(ft, "EIA_API_KEY", "")
        sig = score_cushing(None, None)
        assert _is_na(sig)


# ─────────────────────────────────────────────────────────────────────────────
# Additional scorer tests
# ─────────────────────────────────────────────────────────────────────────────
from scorers import (
    score_sofr_volume,
    score_sofr_bgcr_spread,
    score_bgcr_tgcr_spread,
    score_ust_repo_fails,
    score_fed_sec_lending,
    score_microstructure,
    score_equity_breadth,
    score_tga_daily,
    score_rate_expectations,
    score_credit_cliff,
    score_zillow_lead,
    score_auction_tail,
    score_congressional_trading,
    score_fomc_tone,
    score_twitter_watch,
    score_grid_demand,
    score_reddit_sentiment,
    score_ais_traffic,
    score_cpi_basket,
    score_underwear_index,
    score_kcfsi,
    score_defi_tvl,
    score_mempool_fees,
    score_wiki_stress_views,
    score_wiki_gme_views,
    score_tsa_throughput,
    score_github_gme,
    score_cuts_priced_in,
    score_bank_stress_proxy,
    score_revision_breadth,
    score_gme_ftd,
    score_finra_ats_dark_pool,
)


# ── score_sofr_volume ─────────────────────────────────────────────────────────
class TestScoreSofrVolume:
    def test_red(self):
        assert _is_red(score_sofr_volume(1500.0))  # < 2000

    def test_amber(self):
        assert _is_amber(score_sofr_volume(2200.0))  # < 2500

    def test_green(self):
        assert _is_green(score_sofr_volume(3000.0))

    def test_na(self):
        assert _is_na(score_sofr_volume(None))


# ── score_sofr_bgcr_spread ────────────────────────────────────────────────────
class TestScoreSofrBgcrSpread:
    def test_red(self):
        # SOFR 0.20%, BGCR 0.09% → spread 11bps > 10 → RED
        assert _is_red(score_sofr_bgcr_spread(0.20, 0.09))

    def test_amber(self):
        # spread 7bps > 5
        assert _is_amber(score_sofr_bgcr_spread(0.15, 0.08))

    def test_green(self):
        assert _is_green(score_sofr_bgcr_spread(0.10, 0.09))

    def test_na_sofr_none(self):
        assert _is_na(score_sofr_bgcr_spread(None, 0.10))

    def test_na_bgcr_none(self):
        assert _is_na(score_sofr_bgcr_spread(0.10, None))


# ── score_bgcr_tgcr_spread ────────────────────────────────────────────────────
class TestScoreBgcrTgcrSpread:
    def test_red(self):
        # spread 6bps > 5
        assert _is_red(score_bgcr_tgcr_spread(0.16, 0.10))

    def test_amber(self):
        # spread 3bps > 2
        assert _is_amber(score_bgcr_tgcr_spread(0.13, 0.10))

    def test_green(self):
        assert _is_green(score_bgcr_tgcr_spread(0.11, 0.10))

    def test_na(self):
        assert _is_na(score_bgcr_tgcr_spread(None, 0.10))


# ── score_ust_repo_fails ──────────────────────────────────────────────────────
class TestScoreUstRepoFails:
    def test_red(self):
        assert _is_red(score_ust_repo_fails(350e9))  # > $300B

    def test_amber(self):
        assert _is_amber(score_ust_repo_fails(150e9))  # > $100B

    def test_green(self):
        assert _is_green(score_ust_repo_fails(50e9))

    def test_na(self):
        assert _is_na(score_ust_repo_fails(None))


# ── score_fed_sec_lending ─────────────────────────────────────────────────────
class TestScoreFedSecLending:
    def test_amber_above_ma(self):
        # val > 1.25 * ma
        assert _is_amber(score_fed_sec_lending(10e9, 7e9))

    def test_green(self):
        assert _is_green(score_fed_sec_lending(5e9, 6e9))

    def test_na_val_none(self):
        assert _is_na(score_fed_sec_lending(None, 5e9))

    def test_na_ma_none(self):
        # val present but no baseline
        sig = score_fed_sec_lending(5e9, None)
        assert _is_na(sig)


# ── score_microstructure ──────────────────────────────────────────────────────
class TestScoreMicrostructure:
    def test_na_empty(self):
        assert _is_na(score_microstructure({}))

    def test_na_none_fields(self):
        assert _is_na(score_microstructure({"odd_closes": None, "dark_pool_premium": None}))

    def test_green_stub(self):
        assert _is_green(score_microstructure({"odd_closes": 100, "dark_pool_premium": 0.5}))


# ── score_equity_breadth ──────────────────────────────────────────────────────
class TestScoreEquityBreadth:
    def test_red_rsp(self):
        assert _is_red(score_equity_breadth(0.9, -4.0, None))

    def test_amber_rsp(self):
        assert _is_amber(score_equity_breadth(0.9, -2.0, None))

    def test_red_iwm(self):
        assert _is_red(score_equity_breadth(0.9, None, -6.0))

    def test_amber_iwm(self):
        assert _is_amber(score_equity_breadth(0.9, None, -4.0))

    def test_green(self):
        assert _is_green(score_equity_breadth(0.9, 0.5, 0.5))

    def test_na_both_none(self):
        assert _is_na(score_equity_breadth(None, None, None))


# ── score_tga_daily ───────────────────────────────────────────────────────────
class TestScoreTgaDaily:
    def test_delegates_to_score_tga_red(self):
        from scorers import score_tga
        assert score_tga_daily(2e12).level == score_tga(2e12).level

    def test_delegates_na(self):
        assert _is_na(score_tga_daily(None))


# ── score_rate_expectations ───────────────────────────────────────────────────
class TestScoreRateExpectations:
    def test_red_when_slope_emergency(self):
        # slope < -75 → RED
        sig = score_rate_expectations(-100.0, None)
        assert _is_red(sig)

    def test_amber_when_slope_cut(self):
        # -75 < slope < -25 → AMBER
        sig = score_rate_expectations(-50.0, None)
        assert _is_amber(sig)

    def test_green_both_neutral(self):
        sig = score_rate_expectations(0.0, 0.0)
        assert _is_green(sig)

    def test_na_both_none(self):
        sig = score_rate_expectations(None, None)
        assert _is_na(sig)


# ── score_credit_cliff ────────────────────────────────────────────────────────
class TestScoreCreditCliff:
    def test_returns_three_signals(self):
        sigs = score_credit_cliff({"bbb_oas": 1.0, "ccc_oas": 10.0, "bb_oas": 2.0, "ci_tight": 5.0})
        assert len(sigs) == 3

    def test_bbb_red(self):
        sigs = score_credit_cliff({"bbb_oas": 3.0, "ccc_oas": None, "bb_oas": None, "ci_tight": None})
        assert _is_red(sigs[0])

    def test_bbb_amber(self):
        sigs = score_credit_cliff({"bbb_oas": 2.0, "ccc_oas": None, "bb_oas": None, "ci_tight": None})
        assert _is_amber(sigs[0])

    def test_ci_red(self):
        sigs = score_credit_cliff({"bbb_oas": None, "ccc_oas": None, "bb_oas": None, "ci_tight": 35.0})
        assert _is_red(sigs[2])

    def test_all_na(self):
        sigs = score_credit_cliff({})
        assert all(_is_na(s) for s in sigs)


# ── score_zillow_lead ─────────────────────────────────────────────────────────
class TestScoreZillowLead:
    def test_red_large_diff(self):
        # ZORI 8%, CPI 4% → diff 4 > 3 → RED
        assert _is_red(score_zillow_lead(8.0, 4.0))

    def test_amber_moderate_diff(self):
        # diff 2 > 1.5 → AMBER
        assert _is_amber(score_zillow_lead(6.0, 4.0))

    def test_amber_no_cpi(self):
        assert _is_amber(score_zillow_lead(5.0, None))

    def test_green_negative_diff(self):
        # diff -4 < -3 → GREEN
        assert _is_green(score_zillow_lead(2.0, 6.0))

    def test_green_normal(self):
        assert _is_green(score_zillow_lead(4.0, 4.0))

    def test_na_no_zori(self):
        assert _is_na(score_zillow_lead(None, 4.0))


# ── score_auction_tail ────────────────────────────────────────────────────────
class TestScoreAuctionTail:
    def test_red(self):
        assert _is_red(score_auction_tail({"10Y": 5.0}))

    def test_amber(self):
        assert _is_amber(score_auction_tail({"10Y": 2.5}))

    def test_green(self):
        assert _is_green(score_auction_tail({"10Y": 0.5}))

    def test_na_empty(self):
        assert _is_na(score_auction_tail({}))

    def test_na_all_none(self):
        assert _is_na(score_auction_tail({"2Y": None, "10Y": None, "30Y": None}))


# ── score_congressional_trading ───────────────────────────────────────────────
class TestScoreCongressionalTrading:
    def test_red(self):
        assert _is_red(score_congressional_trading({"cluster_count": 10, "sell_dominated": True, "raw_count": 50, "top_tickers": ["SPY"]}))

    def test_amber(self):
        assert _is_amber(score_congressional_trading({"cluster_count": 5, "sell_dominated": False, "raw_count": 20, "top_tickers": []}))

    def test_green(self):
        assert _is_green(score_congressional_trading({"cluster_count": 1, "sell_dominated": False, "raw_count": 3, "top_tickers": []}))

    def test_na(self):
        assert _is_na(score_congressional_trading({"cluster_count": None}))


# ── score_fomc_tone ───────────────────────────────────────────────────────────
class TestScoreFomcTone:
    def test_red_hawkish(self):
        assert _is_red(score_fomc_tone({"score": 0.40, "doc_date": "2026-05-01"}))

    def test_amber_leaning(self):
        assert _is_amber(score_fomc_tone({"score": 0.10, "doc_date": "2026-05-01"}))

    def test_green_dovish(self):
        assert _is_green(score_fomc_tone({"score": -0.30, "doc_date": "2026-05-01"}))

    def test_green_neutral(self):
        assert _is_green(score_fomc_tone({"score": 0.00, "doc_date": "2026-05-01"}))

    def test_na(self):
        assert _is_na(score_fomc_tone({"score": None}))


# ── score_twitter_watch ───────────────────────────────────────────────────────
class TestScoreTwitterWatch:
    def test_green_no_posts(self):
        assert _is_green(score_twitter_watch({"new_24h": 0}))

    def test_red_bearish_vader(self):
        assert _is_red(score_twitter_watch({"new_24h": 2, "vader_compound": -0.7, "latest_author": "RC"}))

    def test_green_bullish_vader(self):
        assert _is_green(score_twitter_watch({"new_24h": 1, "vader_compound": 0.8, "latest_author": "DFV"}))

    def test_amber_no_vader(self):
        assert _is_amber(score_twitter_watch({"new_24h": 3, "latest_author": "RC"}))


# ── score_grid_demand ─────────────────────────────────────────────────────────
class TestScoreGridDemand:
    def test_red(self):
        assert _is_red(score_grid_demand({"yoy_pct": -5.0}))

    def test_amber(self):
        assert _is_amber(score_grid_demand({"yoy_pct": -2.0}))

    def test_green(self):
        assert _is_green(score_grid_demand({"yoy_pct": 1.5}))

    def test_na(self):
        assert _is_na(score_grid_demand({"yoy_pct": None}))


# ── score_reddit_sentiment ────────────────────────────────────────────────────
class TestScoreRedditSentiment:
    def test_red_panic_zscore(self):
        assert _is_red(score_reddit_sentiment({"compound": -0.5, "z_score": -2.5, "post_count": 100}))

    def test_amber_mania(self):
        assert _is_amber(score_reddit_sentiment({"compound": 0.6, "z_score": 2.5, "post_count": 100}))

    def test_amber_negative_sentiment(self):
        assert _is_amber(score_reddit_sentiment({"compound": -0.4, "z_score": None, "post_count": 50}))

    def test_green(self):
        assert _is_green(score_reddit_sentiment({"compound": 0.1, "z_score": 0.5, "post_count": 80}))

    def test_na(self):
        assert _is_na(score_reddit_sentiment({"compound": None}))


# ── score_ais_traffic ─────────────────────────────────────────────────────────
class TestScoreAisTraffic:
    def test_red_low_ratio(self):
        sig = score_ais_traffic({"counts": {"Malacca": 10}, "ratios": {"Malacca": 0.50}})
        assert _is_red(sig)

    def test_amber_below_normal(self):
        sig = score_ais_traffic({"counts": {"Malacca": 15}, "ratios": {"Malacca": 0.75}})
        assert _is_amber(sig)

    def test_green(self):
        sig = score_ais_traffic({"counts": {"Malacca": 20}, "ratios": {"Malacca": 0.95}})
        assert _is_green(sig)

    def test_na_no_counts(self):
        assert _is_na(score_ais_traffic({"counts": {}, "ratios": {}}))


# ── score_cpi_basket ──────────────────────────────────────────────────────────
class TestScoreCpiBasket:
    def test_red(self):
        assert _is_red(score_cpi_basket({"yoy_pct": 8.0}))

    def test_amber(self):
        assert _is_amber(score_cpi_basket({"yoy_pct": 5.0}))

    def test_green_deflation(self):
        assert _is_green(score_cpi_basket({"yoy_pct": -0.5}))

    def test_green_normal(self):
        assert _is_green(score_cpi_basket({"yoy_pct": 2.5}))

    def test_na(self):
        assert _is_na(score_cpi_basket({"yoy_pct": None}))


# ── score_underwear_index ─────────────────────────────────────────────────────
class TestScoreUnderwearIndex:
    def test_red(self):
        assert _is_red(score_underwear_index({"yoy_pct": -6.0}))

    def test_amber(self):
        assert _is_amber(score_underwear_index({"yoy_pct": -3.0}))

    def test_green(self):
        assert _is_green(score_underwear_index({"yoy_pct": 2.0}))

    def test_na(self):
        assert _is_na(score_underwear_index({"yoy_pct": None}))


# ── score_kcfsi ───────────────────────────────────────────────────────────────
class TestScoreKcfsi:
    def test_red(self):
        assert _is_red(score_kcfsi(1.5))

    def test_amber(self):
        assert _is_amber(score_kcfsi(0.7))

    def test_green(self):
        assert _is_green(score_kcfsi(-0.2))

    def test_na(self):
        assert _is_na(score_kcfsi(None))


# ── score_defi_tvl ────────────────────────────────────────────────────────────
class TestScoreDefiTvl:
    def test_red(self):
        assert _is_red(score_defi_tvl(-35.0))

    def test_amber_drop(self):
        assert _is_amber(score_defi_tvl(-20.0))

    def test_amber_surge(self):
        assert _is_amber(score_defi_tvl(25.0))

    def test_green(self):
        assert _is_green(score_defi_tvl(5.0))

    def test_na(self):
        assert _is_na(score_defi_tvl(None))


# ── score_mempool_fees ────────────────────────────────────────────────────────
class TestScoreMempoolFees:
    def test_red(self):
        assert _is_red(score_mempool_fees(600.0))

    def test_amber(self):
        assert _is_amber(score_mempool_fees(150.0))

    def test_green(self):
        assert _is_green(score_mempool_fees(30.0))

    def test_na(self):
        assert _is_na(score_mempool_fees(None))


# ── score_wiki_stress_views ───────────────────────────────────────────────────
class TestScoreWikiStressViews:
    def test_red(self):
        assert _is_red(score_wiki_stress_views(450.0))

    def test_amber(self):
        assert _is_amber(score_wiki_stress_views(200.0))

    def test_green(self):
        assert _is_green(score_wiki_stress_views(50.0))

    def test_na(self):
        assert _is_na(score_wiki_stress_views(None))


# ── score_wiki_gme_views ──────────────────────────────────────────────────────
class TestScoreWikiGmeViews:
    def test_red(self):
        assert _is_red(score_wiki_gme_views(600.0))

    def test_amber(self):
        assert _is_amber(score_wiki_gme_views(250.0))

    def test_green(self):
        assert _is_green(score_wiki_gme_views(80.0))

    def test_na(self):
        assert _is_na(score_wiki_gme_views(None))


# ── score_tsa_throughput ──────────────────────────────────────────────────────
class TestScoreTsaThroughput:
    def test_red(self):
        assert _is_red(score_tsa_throughput(-30.0))

    def test_amber(self):
        assert _is_amber(score_tsa_throughput(-15.0))

    def test_green(self):
        assert _is_green(score_tsa_throughput(-5.0))

    def test_na(self):
        assert _is_na(score_tsa_throughput(None))


# ── score_github_gme ──────────────────────────────────────────────────────────
class TestScoreGithubGme:
    def test_na_none(self):
        assert _is_na(score_github_gme(None))

    def test_na_zero(self):
        assert _is_na(score_github_gme(0))

    def test_green_active(self):
        assert _is_green(score_github_gme(60))

    def test_amber_limited(self):
        assert _is_amber(score_github_gme(20))

    def test_na_minimal(self):
        assert _is_na(score_github_gme(5))


# ── score_cuts_priced_in ──────────────────────────────────────────────────────
class TestScoreCutsPricedIn:
    def test_red_panic_cuts(self):
        assert _is_red(score_cuts_priced_in(3.5))

    def test_amber_aggressive_cuts(self):
        assert _is_amber(score_cuts_priced_in(2.5))

    def test_amber_hike_path(self):
        assert _is_amber(score_cuts_priced_in(-1.5))

    def test_green(self):
        assert _is_green(score_cuts_priced_in(0.5))

    def test_na(self):
        assert _is_na(score_cuts_priced_in(None))


# ── score_bank_stress_proxy ───────────────────────────────────────────────────
class TestScoreBankStressProxy:
    def test_red_iv_and_dep(self):
        # iv_rv > 2.0 AND dep < 0 → RED
        assert _is_red(score_bank_stress_proxy({"iv_rv_ratio": 2.5, "deposit_wow_pct": -1.0}))

    def test_amber_high_iv(self):
        # iv_rv > 1.8 but dep >= 0
        assert _is_amber(score_bank_stress_proxy({"iv_rv_ratio": 1.9, "deposit_wow_pct": 0.5}))

    def test_amber_dep_drop(self):
        assert _is_amber(score_bank_stress_proxy({"iv_rv_ratio": 1.0, "deposit_wow_pct": -3.0}))

    def test_green(self):
        assert _is_green(score_bank_stress_proxy({"iv_rv_ratio": 1.2, "deposit_wow_pct": 0.5}))

    def test_na_both_none(self):
        assert _is_na(score_bank_stress_proxy({"iv_rv_ratio": None, "deposit_wow_pct": None}))


# ── score_revision_breadth ────────────────────────────────────────────────────
class TestScoreRevisionBreadth:
    def test_red(self):
        assert _is_red(score_revision_breadth(0.70))

    def test_amber(self):
        assert _is_amber(score_revision_breadth(0.55))

    def test_green(self):
        assert _is_green(score_revision_breadth(0.30))

    def test_na(self):
        assert _is_na(score_revision_breadth(None))


# ── score_gme_ftd ─────────────────────────────────────────────────────────────
class TestScoreGmeFtd:
    def test_red_shares(self):
        assert _is_red(score_gme_ftd({"ftd_shares": 600_000, "notional": 0, "settlement_date": "2026-05-01"}))

    def test_red_notional(self):
        assert _is_red(score_gme_ftd({"ftd_shares": 50_000, "notional": 12e6, "settlement_date": "2026-05-01"}))

    def test_amber_shares(self):
        assert _is_amber(score_gme_ftd({"ftd_shares": 150_000, "notional": 0, "settlement_date": "2026-05-01"}))

    def test_green_small(self):
        assert _is_green(score_gme_ftd({"ftd_shares": 5_000, "notional": 100_000, "settlement_date": "2026-05-01"}))

    def test_green_zero(self):
        assert _is_green(score_gme_ftd({"ftd_shares": 0, "notional": 0, "settlement_date": "2026-05-01"}))

    def test_na(self):
        assert _is_na(score_gme_ftd({"ftd_shares": None}))


# ── score_finra_ats_dark_pool ─────────────────────────────────────────────────
class TestScoreFinraAtsDarkPool:
    def test_na_when_none(self):
        assert _is_na(score_finra_ats_dark_pool(None))

    def test_green_normal_range(self):
        assert _is_green(score_finra_ats_dark_pool(0.37))   # 37% — normal

    def test_amber_elevated(self):
        assert _is_amber(score_finra_ats_dark_pool(0.43))   # 43% — above norm

    def test_red_surge(self):
        assert _is_red(score_finra_ats_dark_pool(0.48))     # 48% — unusual surge

    def test_accepts_percent_form(self):
        sig = score_finra_ats_dark_pool(38.0)               # passed as pct not fraction
        assert _is_green(sig)

    def test_detail_contains_pct(self):
        sig = score_finra_ats_dark_pool(0.40)
        assert "40.0%" in sig.detail
