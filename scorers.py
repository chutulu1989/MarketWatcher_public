"""Pure scoring functions — all take raw data, return Signal. No I/O, no network."""
from __future__ import annotations
from typing import Optional, Dict, Any, List, Tuple
from statistics import mean
from db import Signal, max_level, bps, fmt_usd, _safe_float, _z_score
from thresholds import _t, _t_reg

__all__ = [
    "score_sofr_volume", "score_sofr_bgcr_spread", "score_bgcr_tgcr_spread",
    "score_ust_repo_fails", "score_otr_oftr_spread", "score_rrp", "score_move", "score_nfci", "score_stlfsi",
    "score_baa10y", "score_usd_index", "score_sofr_effr", "score_srf",
    "score_vix_curve", "score_fed_sec_lending", "score_hy_oas",
    "score_intraday_rates_moves", "score_microstructure", "score_usdjpy",
    "score_jp10y", "score_us_jp_spread", "score_tga", "score_bank_reserves",
    "score_obfr_effr", "score_ig_oas", "score_cp_ted", "score_yield_curve",
    "score_real_yield", "score_breakeven", "score_mortgage_spread", "score_vvix",
    "score_skew", "score_vix_front_end", "score_move_vix_ratio", "score_gold",
    "score_em_fx_stress", "score_fed_bs_delta", "score_rrp_wow", "score_tga_wow",
    "score_sofr90_ois_proxy", "score_equity_breadth", "score_jgb_velocity",
    "score_nikkei", "score_eurjpy_carry", "score_spy_pcr",
    "score_primary_dealer_net", "score_tga_daily", "score_sofr_slope",
    "score_fedwatch", "score_rate_expectations", "score_cot", "score_auction", "score_credit_cliff",
    "score_ofr_fsi", "score_anfci", "score_initial_claims",
    "score_vol_risk_premium", "score_skew_slope", "score_cip_proxy",
    "score_wti", "score_copper_gold", "score_euro_hy", "score_emb_lqd",
    "score_bdi", "score_withholding", "score_cfpb", "score_btc_funding",
    "score_zillow_lead", "score_edgar_going_concern", "score_auction_tail",
    "score_congressional_trading", "score_fomc_tone", "score_finra_short_ratio",
    "score_finra_ats_dark_pool",
    "score_insider_clusters", "score_twitter_watch", "score_grid_demand",
    "score_reddit_sentiment", "score_ais_traffic", "score_cpi_basket",
    "score_underwear_index", "score_bee_colony", "score_kcfsi",
    "score_fdic_failures", "score_cnn_fear_greed", "score_crypto_fear_greed",
    "score_defi_tvl", "score_mempool_fees", "score_wiki_stress_views",
    "score_wiki_gme_views", "score_tsa_throughput", "score_github_gme",
    "score_cuts_priced_in", "score_bank_stress_proxy", "score_revision_breadth",
    "score_gme_ftd",
    "score_joint_conditions",
]

def score_sofr_volume(vol_b: Optional[float]) -> Signal:
    """Repo market depth — low volume signals liquidity impairment."""
    if vol_b is None:
        return Signal("N/A", "SOFR volume unavailable")
    if vol_b < 2000:
        return Signal("RED",   f"SOFR volume ${vol_b:.0f}B/day (repo depth collapse)")
    if vol_b < 2500:
        return Signal("AMBER", f"SOFR volume ${vol_b:.0f}B/day (below normal range)")
    return Signal("GREEN", f"SOFR volume ${vol_b:.0f}B/day")

def score_otr_oftr_spread(spread_bps: Optional[float]) -> Signal:
    """On-the-run / off-the-run 10Y Treasury spread. Widens during liquidity fragmentation."""
    if spread_bps is None:
        return Signal("N/A", "OTR/OFTR spread unavailable (NY Fed TSS endpoint)")
    if spread_bps > 15:
        return Signal("RED",   f"OTR/OFTR 10Y spread {spread_bps:.1f}bps — UST liquidity fragmentation")
    if spread_bps > 5:
        return Signal("AMBER", f"OTR/OFTR 10Y spread {spread_bps:.1f}bps — elevated liquidity premium")
    return Signal("GREEN", f"OTR/OFTR 10Y spread {spread_bps:.1f}bps")


def score_sofr_bgcr_spread(sofr_pct: Optional[float], bgcr_pct: Optional[float]) -> Signal:
    """SOFR minus BGCR in bps. Bilateral repo priced above tri-party = stress."""
    if sofr_pct is None or bgcr_pct is None:
        return Signal("N/A", "SOFR-BGCR spread unavailable")
    spread = round((float(sofr_pct) - float(bgcr_pct)) * 100, 2)
    if spread > 10:
        return Signal("RED",   f"SOFR-BGCR {spread:.1f}bps (bilateral repo stress)")
    if spread > 5:
        return Signal("AMBER", f"SOFR-BGCR {spread:.1f}bps (bilateral premium elevated)")
    return Signal("GREEN", f"SOFR-BGCR {spread:.1f}bps")

def score_bgcr_tgcr_spread(bgcr_pct: Optional[float], tgcr_pct: Optional[float]) -> Signal:
    """BGCR minus TGCR in bps. GCF bilateral repo premium above tri-party-only."""
    if bgcr_pct is None or tgcr_pct is None:
        return Signal("N/A", "BGCR-TGCR spread unavailable")
    spread = round((float(bgcr_pct) - float(tgcr_pct)) * 100, 2)
    if spread > 5:
        return Signal("RED",   f"BGCR-TGCR {spread:.1f}bps (GCF bilateral stress)")
    if spread > 2:
        return Signal("AMBER", f"BGCR-TGCR {spread:.1f}bps (elevated GCF premium)")
    return Signal("GREEN", f"BGCR-TGCR {spread:.1f}bps")

def score_ust_repo_fails(val: Optional[float]) -> Signal:
    if val is None:
        return Signal("N/A", "UST repo fails unavailable (NY Fed endpoint)")
    val_b = val / 1e9
    if val > 300e9:
        return Signal("RED",   f"UST repo fails ${val_b:.0f}B/day (settlement stress)")
    if val > 100e9:
        return Signal("AMBER", f"UST repo fails ${val_b:.0f}B/day (elevated)")
    return Signal("GREEN", f"UST repo fails ${val_b:.0f}B/day")

def score_rrp(rrp_total: Optional[float], counterparties: Optional[float]) -> Signal:
    if rrp_total is None:
        return Signal("N/A", "RRP unavailable")
    cnt_txt = "n/a" if counterparties is None else f"{int(counterparties)}"
    red_floor  = _t_reg("rrp", "red_below_total_usd",    25e9)
    amb_floor  = _t_reg("rrp", "amber_below_total_usd",  75e9)
    amb_max_cp = _t_reg("rrp", "amber_max_counterparties", 15)
    if rrp_total < red_floor:
        return Signal("RED",   f"RRP {fmt_usd(rrp_total)} ({cnt_txt} counterparties)")
    if rrp_total < amb_floor and (counterparties is not None and counterparties <= amb_max_cp):
        return Signal("AMBER", f"RRP {fmt_usd(rrp_total)}, counterparties {cnt_txt}")
    return     Signal("GREEN", f"RRP {fmt_usd(rrp_total)}, counterparties {cnt_txt}")

def score_move(val) -> Signal:
    try:
        v = float(val)
    except (TypeError, ValueError):
        return Signal("N/A", "MOVE unavailable")
    if v > _t("move", "red_above", 130):
        return Signal("RED",   f"High Treasury volatility ({v:.0f})")
    if v > _t("move", "amber_above", 110):
        return Signal("AMBER", f"Elevated Treasury volatility ({v:.0f})")
    return     Signal("GREEN", f"Normal Treasury volatility ({v:.0f})")

def score_nfci(val: float | None) -> Signal:
    if val is None:
        return Signal("N/A", "NFCI unavailable")
    if val > _t_reg("nfci", "red_above", 0.5):
        return Signal("RED",   f"NFCI {val:+.2f} (tight conditions)")
    if val > _t_reg("nfci", "amber_above", 0.0):
        return Signal("AMBER", f"NFCI {val:+.2f} (slightly tight)")
    return     Signal("GREEN", f"NFCI {val:+.2f} (loose)")

def score_stlfsi(val: float | None) -> Signal:
    if val is None:
        return Signal("N/A", "STLFSI unavailable")
    if val > 1.0:
        return Signal("RED",   f"STLFSI {val:+.2f} (financial stress)")
    if val > 0.0:
        return Signal("AMBER", f"STLFSI {val:+.2f}")
    return     Signal("GREEN", f"STLFSI {val:+.2f}")

def score_baa10y(val: float | None) -> Signal:
    if val is None:
        return Signal("N/A", "Baa–10Y spread unavailable")
    if val > 250:
        return Signal("RED",   f"Baa–10Y spread {val:.0f} bps (credit stress)")
    if val > 150:
        return Signal("AMBER", f"Baa–10Y spread {val:.0f} bps")
    return     Signal("GREEN", f"Baa–10Y spread {val:.0f} bps")

def score_usd_index(val: float | None) -> Signal:
    if val is None:
        return Signal("N/A", "USD index unavailable")
    if val > 120:
        return Signal("RED",   f"USD index {val:.1f} (tight global liquidity)")
    if val > 110:
        return Signal("AMBER", f"USD index {val:.1f}")
    return     Signal("GREEN", f"USD index {val:.1f}")

