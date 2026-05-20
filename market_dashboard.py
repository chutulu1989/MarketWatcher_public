#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
market_dashboard -- thin orchestrator.

Data fetching:  fetchers/ package  (dispatched via _mw_fetch.parallel_fetch)
Scoring:        scorers.py
DB / utilities: db.py
Metadata:       _mw_meta.py  (METRIC_META, fetch plan, cadence)
Fetch infra:    _mw_fetch.py (lock, parallel_fetch)
"""
from __future__ import annotations
import os, sys, datetime as dt
import pandas as pd
sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]


import thresholds as _config
from alerts import dispatch_alerts
from db import (
    DB_PATH, Signal, max_level, _today,
    db_integrity_check,
    bps, fmt_usd, last_value, last_two_values,
    recent_days, _safe_float, _z_score,
    db_connect, db_init, db_get_or_create_run, db_get_metric_id,
    extract_first_number,
    db_save_metric_value, db_finalize,
    _log_fetch_error, _log_fetch_ok,
    db_upsert_outcome, MetricValue,
)
import fetchers                            # module ref — _stale_metrics access
from fetchers._config import ROOT, DATA_DIR, REPORT_DIR
# Impure scorers live in fetchers (they hold mutable state / caches)
from fetchers import (
    score_cushing,
    score_google_trends,
    score_edgar_auditor_surge,
    score_financial_news_sentiment,
)
from scorers import (                       # all pure score_* functions
    score_sofr_volume, score_sofr_bgcr_spread, score_bgcr_tgcr_spread,
    score_ust_repo_fails, score_otr_oftr_spread,
    score_rrp, score_move, score_nfci, score_stlfsi,
    score_baa10y, score_usd_index, score_sofr_effr, score_srf,
    score_vix_curve, score_fed_sec_lending, score_hy_oas,
    score_intraday_rates_moves, score_microstructure, score_usdjpy,
    score_jp10y, score_us_jp_spread, score_tga, score_bank_reserves,
    score_obfr_effr, score_ig_oas, score_cp_ted, score_yield_curve,
    score_real_yield, score_breakeven, score_mortgage_spread, score_vvix,
    score_skew, score_vix_front_end, score_move_vix_ratio, score_gold,
    score_em_fx_stress, score_fed_bs_delta, score_rrp_wow, score_tga_wow,
    score_sofr90_ois_proxy, score_equity_breadth, score_jgb_velocity,
    score_nikkei, score_eurjpy_carry, score_spy_pcr,
    score_primary_dealer_net, score_tga_daily, score_rate_expectations,
    score_cot, score_auction, score_credit_cliff,
    score_ofr_fsi, score_anfci, score_initial_claims,
    score_vol_risk_premium, score_skew_slope, score_cip_proxy,
    score_wti, score_copper_gold, score_euro_hy, score_emb_lqd,
    score_bdi, score_withholding, score_cfpb, score_btc_funding,
    score_zillow_lead, score_edgar_going_concern, score_auction_tail,
    score_congressional_trading, score_finra_short_ratio,
    score_finra_ats_dark_pool, score_insider_clusters, score_grid_demand,
    score_kcfsi, score_fdic_failures, score_tsa_throughput,
    score_cuts_priced_in, score_bank_stress_proxy, score_revision_breadth,
    score_underwear_index, score_bee_colony,
    score_joint_conditions,
)
from _mw_meta import METRIC_META           # source/unit registry
from _mw_fetch import parallel_fetch, _acquire_lock, _release_lock
from dashboard._compute import compute_weighted_score

# METRIC_META    → _mw_meta.py (imported above)
# Lock + fetch   → _mw_fetch.py (imported above)




# ---------- Main ----------
def _run() -> dict:
    _t0 = dt.datetime.now(dt.timezone.utc)
    datestamp = _today().strftime("%Y%m%d")
    rows: list = []

    F, _stale_from_cadence = parallel_fetch()

    # Set regime before scoring so _t_reg() picks the right thresholds.
    # high_rate when 3m10y is negative (inverted curve = tight-policy environment).
    _config.set_regime(F.get("s3m10y"))

    # ── helpers for safe dict access ──────────────────────────────────────────
    def _d(key: str, default: dict | None = None) -> dict:
        v = F.get(key)
        return v if isinstance(v, dict) else (default or {})

    def _v(key: str):
        return F.get(key)

    # ── scoring (sequential) ──────────────────────────────────────────────────

    rrp = _d("rrp")
    sig = score_rrp(rrp.get("rrp_total"), rrp.get("rrp_counterparties"))
    rows.append(["RRP total & counterparties", sig.level, sig.detail])

    sig = score_sofr_effr(_v("sofr_effr"))
    rows.append(["SOFR – EFFR spread", sig.level, sig.detail])

    sig = score_srf(_v("srf"))
    rows.append(["Standing Repo Facility usage", sig.level, sig.detail])

    vixc = _d("vix_futures")
    sig  = score_vix_curve(vixc.get("m1"), vixc.get("m2"), fallback=bool(vixc.get("fallback")))
    rows.append(["VIX curve (M1 vs M2)", sig.level, sig.detail])

    sig = score_fed_sec_lending(_v("sec_lend"), _v("sec_lend_ma"))
    rows.append(["Fed securities lending", sig.level, sig.detail])

    pd_net = _v("pd_net")
    if pd_net is None:
        rows.append(["Primary dealer net UST", "N/A", "NY Fed PD stats unavailable"])
    else:
        sig = score_primary_dealer_net(pd_net)
        rows.append(["Primary dealer net UST", sig.level, sig.detail])

    sig = score_hy_oas(_v("hy_oas"))
    rows.append(["HY OAS", sig.level, sig.detail])

    intr = _d("intraday")
    sig  = score_intraday_rates_moves(intr.get("tlt_pct"), intr.get("tnx_bps"))
    rows.append(["TLT & UST10y intraday", sig.level, sig.detail])

    sig = score_microstructure(_d("micro"))
    rows.append(["Exchange microstructure", sig.level, sig.detail])

    move = _v("move")
    sig  = score_move(move)
    rows.append(["MOVE (Treasury volatility)", sig.level, sig.detail])

    sig = score_nfci(_v("nfci"))
    rows.append(["NFCI (financial conditions)", sig.level, sig.detail])

    sig = score_stlfsi(_v("stlfsi"))
    rows.append(["STLFSI4 (financial stress)", sig.level, sig.detail])

    sig = score_baa10y(_v("baa10y"))
    rows.append(["Baa–10Y spread (credit risk)", sig.level, sig.detail])

    sig = score_usd_index(_v("usd_index"))
    rows.append(["USD index (DTWEXBGS)", sig.level, sig.detail])

    sig = score_jp10y(_v("jp10y"))
    rows.append(["Japan 10Y (JGB10)", sig.level, sig.detail])

    sig = score_usdjpy(_v("usdjpy_pct"), _v("usdjpy_spot"))
    rows.append(["USD/JPY (carry proxy)", sig.level, sig.detail])

    sig = score_us_jp_spread(_v("us_jp_spread"))
    rows.append(["US10Y–JP10Y spread", sig.level, sig.detail])

    sig = score_tga(_v("tga"))
    rows.append(["TGA balance", sig.level, sig.detail])

    sig = score_bank_reserves(_v("reserves"))
    rows.append(["Bank reserves (WRESBAL)", sig.level, sig.detail])

    sig = score_obfr_effr(_v("obfr_effr"))
    rows.append(["OBFR–EFFR spread", sig.level, sig.detail])

    sig = score_ig_oas(_v("ig_oas"))
    rows.append(["IG OAS (BAMLC0A0CM)", sig.level, sig.detail])

    sig = score_cp_ted(_v("cp_ted"))
    rows.append(["CP–T-bill spread (TED proxy)", sig.level, sig.detail])

    sig = score_yield_curve(_v("s2s10s"), "2s10s")
    rows.append(["2s10s yield curve", sig.level, sig.detail])

    sig = score_yield_curve(_v("s3m10y"), "3m10y")
    rows.append(["3m10y yield curve", sig.level, sig.detail])

    real_yield = _v("real_yield")
    sig = score_real_yield(real_yield)
    rows.append(["10Y TIPS real yield", sig.level, sig.detail])

    sig = score_breakeven(_v("breakeven"))
    rows.append(["10Y breakeven inflation", sig.level, sig.detail])

    sig = score_mortgage_spread(_v("mort_spread"))
    rows.append(["30Y Mortgage–10Y spread", sig.level, sig.detail])

    sig = score_vvix(_v("vvix"))
    rows.append(["VVIX (vol-of-VIX)", sig.level, sig.detail])

    sig = score_skew(_v("skew"))
    rows.append(["SKEW (tail risk)", sig.level, sig.detail])

    vfe = _d("vix_fe")
    sig = score_vix_front_end(vfe.get("vix9d"), vfe.get("vix_spot"), vfe.get("vix1d"))
    rows.append(["VIX front-end (VIX9D/VIX1D)", sig.level, sig.detail])

    sig = score_move_vix_ratio(move, vfe.get("vix_spot") or vixc.get("m1"))
    rows.append(["MOVE/VIX ratio", sig.level, sig.detail])

    gold = _d("gold")
    sig  = score_gold(gold.get("price"), real_yield, gold.get("pct_chg"))
    rows.append(["Gold vs real yields", sig.level, sig.detail])

    em_fx = _d("em_fx")
    sig   = score_em_fx_stress(em_fx.get("usdtry"), em_fx.get("usdbrl"))
    rows.append(["EM FX stress (TRY/BRL)", sig.level, sig.detail])

    sig = score_fed_bs_delta(_v("fed_bs"))
    rows.append(["Fed balance sheet WoW delta", sig.level, sig.detail])

    sig = score_rrp_wow(_v("rrp_wow"))
    rows.append(["RRP weekly velocity", sig.level, sig.detail])

    sig = score_tga_wow(_v("tga_wow"))
    rows.append(["TGA weekly velocity", sig.level, sig.detail])

    sig = score_sofr90_ois_proxy(_v("sofr90"))
    rows.append(["FRA-OIS proxy (SOFR90-EFFR)", sig.level, sig.detail])

    breadth = _d("breadth")
    sig = score_equity_breadth(
        breadth.get("rsp_spy_ratio"), breadth.get("rsp_spy_1m_pct"), breadth.get("iwm_spy_1m_pct"),
    )
    rows.append(["Equity breadth (RSP/SPY & IWM/SPY)", sig.level, sig.detail])

    sig = score_spy_pcr(_v("spy_pcr"))
    rows.append(["SPY put/call ratio", sig.level, sig.detail])

    sig = score_jgb_velocity(_v("jgb_vel"))
    rows.append(["JGB 10Y velocity (MoM bps)", sig.level, sig.detail])

    sig = score_nikkei(_v("nikkei"))
    rows.append(["Nikkei 225 (carry proxy)", sig.level, sig.detail])

    sig = score_eurjpy_carry(_v("eurjpy"))
    rows.append(["EUR/JPY (broad yen signal)", sig.level, sig.detail])

    rows.append(["Cross-currency basis", "N/A",
                 "USD/JPY 3M & EUR/USD basis swaps — requires Bloomberg/Refinitiv"])

    sig = score_tga_daily(_v("tga_daily"))
    rows.append(["TGA balance (daily)", sig.level, sig.detail])

    sig = score_rate_expectations(_v("sofr_slope"), _v("fedwatch"))
    rows.append(["Rate expectations (SOFR/FedWatch)", sig.level, sig.detail])

    cot = _d("cot")
    cot_labels = {
        "10Y_Treas": "COT: 10Y Treasury spec net",
        "JPY":       "COT: JPY spec net",
        "SP500":     "COT: S&P 500 spec net",
        "Gold":      "COT: Gold spec net",
        "EUR":       "COT: EUR spec net",
    }
    for cot_key, metric_name in cot_labels.items():
        d = cot.get(cot_key) or {"net": None, "zscore": None}
        sig = score_cot(cot_key, d.get("net"), d.get("zscore"))
        rows.append([metric_name, sig.level, sig.detail])

    auctions = _d("auctions")
    for tenor in ["2Y", "10Y", "30Y"]:
        a = auctions.get(tenor) or {}
        sig = score_auction(tenor, a.get("btc"), a.get("indirect_pct"))
        rows.append([f"Auction health: {tenor}", sig.level, sig.detail])

    cliff      = _d("cliff")
    cliff_sigs = score_credit_cliff(cliff)
    for name, s in zip(["BBB OAS (fallen-angel cliff)", "CCC/BB OAS ratio", "C&I loan tightening"], cliff_sigs):
        rows.append([name, s.level, s.detail])

    sig = score_ofr_fsi(_v("ofr_fsi"))
    rows.append(["OFR Financial Stress Index", sig.level, sig.detail])

    sig = score_anfci(_v("anfci"))
    rows.append(["ANFCI (adj. fin. conditions)", sig.level, sig.detail])

    claims = _d("claims")
    sig = score_initial_claims(claims.get("icsa"), claims.get("ic4wma"))
    rows.append(["Initial jobless claims", sig.level, sig.detail])

    sig = score_vol_risk_premium(_v("vrp"))
    rows.append(["Vol risk premium (VIX/RV)", sig.level, sig.detail])

    sig = score_skew_slope(_v("skew_slope"))
    rows.append(["SPX skew slope", sig.level, sig.detail])

    sig = score_cip_proxy(_v("cip"))
    rows.append(["CIP deviation (USD/JPY)", sig.level, sig.detail])

    sig = score_wti(_v("wti"))
    rows.append(["WTI crude 5d move", sig.level, sig.detail])

    sig = score_copper_gold(_v("cu_ratio"), _v("cu_1m"))
    rows.append(["Copper/Gold ratio", sig.level, sig.detail])

    sig = score_euro_hy(_v("euro_hy"))
    rows.append(["Euro HY OAS", sig.level, sig.detail])

    sig = score_emb_lqd(_v("emb_lqd"))
    rows.append(["EMB–LQD 1M return spread", sig.level, sig.detail])

    sig = score_finra_ats_dark_pool(_v("finra_ats"))
    rows.append(["FINRA ATS dark pool share", sig.level, sig.detail])

    sig = score_ust_repo_fails(_v("ust_fails"))
    rows.append(["UST repo fails", sig.level, sig.detail])

    sig = score_otr_oftr_spread(_v("otr_oftr"))
    rows.append(["OTR/OFTR 10Y spread", sig.level, sig.detail])

    sig = score_sofr_volume(_v("sofr_vol"))
    rows.append(["SOFR daily volume", sig.level, sig.detail])

    gcr = _d("sofr_bgcr")
    sig = score_sofr_bgcr_spread(gcr.get("sofr"), gcr.get("bgcr"))
    rows.append(["SOFR–BGCR spread", sig.level, sig.detail])

    sig = score_bgcr_tgcr_spread(gcr.get("bgcr"), gcr.get("tgcr"))
    rows.append(["BGCR–TGCR spread", sig.level, sig.detail])

    sig = score_bdi(_v("bdi"), _v("bdi_1m"))
    rows.append(["Baltic Dry Index (BDI)", sig.level, sig.detail])

    sig = score_cushing(_v("cushing"), _v("cushing_d"))
    rows.append(["Cushing crude inventory", sig.level, sig.detail])

    sig = score_withholding(_v("withholding"))
    rows.append(["Withheld tax receipts WoW%", sig.level, sig.detail])

    sig = score_google_trends(_d("gtrends"))
    rows.append(["Google Trends stress signal", sig.level, sig.detail])

    sig = score_cfpb(_v("cfpb"))
    rows.append(["CFPB bank complaint surge", sig.level, sig.detail])

    sig = score_btc_funding(_v("btc_fund"))
    rows.append(["BTC perp funding rate", sig.level, sig.detail])

    sig = score_zillow_lead(_v("zori"), _v("cpi_shelter"))
    rows.append(["Zillow rent vs CPI shelter lead", sig.level, sig.detail])

    sig = score_edgar_going_concern(_d("edgar_gc"))
    rows.append(["SEC going concern filings (30d)", sig.level, sig.detail])

    sig = score_auction_tail(_d("auction_tail"))
    rows.append(["Auction tail (2Y/10Y/30Y)", sig.level, sig.detail])

    sig = score_finra_short_ratio(_d("finra_short"))
    rows.append(["FINRA short ratio (S&P basket)", sig.level, sig.detail])

    sig = score_congressional_trading(_d("congress"))
    rows.append(["Congressional trading clusters", sig.level, sig.detail])

    sig = score_insider_clusters(_d("insider"))
    rows.append(["Form 4 insider clusters", sig.level, sig.detail])

    sig = score_grid_demand(_d("eia_grid"))
    rows.append(["Power grid demand YoY (EIA)", sig.level, sig.detail])

    sig = score_kcfsi(_v("kcfsi"))
    rows.append(["KCFSI (Kansas City FSI)", sig.level, sig.detail])

    sig = score_fdic_failures(_v("fdic"))
    rows.append(["FDIC bank failures (90d)", sig.level, sig.detail])

    sig = score_tsa_throughput(_v("tsa"))
    rows.append(["TSA throughput WoW%", sig.level, sig.detail])

    sig = score_cuts_priced_in(_v("cuts"))
    rows.append(["Cuts priced in (3M)", sig.level, sig.detail])

    sig = score_bank_stress_proxy(_d("bank_stress"))
    rows.append(["Bank stress proxy (XLF IV/RV)", sig.level, sig.detail])

    sig = score_revision_breadth(_v("rev_breadth"))
    rows.append(["Earnings revision breadth", sig.level, sig.detail])

    sig = score_financial_news_sentiment(_d("news_sent"))
    rows.append(["Financial news sentiment (RSS)", sig.level, sig.detail])

    sig = score_edgar_auditor_surge(_d("edgar_aud"))
    rows.append(["EDGAR going-concern entity surge", sig.level, sig.detail])

    # ---------- CURIOSITIES (excluded from composite score) ----------
    sig = fetchers.score_steam_players(F.get("steam"))
    rows.append(["Steam concurrent players", sig.level, sig.detail])

    sig = score_bee_colony(_d("bee"))
    rows.append(["Bee colony loss (USDA NASS)", sig.level, sig.detail])

    sig = score_underwear_index(_d("underwear"))
    rows.append(["Men's Underwear Index (HBI)", sig.level, sig.detail])

    # ---------- Assemble DataFrame ----------
    df = pd.DataFrame(rows, columns=["Metric", "Signal", "Details"])

    csv_path = os.path.join(DATA_DIR, f"{datestamp}_market_snapshot.csv")
    df.to_csv(csv_path, index=False)

    # Build lookup once — used by composite score, DB persist, and markdown report.
    _lookup = dict(zip(df["Metric"], df["Signal"]))

    # ---------- Explicit numeric values for core metrics ----------
    # Avoids extract_first_number() regex on formatted detail strings.
    # Only the canonical scalar matters; complex dict results keep fallback.
    _rrp = F.get("rrp") or {}
    _vxc = F.get("vix_futures") or {}
    _gld = F.get("gold") or {}
    _gcr = F.get("sofr_bgcr") or {}
    _VALUE_NUMS: dict[str, float | None] = {
        # FUNDING PLUMBING
        "RRP total & counterparties":         _rrp.get("rrp_total"),
        "SOFR – EFFR spread":                 F.get("sofr_effr"),
        "Standing Repo Facility usage":       F.get("srf"),
        "VIX curve (M1 vs M2)":             _vxc.get("m1"),
        "Fed securities lending":             F.get("sec_lend"),
        "Primary dealer net UST":             F.get("pd_net"),
        "HY OAS":                             F.get("hy_oas"),
        "TLT & UST10y intraday":             (F.get("intraday") or {}).get("tnx_bps"),
        "MOVE (Treasury volatility)":         F.get("move"),
        "SOFR daily volume":                  F.get("sofr_vol"),
        "OTR/OFTR 10Y spread":               F.get("otr_oftr"),
        "UST repo fails":                     F.get("ust_fails"),
        "SOFR–BGCR spread":                  round((float(_gcr["sofr"]) - float(_gcr["bgcr"])) * 100, 2)
                                             if _gcr.get("sofr") is not None and _gcr.get("bgcr") is not None
                                             else None,
        "BGCR–TGCR spread":                 round((float(_gcr["bgcr"]) - float(_gcr["tgcr"])) * 100, 2)
                                             if _gcr.get("bgcr") is not None and _gcr.get("tgcr") is not None
                                             else None,
        # CREDIT / SPREADS
        "IG OAS (BAMLC0A0CM)":               F.get("ig_oas"),
        "Baa–10Y spread (credit risk)":       F.get("baa10y"),
        "CP–T-bill spread (TED proxy)":       F.get("cp_ted"),
        "OBFR–EFFR spread":                   F.get("obfr_effr"),
        "Euro HY OAS":                        F.get("euro_hy"),
        "EMB–LQD 1M return spread":           F.get("emb_lqd"),
        "BBB OAS (fallen-angel cliff)":       cliff.get("bbb_oas"),
        "CCC/BB OAS ratio":                   cliff.get("ccc_oas"),
        # RATES / YIELD CURVE
        "2s10s yield curve":                  F.get("s2s10s"),
        "3m10y yield curve":                  F.get("s3m10y"),
        "10Y TIPS real yield":                F.get("real_yield"),
        "10Y breakeven inflation":            F.get("breakeven"),
        "30Y Mortgage–10Y spread":            F.get("mort_spread"),
        "Japan 10Y (JGB10)":                 F.get("jp10y"),
        "US10Y–JP10Y spread":                F.get("us_jp_spread"),
        "JGB 10Y velocity (MoM bps)":        F.get("jgb_vel"),
        # VOLATILITY / TAIL
        "VVIX (vol-of-VIX)":                 F.get("vvix"),
        "SKEW (tail risk)":                  F.get("skew"),
        "VIX front-end (VIX9D/VIX1D)":      vfe.get("vix9d"),
        "Vol risk premium (VIX/RV)":         F.get("vrp"),
        "SPX skew slope":                    F.get("skew_slope"),
        # JPY / CARRY
        "USD/JPY (carry proxy)":              F.get("usdjpy_spot"),
        "Nikkei 225 (carry proxy)":          F.get("nikkei"),
        "EUR/JPY (broad yen signal)":        F.get("eurjpy"),
        # MACRO INDICES
        "NFCI (financial conditions)":        F.get("nfci"),
        "STLFSI4 (financial stress)":        F.get("stlfsi"),
        "OFR Financial Stress Index":        F.get("ofr_fsi"),
        "ANFCI (adj. fin. conditions)":      F.get("anfci"),
        "KCFSI (Kansas City FSI)":           F.get("kcfsi"),
        "Initial jobless claims":            claims.get("icsa"),
        "C&I loan tightening":               cliff.get("ci_tightening"),
        # FED / LIQUIDITY
        "TGA balance":                        F.get("tga"),
        "Bank reserves (WRESBAL)":            F.get("reserves"),
        "Fed balance sheet WoW delta":        F.get("fed_bs"),
        "RRP weekly velocity":               F.get("rrp_wow"),
        "TGA weekly velocity":               F.get("tga_wow"),
        "TGA balance (daily)":               F.get("tga_daily"),
        "FRA-OIS proxy (SOFR90-EFFR)":       F.get("sofr90"),
        "Rate expectations (SOFR/FedWatch)": F.get("sofr_slope"),
        # EQUITY BREADTH
        "Equity breadth (RSP/SPY & IWM/SPY)": (F.get("breadth") or {}).get("rsp_spy_ratio"),
        "SPY put/call ratio":                F.get("spy_pcr"),
        # COMMODITIES
        "Gold vs real yields":              _gld.get("price"),
        "WTI crude 5d move":               F.get("wti"),
        "Copper/Gold ratio":               F.get("cu_ratio"),
        "Baltic Dry Index (BDI)":          F.get("bdi"),
        "Cushing crude inventory":         F.get("cushing"),
        # TSY INTERNALS
        "USD index (DTWEXBGS)":            F.get("usd_index"),
        "Auction health: 2Y":              (auctions.get("2Y") or {}).get("btc"),
        "Auction health: 10Y":             (auctions.get("10Y") or {}).get("btc"),
        "Auction health: 30Y":             (auctions.get("30Y") or {}).get("btc"),
        "COT: 10Y Treasury spec net":      (cot.get("10Y_Treas") or {}).get("net"),
        "COT: JPY spec net":               (cot.get("JPY") or {}).get("net"),
        "COT: S&P 500 spec net":           (cot.get("SP500") or {}).get("net"),
        "COT: Gold spec net":              (cot.get("Gold") or {}).get("net"),
        "COT: EUR spec net":               (cot.get("EUR") or {}).get("net"),
        # ADVANCED
        "CIP deviation (USD/JPY)":         F.get("cip"),
        "Bank stress proxy (XLF IV/RV)":   (F.get("bank_stress") or {}).get("iv_rv_ratio"),
        "Earnings revision breadth":       F.get("rev_breadth"),
        "FDIC bank failures (90d)":        F.get("fdic"),
        "Cuts priced in (3M)":             F.get("cuts"),
        # OSINT / ALT DATA
        "BTC perp funding rate":           F.get("btc_fund"),
        "Withheld tax receipts WoW%":      F.get("withholding"),
        "CFPB bank complaint surge":       F.get("cfpb"),
        "Zillow rent vs CPI shelter lead": F.get("zori"),
        "SEC going concern filings (30d)": (F.get("edgar_gc") or {}).get("count_30d"),
        "FINRA short ratio (S&P basket)":  (F.get("finra_short") or {}).get("ratio"),
        "Power grid demand YoY (EIA)":     (F.get("eia_grid") or {}).get("yoy_pct"),
        "TSA throughput WoW%":             F.get("tsa"),
        "Financial news sentiment (RSS)":  (F.get("news_sent") or {}).get("compound"),
        "EDGAR going-concern entity surge":(F.get("edgar_aud") or {}).get("entity_count"),
        "Congressional trading clusters":  (F.get("congress") or {}).get("cluster_count"),
        "Form 4 insider clusters":         (F.get("insider") or {}).get("cluster_count"),
        # CURIOSITIES
        "Steam concurrent players":        F.get("steam"),
        "Bee colony loss (USDA NASS)":     (F.get("bee") or {}).get("loss_count"),
        "Men's Underwear Index (HBI)":     (F.get("underwear") or {}).get("yoy_pct"),
    }

    # ---------- Persist to DB ----------
    db_init()
    con = db_connect()
    _persist_errors: list[tuple[str, Exception]] = []
    try:
        run_id = db_get_or_create_run(con, _today())
        for _, r in df.iterrows():
            try:
                src, unit = METRIC_META.get(r["Metric"], (None, None))
                mv = MetricValue(
                    name=r["Metric"],
                    signal=r["Signal"],
                    detail=r["Details"] or "",
                    source=src,
                    unit=unit,
                    is_stale=r["Metric"] in fetchers._stale_metrics or r["Metric"] in _stale_from_cadence,
                    value_num=_VALUE_NUMS.get(r["Metric"]),
                )
                db_save_metric_value(con, run_id, mv)
            except Exception as _mv_exc:
                _persist_errors.append((r["Metric"], _mv_exc))
                _log_fetch_error(f"DB:persist:{r['Metric']}", _mv_exc)
        if _persist_errors:
            print(f"[WARN] {len(_persist_errors)} metric(s) failed to persist: "
                  f"{[m for m, _ in _persist_errors]}")
        db_finalize(con, run_id)
        _n_red   = int((df["Signal"] == "RED").sum())
        _n_amber = int((df["Signal"] == "AMBER").sum())
        _composite = compute_weighted_score(df, _lookup)
        db_upsert_outcome(con, _today(), _composite, _n_red, _n_amber)
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()

    # Clear stale-metric flags after DB persist so is_stale checks above read
    # this run's flags, not leftovers from the previous run.
    fetchers._stale_metrics.clear()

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

    # Composite joint-condition signals
    _composites = score_joint_conditions(_lookup)
    if _composites:
        md.append("")
        md.append("## COMPOSITE SIGNALS")
        for cs in _composites:
            _ce = {"RED": "🔴", "AMBER": "🟠"}.get(cs.level, "⚪")
            md.append(f"- {_ce} {cs.detail}")

    md_path = os.path.join(REPORT_DIR, f"{datestamp}_market_report.md")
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
    _log_path = os.path.join(_logs_dir, f"{datestamp}_run.json")
    with open(_log_path, "w", encoding="utf-8") as _f:
        json.dump(_run_meta, _f, indent=2)
    _heartbeat = os.path.join(ROOT, ".last_run.json")
    with open(_heartbeat, "w", encoding="utf-8") as _f:
        json.dump(_run_meta, _f, indent=2)
    print(f"Run log: {_log_path} ({_duration:.1f}s)")

    # P1-E: N/A rate alarm — warn operator when data coverage degrades.
    _na_total = _run_meta["metrics_na"]
    _na_pct   = _na_total / max(_run_meta["metrics_total"], 1)
    if _na_pct > 0.30:
        _warn = (
            f"[WARN] HIGH N/A RATE: {_na_total}/{_run_meta['metrics_total']} metrics "
            f"({_na_pct:.0%}) returned N/A — check API keys and data sources."
        )
        print(_warn)
        try:
            from winotify import Notification, audio  # type: ignore[import-untyped]
            n = Notification(
                app_id="MarketWatcher",
                title="DATA COVERAGE DEGRADED",
                msg=f"{_na_pct:.0%} N/A ({_na_total} metrics) — check API keys",
                duration="long",
            )
            n.set_audio(audio.Default, loop=False)
            n.show()
        except Exception:
            pass

    return _run_meta

def _tag_pending_outcomes() -> None:
    """Fetch SPY 5-day forward return for any untagged signal_outcomes rows.

    A row is eligible once its run_date is >= 6 calendar days ago (giving the
    market 5 full trading sessions to play out). Uses yfinance; silently skips
    on any error so a network failure never blocks the main scan.
    """
    try:
        with db_connect() as con:
            pending = [
                r[0] for r in con.execute(
                    "SELECT run_date FROM signal_outcomes "
                    "WHERE outcome_tagged=0 AND run_date <= date('now','-6 days') "
                    "ORDER BY run_date"
                ).fetchall()
            ]
        if not pending:
            return

        import yfinance as yf
        earliest = pending[0]
        latest   = (dt.date.fromisoformat(pending[-1]) + dt.timedelta(days=15)).isoformat()
        spy_raw  = yf.download("SPY", start=earliest, end=latest,
                               auto_adjust=True, progress=False)
        if not isinstance(spy_raw, pd.DataFrame) or spy_raw.empty:
            return

        closes: pd.Series = spy_raw["Close"].squeeze()  # type: ignore[union-attr,assignment]
        _idx = [d.date() if hasattr(d, "date") else d
                for d in pd.to_datetime(closes.index)]
        trade_dates = sorted(_idx)

        def _nth_close(from_str: str, n: int = 5):
            after = [d for d in trade_dates if d >= dt.date.fromisoformat(from_str)]
            if len(after) < n + 1:
                return None, None
            return float(closes[after[0]]), float(closes[after[n]])

        with db_connect() as con:
            tagged = 0
            for run_date in pending:
                p0, p5 = _nth_close(run_date)
                if p0 is None or p5 is None or p0 == 0:
                    continue
                ret = round((p5 - p0) / p0 * 100, 4)
                con.execute(
                    "UPDATE signal_outcomes SET spy_5d_return=?, outcome_tagged=1 "
                    "WHERE run_date=?",
                    (ret, run_date),
                )
                tagged += 1
        if tagged:
            print(f"[outcome-tagger] Tagged {tagged} run(s) with SPY 5d returns.")
    except Exception as exc:
        print(f"[outcome-tagger] {exc}")


def main() -> None:
    if not _acquire_lock():
        sys.exit(1)
    try:
        if os.environ.get("DB_INTEGRITY_CHECK") == "1":
            db_integrity_check(verbose=True)
        run_meta = _run()
        dispatch_alerts(run_meta, DB_PATH)
        _tag_pending_outcomes()
    finally:
        _release_lock()

if __name__ == "__main__":
    main()
