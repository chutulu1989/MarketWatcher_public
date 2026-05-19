#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
market_dashboard -- thin orchestrator.

Data fetching:  fetchers.py
Scoring:        scorers.py
DB / utilities: db.py
"""
from __future__ import annotations
import json as _json
import os, sys, datetime as dt
from pathlib import Path
import pandas as pd
sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]

from typing import Any, Dict, Tuple
import config as _config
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
import fetchers           # module ref — needed for _stale_metrics access
from fetchers import *   # all get_* functions + impure scorers + infrastructure
from scorers import *    # all pure score_* functions

# ---------- Metric metadata ----------
METRIC_META: Dict[str, Tuple[str, str]] = {
    "RRP total & counterparties":    ("FRED",          "USD"),
    "SOFR – EFFR spread":            ("FRED",          "bps"),
    "Standing Repo Facility usage":  ("NYFed",         "USD"),
    "Fed securities lending":        ("NYFed",         "USD"),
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
    "Primary dealer net UST":        ("NYFed",         "USD"),
    "Rate expectations (SOFR/FedWatch)": ("FRED+CME",   "bps"),
    "COT: 10Y Treasury spec net":    ("CFTC",          "contracts"),
    "COT: JPY spec net":             ("CFTC",          "contracts"),
    "COT: S&P 500 spec net":         ("CFTC",          "contracts"),
    "COT: Gold spec net":            ("CFTC",          "contracts"),
    "COT: EUR spec net":             ("CFTC",          "contracts"),
    "Auction health: 2Y":            ("Treasury",      "ratio/%"),
    "Auction health: 10Y":           ("Treasury",      "ratio/%"),
    "Auction health: 30Y":           ("Treasury",      "ratio/%"),
    "BBB OAS (fallen-angel cliff)":  ("FRED",          "%"),
    "CCC/BB OAS ratio":              ("FRED",          "ratio"),
    "C&I loan tightening":           ("FRED",          "%net"),
    "OFR Financial Stress Index":    ("FRED/OFR",      "index"),
    "ANFCI (adj. fin. conditions)":  ("FRED",          "index"),
    "Initial jobless claims":        ("FRED",          "persons"),
    "Vol risk premium (VIX/RV)":     ("Yahoo",         "ratio"),
    "SPX skew slope":                ("Yahoo",         "vol pts"),
    "CIP deviation (USD/JPY)":       ("Yahoo+FRED",    "bps"),
    "TGA balance (daily)":           ("Treasury",      "USD"),
    "UST repo fails":                ("NYFed",         "USD"),
    "OTR/OFTR 10Y spread":          ("NYFed",         "bps"),
    # NY Fed reference rate metrics
    "SOFR daily volume":             ("NYFed",         "B USD"),
    "SOFR–BGCR spread":              ("NYFed",         "bps"),
    "BGCR–TGCR spread":              ("NYFed",         "bps"),
    "WTI crude 5d move":             ("Yahoo",         "%"),
    "Copper/Gold ratio":             ("Yahoo",         "ratio"),
    "Euro HY OAS":                   ("FRED",          "%"),
    "EMB–LQD 1M return spread":      ("Yahoo",         "%"),
    "FINRA ATS dark pool share":     ("FINRA",         "%"),
    # OSINT / Alt Data
    "Baltic Dry Index (BDI)":        ("FRED",          "index"),
    "Cushing crude inventory":       ("FRED",          "million bbls"),
    "Withheld tax receipts WoW%":    ("Treasury",      "%"),
    "Google Trends stress signal":   ("Google",        "z-score"),
    "CFPB bank complaint surge":     ("CFPB",          "WoW%"),
    "BTC perp funding rate":         ("Binance",       "bps ann."),
    "Zillow rent vs CPI shelter lead": ("Zillow/FRED", "YoY %"),
    "SEC going concern filings (30d)": ("EDGAR",       "count"),
    "Auction tail (2Y/10Y/30Y)":         ("Treasury",    "bps"),
    "Congressional trading clusters":    ("House/Senate", "count"),
    "FINRA short ratio (S&P basket)":    ("FINRA",       "%"),
    "Form 4 insider clusters":           ("EDGAR",       "count"),
    "Power grid demand YoY (EIA)":    ("EIA",         "% YoY"),
    "KCFSI (Kansas City FSI)":        ("FRED",        "index"),
    "FDIC bank failures (90d)":       ("FDIC",        "count"),
    "TSA throughput WoW%":            ("TSA",         "%"),
    "Cuts priced in (3M)":            ("FRED",        "# cuts"),
    "Bank stress proxy (XLF IV/RV)":  ("Yahoo+FRED",  "ratio/%"),
    "Earnings revision breadth":      ("Yahoo",       "fraction"),
    "Financial news sentiment (RSS)":        ("RSS/NLP",  "compound"),
    "EDGAR going-concern entity surge":      ("EDGAR",    "entities"),
}

# ---------- Run lock ----------
_LOCK_PATH = Path(os.path.dirname(os.path.abspath(__file__))) / ".run.lock"

def _acquire_lock() -> bool:
    try:
        fd = os.open(str(_LOCK_PATH), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(fd, "w") as f:
            f.write(str(os.getpid()))
        return True
    except FileExistsError:
        try:
            age = dt.datetime.now() - dt.datetime.fromtimestamp(_LOCK_PATH.stat().st_mtime)
            if age.total_seconds() < 3600:
                print(f"[WARN] Another run appears active (lock age {age.seconds}s). Aborting.")
                return False
            _LOCK_PATH.unlink(missing_ok=True)
            return _acquire_lock()   # retry once after stale-lock removal
        except Exception as exc:
            print(f"[WARN] Lock check failed: {exc}")
            return False

def _release_lock() -> None:
    _LOCK_PATH.unlink(missing_ok=True)

# ---------- Parallel fetch infrastructure ----------
import concurrent.futures as _cf

_FETCH_WORKERS = int(os.environ.get("FETCH_WORKERS", "20"))

# Each entry: (result_key, function_name).
# Names are resolved at call time so monkeypatching in tests works correctly.
_FETCH_PLAN: list[tuple[str, str]] = [
    ("rrp",          "get_rrp_total_and_counterparties"),
    ("sofr_effr",    "get_sofr_effr_spread_bps"),
    ("srf",          "get_srf_usage_total"),
    ("vix_futures",  "get_vix_futures_m1_m2"),
    ("sec_lend",     "get_fed_securities_lending"),
    ("sec_lend_ma",  "get_fed_securities_lending_ma30"),
    ("pd_net",       "get_primary_dealer_net_ust"),
    ("hy_oas",       "get_hy_oas"),
    ("intraday",     "get_intraday_moves_tlt_tnx"),
    ("micro",        "get_microstructure_flags"),
    ("move",         "get_move_index"),
    ("nfci",         "get_nfci"),
    ("stlfsi",       "get_stlfsi"),
    ("baa10y",       "get_baa10y_spread"),
    ("usd_index",    "get_usd_index"),
    ("jp10y",        "get_jp10y"),
    ("usdjpy_spot",  "get_usdjpy"),
    ("usdjpy_pct",   "get_usdjpy_daily_pct"),
    ("us_jp_spread", "get_us10y_jp10y_spread_bps"),
    ("tga",          "get_tga_balance"),
    ("reserves",     "get_bank_reserves"),
    ("obfr_effr",    "get_obfr_effr_spread_bps"),
    ("ig_oas",       "get_ig_oas"),
    ("cp_ted",       "get_cp_ted_spread_bps"),
    ("s2s10s",       "get_2s10s_bps"),
    ("s3m10y",       "get_3m10y_bps"),
    ("real_yield",   "get_10y_real_yield"),
    ("breakeven",    "get_10y_breakeven"),
    ("mort_spread",  "get_mortgage_10y_spread_bps"),
    ("vvix",         "get_vvix"),
    ("skew",         "get_skew"),
    ("vix_fe",       "get_vix_front_end"),
    ("gold",         "get_gold"),
    ("em_fx",        "get_em_fx_daily_pct"),
    ("fed_bs",       "get_fed_bs_wow_delta"),
    ("rrp_wow",      "get_rrp_wow_delta"),
    ("tga_wow",      "get_tga_wow_delta"),
    ("sofr90",       "get_sofr90_effr_spread_bps"),
    ("breadth",      "get_equity_breadth"),
    ("spy_pcr",      "get_spy_pcr"),
    ("jgb_vel",      "get_jgb_10y_mom_bps"),
    ("nikkei",       "get_nikkei_daily_pct"),
    ("eurjpy",       "get_eurjpy_daily_pct"),
    ("tga_daily",    "get_tga_daily"),
    ("sofr_slope",   "get_sofr_policy_slope_bps"),
    ("fedwatch",     "get_cme_fedwatch_net_cuts"),
    ("cot",          "get_cot_positioning"),
    ("auctions",     "get_treasury_auction_health"),
    ("cliff",        "get_credit_cliff_metrics"),
    ("ofr_fsi",      "get_ofr_fsi"),
    ("anfci",        "get_anfci"),
    ("claims",       "get_initial_claims"),
    ("vrp",          "get_vol_risk_premium"),
    ("skew_slope",   "get_skew_slope"),
    ("cip",          "get_cip_proxy_bps"),
    ("wti",          "get_wti_weekly_pct"),
    ("cu_ratio",     "get_copper_gold_ratio"),
    ("cu_1m",        "get_copper_gold_1m_pct"),
    ("euro_hy",      "get_euro_hy_oas"),
    ("emb_lqd",      "get_emb_lqd_spread"),
    ("finra_ats",    "get_finra_ats_dark_pool_share"),
    ("ust_fails",    "get_ust_repo_fails"),
    ("otr_oftr",     "get_ontherun_offtherun_spread"),
    ("sofr_vol",     "get_sofr_volume_b"),
    ("sofr_bgcr",    "get_sofr_bgcr_tgcr"),
    ("bdi",          "get_bdi"),
    ("bdi_1m",       "get_bdi_1m_pct"),
    ("cushing",      "get_cushing_inventory_mb"),
    ("cushing_d",    "get_cushing_wow_delta"),
    ("withholding",  "get_withholding_tax_wow_pct"),
    ("gtrends",      "get_google_trends"),
    ("cfpb",         "get_cfpb_wow_pct"),
    ("btc_fund",     "get_btc_funding_rate_ann_bps"),
    ("zori",         "get_zillow_rent_yoy"),
    ("cpi_shelter",  "get_cpi_shelter_yoy"),
    ("edgar_gc",     "get_edgar_going_concern"),
    ("auction_tail", "get_auction_tail_bps"),
    ("finra_short",  "get_finra_short_ratio"),
    ("congress",     "get_congressional_trading_clusters"),
    ("insider",      "get_insider_cluster_count"),
    ("eia_grid",     "get_eia_grid_demand"),
    ("kcfsi",        "get_kcfsi"),
    ("fdic",         "get_fdic_failures_90d"),
    ("tsa",          "get_tsa_throughput_wow_pct"),
    ("cuts",         "get_cuts_priced_in"),
    ("bank_stress",  "get_bank_stress_proxy"),
    ("rev_breadth",  "get_earnings_revision_breadth"),
    ("news_sent",    "get_financial_news_sentiment"),
    ("edgar_aud",    "get_edgar_auditor_surge"),
]

import sys as _sys

# ---------- Publication-aware fetch scheduling (P2-C) ----------
# Minimum calendar days between re-fetches per result key.
# 0 = always fetch (daily market data). 6 = weekly releases.
_FETCH_CADENCE: dict[str, int] = {
    "nfci":        6,   # FRED weekly
    "stlfsi":      6,
    "anfci":       6,
    "ofr_fsi":     6,
    "claims":      6,
    "fed_bs":      6,   # H.4.1 weekly
    "rrp_wow":     6,
    "tga_wow":     6,
    "reserves":    6,
    "jgb_vel":     6,
    "cot":         6,   # CFTC COT weekly
    "cushing":     6,   # EIA weekly
    "withholding": 6,   # Treasury weekly
    "cliff":       6,   # FRED weekly (BBB OAS, CCC/BB, C&I)
    "bank_stress": 6,
}

# Scalar result keys where the last DB value_num can substitute when within cadence.
# Maps result_key → metric name in the observations table.
_CADENCE_SCALAR_FALLBACK: dict[str, str] = {
    "nfci":        "NFCI (financial conditions)",
    "stlfsi":      "STLFSI4 (financial stress)",
    "anfci":       "ANFCI (adj. fin. conditions)",
    "ofr_fsi":     "OFR Financial Stress Index",
    "reserves":    "Bank reserves (WRESBAL)",
    "jgb_vel":     "JGB 10Y velocity (MoM bps)",
    "withholding": "Withheld tax receipts WoW%",
    "fed_bs":      "Fed balance sheet WoW delta",
    "rrp_wow":     "RRP weekly velocity",
    "tga_wow":     "TGA weekly velocity",
}

_FETCH_TS_PATH = Path(os.path.dirname(os.path.abspath(__file__))) / ".fetch_timestamps.json"

def _load_fetch_ts() -> dict[str, str]:
    try:
        return _json.loads(_FETCH_TS_PATH.read_text(encoding="utf-8")) if _FETCH_TS_PATH.exists() else {}
    except Exception:
        return {}

def _save_fetch_ts(ts: dict[str, str]) -> None:
    try:
        _FETCH_TS_PATH.write_text(_json.dumps(ts, indent=2), encoding="utf-8")
    except Exception:
        pass

def _db_latest_scalar(metric_name: str) -> "float | None":
    """Return the most recent value_num for metric_name from the observations table."""
    try:
        with db_connect() as _c:
            row = _c.execute(
                "SELECT o.value_num FROM observations o "
                "JOIN metrics m ON o.metric_id = m.metric_id "
                "JOIN runs r ON o.run_id = r.run_id "
                "WHERE m.name = ? ORDER BY r.run_date DESC LIMIT 1",
                (metric_name,),
            ).fetchone()
        return float(row[0]) if row and row[0] is not None else None
    except Exception:
        return None


def _parallel_fetch() -> "tuple[dict, set[str]]":
    """Run all get_* functions concurrently.

    Returns (F, stale_from_cadence) where stale_from_cadence is the set of
    metric names that used a DB fallback value instead of a live fetch.
    Functions resolved by name at call time so monkeypatching in tests works.
    """
    _mod = _sys.modules[__name__]
    ts       = _load_fetch_ts()
    today    = _today()
    today_iso = today.isoformat()

    active_plan: list[tuple[str, str]] = []
    skipped_keys: list[str] = []

    for key, fn_name in _FETCH_PLAN:
        cadence = _FETCH_CADENCE.get(key, 0)
        if cadence > 0 and (last_iso := ts.get(key)):
            if (today - dt.date.fromisoformat(last_iso)).days < cadence:
                skipped_keys.append(key)
                continue
        active_plan.append((key, fn_name))

    F: dict[str, Any] = {}
    with _cf.ThreadPoolExecutor(max_workers=_FETCH_WORKERS, thread_name_prefix="mw_fetch") as ex:
        futs = {ex.submit(getattr(_mod, fn_name)): key for key, fn_name in active_plan}
        for fut in _cf.as_completed(futs):
            key = futs[fut]
            try:
                result = fut.result()
                F[key] = result
                if result is not None:
                    ts[key] = today_iso
            except Exception as exc:
                print(f"[fetch] {key} failed: {exc}")
                F[key] = None

    # Inject DB fallback for scalar within-cadence keys; others stay None
    stale_from_cadence: set[str] = set()
    for key in skipped_keys:
        metric = _CADENCE_SCALAR_FALLBACK.get(key)
        if metric:
            F[key] = _db_latest_scalar(metric)
            if F[key] is not None:
                stale_from_cadence.add(metric)
        else:
            F[key] = None

    if skipped_keys:
        print(f"[fetch] {len(skipped_keys)} key(s) within cadence "
              f"({len(stale_from_cadence)} DB fallback): {', '.join(sorted(skipped_keys))}")

    _save_fetch_ts(ts)
    return F, stale_from_cadence


# ---------- Main ----------
def _run() -> dict:
    _t0 = dt.datetime.now(dt.timezone.utc)
    datestamp = _today().strftime("%Y%m%d")
    rows: list = []

    F, _stale_from_cadence = _parallel_fetch()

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

    # ---------- Assemble DataFrame ----------
    df = pd.DataFrame(rows, columns=["Metric", "Signal", "Details"])

    csv_path = os.path.join(DATA_DIR, f"{datestamp}_market_snapshot.csv")
    df.to_csv(csv_path, index=False)

    # ---------- Explicit numeric values for core metrics ----------
    # Avoids extract_first_number() regex on formatted detail strings.
    # Only the canonical scalar matters; complex dict results keep fallback.
    _rrp = F.get("rrp") or {}
    _vxc = F.get("vix_futures") or {}
    _gld = F.get("gold") or {}
    _gcr = F.get("sofr_bgcr") or {}
    _VALUE_NUMS: dict[str, float | None] = {
        "RRP total & counterparties":         _rrp.get("rrp_total"),
        "SOFR – EFFR spread":                 F.get("sofr_effr"),
        "VIX curve (M1 vs M2)":              _vxc.get("m1"),
        "HY OAS":                             F.get("hy_oas"),
        "MOVE (Treasury volatility)":         F.get("move"),
        "NFCI (financial conditions)":        F.get("nfci"),
        "2s10s yield curve":                  F.get("s2s10s"),
        "3m10y yield curve":                  F.get("s3m10y"),
        "10Y TIPS real yield":                F.get("real_yield"),
        "10Y breakeven inflation":            F.get("breakeven"),
        "USD/JPY (carry proxy)":              F.get("usdjpy_spot"),
        "Bank reserves (WRESBAL)":            F.get("reserves"),
        "TGA balance":                        F.get("tga"),
        "Fed balance sheet WoW delta":        F.get("fed_bs"),
        "Gold vs real yields":               _gld.get("price"),
        "UST repo fails":                     F.get("ust_fails"),
        "IG OAS (BAMLC0A0CM)":               F.get("ig_oas"),
        "Baa–10Y spread (credit risk)":       F.get("baa10y"),
        "CP–T-bill spread (TED proxy)":       F.get("cp_ted"),
        "30Y Mortgage–10Y spread":            F.get("mort_spread"),
        "VVIX (vol-of-VIX)":                 F.get("vvix"),
        "SOFR daily volume":                  F.get("sofr_vol"),
        "OTR/OFTR 10Y spread":               F.get("otr_oftr"),
        "SOFR–BGCR spread":                  round((float(_gcr["sofr"]) - float(_gcr["bgcr"])) * 100, 2)
                                             if _gcr.get("sofr") is not None and _gcr.get("bgcr") is not None
                                             else None,
    }

    # ---------- Persist to DB ----------
    db_init()
    con = db_connect()
    try:
        run_id = db_get_or_create_run(con, _today())
        for _, r in df.iterrows():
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
        db_finalize(con, run_id)
        _nr = int((df["Signal"] == "RED").sum())
        _na = int((df["Signal"] == "AMBER").sum())
        _nt = len(df)
        db_upsert_outcome(con, _today(),
                          int((_nr * 100 + _na * 45) / max(_nt, 1)), _nr, _na)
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
    _lookup = dict(zip(df["Metric"], df["Signal"]))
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
            from winotify import Notification, audio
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