def score_sofr_effr(spread_bps: Optional[float]) -> Signal:
    if spread_bps is None:
        return Signal("N/A", "SOFR–EFFR spread unavailable")
    if spread_bps >= 10:
        return Signal("RED",   f"{spread_bps:.1f} bps (>=10 RED)")
    if spread_bps >= 5:
        return Signal("AMBER", f"{spread_bps:.1f} bps (>=5 AMBER)")
    return     Signal("GREEN", f"{spread_bps:.1f} bps")

def score_srf(usage_total: Optional[float]) -> Signal:
    if usage_total is None:
        return Signal("N/A", "SRF usage unavailable")
    if usage_total > 5e9:
        return Signal("RED",   f"SRF {fmt_usd(usage_total)}")
    if usage_total > 0:
        return Signal("AMBER", f"SRF {fmt_usd(usage_total)}")
    return     Signal("GREEN", "SRF $0")

def score_vix_curve(m1: Optional[float], m2: Optional[float], fallback=False) -> Signal:
    if m1 is None or m2 is None:
        return Signal("N/A", "VIX futures curve unavailable")
    suffix = " [fallback spot/3M]" if fallback else ""
    if m1 > m2:
        return Signal("RED",   f"Curve inverted (M1 {m1:.2f} > M2 {m2:.2f}){suffix}")
    if m1 > m2 * 0.95:
        return Signal("AMBER", f"Near-flat curve (M1 {m1:.2f} ≈ M2 {m2:.2f}){suffix}")
    return     Signal("GREEN", f"Contango (M1 {m1:.2f} < M2 {m2:.2f}){suffix}")

def score_fed_sec_lending(val: Optional[float], recent_ma: Optional[float]) -> Signal:
    if val is None:
        return Signal("N/A", "Securities lending unavailable")
    if recent_ma is None:
        return Signal("N/A", f"SOMA lending {fmt_usd(val)} (baseline unavailable)")
    if val > 1.25 * recent_ma:
        return Signal("AMBER", f"SOMA lending {fmt_usd(val)} (>125% of 30d MA {fmt_usd(recent_ma)})")
    return     Signal("GREEN", f"{fmt_usd(val)} (~30d MA {fmt_usd(recent_ma)})")

def score_hy_oas(oas_pct: Optional[float]) -> Signal:
    if oas_pct is None:
        return Signal("N/A", "HY OAS unavailable")
    if oas_pct >= 4.5:
        return Signal("RED",   f"{oas_pct:.2f}%")
    if oas_pct >= 3.5:
        return Signal("AMBER", f"{oas_pct:.2f}%")
    return     Signal("GREEN", f"{oas_pct:.2f}%")

def score_intraday_rates_moves(tlt_pct: Optional[float], tnx_bps: Optional[float]) -> Signal:
    if tlt_pct is None and tnx_bps is None:
        return Signal("N/A", "Intraday moves unavailable")
    notes = []
    level = "GREEN"
    if tlt_pct is not None:
        notes.append(f"TLT {tlt_pct:+.2f}%")
        if abs(tlt_pct) >= 2.0:
            level = "AMBER"
    if tnx_bps is not None:
        notes.append(f"UST10y {tnx_bps:+.0f} bps")
        if abs(tnx_bps) >= 20:
            level = "RED"
    return Signal(level, ", ".join(notes))

def score_microstructure(micro: Dict[str, Any]) -> Signal:
    notes = micro.get("notes", "") if micro else ""
    return Signal("N/A", notes or "DATA-GAP: requires Polygon/FINRA paid feed")

def score_usdjpy(daily_pct: float | None, spot: float | None) -> Signal:
    """
    Dual signal: spot level (intervention / carry unwind zone) + daily % change.
    Level thresholds: BOJ intervened at ~160 in 2024/2025; carry trades hurt badly below 148.
    """
    if spot is None:
        return Signal("N/A", "USD/JPY unavailable")
    parts: list[str] = []
    level = "GREEN"
    # ---- spot level ----
    if spot > 160:
        level = "RED"
        parts.append(f"USD/JPY {spot:.2f} (extreme weakness — BOJ intervention imminent)")
    elif spot > 155:
        level = max_level(level, "AMBER")
        parts.append(f"USD/JPY {spot:.2f} (intervention risk zone)")
    elif spot < 140:
        level = "RED"
        parts.append(f"USD/JPY {spot:.2f} (severe carry unwind)")
    elif spot < 148:
        level = max_level(level, "AMBER")
        parts.append(f"USD/JPY {spot:.2f} (carry unwind zone)")
    else:
        parts.append(f"USD/JPY {spot:.2f}")
    # ---- daily move ----
    if daily_pct is not None:
        if daily_pct <= -2.0:
            level = max_level(level, "RED")
            parts.append(f"{daily_pct:+.2f}% (intervention / panic)")
        elif daily_pct <= -1.0:
            level = max_level(level, "RED")
            parts.append(f"{daily_pct:+.2f}% (yen bid — carry unwind)")
        elif daily_pct <= -0.5:
            level = max_level(level, "AMBER")
            parts.append(f"{daily_pct:+.2f}% (yen strengthening)")
        elif daily_pct >= 1.5:
            level = max_level(level, "AMBER")
            parts.append(f"{daily_pct:+.2f}% (rapid yen weakening)")
        else:
            parts.append(f"{daily_pct:+.2f}%")
    return Signal(level, ", ".join(parts))

def score_jp10y(jp10y: float | None) -> Signal:
    """
    Thresholds updated for parabolic JGB selloff: 2.525% as of April 2026, multi-decade high.
    Old RED threshold of 2.0% is now the new AMBER floor. See score_jgb_velocity for acceleration.
    """
    if jp10y is None:
        return Signal("N/A", "Japan 10Y unavailable")
    if jp10y >= 2.50:
        return Signal("RED",   f"JP10Y {jp10y:.2f}% (parabolic — multi-decade high, BOJ trapped)")
    if jp10y >= 2.00:
        return Signal("AMBER", f"JP10Y {jp10y:.2f}% (elevated — BOJ/FX intervention pressure)")
    if jp10y >= 1.50:
        return Signal("AMBER", f"JP10Y {jp10y:.2f}% (rising)")
    return     Signal("GREEN", f"JP10Y {jp10y:.2f}%")

def score_us_jp_spread(spread_bps: float | None) -> Signal:
    if spread_bps is None:
        return Signal("N/A", "US10Y–JP10Y spread unavailable")
    if spread_bps <= 150:
        return Signal("AMBER", f"US10Y–JP10Y {spread_bps:.0f} bps (tightening)")
    return     Signal("GREEN", f"US10Y–JP10Y {spread_bps:.0f} bps")

def score_tga(val: float | None) -> Signal:
    if val is None:
        return Signal("N/A", "TGA unavailable")
    # Very low = debt ceiling bind or pre-refunding stress; very high = reserve drain risk
    if val < 100e9:
        return Signal("AMBER", f"TGA {fmt_usd(val)} (very low — debt ceiling or pre-issuance)")
    if val > 800e9:
        return Signal("AMBER", f"TGA {fmt_usd(val)} (high — reserve drain risk on rebuild)")
    return     Signal("GREEN", f"TGA {fmt_usd(val)}")

def score_bank_reserves(val: float | None) -> Signal:
    if val is None:
        return Signal("N/A", "Bank reserves unavailable")
    if val < _t("bank_reserves", "red_below_usd", 3.0e12):
        return Signal("RED",   f"Reserves {fmt_usd(val)} (scarce — repo stress risk)")
    if val < _t("bank_reserves", "amber_below_usd", 3.5e12):
        return Signal("AMBER", f"Reserves {fmt_usd(val)} (approaching scarcity)")
    return     Signal("GREEN", f"Reserves {fmt_usd(val)}")

def score_obfr_effr(spread_bps: float | None) -> Signal:
    if spread_bps is None:
        return Signal("N/A", "OBFR–EFFR spread unavailable")
    if spread_bps >= 10:
        return Signal("RED",   f"OBFR–EFFR {spread_bps:.1f} bps (bank funding stress)")
    if spread_bps >= 5:
        return Signal("AMBER", f"OBFR–EFFR {spread_bps:.1f} bps")
    return     Signal("GREEN", f"OBFR–EFFR {spread_bps:.1f} bps")

def score_ig_oas(val: float | None) -> Signal:
    if val is None:
        return Signal("N/A", "IG OAS unavailable")
    if val >= 2.0:
        return Signal("RED",   f"IG OAS {val:.2f}% (credit stress)")
    if val >= 1.5:
        return Signal("AMBER", f"IG OAS {val:.2f}%")
    return     Signal("GREEN", f"IG OAS {val:.2f}%")

def score_cp_ted(spread_bps: float | None) -> Signal:
    if spread_bps is None:
        return Signal("N/A", "CP–T-bill spread unavailable")
    if spread_bps >= 50:
        return Signal("RED",   f"CP–T-bill {spread_bps:.0f} bps (non-bank funding seizure)")
    if spread_bps >= 20:
        return Signal("AMBER", f"CP–T-bill {spread_bps:.0f} bps")
    return     Signal("GREEN", f"CP–T-bill {spread_bps:.0f} bps")

def score_yield_curve(spread_bps: float | None, label: str) -> Signal:
    if spread_bps is None:
        return Signal("N/A", f"{label} unavailable")
    if spread_bps < -50:
        return Signal("RED",   f"{label} {spread_bps:+.0f} bps (deeply inverted)")
    if spread_bps < 0:
        return Signal("AMBER", f"{label} {spread_bps:+.0f} bps (inverted)")
    if spread_bps < 30:
        return Signal("AMBER", f"{label} {spread_bps:+.0f} bps (flat)")
    return     Signal("GREEN", f"{label} {spread_bps:+.0f} bps")

