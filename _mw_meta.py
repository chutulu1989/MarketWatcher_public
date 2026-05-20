"""
_mw_meta.py — Static metadata for market_dashboard.py.

Contains METRIC_META (source/unit registry), _FETCH_PLAN (ordered fetch list),
_FETCH_CADENCE (minimum days between re-fetches), and _CADENCE_SCALAR_FALLBACK
(DB metric names for within-cadence scalar substitution).

No imports from fetchers or scorers — purely declarative.
"""
from __future__ import annotations
from typing import Dict, List, Tuple

# ─────────────────────────── Metric metadata ──────────────────────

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
    # CURIOSITIES — Steam/bee/underwear not previously in METRIC_META
    "Men's Underwear Index (HBI)":          ("Yahoo",    "YoY %"),
    "Steam concurrent players":             ("Steam",    "M players"),
    "Bee colony loss (USDA NASS)":          ("USDA",     "% loss"),
}

# ─────────────────────────── Fetch plan ───────────────────────────

# Each entry: (result_key, function_name).
# Function names resolved at call time from the fetchers module so monkeypatching works.
_FETCH_PLAN: List[Tuple[str, str]] = [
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
    # CURIOSITIES — fetched but excluded from composite score
    ("steam",        "get_steam_players"),
    ("bee",          "get_bee_colony_loss"),
    ("underwear",    "get_underwear_index"),
]

# ─────────────────────────── Fetch cadence ────────────────────────

# Minimum calendar days between re-fetches per result key (0 = always fetch).
_FETCH_CADENCE: Dict[str, int] = {
    # ── FRED weekly series ──────────────────────────────────────────
    "nfci":        6,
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
    # ── Slow/multi-call fetchers — throttle to avoid long scan times ─
    "edgar_gc":    3,   # 14 sequential EDGAR EFTS calls; data moves slowly
    "edgar_aud":   7,   # auditor-change data is weekly at best
    "congress":    7,   # Capitol Trades publishes ~weekly
    "insider":     3,   # Form 4 cluster scan; SEC updates every few days
    "gtrends":     1,   # Google Trends; pytrends sleeps 2.5 s/term + 429 backoff
    "cfpb":        7,   # CFPB complaint database updates weekly
    "fdic":        7,   # FDIC bank failures rarely change day-to-day
    "tsa":         1,   # TSA publishes daily but one fetch/day is enough
    "news_sent":   0,   # RSS sentiment: fast, keep daily
    "bee":         7,   # USDA NASS annual/semi-annual data
    "underwear":   7,   # Yahoo quarterly earnings cycle
}

# Scalar result keys where the last DB value_num can substitute when within cadence.
# Maps result_key → metric name in the observations table.
_CADENCE_SCALAR_FALLBACK: Dict[str, str] = {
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
