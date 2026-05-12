#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
market_dashboard -- thin orchestrator.

Data fetching:  fetchers.py
Scoring:        scorers.py
DB / utilities: db.py
"""
from __future__ import annotations
import os, sys, datetime as dt
from pathlib import Path
import pandas as pd
sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]

from typing import Dict, Tuple
from db import (
    DB_PATH, Signal, max_level, _today,
    bps, fmt_usd, last_value, last_two_values,
    recent_days, _safe_float, _z_score,
    db_connect, db_init, db_get_or_create_run, db_get_metric_id,
    extract_first_number,
    db_save_observation, db_finalize, _log_fetch_error, _log_fetch_ok,
)
from fetchers import *   # all get_* functions + impure scorers + infrastructure
from scorers import *    # all pure score_* functions

# ---------- Metric metadata ----------
METRIC_META: Dict[str, Tuple[str, str]] = {
    "RRP total & counterparties":    ("FRED",          "USD"),
    "SOFR – EFFR spread":            ("FRED",          "bps"),
    "Standing Repo Facility usage":  ("NYFed",         "USD"),
    "Fed securities lending":        ("NYFed",         "USD"),
    "Primary dealer volumes":        ("NYFed",         "USD"),
    "VIX curve (M1 vs M2)":         ("Yahoo",         "index"),
    "TLT & UST10y intraday":         ("Yahoo",         "mixed"),
    "HY OAS":                        ("FRED",          "%"),
    "Baa–10Y spread (credit risk)":  ("FRED",          "bps"),
    "MOVE (Treasury volatility)":    ("FRED",          "index"),
    "NFCI (financial conditions)":   ("FRED",          "index"),
    "STLFSI4 (financial stress)":    ("FRED",          "index"),
    "USD index (DTWEXBGS)":          ("FRED",          "index"),
    "Japan 10Y (JGB10)":             ("FRED",          "%"),
    "USD/JPY (carry proxy)":         ("Yahoo",         "pct/day"),
    "US10Y–JP10Y spread":            ("FRED",          "bps"),
    "Exchange microstructure":       ("Polygon/FINRA", "n/a"),
    # Reserve plumbing
    "TGA balance":                   ("FRED",          "USD"),
    "Bank reserves (WRESBAL)":       ("FRED",          "USD"),
    "OBFR–EFFR spread":              ("FRED",          "bps"),
    # Credit
    "IG OAS (BAMLC0A0CM)":           ("FRED",          "%"),
    "CP–T-bill spread (TED proxy)":  ("FRED",          "bps"),
    # Yield curve
    "2s10s yield curve":             ("FRED",          "bps"),
    "3m10y yield curve":             ("FRED",          "bps"),
    # Real rates
    "10Y TIPS real yield":           ("FRED",          "%"),
    "10Y breakeven inflation":       ("FRED",          "%"),
    "30Y Mortgage–10Y spread":       ("FRED",          "bps"),
    # Vol / tail
    "VVIX (vol-of-VIX)":             ("Yahoo",         "index"),
    "SKEW (tail risk)":              ("Yahoo",         "index"),
    # VIX term structure / divergence
    "VIX front-end (VIX9D/VIX1D)":  ("Yahoo",         "index"),
    "MOVE/VIX ratio":                ("computed",      "ratio"),
    # Gold / trust
    "Gold vs real yields":           ("Yahoo+FRED",    "USD/%"),
    # EM stress
    "EM FX stress (TRY/BRL)":       ("Yahoo",         "% change"),
    # Liquidity velocity
    "Fed balance sheet WoW delta":   ("FRED",          "USD"),
    "RRP weekly velocity":           ("FRED",          "USD"),
    "TGA weekly velocity":           ("FRED",          "USD"),
    # FRA-OIS proxy
    "FRA-OIS proxy (SOFR90-EFFR)":  ("FRED",          "bps"),
    # Equity internals
    "Equity breadth (RSP/SPY & IWM/SPY)": ("Yahoo",    "ratio"),
    "SPY put/call ratio":            ("Yahoo",         "ratio"),
    # Japan carry / JGB acceleration
    "JGB 10Y velocity (MoM bps)":   ("FRED",          "bps/mo"),
    "Nikkei 225 (carry proxy)":      ("Yahoo",         "% change"),
    "EUR/JPY (broad yen signal)":    ("Yahoo",         "% change"),
    # Premium-data stubs
    "Cross-currency basis":          ("n/a",           "bps"),
    "Dealer gamma (GEX)":            ("n/a",           "n/a"),
    # Phase 1
    "Primary dealer net UST":        ("NYFed",         "USD"),
    # Phase 2
    "SOFR policy slope":             ("FRED",          "bps"),
    "CME FedWatch implied cuts":     ("CME",           "bps"),
    # Phase 3 — COT
    "COT: 10Y Treasury spec net":    ("CFTC",          "contracts"),
    "COT: JPY spec net":             ("CFTC",          "contracts"),
    "COT: S&P 500 spec net":         ("CFTC",          "contracts"),
    "COT: Gold spec net":            ("CFTC",          "contracts"),
    "COT: EUR spec net":             ("CFTC",          "contracts"),
    # Phase 4 — Auctions
    "Auction health: 2Y":            ("Treasury",      "ratio/%"),
    "Auction health: 10Y":           ("Treasury",      "ratio/%"),
    "Auction health: 30Y":           ("Treasury",      "ratio/%"),
    # Phase 5 — Credit cliff
    "BBB OAS (fallen-angel cliff)":  ("FRED",          "%"),
    "CCC/BB OAS ratio":              ("FRED",          "ratio"),
    "C&I loan tightening":           ("FRED",          "%net"),
    # Phase 6 — Stress indices
    "OFR Financial Stress Index":    ("FRED/OFR",      "index"),
    "ANFCI (adj. fin. conditions)":  ("FRED",          "index"),
    # Phase 7 — Labor
    "Initial jobless claims":        ("FRED",          "persons"),
    # Phase 8 — Options flow
    "Vol risk premium (VIX/RV)":     ("Yahoo",         "ratio"),
    "SPX skew slope":                ("Yahoo",         "vol pts"),
    # Phase 9 — CIP
    "CIP deviation (USD/JPY)":       ("Yahoo+FRED",    "bps"),
    # Phase 10 — TGA daily
    "TGA balance (daily)":           ("Treasury",      "USD"),
    # Fix 6 — UST repo fails
    "UST repo fails":                ("NYFed",         "USD"),
    # NY Fed reference rate metrics
    "SOFR daily volume":             ("NYFed",         "B USD"),
    "SOFR–BGCR spread":              ("NYFed",         "bps"),
    "BGCR–TGCR spread":              ("NYFed",         "bps"),
    # Phase 11 — Commodities
    "WTI crude 5d move":             ("Yahoo",         "%"),
    "Copper/Gold ratio":             ("Yahoo",         "ratio"),
    # Phase 12 — Sovereign
    "Euro HY OAS":                   ("FRED",          "%"),
    "EMB–LQD 1M return spread":      ("Yahoo",         "%"),
    # OSINT / Alt Data (Parts B1–B8)
    "Baltic Dry Index (BDI)":        ("FRED",          "index"),
    "Cushing crude inventory":       ("FRED",          "million bbls"),
    "Withheld tax receipts WoW%":    ("Treasury",      "%"),
    "Google Trends stress signal":   ("Google",        "z-score"),
    "CFPB bank complaint surge":     ("CFPB",          "WoW%"),
    "BTC perp funding rate":         ("Binance",       "bps ann."),
    "Zillow rent vs CPI shelter lead": ("Zillow/FRED", "YoY %"),
    "SEC going concern filings (30d)": ("EDGAR",       "count"),
    # Phase A1 — Auction tail
    "Auction tail (2Y/10Y/30Y)":      ("Treasury",    "bps"),
    # Phase A2 — Congressional trading
    "Congressional trading clusters": ("Quiverquant", "count"),
    # Phase A3 — FOMC NLP
    "FOMC tone (hawk/dove NLP)":      ("Fed/VADER",   "score"),
    # Phase A4 — FINRA short volume
    "FINRA short ratio (S&P basket)": ("FINRA",       "%"),
    # Phase A5 — Form 4
    "Form 4 insider clusters":        ("EDGAR",       "count"),
    # Phase B1 — Twitter watch
    "RC/DFV/Burry tweet watch":       ("Nitter/RSS",  "posts/24h"),
    # Phase B2 — EIA grid
    "Power grid demand YoY (EIA)":    ("EIA",         "% YoY"),
    # Phase B3 — Reddit sentiment
    "Reddit fin sentiment (WSB/Stonk)":("Reddit",     "VADER"),
    # Phase B4 — AIS
    "AIS vessel traffic (Malacca/LA)": ("AISstream",  "vessels/30s"),
    # Phase B5 — CPI basket
    "Real-time CPI basket":           ("BLS+EIA",     "% YoY"),
    # Phase C1 — Underwear index
    "Men's Underwear Index (HBI)":    ("EDGAR/DB",    "% YoY"),
    # Phase C2 — Steam
    "Steam concurrent players":       ("Steam API",   "M players"),
    # Phase C3 — Bee colony
    "Bee colony loss (USDA NASS)":    ("USDA NASS",   "colonies"),
    # Phase D — OSINT expansion
    "KCFSI (Kansas City FSI)":        ("FRED",        "index"),
    "FDIC bank failures (90d)":       ("FDIC",        "count"),
    "CNN Fear & Greed":               ("CNN",         "0-100"),
    "Crypto Fear & Greed":            ("alt.me",      "0-100"),
    "DeFiLlama TVL WoW%":            ("DeFiLlama",   "%"),
    "BTC mempool fee rate":           ("mempool.space","sat/vB"),
    "StockTwits GME bullish%":        ("StockTwits",  "%"),
    "Wiki stress article views WoW%": ("Wikimedia",   "%"),
    "Wiki GME views WoW%":            ("Wikimedia",   "%"),
    "TSA throughput WoW%":            ("TSA",         "%"),
    "GitHub GME commits (30d)":       ("GitHub",      "count"),
    # Phase 3A-C — new analyst-grade metrics
    "Cuts priced in (3M)":            ("FRED",        "# cuts"),
    "Bank stress proxy (XLF IV/RV)":  ("Yahoo+FRED",  "ratio/%"),
    "Earnings revision breadth":      ("Yahoo",       "fraction"),
    # Kali-2A — RSS news sentiment
    "Financial news sentiment (RSS)":        ("RSS/NLP",  "compound"),
    # Kali-2C — EDGAR entity surge
    "EDGAR going-concern entity surge":      ("EDGAR",    "entities"),
    # GME FTD — SEC semi-monthly fails-to-deliver
    "GME FTD daily":                         ("SEC",      "shares"),
}

# ---------- Run lock ----------
_LOCK_PATH = Path(os.path.dirname(os.path.abspath(__file__))) / ".run.lock"

def _acquire_lock() -> bool:
    if _LOCK_PATH.exists():
        age = dt.datetime.now() - dt.datetime.fromtimestamp(_LOCK_PATH.stat().st_mtime)
        if age.total_seconds() < 3600:
            print(f"[WARN] Another run appears active (lock age {age.seconds}s). Aborting.")
            return False
        _LOCK_PATH.unlink(missing_ok=True)
    _LOCK_PATH.write_text(str(os.getpid()))
    return True

def _release_lock() -> None:
    _LOCK_PATH.unlink(missing_ok=True)

# ---------- Main ----------
def _run() -> None:
    _t0 = dt.datetime.now(dt.timezone.utc)
    rows = []

    # RRP
    rrp     = get_rrp_total_and_counterparties()
    rrp_sig = score_rrp(rrp["rrp_total"], rrp["rrp_counterparties"])
    rows.append(["RRP total & counterparties", rrp_sig.level, rrp_sig.detail])

    # SOFR–EFFR
    spread   = get_sofr_effr_spread_bps()
    sofr_sig = score_sofr_effr(spread)
    rows.append(["SOFR – EFFR spread", sofr_sig.level, sofr_sig.detail])

    # SRF
    srf     = get_srf_usage_total()
    srf_sig = score_srf(srf)
    rows.append(["Standing Repo Facility usage", srf_sig.level, srf_sig.detail])

    # VIX curve
    vixc    = get_vix_futures_m1_m2()
    vix_sig = score_vix_curve(vixc["m1"], vixc["m2"], fallback=bool(vixc["fallback"]))
    rows.append(["VIX curve (M1 vs M2)", vix_sig.level, vix_sig.detail])

    # Fed securities lending (with real MA30)
    sec_lend_val  = get_fed_securities_lending()
    sec_lend_ma30 = get_fed_securities_lending_ma30()
    sec_lend_sig  = score_fed_sec_lending(sec_lend_val, sec_lend_ma30)
    rows.append(["Fed securities lending", sec_lend_sig.level, sec_lend_sig.detail])

    # Primary dealer net UST position
    pd_net = get_primary_dealer_net_ust()
    if pd_net is None:
        rows.append(["Primary dealer net UST", "N/A", "NY Fed PD stats unavailable"])
    else:
        sig = score_primary_dealer_net(pd_net)
        rows.append(["Primary dealer net UST", sig.level, sig.detail])

    # HY OAS
    hy     = get_hy_oas()
    hy_sig = score_hy_oas(hy)
    rows.append(["HY OAS", hy_sig.level, hy_sig.detail])

    # Intraday TLT / UST10y
    intr     = get_intraday_moves_tlt_tnx()
    intr_sig = score_intraday_rates_moves(intr["tlt_pct"], intr["tnx_bps"])
    rows.append(["TLT & UST10y intraday", intr_sig.level, intr_sig.detail])

    # Microstructure
    micro     = get_microstructure_flags()
    micro_sig = score_microstructure(micro)
    rows.append(["Exchange microstructure", micro_sig.level, micro_sig.detail])

    # FRED macro stress indicators
    move      = get_move_index()
    nfci      = get_nfci()
    stlfsi    = get_stlfsi()
    baa10y    = get_baa10y_spread()
    usd_index = get_usd_index()

    sig = score_move(move)
    rows.append(["MOVE (Treasury volatility)", sig.level, sig.detail])

    sig = score_nfci(nfci)
    rows.append(["NFCI (financial conditions)", sig.level, sig.detail])

    sig = score_stlfsi(stlfsi)
    rows.append(["STLFSI4 (financial stress)", sig.level, sig.detail])

    sig = score_baa10y(baa10y)
    rows.append(["Baa–10Y spread (credit risk)", sig.level, sig.detail])

    sig = score_usd_index(usd_index)
    rows.append(["USD index (DTWEXBGS)", sig.level, sig.detail])

    # Japan / carry trade
    jp10y = get_jp10y()
    sig = score_jp10y(jp10y)
    rows.append(["Japan 10Y (JGB10)", sig.level, sig.detail])

    usdjpy_spot = get_usdjpy()
    usdjpy_pct  = get_usdjpy_daily_pct()
    sig = score_usdjpy(usdjpy_pct, usdjpy_spot)
    rows.append(["USD/JPY (carry proxy)", sig.level, sig.detail])

    us_jp_spread = get_us10y_jp10y_spread_bps()
    sig = score_us_jp_spread(us_jp_spread)
    rows.append(["US10Y–JP10Y spread", sig.level, sig.detail])

    # --- Reserve plumbing ---
    sig = score_tga(get_tga_balance())
    rows.append(["TGA balance", sig.level, sig.detail])

    sig = score_bank_reserves(get_bank_reserves())
    rows.append(["Bank reserves (WRESBAL)", sig.level, sig.detail])

    sig = score_obfr_effr(get_obfr_effr_spread_bps())
    rows.append(["OBFR–EFFR spread", sig.level, sig.detail])

    # --- Credit ---
    sig = score_ig_oas(get_ig_oas())
    rows.append(["IG OAS (BAMLC0A0CM)", sig.level, sig.detail])

    sig = score_cp_ted(get_cp_ted_spread_bps())
    rows.append(["CP–T-bill spread (TED proxy)", sig.level, sig.detail])

    # --- Yield curve ---
    sig = score_yield_curve(get_2s10s_bps(), "2s10s")
    rows.append(["2s10s yield curve", sig.level, sig.detail])

    sig = score_yield_curve(get_3m10y_bps(), "3m10y")
    rows.append(["3m10y yield curve", sig.level, sig.detail])

    # --- Real rates / inflation ---
    sig = score_real_yield(get_10y_real_yield())
    rows.append(["10Y TIPS real yield", sig.level, sig.detail])

    sig = score_breakeven(get_10y_breakeven())
    rows.append(["10Y breakeven inflation", sig.level, sig.detail])

    sig = score_mortgage_spread(get_mortgage_10y_spread_bps())
    rows.append(["30Y Mortgage–10Y spread", sig.level, sig.detail])

    # --- Vol / tail risk ---
    sig = score_vvix(get_vvix())
    rows.append(["VVIX (vol-of-VIX)", sig.level, sig.detail])

    sig = score_skew(get_skew())
    rows.append(["SKEW (tail risk)", sig.level, sig.detail])

    # --- VIX front-end term structure ---
    vfe = get_vix_front_end()
    sig = score_vix_front_end(vfe["vix9d"], vfe["vix_spot"], vfe["vix1d"])
    rows.append(["VIX front-end (VIX9D/VIX1D)", sig.level, sig.detail])

    # --- MOVE/VIX divergence (bond vol vs equity vol) ---
    sig = score_move_vix_ratio(move, vfe["vix_spot"] or vixc.get("m1"))
    rows.append(["MOVE/VIX ratio", sig.level, sig.detail])

    # --- Gold vs real yields ---
    gold         = get_gold()
    real_yield_g = get_10y_real_yield()
    sig = score_gold(gold["price"], real_yield_g, gold["pct_chg"])
    rows.append(["Gold vs real yields", sig.level, sig.detail])

    # --- EM FX stress ---
    em_fx = get_em_fx_daily_pct()
    sig = score_em_fx_stress(em_fx["usdtry"], em_fx["usdbrl"])
    rows.append(["EM FX stress (TRY/BRL)", sig.level, sig.detail])

    # --- Liquidity velocity (WoW deltas) ---
    sig = score_fed_bs_delta(get_fed_bs_wow_delta())
    rows.append(["Fed balance sheet WoW delta", sig.level, sig.detail])

    sig = score_rrp_wow(get_rrp_wow_delta())
    rows.append(["RRP weekly velocity", sig.level, sig.detail])

    sig = score_tga_wow(get_tga_wow_delta())
    rows.append(["TGA weekly velocity", sig.level, sig.detail])

    # --- FRA-OIS proxy ---
    sig = score_sofr90_ois_proxy(get_sofr90_effr_spread_bps())
    rows.append(["FRA-OIS proxy (SOFR90-EFFR)", sig.level, sig.detail])

    # --- Equity breadth ---
    breadth = get_equity_breadth()
    sig = score_equity_breadth(
        breadth["rsp_spy_ratio"], breadth["rsp_spy_1m_pct"], breadth["iwm_spy_1m_pct"],
    )
    rows.append(["Equity breadth (RSP/SPY & IWM/SPY)", sig.level, sig.detail])

    # --- SPY put/call ratio ---
    sig = score_spy_pcr(get_spy_pcr())
    rows.append(["SPY put/call ratio", sig.level, sig.detail])

    # --- Japan carry cluster ---
    sig = score_jgb_velocity(get_jgb_10y_mom_bps())
    rows.append(["JGB 10Y velocity (MoM bps)", sig.level, sig.detail])

    sig = score_nikkei(get_nikkei_daily_pct())
    rows.append(["Nikkei 225 (carry proxy)", sig.level, sig.detail])

    sig = score_eurjpy_carry(get_eurjpy_daily_pct())
    rows.append(["EUR/JPY (broad yen signal)", sig.level, sig.detail])

    # --- Premium-data stubs ---
    rows.append(["Cross-currency basis", "N/A",
                 "USD/JPY 3M & EUR/USD basis swaps — requires Bloomberg/Refinitiv"])
    rows.append(["Dealer gamma (GEX)", "N/A",
                 "SPX dealer gamma exposure — requires SpotGamma/Tier1Alpha/options analytics"])

    # === NEW PHASES ===

    # Phase 10: TGA daily (fiscaldata.treasury.gov — lower lag than FRED)
    tga_daily = get_tga_daily()
    sig = score_tga_daily(tga_daily)
    rows.append(["TGA balance (daily)", sig.level, sig.detail])

    # Phase 2: Implied policy path
    sig = score_sofr_slope(get_sofr_policy_slope_bps())
    rows.append(["SOFR policy slope", sig.level, sig.detail])

    fw = get_cme_fedwatch_net_cuts()
    sig = score_fedwatch(fw)
    rows.append(["CME FedWatch implied cuts", sig.level, sig.detail])

    # Phase 3: CFTC COT positioning
    cot = get_cot_positioning()
    cot_labels = {
        "10Y_Treas": "COT: 10Y Treasury spec net",
        "JPY":       "COT: JPY spec net",
        "SP500":     "COT: S&P 500 spec net",
        "Gold":      "COT: Gold spec net",
        "EUR":       "COT: EUR spec net",
    }
    for cot_key, metric_name in cot_labels.items():
        d = cot.get(cot_key, {"net": None, "zscore": None})
        sig = score_cot(cot_key, d["net"], d["zscore"])
        rows.append([metric_name, sig.level, sig.detail])

    # Phase 4: Treasury auction health
    auctions = get_treasury_auction_health()
    for tenor in ["2Y", "10Y", "30Y"]:
        a = auctions.get(tenor, {})
        sig = score_auction(tenor, a.get("btc"), a.get("indirect_pct"))
        rows.append([f"Auction health: {tenor}", sig.level, sig.detail])

    # Phase 5: Credit cliff
    cliff = get_credit_cliff_metrics()
    cliff_sigs = score_credit_cliff(cliff)
    cliff_names = [
        "BBB OAS (fallen-angel cliff)",
        "CCC/BB OAS ratio",
        "C&I loan tightening",
    ]
    for name, s in zip(cliff_names, cliff_sigs):
        rows.append([name, s.level, s.detail])

    # Phase 6: Additional stress indices
    sig = score_ofr_fsi(get_ofr_fsi())
    rows.append(["OFR Financial Stress Index", sig.level, sig.detail])

    sig = score_anfci(get_anfci())
    rows.append(["ANFCI (adj. fin. conditions)", sig.level, sig.detail])

    # Phase 7: Labor
    claims = get_initial_claims()
    sig = score_initial_claims(claims["icsa"], claims["ic4wma"])
    rows.append(["Initial jobless claims", sig.level, sig.detail])

    # Phase 8: Options flow upgrade
    sig = score_vol_risk_premium(get_vol_risk_premium())
    rows.append(["Vol risk premium (VIX/RV)", sig.level, sig.detail])

    sig = score_skew_slope(get_skew_slope())
    rows.append(["SPX skew slope", sig.level, sig.detail])

    # Phase 9: CIP proxy
    sig = score_cip_proxy(get_cip_proxy_bps())
    rows.append(["CIP deviation (USD/JPY)", sig.level, sig.detail])

    # Phase 11: Commodities
    sig = score_wti(get_wti_weekly_pct())
    rows.append(["WTI crude 5d move", sig.level, sig.detail])

    cu_ratio = get_copper_gold_ratio()
    cu_1m    = get_copper_gold_1m_pct()
    sig = score_copper_gold(cu_ratio, cu_1m)
    rows.append(["Copper/Gold ratio", sig.level, sig.detail])

    # Phase 12: Sovereign stress
    sig = score_euro_hy(get_euro_hy_oas())
    rows.append(["Euro HY OAS", sig.level, sig.detail])

    sig = score_emb_lqd(get_emb_lqd_spread())
    rows.append(["EMB–LQD 1M return spread", sig.level, sig.detail])

    # Phase 13: FINRA ATS dark pool (data published weekly, ~1-week lag)
    rows.append(["FINRA ATS dark pool share", "N/A",
                 "otctransparency.finra.org — weekly file, implement parse in next iteration"])

    # Fix 6: UST repo fails (NY Fed)
    sig = score_ust_repo_fails(get_ust_repo_fails())
    rows.append(["UST repo fails", sig.level, sig.detail])

    # NY Fed reference rates: SOFR volume + spread metrics
    sofr_vol = get_sofr_volume_b()
    sig = score_sofr_volume(sofr_vol)
    rows.append(["SOFR daily volume", sig.level, sig.detail])

    gcr = get_sofr_bgcr_tgcr()
    sig = score_sofr_bgcr_spread(gcr["sofr"], gcr["bgcr"])
    rows.append(["SOFR–BGCR spread", sig.level, sig.detail])

    sig = score_bgcr_tgcr_spread(gcr["bgcr"], gcr["tgcr"])
    rows.append(["BGCR–TGCR spread", sig.level, sig.detail])

    # === OSINT / ALT DATA (Parts B1–B8) ===

    # B1: Baltic Dry Index
    bdi_val    = get_bdi()
    bdi_1m     = get_bdi_1m_pct()
    sig = score_bdi(bdi_val, bdi_1m)
    rows.append(["Baltic Dry Index (BDI)", sig.level, sig.detail])

    # B2: Cushing crude inventory
    cushing_mb    = get_cushing_inventory_mb()
    cushing_delta = get_cushing_wow_delta()
    sig = score_cushing(cushing_mb, cushing_delta)
    rows.append(["Cushing crude inventory", sig.level, sig.detail])

    # B3: DTS withholding taxes
    sig = score_withholding(get_withholding_tax_wow_pct())
    rows.append(["Withheld tax receipts WoW%", sig.level, sig.detail])

    # B4: Google Trends (cached; slow on first run)
    gt_scores = get_google_trends()
    sig = score_google_trends(gt_scores)
    rows.append(["Google Trends stress signal", sig.level, sig.detail])

    # B5: CFPB bank complaints
    sig = score_cfpb(get_cfpb_wow_pct())
    rows.append(["CFPB bank complaint surge", sig.level, sig.detail])

    # B6: BTC perp funding
    sig = score_btc_funding(get_btc_funding_rate_ann_bps())
    rows.append(["BTC perp funding rate", sig.level, sig.detail])

    # B7: Zillow ZORI rent lead
    zori_yoy = get_zillow_rent_yoy()
    cpi_yoy  = get_cpi_shelter_yoy()
    sig = score_zillow_lead(zori_yoy, cpi_yoy)
    rows.append(["Zillow rent vs CPI shelter lead", sig.level, sig.detail])

    # B8: EDGAR going concern count
    gc_data = get_edgar_going_concern()
    sig = score_edgar_going_concern(gc_data)
    rows.append(["SEC going concern filings (30d)", sig.level, sig.detail])

    # === Phase A1: Treasury auction tail ===
    sig = score_auction_tail(get_auction_tail_bps())
    rows.append(["Auction tail (2Y/10Y/30Y)", sig.level, sig.detail])

    # === Phase A2: Congressional trading ===
    sig = score_congressional_trading(get_congressional_trading_clusters())
    rows.append(["Congressional trading clusters", sig.level, sig.detail])

    # === Phase A3: FOMC tone NLP ===
    sig = score_fomc_tone(get_fomc_nlp_score())
    rows.append(["FOMC tone (hawk/dove NLP)", sig.level, sig.detail])

    # === Phase A4: FINRA short volume ===
    sig = score_finra_short_ratio(get_finra_short_ratio())
    rows.append(["FINRA short ratio (S&P basket)", sig.level, sig.detail])

    # === Phase A5: Form 4 insider clusters ===
    sig = score_insider_clusters(get_insider_cluster_count())
    rows.append(["Form 4 insider clusters", sig.level, sig.detail])

    # === Phase B1: Twitter/X watch ===
    sig = score_twitter_watch(get_twitter_watch_posts())
    rows.append(["RC/DFV/Burry tweet watch", sig.level, sig.detail])

    # === Phase B2: EIA grid demand ===
    sig = score_grid_demand(get_eia_grid_demand())
    rows.append(["Power grid demand YoY (EIA)", sig.level, sig.detail])

    # === Phase B3: Reddit sentiment ===
    sig = score_reddit_sentiment(get_reddit_sentiment())
    rows.append(["Reddit fin sentiment (WSB/Stonk)", sig.level, sig.detail])

    # === Phase B4: AIS vessel traffic ===
    sig = score_ais_traffic(get_ais_vessel_count())
    rows.append(["AIS vessel traffic (Malacca/LA)", sig.level, sig.detail])

    # === Phase B5: CPI basket proxy ===
    sig = score_cpi_basket(get_cpi_basket_yoy())
    rows.append(["Real-time CPI basket", sig.level, sig.detail])

    # === Phase C1: Men's Underwear Index ===
    sig = score_underwear_index(get_underwear_index())
    rows.append(["Men's Underwear Index (HBI)", sig.level, sig.detail])

    # === Phase C2: Steam players ===
    sig = score_steam_players(get_steam_players())
    rows.append(["Steam concurrent players", sig.level, sig.detail])

    # === Phase C3: Bee colony loss ===
    sig = score_bee_colony(get_bee_colony_loss())
    rows.append(["Bee colony loss (USDA NASS)", sig.level, sig.detail])

    # === Phase D: OSINT expansion ===
    sig = score_kcfsi(get_kcfsi())
    rows.append(["KCFSI (Kansas City FSI)", sig.level, sig.detail])

    sig = score_fdic_failures(get_fdic_failures_90d())
    rows.append(["FDIC bank failures (90d)", sig.level, sig.detail])

    sig = score_cnn_fear_greed(get_cnn_fear_greed())
    rows.append(["CNN Fear & Greed", sig.level, sig.detail])

    sig = score_crypto_fear_greed(get_crypto_fear_greed())
    rows.append(["Crypto Fear & Greed", sig.level, sig.detail])

    sig = score_defi_tvl(get_defi_tvl_wow_pct())
    rows.append(["DeFiLlama TVL WoW%", sig.level, sig.detail])

    sig = score_mempool_fees(get_mempool_fee_rate())
    rows.append(["BTC mempool fee rate", sig.level, sig.detail])

    sig = score_stocktwits_gme(get_stocktwits_gme_sentiment())
    rows.append(["StockTwits GME bullish%", sig.level, sig.detail])

    sig = score_wiki_stress_views(get_wiki_stress_views_wow())
    rows.append(["Wiki stress article views WoW%", sig.level, sig.detail])

    sig = score_wiki_gme_views(get_wiki_gme_views_wow())
    rows.append(["Wiki GME views WoW%", sig.level, sig.detail])

    sig = score_tsa_throughput(get_tsa_throughput_wow_pct())
    rows.append(["TSA throughput WoW%", sig.level, sig.detail])

    sig = score_github_gme(get_github_gme_commits())
    rows.append(["GitHub GME commits (30d)", sig.level, sig.detail])

    sig = score_gme_ftd(get_gme_ftd())
    rows.append(["GME FTD daily", sig.level, sig.detail])

    # === Phase 3A: Cuts priced in ===
    sig = score_cuts_priced_in(get_cuts_priced_in())
    rows.append(["Cuts priced in (3M)", sig.level, sig.detail])

    # === Phase 3B: Bank stress proxy ===
    sig = score_bank_stress_proxy(get_bank_stress_proxy())
    rows.append(["Bank stress proxy (XLF IV/RV)", sig.level, sig.detail])

    # === Phase 3C: Earnings revision breadth ===
    sig = score_revision_breadth(get_earnings_revision_breadth())
    rows.append(["Earnings revision breadth", sig.level, sig.detail])

    # === Kali-2A: Financial news RSS sentiment ===
    sig = score_financial_news_sentiment(get_financial_news_sentiment())
    rows.append(["Financial news sentiment (RSS)", sig.level, sig.detail])

    # === Kali-2C: EDGAR auditor/entity surge ===
    sig = score_edgar_auditor_surge(get_edgar_auditor_surge())
    rows.append(["EDGAR going-concern entity surge", sig.level, sig.detail])

    # ---------- Assemble DataFrame ----------
    df = pd.DataFrame(rows, columns=["Metric", "Signal", "Details"])

    csv_path = os.path.join(DATA_DIR, f"{DATESTAMP}_market_snapshot.csv")
    df.to_csv(csv_path, index=False)

    # ---------- Persist to DB ----------
    db_init()
    con = db_connect()
    try:
        run_id = db_get_or_create_run(con, _today())
        for _, r in df.iterrows():
            src, unit = METRIC_META.get(r["Metric"], (None, None))
            db_save_observation(
                con, run_id, r["Metric"], r["Signal"], r["Details"],
                source=src, unit=unit,
            )
        db_finalize(con, run_id)
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()

    # ---------- Markdown report ----------
    level_order  = {"RED": 3, "AMBER": 2, "GREEN": 1, "N/A": 0}
    level_emoji  = {"RED": "🔴", "AMBER": "🟠", "GREEN": "🟢", "N/A": "⚪"}
    df_sorted    = df.sort_values(by="Signal", key=lambda s: s.map(level_order), ascending=False)

    md = [f"# Market Dashboard — {_today().isoformat()}", ""]
    for _, r in df_sorted.iterrows():
        emoji = level_emoji.get(r["Signal"], "⚪")
        md.append(f"- {emoji} **{r['Metric']}** — {r['Details']}")

    reds   = df[df["Signal"] == "RED"].shape[0]
    ambers = df[df["Signal"] == "AMBER"].shape[0]
    greens = df[df["Signal"] == "GREEN"].shape[0]
    md.append("")
    md.append(f"**Summary:** RED={reds}, AMBER={ambers}, GREEN={greens}")

    md_path = os.path.join(REPORT_DIR, f"{DATESTAMP}_market_report.md")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(md))

    print(f"Saved: {csv_path}")
    print(f"Saved: {md_path}")
    print()
    print("\n".join(md))

    # ---------- Structured run log + heartbeat ----------
    import json
    _t1       = dt.datetime.now(dt.timezone.utc)
    _duration = (_t1 - _t0).total_seconds()
    _run_meta = {
        "run_date":       _today().isoformat(),
        "run_id":         run_id,
        "metrics_total":  int(reds + ambers + greens + df[df["Signal"] == "N/A"].shape[0]),
        "metrics_red":    int(reds),
        "metrics_amber":  int(ambers),
        "metrics_green":  int(greens),
        "metrics_na":     int(df[df["Signal"] == "N/A"].shape[0]),
        "completed_at":   _t1.isoformat(),
        "duration_s":     round(_duration, 1),
    }
    _logs_dir = os.path.join(ROOT, "logs")
    os.makedirs(_logs_dir, exist_ok=True)
    _log_path = os.path.join(_logs_dir, f"{DATESTAMP}_run.json")
    with open(_log_path, "w", encoding="utf-8") as _f:
        json.dump(_run_meta, _f, indent=2)
    _heartbeat = os.path.join(ROOT, ".last_run.json")
    with open(_heartbeat, "w", encoding="utf-8") as _f:
        json.dump(_run_meta, _f, indent=2)
    print(f"Run log: {_log_path} ({_duration:.1f}s)")

def main() -> None:
    if not _acquire_lock():
        sys.exit(1)
    try:
        _run()
    finally:
        _release_lock()

if __name__ == "__main__":
    main()