def score_real_yield(val: float | None) -> Signal:
    if val is None:
        return Signal("N/A", "10Y real yield unavailable")
    if val >= 3.0:
        return Signal("RED",   f"10Y real yield {val:.2f}% (very restrictive)")
    if val >= 2.5:
        return Signal("AMBER", f"10Y real yield {val:.2f}% (restrictive)")
    return     Signal("GREEN", f"10Y real yield {val:.2f}%")

def score_breakeven(val: float | None) -> Signal:
    if val is None:
        return Signal("N/A", "10Y breakeven unavailable")
    if val > 3.0:
        return Signal("RED",   f"10Y breakeven {val:.2f}% (de-anchoring risk)")
    if val > 2.75 or val < 1.5:
        return Signal("AMBER", f"10Y breakeven {val:.2f}%")
    return     Signal("GREEN", f"10Y breakeven {val:.2f}%")

def score_mortgage_spread(spread_bps: float | None) -> Signal:
    if spread_bps is None:
        return Signal("N/A", "Mortgage–10Y spread unavailable")
    if spread_bps >= 250:
        return Signal("RED",   f"30Y Mtg–UST10Y {spread_bps:.0f} bps (MBS/convexity stress)")
    if spread_bps >= 200:
        return Signal("AMBER", f"30Y Mtg–UST10Y {spread_bps:.0f} bps")
    return     Signal("GREEN", f"30Y Mtg–UST10Y {spread_bps:.0f} bps")

def score_vvix(val: float | None) -> Signal:
    if val is None:
        return Signal("N/A", "VVIX unavailable")
    if val >= 130:
        return Signal("RED",   f"VVIX {val:.0f} (extreme vol-of-vol)")
    if val >= 110:
        return Signal("AMBER", f"VVIX {val:.0f} (elevated)")
    return     Signal("GREEN", f"VVIX {val:.0f}")

def score_skew(val: float | None) -> Signal:
    if val is None:
        return Signal("N/A", "SKEW unavailable")
    if val >= 165:
        return Signal("RED",   f"SKEW {val:.0f} (heavy tail hedging)")
    if val >= 145:
        return Signal("AMBER", f"SKEW {val:.0f} (elevated put demand)")
    return     Signal("GREEN", f"SKEW {val:.0f}")

def score_vix_front_end(vix9d: Optional[float], vix_spot: Optional[float],
                         vix1d: Optional[float] = None) -> Signal:
    """VIX9D / VIX1D vs spot VIX. Front-end inversion = stress event starting."""
    if vix9d is None and vix1d is None:
        return Signal("N/A", "VIX9D/VIX1D unavailable")
    parts: list[str] = []
    level = "GREEN"
    if vix1d is not None:
        parts.append(f"VIX1D {vix1d:.1f}")
        if vix_spot is not None and vix1d > vix_spot * 1.1:
            level = "RED"
    if vix9d is not None:
        parts.append(f"VIX9D {vix9d:.1f}")
        if vix_spot is not None and vix9d > vix_spot:
            level = max_level(level, "RED")
        elif vix_spot is not None and vix9d > vix_spot * 0.92:
            level = max_level(level, "AMBER")
    return Signal(level, ", ".join(parts) or "Normal")

def score_move_vix_ratio(move: Optional[float], vix: Optional[float]) -> Signal:
    """MOVE/VIX ratio. >8 = bond vol leading (systemic stress); <2 = equity panic."""
    if move is None or vix is None or vix == 0:
        return Signal("N/A", "MOVE/VIX ratio unavailable")
    ratio = move / vix
    if ratio > 8:
        return Signal("RED",   f"MOVE/VIX {ratio:.1f} (bond vol leading — systemic)")
    if ratio > 6:
        return Signal("AMBER", f"MOVE/VIX {ratio:.1f} (bond vol elevated vs equity)")
    if ratio < 2:
        return Signal("RED",   f"MOVE/VIX {ratio:.1f} (equity panic)")
    if ratio < 3:
        return Signal("AMBER", f"MOVE/VIX {ratio:.1f} (equity-led stress)")
    return Signal("GREEN", f"MOVE/VIX {ratio:.1f}")

def score_gold(price: Optional[float], real_yield: Optional[float],
               pct_chg: Optional[float]) -> Signal:
    """Gold vs TIPS real yield. Both elevated simultaneously = trust-breakdown signal."""
    if price is None:
        return Signal("N/A", "Gold price unavailable")
    chg = f" ({pct_chg:+.2f}%)" if pct_chg is not None else ""
    ry  = f", TIPS {real_yield:.2f}%" if real_yield is not None else ""
    if price > 3000 and real_yield is not None and real_yield > 1.5:
        return Signal("AMBER", f"Gold ${price:,.0f}{chg}{ry} (trust breakdown: both elevated)")
    if pct_chg is not None and abs(pct_chg) >= 2.0:
        return Signal("AMBER", f"Gold ${price:,.0f}{chg}{ry}")
    return Signal("GREEN", f"Gold ${price:,.0f}{chg}{ry}")

def score_em_fx_stress(usdtry: Optional[float], usdbrl: Optional[float]) -> Signal:
    """EM FX daily % change. EM currency weakness = global dollar shortage signal."""
    if usdtry is None and usdbrl is None:
        return Signal("N/A", "EM FX data unavailable")
    parts: list[str] = []
    level = "GREEN"
    if usdtry is not None:
        parts.append(f"USD/TRY {usdtry:+.2f}%")
        if usdtry > 3:
            level = "RED"
        elif usdtry > 2:
            level = max_level(level, "AMBER")
    if usdbrl is not None:
        parts.append(f"USD/BRL {usdbrl:+.2f}%")
        if usdbrl > 3:
            level = "RED"
        elif usdbrl > 2:
            level = max_level(level, "AMBER")
    return Signal(level, ", ".join(parts))

def score_fed_bs_delta(delta: Optional[float]) -> Signal:
    """Fed balance sheet WoW change. Rapid contraction = reserve drain."""
    if delta is None:
        return Signal("N/A", "Fed balance sheet delta unavailable")
    red_floor = _t_reg("fed_bs_delta", "red_below_usd",   -200e9)
    amb_floor = _t_reg("fed_bs_delta", "amber_below_usd",  -50e9)
    amb_inj   = _t_reg("fed_bs_delta", "amber_above_usd",  100e9)
    if delta < red_floor:
        return Signal("RED",   f"Fed BS {fmt_usd(delta)}/wk (aggressive QT)")
    if delta < amb_floor:
        return Signal("AMBER", f"Fed BS {fmt_usd(delta)}/wk (QT)")
    if delta > amb_inj:
        return Signal("AMBER", f"Fed BS +{fmt_usd(abs(delta))}/wk (emergency injection?)")
    return Signal("GREEN", f"Fed BS {fmt_usd(delta)}/wk")

def score_rrp_wow(delta: Optional[float]) -> Signal:
    """RRP WoW velocity. Large drain = cash leaving system."""
    if delta is None:
        return Signal("N/A", "RRP weekly delta unavailable")
    if delta < -200e9:
        return Signal("RED",   f"RRP {fmt_usd(delta)}/wk (very rapid drain)")
    if delta < -100e9:
        return Signal("AMBER", f"RRP {fmt_usd(delta)}/wk (rapid drain)")
    return Signal("GREEN", f"RRP {fmt_usd(delta)}/wk")

def score_tga_wow(delta: Optional[float]) -> Signal:
    """TGA WoW change. Rapid rise = reserve drain building; rapid fall = Treasury spending."""
    if delta is None:
        return Signal("N/A", "TGA weekly delta unavailable")
    if delta > 100e9:
        return Signal("AMBER", f"TGA +{fmt_usd(abs(delta))}/wk (reserve drain building)")
    if delta < -100e9:
        return Signal("AMBER", f"TGA {fmt_usd(delta)}/wk (Treasury spending down)")
    return Signal("GREEN", f"TGA {fmt_usd(delta)}/wk")

def score_sofr90_ois_proxy(spread_bps: Optional[float]) -> Signal:
    """SOFR 90d avg – EFFR (bps). FRA-OIS proxy: widening = forward funding stress."""
    if spread_bps is None:
        return Signal("N/A", "SOFR90–EFFR spread unavailable")
    if spread_bps >= 40:
        return Signal("RED",   f"SOFR90–EFFR {spread_bps:.1f} bps (forward funding stress)")
    if spread_bps >= 20:
        return Signal("AMBER", f"SOFR90–EFFR {spread_bps:.1f} bps")
    return Signal("GREEN", f"SOFR90–EFFR {spread_bps:.1f} bps")

def score_equity_breadth(rsp_spy_ratio: Optional[float], rsp_spy_1m_pct: Optional[float],
                          iwm_spy_1m_pct: Optional[float]) -> Signal:
    """RSP/SPY and IWM/SPY 1-month trend. Falling = narrowing breadth / large-cap dominance."""
    if rsp_spy_1m_pct is None and iwm_spy_1m_pct is None:
        return Signal("N/A", "Equity breadth data unavailable")
    parts: list[str] = []
    level = "GREEN"
    if rsp_spy_1m_pct is not None:
        ratio_txt = f"RSP/SPY {rsp_spy_ratio:.4f}" if rsp_spy_ratio is not None else "RSP/SPY"
        parts.append(f"{ratio_txt} ({rsp_spy_1m_pct:+.1f}% 1M)")
        if rsp_spy_1m_pct < -3.0:
            level = "RED"
        elif rsp_spy_1m_pct < -1.5:
            level = max_level(level, "AMBER")
    if iwm_spy_1m_pct is not None:
        parts.append(f"IWM/SPY ({iwm_spy_1m_pct:+.1f}% 1M)")
        if iwm_spy_1m_pct < -5.0:
            level = max_level(level, "RED")
        elif iwm_spy_1m_pct < -3.0:
            level = max_level(level, "AMBER")
    return Signal(level, ", ".join(parts))

