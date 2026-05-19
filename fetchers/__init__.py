"""
fetchers/ package -- re-exports all public symbols from submodules.

Submodule layout:
  _config.py  -- shared infrastructure (API keys, HTTP session, caches)
  _rates.py   -- FRED, NY Fed, Yahoo/stooq, COT, commodities, withholding tax
  _edgar.py   -- Google Trends, CFPB, BTC, Zillow, EDGAR GC, FOMC NLP, FINRA
  _osint.py   -- Twitter/Nitter, Reddit, AIS, BLS, Steam, GME, news RSS
"""
from __future__ import annotations

# Shared state accessed directly by market_dashboard.py and tests
from ._config import ROOT, DATA_DIR, REPORT_DIR, DATESTAMP
from ._config import _stale_metrics
from ._config import _session          # exposed for test monkeypatching
from ._config import _sign_cache, _verify_cache  # exposed for test access
from ._config import load_osint_config, save_osint_config

# Private helpers accessed by tests (underscore-prefix; not in __all__)
from ._rates import _fetch_stooq_jgb10y          # noqa: F401
from ._edgar import _edgar_gc_count              # noqa: F401
from ._edgar import _GT_CACHE_TTL_HOURS          # noqa: F401

# All public fetchers / scorers
from ._rates import *   # noqa: F401,F403
from ._edgar import *   # noqa: F401,F403
from ._osint import *   # noqa: F401,F403

__all__ = [
    # Infrastructure (used by market_dashboard.py)
    "ROOT", "DATA_DIR", "REPORT_DIR", "DATESTAMP",
    # Data fetchers
    "get_fred_value",
    "get_move_index", "get_nfci", "get_stlfsi",
    "get_baa10y_spread", "get_usd_index",
    "get_rrp_total_and_counterparties",
    "get_sofr_effr_spread_bps", "get_srf_usage_total",
    "get_vix_futures_m1_m2", "get_fed_securities_lending",
    "get_fed_securities_lending_ma30", "get_primary_dealer_net_ust",
    "get_sofr_volume_b", "get_sofr_bgcr_tgcr", "get_ust_repo_fails",
    "get_hy_oas", "get_intraday_moves_tlt_tnx", "get_microstructure_flags",
    "get_jp10y", "get_usdjpy", "get_usdjpy_daily_pct",
    "get_us10y_jp10y_spread_bps",
    "get_tga_balance", "get_bank_reserves",
    "get_obfr_effr_spread_bps", "get_ig_oas", "get_cp_ted_spread_bps",
    "get_2s10s_bps", "get_3m10y_bps",
    "get_10y_real_yield", "get_10y_breakeven", "get_mortgage_10y_spread_bps",
    "get_vvix", "get_skew", "get_vix_front_end",
    "get_gold", "get_em_fx_daily_pct",
    "get_fed_bs_wow_delta", "get_rrp_wow_delta", "get_tga_wow_delta",
    "get_sofr90_effr_spread_bps", "get_equity_breadth", "get_spy_pcr",
    "get_jgb_10y_mom_bps", "get_nikkei_daily_pct", "get_eurjpy_daily_pct",
    "get_tga_daily", "get_sofr_policy_slope_bps", "get_cme_fedwatch_net_cuts",
    "get_cot_positioning", "get_treasury_auction_health",
    "get_credit_cliff_metrics", "get_ofr_fsi", "get_anfci", "get_kcfsi",
    "get_initial_claims", "get_vol_risk_premium", "get_skew_slope",
    "get_cip_proxy_bps", "get_wti_weekly_pct",
    "get_copper_gold_ratio", "get_copper_gold_1m_pct",
    "get_euro_hy_oas", "get_emb_lqd_spread", "get_bdi", "get_bdi_1m_pct",
    "get_cushing_inventory_mb", "get_cushing_wow_delta",
    "get_withholding_tax_wow_pct",
    "get_google_trends", "get_cfpb_wow_pct",
    "get_btc_funding_rate_ann_bps", "get_zillow_rent_yoy",
    "get_cpi_shelter_yoy", "get_edgar_going_concern",
    "get_auction_tail_bps", "get_congressional_trading_clusters",
    "get_fomc_nlp_score", "get_finra_short_ratio",
    "get_insider_cluster_count", "get_twitter_watch_posts",
    "get_eia_grid_demand", "get_reddit_sentiment", "get_ais_vessel_count",
    "get_cpi_basket_yoy", "get_underwear_index",
    "get_steam_players", "get_bee_colony_loss",
    "get_fdic_failures_90d", "get_cnn_fear_greed", "get_crypto_fear_greed",
    "get_defi_tvl_wow_pct", "get_mempool_fee_rate",
    "get_stocktwits_gme_sentiment",
    "get_wiki_stress_views_wow", "get_wiki_gme_views_wow",
    "get_tsa_throughput_wow_pct", "get_github_gme_commits",
    "get_gme_ftd", "get_cuts_priced_in", "get_bank_stress_proxy",
    "get_earnings_revision_breadth", "get_financial_news_sentiment",
    "get_edgar_auditor_surge",
    "get_finra_ats_dark_pool_share",
    "get_ontherun_offtherun_spread",
    # Impure scorers (state lives in this module)
    "score_cushing", "score_google_trends", "score_steam_players",
    "score_stocktwits_gme", "score_edgar_auditor_surge",
    "score_financial_news_sentiment",
]