def score_jgb_velocity(mom_bps: Optional[float]) -> Signal:
    """JGB 10Y MoM change in bps. Tracks the acceleration of the yield parabola."""
    if mom_bps is None:
        return Signal("N/A", "JGB velocity unavailable")
    if mom_bps > 30:
        return Signal("RED",   f"JGB 10Y +{mom_bps:.0f} bps/mo (parabolic — BOJ losing control)")
    if mom_bps > 15:
        return Signal("AMBER", f"JGB 10Y +{mom_bps:.0f} bps/mo (accelerating)")
    if mom_bps < -30:
        return Signal("AMBER", f"JGB 10Y {mom_bps:.0f} bps/mo (sharp rally — emergency BOJ buying?)")
    if mom_bps < -15:
        return Signal("AMBER", f"JGB 10Y {mom_bps:.0f} bps/mo (yields falling fast)")
    return Signal("GREEN", f"JGB 10Y {mom_bps:+.0f} bps/mo")

def score_nikkei(pct: Optional[float]) -> Signal:
    """Nikkei 225 daily %. Sharp fall = yen surge destroying carry trade / export earnings."""
    if pct is None:
        return Signal("N/A", "Nikkei unavailable")
    if pct <= -3.0:
        return Signal("RED",   f"Nikkei {pct:+.2f}% (carry unwind / yen shock)")
    if pct <= -1.5:
        return Signal("AMBER", f"Nikkei {pct:+.2f}% (yen pressure on equities)")
    if pct >= 2.0:
        return Signal("AMBER", f"Nikkei {pct:+.2f}% (yen weakening driving rally)")
    return Signal("GREEN", f"Nikkei {pct:+.2f}%")

def score_eurjpy_carry(pct: Optional[float]) -> Signal:
    """EUR/JPY daily %. Yen strengthening vs EUR as well as USD = systemic carry unwind, not USD-specific."""
    if pct is None:
        return Signal("N/A", "EUR/JPY unavailable")
    if pct <= -1.5:
        return Signal("RED",   f"EUR/JPY {pct:+.2f}% (broad yen surge — carry unwinding systemically)")
    if pct <= -0.7:
        return Signal("AMBER", f"EUR/JPY {pct:+.2f}% (yen bid broadly)")
    if pct >= 1.0:
        return Signal("AMBER", f"EUR/JPY {pct:+.2f}% (yen weakening broadly)")
    return Signal("GREEN", f"EUR/JPY {pct:+.2f}%")

def score_spy_pcr(pcr: Optional[float]) -> Signal:
    """SPY front-month put/call volume ratio. >2 = extreme put demand; <0.5 = complacency."""
    if pcr is None:
        return Signal("N/A", "SPY P/C ratio unavailable")
    if pcr > 2.0:
        return Signal("RED",   f"SPY P/C {pcr:.2f} (extreme put demand)")
    if pcr > 1.5:
        return Signal("AMBER", f"SPY P/C {pcr:.2f} (heavy put buying)")
    if pcr < 0.5:
        return Signal("AMBER", f"SPY P/C {pcr:.2f} (complacency — low hedging)")
    return Signal("GREEN", f"SPY P/C {pcr:.2f}")

def score_primary_dealer_net(net_mm: Optional[float]) -> Signal:
    """Primary dealer net UST position (millions). Large short = duration risk offloaded."""
    if net_mm is None:
        return Signal("N/A", "Primary dealer UST position unavailable")
    net_b = net_mm / 1e3  # millions → billions for display
    if net_mm < -200_000:
        return Signal("RED",   f"PD net UST ${net_b:+.0f}B (large net short — stress signal)")
    if net_mm < -100_000:
        return Signal("AMBER", f"PD net UST ${net_b:+.0f}B (net short)")
    return Signal("GREEN", f"PD net UST ${net_b:+.0f}B")

def score_tga_daily(val: Optional[float]) -> Signal:
    """Same logic as score_tga but sourced from daily fiscal statement."""
    return score_tga(val)

def score_sofr_slope(slope_bps: Optional[float]) -> Signal:
    """SOFR 180d avg minus EFFR. Negative = cuts priced; deeply negative = emergency cuts."""
    if slope_bps is None:
        return Signal("N/A", "SOFR slope unavailable")
    cuts_implied = -slope_bps / 25  # each -25 bps = ~1 cut
    desc = f"SOFR slope {slope_bps:+.1f} bps (~{cuts_implied:.1f} cuts priced)"
    if slope_bps < -75:
        return Signal("RED",   desc + " (emergency easing priced)")
    if slope_bps < -25:
        return Signal("AMBER", desc)
    if slope_bps > 25:
        return Signal("AMBER", f"SOFR slope {slope_bps:+.1f} bps (hikes still priced)")
    return Signal("GREEN", desc)

def score_fedwatch(net_bps: Optional[float]) -> Signal:
    """CME FedWatch probability-weighted net rate change for next 3 meetings."""
    if net_bps is None:
        return Signal("N/A", "CME FedWatch data unavailable")
    cuts = -net_bps / 25
    desc = f"FedWatch {net_bps:+.0f} bps implied (~{cuts:.1f} cuts)"
    if net_bps < -75:
        return Signal("RED",   desc + " (panic cuts priced)")
    if net_bps < -25:
        return Signal("AMBER", desc)
    return Signal("GREEN", desc)


def score_rate_expectations(
    sofr_slope_bps: Optional[float],
    fedwatch_net_bps: Optional[float],
) -> Signal:
    """Worst-of SOFR policy slope and CME FedWatch implied cuts.
    Combines two independent market reads on the same concept (cuts priced in)
    — if either source is stressed the combined view is stressed."""
    s_slope   = score_sofr_slope(sofr_slope_bps)
    s_fedwatch = score_fedwatch(fedwatch_net_bps)
    worst = max_level(s_slope.level, s_fedwatch.level)
    # Build a unified detail string from whichever inputs are available
    parts = []
    if sofr_slope_bps is not None:
        parts.append(f"SOFR slope {sofr_slope_bps:+.1f} bps")
    if fedwatch_net_bps is not None:
        parts.append(f"FedWatch {fedwatch_net_bps:+.0f} bps")
    detail = " | ".join(parts) if parts else "rate expectations unavailable"
    return Signal(worst, detail)


_COT_META = {
    # key: (label, stress_direction, stress_note, counter_note)
    # stress_direction: +1 = crowded LONG is primary stress; -1 = crowded SHORT is primary stress; 0 = symmetric
    "10Y_Treas": ("10Y spec net",  -1, "bond vigilante/duration dump", "flight-to-quality crowded"),
    "JPY":       ("JPY spec net",  -1, "carry crowded → unwind risk",  "carry unwind already in"),
    "SP500":     ("S&P spec net",  +1, "leveraged longs crowded",      "panic shorts crowded"),
    "Gold":      ("Gold spec net",  0, "extreme positioning",          "extreme positioning"),
    "EUR":       ("EUR spec net",   0, "extreme positioning",          "extreme positioning"),
}

def score_cot(key: str, net: Optional[float], zscore: Optional[float]) -> Signal:
    meta  = _COT_META.get(key, (key, 0, "extreme positioning", "extreme positioning"))
    label, stress_dir, stress_note, counter_note = meta
    if net is None or zscore is None:
        return Signal("N/A", f"{label} — CFTC data unavailable")
    net_k     = net / 1000
    direction = "long" if net_k >= 0 else "short"
    desc      = f"{label} {net_k:+.0f}k contracts ({direction}, z={zscore:+.1f})"
    az = abs(zscore)
    in_stress_dir = (stress_dir == 0) or (stress_dir > 0 and zscore > 0) or (stress_dir < 0 and zscore < 0)
    if az >= 2.0:
        note = stress_note if in_stress_dir else counter_note
        level = "RED" if in_stress_dir else "AMBER"
        return Signal(level, f"{desc} ({note})")
    if az >= 1.0:
        return Signal("AMBER", desc + " (crowded)")
    return Signal("GREEN", desc)

def score_auction(tenor: str, btc: Optional[float], indirect_pct: Optional[float]) -> Signal:
    _btc_cfg = _t("auction_btc", tenor, {})
    _ind_cfg = _t("auction_indirect", tenor, None)
    btc_min  = _btc_cfg.get("floor", {"2Y": 2.5, "10Y": 2.4, "30Y": 2.3}.get(tenor, 2.4))
    btc_rmgn = _btc_cfg.get("red_margin", 0.3)
    ind_min  = _ind_cfg if isinstance(_ind_cfg, (int, float)) else {"2Y": 62, "10Y": 60, "30Y": 58}.get(tenor, 60)
    ind_rmgn = _t("auction_indirect", "red_margin_pct", 5)
    parts, level = [], "GREEN"
    if btc is not None:
        parts.append(f"BTC {btc:.2f}")
        if btc < btc_min - btc_rmgn:
            level = "RED"
        elif btc < btc_min:
            level = max_level(level, "AMBER")
    if indirect_pct is not None:
        parts.append(f"Indir {indirect_pct:.1f}%")
        if indirect_pct < ind_min - ind_rmgn:
            level = max_level(level, "RED")
        elif indirect_pct < ind_min:
            level = max_level(level, "AMBER")
    if not parts:
        return Signal("N/A", f"{tenor} auction data unavailable")
    return Signal(level, f"{tenor}: " + ", ".join(parts))

def score_credit_cliff(metrics: Dict[str, Optional[float]]) -> List[Signal]:
    """Returns one Signal per credit-cliff sub-metric."""
    out = []
    # BBB OAS (fallen-angel cliff)
    v = metrics.get("bbb_oas")
    if v is None:
        out.append(Signal("N/A", "BBB OAS unavailable"))
    elif v >= 2.5:
        out.append(Signal("RED",   f"BBB OAS {v:.2f}% (fallen-angel risk)"))
    elif v >= 1.8:
        out.append(Signal("AMBER", f"BBB OAS {v:.2f}%"))
    else:
        out.append(Signal("GREEN", f"BBB OAS {v:.2f}%"))

    # CCC/BB ratio (compression = cliff risk)
    ccc = metrics.get("ccc_oas")
    bb  = metrics.get("bb_oas")
    if ccc and bb and bb > 0:
        ratio = ccc / bb
        if ratio > 5.0:
            out.append(Signal("RED",   f"CCC/BB {ratio:.1f}x (cliff risk)"))
        elif ratio > 3.5:
            out.append(Signal("AMBER", f"CCC/BB {ratio:.1f}x"))
        else:
            out.append(Signal("GREEN", f"CCC/BB {ratio:.1f}x"))
    else:
        out.append(Signal("N/A", "CCC/BB ratio unavailable"))

    # C&I loan tightening
    ci = metrics.get("ci_tight")
    if ci is None:
        out.append(Signal("N/A", "C&I loan conditions unavailable"))
    elif ci > 30:
        out.append(Signal("RED",   f"C&I tightening {ci:.0f}% net (credit contraction)"))
    elif ci > 10:
        out.append(Signal("AMBER", f"C&I tightening {ci:.0f}% net"))
    else:
        out.append(Signal("GREEN", f"C&I tightening {ci:.0f}% net"))
    return out

def score_ofr_fsi(val: Optional[float]) -> Signal:
    if val is None:
        return Signal("N/A", "OFR FSI unavailable")
    if val > 1.0:
        return Signal("RED",   f"OFR FSI {val:+.2f} (financial stress)")
    if val > 0.0:
        return Signal("AMBER", f"OFR FSI {val:+.2f}")
    return Signal("GREEN", f"OFR FSI {val:+.2f}")

def score_anfci(val: Optional[float]) -> Signal:
    if val is None:
        return Signal("N/A", "ANFCI unavailable")
    if val > 0.5:
        return Signal("RED",   f"ANFCI {val:+.2f} (excess financial tightening)")
    if val > 0.0:
        return Signal("AMBER", f"ANFCI {val:+.2f}")
    return Signal("GREEN", f"ANFCI {val:+.2f}")

def score_initial_claims(icsa: Optional[float], ic4wma: Optional[float]) -> Signal:
    if icsa is None and ic4wma is None:
        return Signal("N/A", "Initial claims unavailable")
    parts, level = [], "GREEN"
    if icsa is not None:
        parts.append(f"IC {icsa/1000:.0f}k")
        if icsa > 350_000:
            level = "RED"
        elif icsa > 280_000:
            level = max_level(level, "AMBER")
    if ic4wma is not None:
        parts.append(f"4wMA {ic4wma/1000:.0f}k")
        if ic4wma > 300_000:
            level = max_level(level, "RED")
        elif ic4wma > 250_000:
            level = max_level(level, "AMBER")
    return Signal(level, ", ".join(parts))

def score_vol_risk_premium(vrp: Optional[float]) -> Signal:
    if vrp is None:
        return Signal("N/A", "VRP unavailable")
    if vrp < 1.0:
        return Signal("RED",   f"VRP {vrp:.2f} (VIX cheap vs realized — complacency or crash aftermath)")
    if vrp > 3.0:
        return Signal("RED",   f"VRP {vrp:.2f} (VIX very expensive — extreme fear)")
    if vrp > 2.0:
        return Signal("AMBER", f"VRP {vrp:.2f} (elevated fear premium)")
    return Signal("GREEN", f"VRP {vrp:.2f}")

def score_skew_slope(slope_pts: Optional[float]) -> Signal:
    """95% put IV minus ATM IV in vol points. Rising = crash protection demand."""
    if slope_pts is None:
        return Signal("N/A", "SPX skew slope unavailable")
    if slope_pts > 15:
        return Signal("RED",   f"SPX skew slope {slope_pts:.1f} pts (heavy OTM put demand)")
    if slope_pts > 8:
        return Signal("AMBER", f"SPX skew slope {slope_pts:.1f} pts (elevated)")
    return Signal("GREEN", f"SPX skew slope {slope_pts:.1f} pts")

def score_cip_proxy(bps_val: Optional[float]) -> Signal:
    if bps_val is None:
        return Signal("N/A", "CIP proxy unavailable (need 1M USD/JPY forward)")
    if bps_val < -30:
        return Signal("RED",   f"CIP dev {bps_val:+.0f} bps (dollar shortage vs JPY)")
    if bps_val < -10:
        return Signal("AMBER", f"CIP dev {bps_val:+.0f} bps")
    if bps_val > 30:
        return Signal("AMBER", f"CIP dev {bps_val:+.0f} bps (excess dollar supply)")
    return Signal("GREEN", f"CIP dev {bps_val:+.0f} bps")

def score_wti(wk_pct: Optional[float]) -> Signal:
    if wk_pct is None:
        return Signal("N/A", "WTI unavailable")
    if wk_pct < -10:
        return Signal("RED",   f"WTI {wk_pct:+.1f}% 5d (demand shock)")
    if wk_pct < -5:
        return Signal("AMBER", f"WTI {wk_pct:+.1f}% 5d (sharp drop)")
    if wk_pct > 8:
        return Signal("AMBER", f"WTI {wk_pct:+.1f}% 5d (supply spike / geopolitical)")
    return Signal("GREEN", f"WTI {wk_pct:+.1f}% 5d")

def score_copper_gold(ratio: Optional[float], pct_1m: Optional[float]) -> Signal:
    """Copper/Gold ratio level and 1M trend."""
    if ratio is None:
        return Signal("N/A", "Copper/Gold ratio unavailable")
    chg = f" ({pct_1m:+.1f}% 1M)" if pct_1m is not None else ""
    if pct_1m is not None and pct_1m < -8:
        return Signal("RED",   f"Cu/Au {ratio:.4f}{chg} (growth pessimism)")
    if pct_1m is not None and pct_1m < -4:
        return Signal("AMBER", f"Cu/Au {ratio:.4f}{chg}")
    return Signal("GREEN", f"Cu/Au {ratio:.4f}{chg}")

def score_euro_hy(oas: Optional[float]) -> Signal:
    if oas is None:
        return Signal("N/A", "Euro HY OAS unavailable")
    if oas >= 6.0:
        return Signal("RED",   f"Euro HY {oas:.2f}% (European credit stress)")
    if oas >= 4.5:
        return Signal("AMBER", f"Euro HY {oas:.2f}%")
    return Signal("GREEN", f"Euro HY {oas:.2f}%")

def score_emb_lqd(spread_pct: Optional[float]) -> Signal:
    """EMB minus LQD 1M return. Negative = EM sovereign underperforming IG = dollar scarcity."""
    if spread_pct is None:
        return Signal("N/A", "EMB/LQD spread unavailable")
    if spread_pct < -5:
        return Signal("RED",   f"EMB–LQD {spread_pct:+.1f}% 1M (EM sovereign stress)")
    if spread_pct < -2:
        return Signal("AMBER", f"EMB–LQD {spread_pct:+.1f}% 1M")
    return Signal("GREEN", f"EMB–LQD {spread_pct:+.1f}% 1M")

def score_bdi(val: Optional[float], pct_1m: Optional[float]) -> Signal:
    if val is None:
        return Signal("N/A", "BDRY (BDI proxy) unavailable")
    chg = f" ({pct_1m:+.0f}% 1M)" if pct_1m is not None else ""
    if pct_1m is not None and pct_1m < -30:
        return Signal("RED",   f"BDRY ${val:.2f}{chg} (dry bulk collapse — demand shock)")
    if pct_1m is not None and pct_1m < -15:
        return Signal("AMBER", f"BDRY ${val:.2f}{chg} (dry bulk weakness)")
    if pct_1m is not None and pct_1m > 40:
        return Signal("AMBER", f"BDRY ${val:.2f}{chg} (supply squeeze / demand surge)")
    return Signal("GREEN", f"BDRY ${val:.2f}{chg}")


def score_withholding(pct: Optional[float]) -> Signal:
    if pct is None:
        return Signal("N/A", "Withheld tax receipts unavailable (DTS table 3)")
    if pct < -8:
        return Signal("RED",   f"Withheld taxes {pct:+.1f}% WoW (sharp employment contraction)")
    if pct < -4:
        return Signal("AMBER", f"Withheld taxes {pct:+.1f}% WoW")
    if pct > 8:
        return Signal("GREEN", f"Withheld taxes {pct:+.1f}% WoW (employment/earnings surging)")
    return Signal("GREEN", f"Withheld taxes {pct:+.1f}% WoW")

def score_cfpb(wow_pct: Optional[float]) -> Signal:
    if wow_pct is None:
        return Signal("N/A", "CFPB complaint data unavailable")
    if wow_pct > 100:
        return Signal("RED",   f"CFPB bank complaints {wow_pct:+.0f}% WoW (depositor distress)")
    if wow_pct > 50:
        return Signal("AMBER", f"CFPB bank complaints {wow_pct:+.0f}% WoW (elevated)")
    if wow_pct < -30:
        return Signal("GREEN", f"CFPB bank complaints {wow_pct:+.0f}% WoW (easing)")
    return Signal("GREEN", f"CFPB bank complaints {wow_pct:+.0f}% WoW")

def score_btc_funding(ann_bps: Optional[float]) -> Signal:
    if ann_bps is None:
        return Signal("N/A", "BTC funding rate unavailable")
    ann_pct = ann_bps / 100
    if ann_bps > 3000:
        return Signal("AMBER", f"BTC funding {ann_pct:.0f}% ann. / {ann_bps:.0f} bps (euphoria / leverage crowded)")
    if ann_bps < -2000:
        return Signal("RED",   f"BTC funding {ann_pct:.0f}% ann. / {ann_bps:.0f} bps (extreme capitulation)")
    if ann_bps < -1000:
        return Signal("AMBER", f"BTC funding {ann_pct:.0f}% ann. / {ann_bps:.0f} bps (capitulation — watch for bottom)")
    return Signal("GREEN", f"BTC funding {ann_pct:.1f}% ann. ({ann_bps:.0f} bps)")

def score_zillow_lead(zori_yoy: Optional[float], cpi_yoy: Optional[float]) -> Signal:
    if zori_yoy is None:
        return Signal("N/A", "Zillow ZORI unavailable (Zillow static CSV may have moved)")
    if cpi_yoy is None:
        return Signal("AMBER", f"ZORI YoY {zori_yoy:+.1f}% (CPI shelter lag unavailable)")
    diff = zori_yoy - cpi_yoy
    if diff > 3:
        return Signal("RED",   f"ZORI {zori_yoy:+.1f}% vs CPI Shelter {cpi_yoy:+.1f}% (lead: {diff:+.1f}pp shelter re-acceleration incoming)")
    if diff > 1.5:
        return Signal("AMBER", f"ZORI {zori_yoy:+.1f}% vs CPI Shelter {cpi_yoy:+.1f}% (lead: {diff:+.1f}pp)")
    if diff < -3:
        return Signal("GREEN", f"ZORI {zori_yoy:+.1f}% vs CPI Shelter {cpi_yoy:+.1f}% (disinflation in pipeline)")
    return Signal("GREEN", f"ZORI {zori_yoy:+.1f}% vs CPI Shelter {cpi_yoy:+.1f}% (spread: {diff:+.1f}pp)")

def score_edgar_going_concern(data: Dict[str, Optional[float]]) -> Signal:
    count      = data.get("count_30d")
    avg_12m    = data.get("avg_12m")
    prior_year = data.get("count_prior_year")
    if count is None:
        return Signal("N/A", "EDGAR going concern count unavailable")
    # YoY ratio as primary signal — removes seasonal Q1/Q4 audit spike bias
    if prior_year and prior_year > 0:
        yoy = count / prior_year
        yoy_str = f"YoY {yoy:.2f}x"
        if yoy > 1.6:
            return Signal("RED",   f"Going concern filings: {count} vs {prior_year} prior-year ({yoy_str})")
        if yoy > 1.3:
            return Signal("AMBER", f"Going concern filings: {count} vs {prior_year} prior-year ({yoy_str})")
        # YoY in range — 12M z-score as secondary confirmation
        if avg_12m and avg_12m > 0:
            z = (count - avg_12m) / max(avg_12m ** 0.5, 1)
            if z > 2.5:
                return Signal("RED",   f"Going concern filings: {count} (z={z:.1f}, {yoy_str})")
            if z > 1.5:
                return Signal("AMBER", f"Going concern filings: {count} (z={z:.1f}, {yoy_str})")
        return Signal("GREEN", f"Going concern filings: {count} vs {prior_year} prior-year ({yoy_str})")
    # No prior-year data — fall back to 12M z-score
    if avg_12m and avg_12m > 0:
        z = (count - avg_12m) / max(avg_12m ** 0.5, 1)
        if z > 2.5:
            return Signal("RED",   f"Going concern filings: {count} (z={z:.1f} vs 12M avg {avg_12m:.0f})")
        if z > 1.5:
            return Signal("AMBER", f"Going concern filings: {count} (z={z:.1f} vs 12M avg {avg_12m:.0f})")
        return Signal("GREEN", f"Going concern filings: {count} (z={z:.1f} vs 12M avg {avg_12m:.0f})")
    # No baseline at all — absolute threshold
    if count > 50:
        return Signal("RED",   f"Going concern filings: {count}/30d (elevated)")
    if count > 30:
        return Signal("AMBER", f"Going concern filings: {count}/30d")
    return Signal("GREEN", f"Going concern filings: {count}/30d")

def score_auction_tail(tails: Dict[str, Optional[float]]) -> Signal:
    parts = []
    worst: Optional[float] = None
    for tenor in ("2Y", "10Y", "30Y"):
        t = tails.get(tenor)
        if t is None:
            continue
        parts.append(f"{tenor}:{t:+.1f}bp")
        if worst is None or t > worst:
            worst = t
    if not parts:
        return Signal("N/A", "Auction tail data unavailable")
    detail = "Auction tail: " + ", ".join(parts)
    if worst is not None and worst >= 4.0:
        return Signal("RED",   detail + " (severe tail — weak demand)")
    if worst is not None and worst >= 2.0:
        return Signal("AMBER", detail)
    return Signal("GREEN", detail)

def score_congressional_trading(data: Dict[str, Any]) -> Signal:
    n = data.get("cluster_count")
    if n is None:
        return Signal("N/A", "Congressional trading data unavailable (Senate+House APIs)")
    tops   = ", ".join(data.get("top_tickers", [])[:3]) or "—"
    sell_d = data.get("sell_dominated", False)
    direction = "sell-heavy" if sell_d else "buy-heavy"
    detail = (f"{n} cluster(s) {direction}/30d "
              f"({data.get('raw_count', 0)} trades; top: {tops})")
    if n >= 8:
        return Signal("RED",   detail)
    if n >= 4:
        return Signal("AMBER", detail)
    return Signal("GREEN", detail)

def score_fomc_tone(data: Dict[str, Any]) -> Signal:
    score = data.get("score")
    date  = data.get("doc_date") or "?"
    if score is None:
        return Signal("N/A", f"FOMC NLP unavailable (doc_date={date})")
    excerpt = data.get("excerpt", "")[:80]
    detail  = f"FOMC tone {score:+.2f} ({date}): \"{excerpt}\""
    if score > 0.30:
        return Signal("RED",   detail + " [hawkish]")
    if score > 0.05:
        return Signal("AMBER", detail + " [leaning hawkish]")
    if score < -0.20:
        return Signal("GREEN", detail + " [dovish/easing]")
    return Signal("GREEN", detail + " [neutral]")

def score_finra_short_ratio(data: Dict[str, Any]) -> Signal:
    ratio = data.get("ratio")
    date  = data.get("date") or "?"
    if ratio is None:
        return Signal("N/A", "FINRA REGSHO unavailable")
    pct    = ratio * 100
    detail = f"Short/total vol {pct:.1f}% (S&P basket, {date})"
    if pct >= 60.0:
        return Signal("RED",   detail + " (extreme short pressure)")
    if pct >= 52.0:
        return Signal("AMBER", detail + " (elevated)")
    return Signal("GREEN", detail)

def score_finra_ats_dark_pool(share: Optional[float]) -> Signal:
    """ATS (dark pool) share of total US equity volume. Normal band ~35-42%."""
    if share is None:
        return Signal("N/A", "FINRA ATS dark pool share unavailable (weekly lag — otctransparency.finra.org)")
    pct = share * 100 if share <= 1.0 else share
    detail = f"ATS dark pool share: {pct:.1f}% of US equity volume"
    if pct > 45:
        return Signal("RED",   detail + " (unusual surge — liquidity shifting to dark)")
    if pct > 42:
        return Signal("AMBER", detail + " (above 35-42% historical norm)")
    return Signal("GREEN", detail)

def score_insider_clusters(data: Dict[str, Any]) -> Signal:
    n = data.get("cluster_count")
    if n is None:
        return Signal("N/A", "Form 4 insider data unavailable")
    cos    = ", ".join(data.get("companies", [])[:3]) or "—"
    detail = f"{n} co(s) with ≥3 insider disposals/14d (top: {cos})"
    if n >= 4:
        return Signal("RED",   detail)
    if n >= 2:
        return Signal("AMBER", detail)
    return Signal("GREEN", detail)

def score_twitter_watch(data: Dict[str, Any]) -> Signal:
    new    = data.get("new_24h", 0)
    vader  = data.get("vader_compound")
    author = data.get("latest_author") or "watch list"
    if new == 0:
        return Signal("GREEN", "No new RC/DFV/Burry posts in 24h")
    detail = f"{new} post(s) in 24h ({author})"
    if vader is not None:
        detail += f" VADER {vader:+.2f}"
        if vader < -0.5:
            return Signal("RED",   detail + " [bearish warning]")
        if vader > 0.5:
            return Signal("GREEN", detail + " [bullish signal]")
    return Signal("AMBER", detail + " [attention]")

def score_grid_demand(data: Dict[str, Any]) -> Signal:
    yoy  = data.get("yoy_pct")
    note = data.get("note", "")
    if yoy is None:
        return Signal("N/A", f"EIA grid demand: {note or 'unavailable'}")
    detail = f"Grid demand YoY {yoy:+.1f}% (CISO+PJM+MISO 7d)"
    if yoy < -3.0:
        return Signal("RED",   detail + " [recession-level contraction]")
    if yoy < -1.0:
        return Signal("AMBER", detail + " [notable demand drop]")
    return Signal("GREEN", detail)

def score_reddit_sentiment(data: Dict[str, Any]) -> Signal:
    c = data.get("compound")
    z = data.get("z_score")
    n = data.get("post_count", 0)
    if c is None:
        return Signal("N/A", "Reddit sentiment unavailable")
    detail = f"Reddit fin VADER {c:+.2f} ({n} posts)"
    if z is not None:
        detail += f" z={z:+.1f}"
        if z < -2.0:
            return Signal("RED",   detail + " [fear/panic]")
        if z > 2.0:
            return Signal("AMBER", detail + " [mania]")
    if c < -0.30:
        return Signal("AMBER", detail + " [negative sentiment]")
    return Signal("GREEN", detail)

def score_ais_traffic(data: Dict[str, Any]) -> Signal:
    counts = data.get("counts", {})
    ratios = data.get("ratios", {})
    note   = data.get("note", "")
    if not counts:
        return Signal("N/A", f"AIS vessel traffic: {note or 'no data'}")
    parts  = [f"{cp}:{cnt}" for cp, cnt in counts.items()]
    detail = "Vessels: " + ", ".join(parts)
    worst  = min((v for v in ratios.values() if v is not None), default=None)
    if worst is not None:
        detail += f" (ratio {worst:.2f})"
        if worst < 0.60:
            return Signal("RED",   detail + " [major disruption]")
        if worst < 0.80:
            return Signal("AMBER", detail + " [below normal]")
    return Signal("GREEN", detail)

def score_cpi_basket(data: Dict[str, Any]) -> Signal:
    yoy  = data.get("yoy_pct")
    note = data.get("note", "")
    if yoy is None:
        return Signal("N/A", f"CPI basket: {note or 'unavailable'}")
    detail = f"Food+gas basket YoY {yoy:+.1f}% ({note})"
    if yoy > 7.0:
        return Signal("RED",   detail + " [high inflation]")
    if yoy > 4.0:
        return Signal("AMBER", detail + " [above target]")
    if yoy < 0.0:
        return Signal("GREEN", detail + " [deflationary]")
    return Signal("GREEN", detail)

def score_underwear_index(data: Dict[str, Any]) -> Signal:
    yoy  = data.get("yoy_pct")
    note = data.get("note", "")
    if yoy is None:
        return Signal("N/A", f"Underwear Index: {note}")
    detail = f"HBI revenue YoY {yoy:+.1f}% — {note}"
    if yoy < -5.0:
        return Signal("RED",   detail + " [Greenspan recession threshold]")
    if yoy < -2.0:
        return Signal("AMBER", detail + " [consumer stress]")
    return Signal("GREEN", detail)

def score_bee_colony(data: Dict[str, Any]) -> Signal:
    loss = data.get("loss_count")
    note = data.get("note", "")
    if loss is None:
        return Signal("N/A", f"Bee colony: {note}")
    detail = f"Bee colony loss: {note}"
    # US total colonies ~2.7M; >55% loss ≈ >1.49M, >65% ≈ >1.76M
    if loss > 1_760_000:
        return Signal("RED",   detail + " [>65% annual loss — food supply risk]")
    if loss > 1_490_000:
        return Signal("AMBER", detail + " [>55% — above normal stress]")
    return Signal("GREEN", detail + " [annual background signal]")

def score_kcfsi(val: Optional[float]) -> Signal:
    if val is None:
        return Signal("N/A", "KCFSI unavailable")
    if val > 1.0:
        return Signal("RED",   f"KCFSI {val:+.2f} (financial stress elevated)")
    if val > 0.5:
        return Signal("AMBER", f"KCFSI {val:+.2f} (above-average stress)")
    return Signal("GREEN",     f"KCFSI {val:+.2f}")

def score_fdic_failures(count: Optional[int]) -> Signal:
    if count is None:
        return Signal("N/A", "FDIC bank failure data unavailable")
    if count > 7:
        return Signal("RED",   f"FDIC failures (90d): {count} — systemic stress")
    if count > 3:
        return Signal("AMBER", f"FDIC failures (90d): {count} — elevated closure rate")
    if count > 0:
        return Signal("GREEN", f"FDIC failures (90d): {count} — background rate")
    return Signal("GREEN",     "FDIC failures (90d): 0 — no closures")

def score_cnn_fear_greed(score: Optional[float]) -> Signal:
    if score is None:
        return Signal("N/A", "CNN Fear & Greed unavailable")
    label = ("Extreme Fear" if score < 25 else "Fear" if score < 45 else
             "Neutral" if score < 55 else "Greed" if score < 75 else "Extreme Greed")
    if score < 10:
        return Signal("RED",   f"CNN F&G: {score:.0f} — {label} (capitulation zone)")
    if score < 25:
        return Signal("AMBER", f"CNN F&G: {score:.0f} — {label}")
    if score > 80:
        return Signal("AMBER", f"CNN F&G: {score:.0f} — {label} (leverage crowded, reversal risk)")
    return Signal("GREEN",     f"CNN F&G: {score:.0f} — {label}")

def score_crypto_fear_greed(score: Optional[float]) -> Signal:
    if score is None:
        return Signal("N/A", "Crypto Fear & Greed unavailable")
    label = ("Extreme Fear" if score < 25 else "Fear" if score < 45 else
             "Neutral" if score < 55 else "Greed" if score < 75 else "Extreme Greed")
    if score < 10:
        return Signal("RED",   f"Crypto F&G: {score:.0f} — {label} (capitulation)")
    if score < 20:
        return Signal("AMBER", f"Crypto F&G: {score:.0f} — {label}")
    if score > 85:
        return Signal("AMBER", f"Crypto F&G: {score:.0f} — {label} (leverage crowded)")
    return Signal("GREEN",     f"Crypto F&G: {score:.0f} — {label}")

def score_defi_tvl(wow_pct: Optional[float]) -> Signal:
    if wow_pct is None:
        return Signal("N/A", "DeFiLlama TVL unavailable")
    if wow_pct < -30:
        return Signal("RED",   f"DeFi TVL WoW: {wow_pct:+.1f}% — mass de-risking / contagion")
    if wow_pct < -15:
        return Signal("AMBER", f"DeFi TVL WoW: {wow_pct:+.1f}% — significant outflows")
    if wow_pct > 20:
        return Signal("AMBER", f"DeFi TVL WoW: {wow_pct:+.1f}% — leverage surging (crowding risk)")
    return Signal("GREEN",     f"DeFi TVL WoW: {wow_pct:+.1f}%")

def score_mempool_fees(fee: Optional[float]) -> Signal:
    if fee is None:
        return Signal("N/A", "Mempool fee data unavailable")
    if fee > 500:
        return Signal("RED",   f"BTC mempool: {fee:.0f} sat/vB — extreme congestion / forced-sell pressure")
    if fee > 100:
        return Signal("AMBER", f"BTC mempool: {fee:.0f} sat/vB — elevated network congestion")
    return Signal("GREEN",     f"BTC mempool: {fee:.0f} sat/vB — normal")

def score_wiki_stress_views(wow_pct: Optional[float]) -> Signal:
    if wow_pct is None:
        return Signal("N/A", "Wikipedia stress views unavailable")
    if wow_pct > 400:
        return Signal("RED",   f"Wiki stress articles WoW: {wow_pct:+.0f}% — public panic spike")
    if wow_pct > 150:
        return Signal("AMBER", f"Wiki stress articles WoW: {wow_pct:+.0f}% — elevated awareness")
    return Signal("GREEN",     f"Wiki stress articles WoW: {wow_pct:+.0f}%")

def score_wiki_gme_views(wow_pct: Optional[float]) -> Signal:
    if wow_pct is None:
        return Signal("N/A", "Wikipedia GME views unavailable")
    if wow_pct > 500:
        return Signal("RED",   f"Wiki GME views WoW: {wow_pct:+.0f}% — viral attention spike")
    if wow_pct > 200:
        return Signal("AMBER", f"Wiki GME views WoW: {wow_pct:+.0f}% — elevated interest")
    return Signal("GREEN",     f"Wiki GME views WoW: {wow_pct:+.0f}%")

def score_tsa_throughput(wow_pct: Optional[float]) -> Signal:
    if wow_pct is None:
        return Signal("N/A", "TSA throughput data unavailable")
    if wow_pct < -25:
        return Signal("RED",   f"TSA throughput WoW: {wow_pct:+.1f}% — travel demand collapse")
    if wow_pct < -12:
        return Signal("AMBER", f"TSA throughput WoW: {wow_pct:+.1f}% — consumer pullback signal")
    return Signal("GREEN",     f"TSA throughput WoW: {wow_pct:+.1f}%")

def score_github_gme(commits: Optional[int]) -> Signal:
    if commits is None:
        return Signal("N/A", "GitHub GME data unavailable")
    if commits == 0:
        return Signal("N/A", "GitHub: no public GameStop org found — pure capital vehicle confirmed")
    if commits > 50:
        return Signal("GREEN", f"GitHub GME: {commits} commits/30d — active tech development (thesis signal)")
    if commits > 10:
        return Signal("AMBER", f"GitHub GME: {commits} commits/30d — limited public activity")
    return Signal("N/A",       f"GitHub GME: {commits} commits/30d — minimal public repos")

def score_cuts_priced_in(cuts: Optional[float]) -> Signal:
    """Negative cuts = hike path priced; positive = cuts priced."""
    if cuts is None:
        return Signal("N/A", "Cuts priced in: SOFR90DAYAVG or EFFR unavailable")
    desc = f"~{cuts:.1f} cuts priced in (3M SOFR vs EFFR)"
    if cuts >= 3.0:
        return Signal("RED",   desc + " (panic easing priced — stress signal)")
    if cuts >= 2.0:
        return Signal("AMBER", desc + " (aggressive easing priced)")
    if cuts <= -1.0:
        return Signal("AMBER", desc.replace("cuts", "hikes") + " (tightening still priced)")
    return Signal("GREEN", desc)

def score_bank_stress_proxy(data: Dict[str, Optional[float]]) -> Signal:
    iv_rv  = data.get("iv_rv_ratio")
    dep    = data.get("deposit_wow_pct")
    if iv_rv is None and dep is None:
        return Signal("N/A", "Bank stress proxy unavailable (XLF options + FRED deposits)")
    parts, level = [], "GREEN"
    if iv_rv is not None:
        parts.append(f"XLF IV/RV {iv_rv:.2f}")
        if iv_rv > 2.0 and (dep is not None and dep < 0):
            level = "RED"
        elif iv_rv > 1.8:
            level = max_level(level, "AMBER")
    if dep is not None:
        parts.append(f"bank dep {dep:+.2f}% WoW")
        if dep < -2.0:
            level = max_level(level, "AMBER")
    return Signal(level, ", ".join(parts) if parts else "Bank stress proxy OK")

def score_revision_breadth(frac: Optional[float]) -> Signal:
    if frac is None:
        return Signal("N/A", "Earnings revision breadth: yfinance targets unavailable")
    pct = frac * 100
    desc = f"Revision breadth: {pct:.0f}% of sample below current price"
    if frac >= 0.65:
        return Signal("RED",   desc + " (broad target downgrades — earnings deterioration)")
    if frac >= 0.50:
        return Signal("AMBER", desc + " (majority below current price)")
    return Signal("GREEN", desc)


def score_gme_ftd(data: Dict[str, Any]) -> Signal:
    """
    GME Fails-to-Deliver from SEC semi-monthly FTD files.
    FTD spikes indicate short-side delivery failure, liquidity stress, or manipulation pressure.
    Thresholds calibrated against historical distribution (2024-2026 data):
      Normal band: 0–50k shares/day
      Elevated:   50k–100k shares/day or notional > $2M
      Stress:     >100k shares/day or notional > $5M
      Extreme:    >500k shares/day or notional > $10M
    """
    ftd = data.get("ftd_shares")
    notional = data.get("notional") or 0
    date_str = data.get("settlement_date", "")
    suffix = f" ({date_str})" if date_str else ""

    if ftd is None:
        return Signal("N/A", "GME FTD unavailable (SEC file not found or delayed)")

    notional_m = notional / 1e6
    detail = f"GME FTD {ftd:,.0f} sh / ${notional_m:.2f}M notional{suffix}"

    if ftd > 500_000 or notional > 10e6:
        return Signal("RED",   detail + " — extreme settlement failure / delivery squeeze")
    if ftd > 100_000 or notional > 5e6:
        return Signal("AMBER", detail + " — elevated delivery failures")
    if ftd > 0:
        return Signal("GREEN", detail)
    return Signal("GREEN", f"GME FTD 0 shares{suffix}")


# ── Joint condition scoring ────────────────────────────────────────────────────
def score_joint_conditions(lookup: Dict[str, str]) -> List[Signal]:
    """Named composite signals from joint conditions across metrics.

    Accepts a dict of {metric_name: signal_level} and returns a list of active
    Signals. Only RED/AMBER composites are returned — when everything is clean
    the list is empty. Each Signal.detail begins with the pattern name in CAPS.
    """
    def _s(name: str) -> str:
        return lookup.get(name, "N/A")

    def _red(name: str) -> bool:
        return _s(name) == "RED"

    def _ar(name: str) -> bool:  # amber or red
        return _s(name) in ("RED", "AMBER")

    results: List[Signal] = []

    # ── 1. CARRY UNWIND ───────────────────────────────────────────────────────
    # JPY squeeze confirmed by multi-asset corroboration
    if _ar("USD/JPY (carry proxy)"):
        n = sum([
            _red("VIX curve (M1 vs M2)"),
            _red("2s10s yield curve"),
            _red("MOVE (Treasury volatility)"),
            _ar("NFCI (financial conditions)"),
            _red("Nikkei 225 (carry proxy)"),
            _red("EUR/JPY (broad yen signal)"),
        ])
        if _red("USD/JPY (carry proxy)") and n >= 3:
            results.append(Signal("RED",
                f"CARRY UNWIND: USD/JPY RED + {n}/6 corroborating stress signals "
                "(VIX/curve/MOVE/global) — forced yen decompression underway"))
        elif n >= 2:
            results.append(Signal("AMBER",
                f"CARRY UNWIND: Yen stress + {n}/6 corroborating signals "
                "— monitor for carry unwind acceleration"))

    # ── 2. FUNDING CRACK ──────────────────────────────────────────────────────
    # Repo/interbank plumbing impairment across multiple rate metrics
    n = sum([
        _ar("SOFR – EFFR spread"),
        _ar("SOFR–BGCR spread"),
        _red("RRP total & counterparties"),
        _ar("UST repo fails"),
        _ar("FRA-OIS proxy (SOFR90-EFFR)"),
    ])
    if n >= 3:
        sev = "RED" if (n >= 4 or _red("SOFR – EFFR spread")) else "AMBER"
        results.append(Signal(sev,
            f"FUNDING CRACK: {n}/5 repo/plumbing metrics stressed "
            "(SOFR-EFFR/BGCR/RRP/fails) — interbank funding impairment"))

    # ── 3. DURATION STRESS ────────────────────────────────────────────────────
    # UST market stress: vol spike + curve/auction/real-rate corroboration
    if _ar("MOVE (Treasury volatility)"):
        n = sum([
            _red("3m10y yield curve"),
            _red("2s10s yield curve"),
            _ar("Auction tail (2Y/10Y/30Y)"),
            _ar("Auction health: 10Y"),
            _ar("10Y TIPS real yield"),
        ])
        if _red("MOVE (Treasury volatility)") and n >= 3:
            results.append(Signal("RED",
                f"DURATION STRESS: MOVE RED + {n}/5 UST market impairment signals "
                "(curve/auction/real yield) — Treasury market under siege"))
        elif n >= 2:
            results.append(Signal("AMBER",
                f"DURATION STRESS: MOVE elevated + {n}/5 UST market signals "
                "— duration risk building"))

    # ── 4. CREDIT CASCADE ─────────────────────────────────────────────────────
    # Spread widening spreading from HY → IG → cross-market
    if _ar("HY OAS") or _red("IG OAS (BAMLC0A0CM)"):
        n = sum([
            _red("HY OAS"),
            _red("IG OAS (BAMLC0A0CM)"),
            _ar("Baa–10Y spread (credit risk)"),
            _ar("BBB OAS (fallen-angel cliff)"),
            _ar("CP–T-bill spread (TED proxy)"),
            _ar("Euro HY OAS"),
            _ar("EMB–LQD 1M return spread"),
        ])
        if _red("HY OAS") and _red("IG OAS (BAMLC0A0CM)") and n >= 4:
            results.append(Signal("RED",
                f"CREDIT CASCADE: HY+IG both RED, {n}/7 credit signals elevated "
                "(cross-market spread widening) — systemic credit stress"))
        elif n >= 3:
            results.append(Signal("AMBER",
                f"CREDIT CASCADE: {n}/7 credit metrics stressed "
                "(HY/IG/Baa/fallen-angel) — spread contagion risk"))

    # ── 5. LIQUIDITY CRUNCH ───────────────────────────────────────────────────
    # System-wide liquidity drain across Fed, Treasury, and funding channels
    n = sum([
        _ar("Fed balance sheet WoW delta"),
        _ar("Bank reserves (WRESBAL)"),
        _red("TGA balance"),
        _red("RRP total & counterparties"),
        _ar("NFCI (financial conditions)"),
        _ar("OFR Financial Stress Index"),
    ])
    if n >= 4:
        sev = "RED" if n >= 5 else "AMBER"
        results.append(Signal(sev,
            f"LIQUIDITY CRUNCH: {n}/6 liquidity metrics stressed "
            "(Fed BS/reserves/TGA/RRP/NFCI) — system-wide liquidity drain"))

    # ── 6. VOL SPIKE ──────────────────────────────────────────────────────────
    # Tail hedging demand across equity and rates vol simultaneously
    n = sum([
        _red("VIX curve (M1 vs M2)"),
        _red("VVIX (vol-of-VIX)"),
        _red("MOVE (Treasury volatility)"),
        _red("Vol risk premium (VIX/RV)"),
    ])
    if n >= 3:
        sev = "RED" if n == 4 else "AMBER"
        results.append(Signal(sev,
            f"VOL SPIKE: {n}/4 vol metrics RED "
            "(VIX/VVIX/MOVE/VRP) — tail risk pricing at extremes"))

    return results
