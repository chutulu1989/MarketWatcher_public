"""
Fetchers — HTTP / API data retrievers and supporting infrastructure.
All get_*() functions live here, plus the three stateful scorers
(score_google_trends, score_steam_players, score_stocktwits_gme) that
read module-level history lists populated by their matching getters.
"""
from __future__ import annotations
import os, sys, math, json, re, time, datetime as dt, hmac, hashlib
sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
from pathlib import Path
from statistics import mean
from typing import Optional, Dict, Any, Tuple, List

import pandas as pd
from db import (
    DB_PATH, Signal, max_level,
    extract_first_number,
    bps, fmt_usd, last_value, last_two_values,
    recent_days, _safe_float, _z_score,
    db_connect, db_init, db_get_or_create_run, db_get_metric_id,
    db_save_observation, db_finalize, _log_fetch_error, _log_fetch_ok,
)
from dotenv import load_dotenv
from fredapi import Fred
import yfinance as yf
import nasdaqdatalink as ndl   # nasdaq-data-link (successor to deprecated quandl 3.x)
import requests

try:
    from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer as _VADER_CLS
    _vader = _VADER_CLS()
except Exception:
    _vader = None  # type: ignore[assignment]

# ── FinBERT (ProsusAI/finbert) — lazy-loaded; falls back to VADER if unavailable ──
_finbert: Any = None

def _get_finbert() -> Any:
    global _finbert
    if _finbert is not None:
        return _finbert
    try:
        from transformers import pipeline as _hf_pipeline  # type: ignore[import]
        _finbert = _hf_pipeline(
            "text-classification",
            model="ProsusAI/finbert",
            device=-1,     # CPU; set 0 for GPU
            top_k=None,
        )
    except Exception:
        _finbert = False   # sentinel: tried and failed — don't retry
    return _finbert


def _sentiment_compound(text: str) -> float | None:
    """Return compound sentiment -1..+1. Tries FinBERT first, falls back to VADER."""
    fb = _get_finbert()
    if fb and fb is not False:
        try:
            results = fb(text[:512])  # FinBERT max token limit
            if results and isinstance(results[0], list):
                results = results[0]
            score_map = {r["label"].lower(): r["score"] for r in results}
            return score_map.get("positive", 0.0) - score_map.get("negative", 0.0)
        except Exception:
            pass
    if _vader is not None:
        return _vader.polarity_scores(text)["compound"]
    return None

# ---------- API keys (loaded from .env) ----------
load_dotenv()
FRED_API_KEY    = os.getenv("FRED_API_KEY", "")
QUANDL_API_KEY  = os.getenv("QUANDL_API_KEY", "")   # nasdaq-data-link key
IEX_TOKEN       = os.getenv("IEX_TOKEN", "")
POLYGON_API_KEY = os.getenv("POLYGON_API_KEY", "")
EIA_API_KEY     = os.getenv("EIA_API_KEY", "")       # free reg: eia.gov/opendata/register.php
_AIS_API_KEY    = os.getenv("AIS_API_KEY",  "")      # aisstream.io free tier
_NASS_API_KEY   = os.getenv("NASS_API_KEY", "")      # quickstats.nass.usda.gov free
_BLS_API_KEY    = os.getenv("BLS_API_KEY",  "")      # bls.gov/developers/ free
_USER_AGENT     = os.getenv("APP_USER_AGENT", "MarketWatcher/1.0 research@example.com")
# Extract contact email so identified UA pool can vary the app name while keeping the real address.
# SEC/EDGAR robots.txt mandates a real contact; only the prefix rotates.
_contact_email  = next(
    (part for part in _USER_AGENT.split() if "@" in part),
    "research@example.com",
)

# ---------- Setup ----------
ROOT       = os.path.dirname(os.path.abspath(__file__))
DATA_DIR   = os.path.join(ROOT, "data")
REPORT_DIR = os.path.join(ROOT, "reports")
os.makedirs(DATA_DIR,   exist_ok=True)
os.makedirs(REPORT_DIR, exist_ok=True)

_today    = dt.date.today                     # callable alias — fresh date on every call
DATESTAMP = _today().strftime("%Y%m%d")       # computed once at startup for file-naming

fred = Fred(api_key=FRED_API_KEY) if FRED_API_KEY else None

if QUANDL_API_KEY:
    ndl.ApiConfig.api_key = QUANDL_API_KEY  # type: ignore[assignment]

# Metrics that used a stale/cached data path during the current run.
# Cleared at the top of each _run() call in market_dashboard.py.
_stale_metrics: set[str] = set()

# ---------- Cache signing ----------
_CACHE_SIGNING_KEY = os.getenv("CACHE_SIGNING_KEY", "").encode()

def _sign_cache(content: bytes) -> str:
    if not _CACHE_SIGNING_KEY:
        return ""
    return hmac.new(_CACHE_SIGNING_KEY, content, hashlib.sha256).hexdigest()

def _verify_cache(content: bytes, sig_path: Path) -> bool:
    if not _CACHE_SIGNING_KEY:
        return True
    if not sig_path.exists():
        return False
    try:
        expected = sig_path.read_text(encoding="ascii").strip()
        actual   = hmac.new(_CACHE_SIGNING_KEY, content, hashlib.sha256).hexdigest()
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False

__all__ = [
    # ── Infrastructure (used by market_dashboard.py) ───────────────────────────
    "ROOT", "DATA_DIR", "REPORT_DIR", "DATESTAMP",
    # ── Data fetchers ──────────────────────────────────────────────────────────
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
    # ── Impure scorers (state lives in this module) ────────────────────────────
    "score_cushing", "score_google_trends", "score_steam_players",
    "score_stocktwits_gme", "score_edgar_auditor_surge",
    "score_financial_news_sentiment",
]

# ---------- HTTP session (shared across all fetchers) ----------
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry as _Retry
import random as _random
import subprocess as _subprocess

NYF_BASE          = "https://markets.newyorkfed.org"
FISCAL_DATA_BASE  = "https://api.fiscaldata.treasury.gov/services/api/v1"
CFTC_BASE         = "https://publicreporting.cftc.gov/resource"
HTTP_TIMEOUT = 12

# ---------- Tor config (all optional — only active when USE_TOR=1) ----------
USE_TOR        = os.getenv("USE_TOR", "").lower() in ("1", "true", "yes")
_TOR_SOCKS_HOST_RAW = os.getenv("TOR_SOCKS_HOST", "127.0.0.1")
_TOR_SOCKS_PORT     = int(os.getenv("TOR_SOCKS_PORT", "9050"))
_TOR_CTRL_PORT      = int(os.getenv("TOR_CTRL_PORT",  "9051"))
_TOR_CTRL_PASS      = os.getenv("TOR_CTRL_PASSWORD",  "")


def _wsl2_kali_ip() -> str:
    """Resolve the WSL2 Kali instance IP so Windows can reach its Tor proxy."""
    try:
        out = _subprocess.check_output(
            ["wsl", "-d", "kali-linux", "--", "hostname", "-I"], timeout=5
        ).decode().strip().split()[0]
        return out
    except Exception:
        return "127.0.0.1"


# Resolve TOR_SOCKS_HOST once at import time ("auto" → WSL2 IP, else literal)
_TOR_HOST = _wsl2_kali_ip() if _TOR_SOCKS_HOST_RAW == "auto" else _TOR_SOCKS_HOST_RAW


def _tor_new_circuit() -> bool:
    """Send SIGNAL NEWNYM to Tor control port to get a fresh exit node.
    Blocks 11 s (Tor enforces a 10 s minimum between NEWNYM signals).
    Returns True on success, False if Tor is unreachable."""
    try:
        import stem
        import stem.control
        with stem.control.Controller.from_port(
            address=_TOR_HOST, port=_TOR_CTRL_PORT
        ) as ctrl:
            ctrl.authenticate(password=_TOR_CTRL_PASS)
            ctrl.signal(stem.Signal.NEWNYM)
        time.sleep(11)
        return True
    except Exception as exc:
        _log_fetch_error("TOR:circuit_renew", exc)
        return False


class _TorAwareAdapter(HTTPAdapter):
    """HTTPAdapter that renews the Tor circuit on rate-limit / block responses."""
    _RENEW_ON = frozenset({403, 429, 520, 521, 522})

    def send(self, request, **kwargs):
        resp = super().send(request, **kwargs)
        if USE_TOR and resp.status_code in self._RENEW_ON:
            if _tor_new_circuit():
                resp = super().send(request, **kwargs)
        return resp


# Browser UA pool — rotated per request by _RotatingSession, not per session.
# Kept at recent-but-not-bleeding-edge versions; exact version matters less than diversity.
_UA_POOL = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36 Edg/132.0.0.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.3 Safari/605.1.15",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 15_2) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.2 Safari/605.1.15",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64; rv:136.0) Gecko/20100101 Firefox/136.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:135.0) Gecko/20100101 Firefox/135.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14.7; rv:136.0) Gecko/20100101 Firefox/136.0",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_3 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.3 Mobile/15E148 Safari/604.1",
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Mobile Safari/537.36",
]

# Identified UA pool for endpoints that mandate a real contact address (SEC/EDGAR, Reddit).
# App name varies per request; contact email is always the real one from APP_USER_AGENT env.
_IDENTIFIED_UA_POOL: list[str] = [
    f"MarketWatcher/1.0 (Financial Research; {_contact_email})",
    f"MWResearch/2.1 (Market Stress Monitor; {_contact_email})",
    f"StressMonitor/1.0 (OSINT Research Tool; {_contact_email})",
    f"FinancialSentinel/1.1 (Market Analysis; {_contact_email})",
    f"MarketSurveillance/1.0 (Research; {_contact_email})",
]


def _next_ua() -> str:
    """Random browser UA — call once per request, not per session."""
    return _random.choice(_UA_POOL)


def _next_identified_ua() -> str:
    """Random app-name variant with real contact email. Use for SEC/EDGAR and Reddit."""
    return _random.choice(_IDENTIFIED_UA_POOL)


class _RotatingSession(requests.Session):
    """Session that injects a fresh browser UA on every request unless caller overrides it.

    This gives per-request UA diversity across all 89 parallel fetchers without
    touching each call site individually. Callers that need an identified UA
    (EDGAR, Reddit) simply pass headers={"User-Agent": _next_identified_ua()}.
    """
    def request(self, method: str, url: str, **kwargs):  # type: ignore[override]
        headers: dict = dict(kwargs.pop("headers", None) or {})
        if "User-Agent" not in headers:
            headers["User-Agent"] = _next_ua()
        return super().request(method, url, headers=headers, **kwargs)


_retry_policy = _Retry(
    total=3,
    backoff_factor=0.5,
    status_forcelist=[500, 502, 503, 504],   # 429 handled by _TorAwareAdapter
    allowed_methods={"GET"},
)


def _make_session() -> _RotatingSession:
    """Build the shared HTTP session. Routes via Tor SOCKS5 when USE_TOR=1."""
    s = _RotatingSession()
    if USE_TOR:
        proxy_url = f"socks5h://{_TOR_HOST}:{_TOR_SOCKS_PORT}"
        s.proxies.update({"http": proxy_url, "https": proxy_url})
        adapter = _TorAwareAdapter(max_retries=_retry_policy)
        print(f"[fetchers] Tor active — SOCKS5 {proxy_url}", file=sys.stderr)
    else:
        adapter = HTTPAdapter(max_retries=_retry_policy)
    s.mount("https://", adapter)
    s.mount("http://",  adapter)
    return s


_session = _make_session()

# ---------- OSINT config ----------
OSINT_CONFIG_PATH = Path(ROOT) / "osint_config.json"

_OSINT_CONFIG_DEFAULT: Dict[str, Any] = {
    "google_trends": {
        "enabled": True,
        "cache_hours": 4,
        "terms": [
            {"term": "bank run",              "red_z": 2.0, "amber_z": 1.5, "enabled": True},
            {"term": "margin call",           "red_z": 2.0, "amber_z": 1.5, "enabled": True},
            {"term": "recession",             "red_z": 2.0, "amber_z": 1.5, "enabled": True},
            {"term": "unemployment benefits", "red_z": 1.8, "amber_z": 1.2, "enabled": True},
            {"term": "mortgage rates",        "red_z": 2.0, "amber_z": 1.5, "enabled": True},
        ],
    },
    "sources": {
        "bdry_bdi":    {"enabled": True,  "label": "Baltic Dry Index (BDRY proxy)"},
        "cushing_eia": {"enabled": True,  "label": "Cushing Crude Inventory", "api_key": ""},
        "withholding": {"enabled": True,  "label": "DTS Withholding Taxes"},
        "cfpb":        {"enabled": True,  "label": "CFPB Bank Complaints"},
        "btc_funding": {"enabled": True,  "label": "BTC Perp Funding Rate"},
        "zillow":      {"enabled": True,  "label": "Zillow Rent vs CPI Shelter"},
        "edgar_gc":    {"enabled": True,  "label": "EDGAR Going Concern Count"},
    },
}


def _validate_osint_cfg(cfg: Any) -> list[str]:
    """Return list of validation error strings; empty list = valid."""
    errors: list[str] = []
    if not isinstance(cfg, dict):
        return ["root must be a JSON object"]
    gt = cfg.get("google_trends")
    if gt is not None:
        if not isinstance(gt, dict):
            errors.append("google_trends must be an object")
        else:
            if not isinstance(gt.get("enabled", True), bool):
                errors.append("google_trends.enabled must be bool")
            ch = gt.get("cache_hours", 4)
            if not isinstance(ch, (int, float)) or ch <= 0:
                errors.append("google_trends.cache_hours must be a positive number")
            terms = gt.get("terms", [])
            if not isinstance(terms, list):
                errors.append("google_trends.terms must be an array")
            else:
                for i, t in enumerate(terms):
                    if not isinstance(t, dict):
                        errors.append(f"google_trends.terms[{i}] must be an object")
                        continue
                    if not isinstance(t.get("term", ""), str):
                        errors.append(f"google_trends.terms[{i}].term must be string")
                    if not isinstance(t.get("enabled", True), bool):
                        errors.append(f"google_trends.terms[{i}].enabled must be bool")
    srcs = cfg.get("sources")
    if srcs is not None:
        if not isinstance(srcs, dict):
            errors.append("sources must be an object")
        else:
            for key, val in srcs.items():
                if not isinstance(val, dict):
                    errors.append(f"sources.{key} must be an object")
                elif not isinstance(val.get("enabled", True), bool):
                    errors.append(f"sources.{key}.enabled must be bool")
    return errors


def load_osint_config() -> Dict[str, Any]:
    """Load osint_config.json, writing defaults if missing. Never raises."""
    try:
        if OSINT_CONFIG_PATH.exists():
            cfg = json.loads(OSINT_CONFIG_PATH.read_text(encoding="utf-8"))
            errs = _validate_osint_cfg(cfg)
            if errs:
                _log_fetch_error("osint_config.json:schema", ValueError("; ".join(errs)))
                save_osint_config(_OSINT_CONFIG_DEFAULT)
                return _OSINT_CONFIG_DEFAULT.copy()
            # Merge any missing default keys so new source additions auto-appear
            for k, v in _OSINT_CONFIG_DEFAULT["sources"].items():
                cfg.setdefault("sources", {}).setdefault(k, v)
            return cfg
    except Exception:
        pass
    save_osint_config(_OSINT_CONFIG_DEFAULT)
    return _OSINT_CONFIG_DEFAULT.copy()


def save_osint_config(cfg: Dict[str, Any]) -> bool:
    try:
        OSINT_CONFIG_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        return True
    except Exception:
        return False

# ---------- NY Fed helpers ----------
def _nyf_json(path: str, params: dict) -> dict | None:
    try:
        r = _session.get(NYF_BASE + path, params=params, timeout=HTTP_TIMEOUT)
        if r.status_code == 200:
            _log_fetch_ok(f"NYFed:{path}")
            return r.json()
    except Exception as exc:
        _log_fetch_error(f"NYFed:{path}", exc)
    return None

def _last_bdays(n: int = 30) -> Tuple[str, str]:
    end   = dt.date.today()
    start = end - dt.timedelta(days=n * 2)   # overfetch to skip weekends/holidays
    return start.isoformat(), end.isoformat()

# ---------- Data Fetchers ----------

def get_fred_value(series_id: str, lookback_days: int = 400) -> float | None:
    if not fred:
        return None
    try:
        s = fred.get_series(series_id, observation_start=recent_days(lookback_days))
        val = last_value(s)
        if val is not None:
            _log_fetch_ok(f"FRED:{series_id}")
        return val
    except Exception as exc:
        _log_fetch_error(f"FRED:{series_id}", exc)
        return None

def get_move_index() -> float | None:
    """ICE BofA MOVE Index via Yahoo Finance ^MOVE.
    FRED does not carry this series — go straight to Yahoo to avoid a logged error
    on every run. Skips data older than 4 calendar days."""
    try:
        h = yf.Ticker("^MOVE").history(period="5d")["Close"].dropna()
        if h.empty:
            return None
        last_date = h.index[-1].date()
        if (_today() - last_date).days > 4:
            return None
        return float(h.iloc[-1])
    except Exception as exc:
        _log_fetch_error("Yahoo:^MOVE", exc)
        return None

def get_nfci() -> float | None:
    return get_fred_value("NFCI")

def get_stlfsi() -> float | None:
    return get_fred_value("STLFSI4")

def get_baa10y_spread() -> float | None:
    val = get_fred_value("BAA10Y")
    return None if val is None else val * 100   # % → bps

def get_usd_index() -> float | None:
    return get_fred_value("DTWEXBGS")

def get_rrp_total_and_counterparties() -> Dict[str, Any]:
    out: Dict[str, Any] = {"rrp_total": None, "rrp_counterparties": None}
    if not fred:
        return out
    try:
        rrp = fred.get_series("RRPONTSYD", observation_start=recent_days(14))
        val_billions = last_value(rrp)   # RRPONTSYD is in Billions of Dollars on FRED
        out["rrp_total"] = None if val_billions is None else val_billions * 1e9
    except Exception as exc:
        _log_fetch_error("FRED:RRPONTSYD", exc)
    # FRED counterparty count series — try active IDs first, then legacy names
    for candidate in ["RRPONTSYCN", "RRPONTSYDCOUNT", "RRPONTSYCT", "RRPONTSYCP"]:
        if out["rrp_counterparties"] is None:
            try:
                c = fred.get_series(candidate, observation_start=recent_days(14))
                out["rrp_counterparties"] = last_value(c)
            except Exception:
                pass  # try next candidate; log only if all fail
    if out["rrp_counterparties"] is None:
        _log_fetch_error("FRED:RRP_counterparties",
                         Exception("No counterparty count series available on FRED"))
    return out

def get_sofr_effr_spread_bps() -> Optional[float]:
    if not fred:
        return None
    try:
        sofr = fred.get_series("SOFR", observation_start=recent_days(45))
        effr = fred.get_series("EFFR", observation_start=recent_days(45))
        df   = pd.concat([sofr.rename("SOFR"), effr.rename("EFFR")], axis=1).dropna()
        if df.empty:
            return None
        # Both in percent → difference in pct pts → convert to bps
        return float((df["SOFR"].iloc[-1] - df["EFFR"].iloc[-1]) * 100.0)
    except Exception as exc:
        _log_fetch_error("FRED:SOFR-EFFR", exc)
        return None

def get_srf_usage_total() -> Optional[float]:
    """Standing Repo Facility usage (total accepted, USD) for the latest op day."""
    start, end = _last_bdays(14)
    candidates = [
        ("/api/repo/srf/results/search.json",   {"startDate": start, "endDate": end}),
        ("/api/repo/srf/search.json",            {"startDate": start, "endDate": end}),
        ("/api/repo/operations/search.json",     {"startDate": start, "endDate": end, "opType": "SRF"}),
    ]
    for path, params in candidates:
        j = _nyf_json(path, params)
        if not j:
            continue
        ops = (j.get("srf") or j.get("operations") or j.get("results") or [])
        if not isinstance(ops, list) or not ops:
            continue
        try:
            valid_ops = [x for x in ops if x.get("operationDate") or x.get("tradeDate")]
            if not valid_ops:
                continue
            last = max(valid_ops, key=lambda x: x.get("operationDate") or x.get("tradeDate") or "")
            for fld in ("totalAmtAccepted", "totalAccepted", "total_accepted", "accepted",
                        "totalAmtSubmitted"):
                raw = last.get(fld)
                if raw is not None:
                    v = float(raw)
                    # NY Fed amounts are in millions when < 1e6, else already in dollars
                    return v * 1e6 if v < 1e6 else v
        except Exception:
            continue
    return None

def get_vix_futures_m1_m2() -> Dict[str, Optional[float]]:
    """
    Prefer Nasdaq Data Link continuous futures (CBOE VX1/VX2).
    Falls back to spot VIX vs VIX3M if no key is configured.
    """
    out: Dict[str, Any] = {"m1": None, "m2": None, "fallback": False}
    if QUANDL_API_KEY:
        try:
            v1 = ndl.get("CHRIS/CBOE_VX1", rows=1)
            v2 = ndl.get("CHRIS/CBOE_VX2", rows=1)
            out["m1"] = float(pd.DataFrame(v1)["Settle"].iloc[-1])
            out["m2"] = float(pd.DataFrame(v2)["Settle"].iloc[-1])
            return out
        except Exception as exc:
            _log_fetch_error("NDL:CHRIS/CBOE_VX1-VX2", exc)
    try:
        vix   = yf.Ticker("^VIX").history(period="5d")["Close"].dropna()
        vix3m = yf.Ticker("^VIX3M").history(period="5d")["Close"].dropna()
        if not vix.empty and not vix3m.empty:
            out["m1"]       = float(vix.iloc[-1])
            out["m2"]       = float(vix3m.iloc[-1])
            out["fallback"] = True
            _stale_metrics.add("VIX curve (M1 vs M2)")
    except Exception as exc:
        _log_fetch_error("Yahoo:^VIX/^VIX3M", exc)
    return out

def _nyf_sec_lending_ops(days_back: int) -> list:
    start, end = _last_bdays(days_back)
    candidates = [
        ("/api/soma/securitieslending/results/search.json",    {"startDate": start, "endDate": end}),
        ("/api/omo/securitieslending/search.json",             {"startDate": start, "endDate": end}),
        ("/api/omo/securitieslending/operations/search.json",  {"startDate": start, "endDate": end}),
        ("/api/soma/securitieslending/operations/search.json", {"startDate": start, "endDate": end}),
    ]
    for path, params in candidates:
        j = _nyf_json(path, params)
        if not j:
            continue
        ops = j.get("securitiesLending") or j.get("operations") or j.get("results") or []
        if isinstance(ops, list) and ops:
            return ops
    return []


def _nyf_sec_lending_val(op: dict) -> Optional[float]:
    for fld in ("totalAmtAccepted", "totalAccepted", "total_accepted", "accepted", "amount"):
        raw = op.get(fld)
        if raw is not None:
            try:
                v = float(raw)
                return v * 1e6 if v < 1e6 else v
            except Exception:
                pass
    return None


def get_fed_securities_lending() -> Optional[float]:
    """SOMA Securities Lending accepted (USD) for the latest session."""
    ops = _nyf_sec_lending_ops(30)
    if not ops:
        return None
    try:
        valid_ops = [x for x in ops if x.get("operationDate") or x.get("tradeDate")]
        if not valid_ops:
            return None
        last = max(valid_ops, key=lambda x: x.get("operationDate") or x.get("tradeDate") or "")
        return _nyf_sec_lending_val(last)
    except Exception:
        return None


def get_fed_securities_lending_ma30() -> Optional[float]:
    """30-day simple average of SOMA Sec Lending accepted (USD)."""
    ops  = _nyf_sec_lending_ops(45)
    vals = [v for o in ops for v in [_nyf_sec_lending_val(o)] if v is not None]
    if not vals:
        return None
    return sum(vals[-30:]) / min(30, len(vals))


def get_primary_dealer_net_ust() -> Optional[float]:
    """NY Fed primary dealer net UST position (millions). Negative = net short duration."""
    start, end = _last_bdays(14)
    candidates = [
        ("/api/pd/get/all/dealer_positions.json", {"startDate": start, "endDate": end}),
        ("/api/pd/list/dealer_positions.json",    {"startDate": start, "endDate": end}),
    ]
    for path, params in candidates:
        j = _nyf_json(path, params)
        if not j:
            continue
        rows = j.get("pd") or j.get("dealerPositions") or j.get("results") or []
        if not isinstance(rows, list) or not rows:
            continue
        try:
            valid_rows = [x for x in rows if x.get("asOfDate") or x.get("date")]
            if not valid_rows:
                continue
            last = max(valid_rows, key=lambda x: x.get("asOfDate") or x.get("date") or "")
            for fld in ("netUSTreasuries", "netUST", "net_ust", "netPosition"):
                raw = last.get(fld)
                if raw is not None:
                    return float(raw)
        except Exception:
            continue
    return None

def _nyf_rate_rec(rate_type: str, secured: bool = True) -> Optional[Dict]:
    """Fetch latest NY Fed reference rate record. Returns raw dict or None."""
    seg = "secured" if secured else "unsecured"
    j = _nyf_json(f"/api/rates/{seg}/{rate_type}/last/1.json", {})
    if not j:
        return None
    rows = j.get("refRates", [])
    return rows[0] if rows else None


def get_sofr_volume_b() -> Optional[float]:
    """SOFR daily notional volume in billions (repo market depth indicator)."""
    rec = _nyf_rate_rec("sofr", secured=True)
    if rec is None:
        return None
    v = rec.get("volumeInBillions")
    return float(v) if v is not None else None


def get_sofr_bgcr_tgcr() -> Dict[str, Optional[float]]:
    """Fetch SOFR, BGCR, TGCR rates + volumes in one logical call."""
    out: Dict[str, Optional[float]] = {
        "sofr": None, "bgcr": None, "tgcr": None,
        "bgcr_vol": None, "tgcr_vol": None,
    }
    for key, rtype, secured in [
        ("sofr", "sofr", True), ("bgcr", "bgcr", True), ("tgcr", "tgcr", True),
    ]:
        rec = _nyf_rate_rec(rtype, secured=secured)
        if rec:
            out[key] = rec.get("percentRate")
            if key in ("bgcr", "tgcr"):
                out[f"{key}_vol"] = rec.get("volumeInBillions")
    return out








def get_ust_repo_fails() -> Optional[float]:
    """NY Fed daily UST fails-to-deliver/receive (USD). 3-path fallback chain."""
    start, end = _last_bdays(5)
    params = {"startDate": start, "endDate": end, "format": "json"}
    paths = [
        "/api/fails/results/search.json",
        "/api/fails/search.json",
        "/api/marketshare/results/fails/search.json",
    ]
    for path in paths:
        j = _nyf_json(path, params)
        if not j:
            continue
        rows = j.get("fails") or j.get("results") or j.get("data") or []
        if not isinstance(rows, list) or not rows:
            continue
        try:
            valid_rows = [x for x in rows
                         if x.get("effectiveDate") or x.get("tradeDate") or x.get("date")]
            if not valid_rows:
                continue
            last = max(valid_rows,
                       key=lambda x: x.get("effectiveDate") or x.get("tradeDate") or x.get("date") or "")
            for fld in ("fails", "totalFails", "failsAmount", "amount", "value"):
                raw = last.get(fld)
                if raw is not None:
                    return float(raw)
        except Exception:
            continue
    return None




def get_hy_oas() -> Optional[float]:
    if not fred:
        return None
    try:
        hy = fred.get_series("BAMLH0A0HYM2", observation_start=recent_days(60))
        return last_value(hy)
    except Exception as exc:
        _log_fetch_error("FRED:BAMLH0A0HYM2", exc)
        return None

def get_intraday_moves_tlt_tnx() -> Dict[str, Optional[float]]:
    out: Dict[str, Optional[float]] = {"tlt_pct": None, "tnx_bps": None}
    try:
        h_tlt = yf.Ticker("TLT").history(period="2d", interval="1d")
        if not h_tlt.empty:
            row = h_tlt.iloc[-1]
            out["tlt_pct"] = float((row["Close"] / row["Open"] - 1.0) * 100.0)
    except Exception as exc:
        _log_fetch_error("Yahoo:TLT", exc)
    try:
        h_tnx = yf.Ticker("^TNX").history(period="2d", interval="1d")
        if not h_tnx.empty and h_tnx.shape[0] >= 2:
            prev  = h_tnx["Close"].iloc[-2]
            last  = h_tnx["Close"].iloc[-1]
            # ^TNX is yield×10 (e.g. 45.00 == 4.50 %); delta in pct pts → bps
            out["tnx_bps"] = bps((float(last - prev) / 10.0) / 100.0)
        elif not h_tnx.empty:
            row = h_tnx.iloc[-1]
            out["tnx_bps"] = bps((float(row["Close"] - row["Open"]) / 10.0) / 100.0)
    except Exception as exc:
        _log_fetch_error("Yahoo:^TNX", exc)
    return out

def get_microstructure_flags() -> Dict[str, Any]:
    """Stub hooks for exchange microstructure — wire Polygon/IEX/FINRA TRF here."""
    return {
        "odd_closes":       None,
        "dark_pool_premium": None,
        "notes":            "Connect Polygon/IEX/Quiver/FINRA TRF here.",
    }

def _fetch_stooq_jgb10y(days_back: int = 60) -> Optional[pd.Series]:
    """Fetch JGB 10Y yield (daily) from stooq.com. Returns a Series indexed by date.
    Stooq ticker '10jpyb.b' is the standard Japan 10Y government bond yield."""
    try:
        d1 = (_today() - dt.timedelta(days=days_back)).strftime("%Y%m%d")
        d2 = _today().strftime("%Y%m%d")
        url = f"https://stooq.com/q/d/l/?s=10jpyb.b&d1={d1}&d2={d2}&i=d"
        resp = _session.get(url, timeout=HTTP_TIMEOUT)
        if not resp.ok:
            return None
        text = resp.text.strip()
        if not text or "Brak danych" in text or text.startswith("<"):
            return None
        from io import StringIO
        df = pd.read_csv(StringIO(text))
        # Stooq occasionally changes column casing — normalise defensively
        col_map = {c.lower(): c for c in df.columns}
        date_col  = col_map.get("date")
        close_col = col_map.get("close")
        if date_col is None or close_col is None:
            return None
        df[date_col] = pd.to_datetime(df[date_col], errors="coerce")
        df = df.dropna(subset=[date_col, close_col]).sort_values(date_col)
        if df.empty:
            return None
        return df.set_index(date_col)[close_col]
    except Exception as exc:
        _log_fetch_error("stooq:10jpyb.b", exc)
        return None


def get_jp10y() -> float | None:
    """Japan 10Y government bond yield (daily).
    Primary: stooq.com (free, daily, no API key).
    Fallback: FRED IRLTLT01JPM156N (monthly — stale by up to 6 weeks).
    """
    s = _fetch_stooq_jgb10y(days_back=10)
    if s is not None and not s.empty:
        last_date = s.index[-1].date()
        if (_today() - last_date).days <= 5:
            return float(s.iloc[-1])
    return get_fred_value("IRLTLT01JPM156N")

def get_usdjpy() -> float | None:
    try:
        h = yf.Ticker("JPY=X").history(period="7d")["Close"].dropna()
        return float(h.iloc[-1]) if not h.empty else None
    except Exception as exc:
        _log_fetch_error("Yahoo:JPY=X", exc)
        return None

def get_usdjpy_daily_pct() -> float | None:
    try:
        h = yf.Ticker("JPY=X").history(period="10d")["Close"].dropna()
        if len(h) < 2:
            return None
        return float((h.iloc[-1] / h.iloc[-2] - 1.0) * 100.0)
    except Exception as exc:
        _log_fetch_error("Yahoo:JPY=X(pct)", exc)
        return None

def get_us10y_jp10y_spread_bps() -> float | None:
    us10y = get_fred_value("DGS10")
    jp10y = get_jp10y()
    if us10y is None or jp10y is None:
        return None
    return float((us10y - jp10y) * 100.0)

# ---- Reserve plumbing ----
def get_tga_balance() -> float | None:
    """Treasury General Account balance (WTREGEN), millions → dollars."""
    val = get_fred_value("WTREGEN", lookback_days=30)
    return None if val is None else val * 1e6

def get_bank_reserves() -> float | None:
    """Reserve balances with Federal Reserve Banks (WRESBAL), millions → dollars."""
    val = get_fred_value("WRESBAL", lookback_days=30)
    return None if val is None else val * 1e6

def get_obfr_effr_spread_bps() -> float | None:
    """OBFR minus EFFR in bps. Widens when broader bank funding diverges from policy rate."""
    obfr = get_fred_value("OBFR")
    effr = get_fred_value("EFFR")
    if obfr is None or effr is None:
        return None
    return float((obfr - effr) * 100.0)

# ---- Credit ----
def get_ig_oas() -> float | None:
    """ICE BofA US Corporate (IG) OAS (BAMLC0A0CM), percent."""
    return get_fred_value("BAMLC0A0CM")

def get_cp_ted_spread_bps() -> float | None:
    """3M AA financial CP rate minus 3M T-bill (modern TED proxy), bps."""
    cp    = get_fred_value("DCPF3M")
    tbill = get_fred_value("DTB3")
    if cp is None or tbill is None:
        return None
    return float((cp - tbill) * 100.0)

# ---- Yield curve ----
def get_2s10s_bps() -> float | None:
    """10Y minus 2Y Treasury spread (T10Y2Y), bps. Negative = inverted."""
    val = get_fred_value("T10Y2Y")
    return None if val is None else float(val * 100.0)

def get_3m10y_bps() -> float | None:
    """10Y minus 3M Treasury spread (T10Y3M), bps. Fed's preferred recession indicator."""
    val = get_fred_value("T10Y3M")
    return None if val is None else float(val * 100.0)

# ---- Real rates / inflation ----
def get_10y_real_yield() -> float | None:
    """10Y TIPS real yield (DFII10), percent."""
    return get_fred_value("DFII10")

def get_10y_breakeven() -> float | None:
    """10Y breakeven inflation rate (T10YIE), percent."""
    return get_fred_value("T10YIE")

def get_mortgage_10y_spread_bps() -> float | None:
    """30Y mortgage rate minus 10Y Treasury, bps. Widens when MBS convexity hedging spills over."""
    mort  = get_fred_value("MORTGAGE30US", lookback_days=30)
    ust10 = get_fred_value("DGS10")
    if mort is None or ust10 is None:
        return None
    return float((mort - ust10) * 100.0)

# ---- Vol / tail risk ----
def get_vvix() -> float | None:
    """CBOE VVIX — volatility of VIX. Spikes before VIX does."""
    try:
        h = yf.Ticker("^VVIX").history(period="5d")["Close"].dropna()
        return float(h.iloc[-1]) if not h.empty else None
    except Exception as exc:
        _log_fetch_error("Yahoo:^VVIX", exc)
        return None

def get_skew() -> float | None:
    """CBOE SKEW — cost of OTM puts vs calls. Elevated = large players buying crash protection."""
    try:
        h = yf.Ticker("^SKEW").history(period="5d")["Close"].dropna()
        return float(h.iloc[-1]) if not h.empty else None
    except Exception as exc:
        _log_fetch_error("Yahoo:^SKEW", exc)
        return None

# ---- VIX front-end term structure ----
def get_vix_front_end() -> Dict[str, Optional[float]]:
    """VIX spot, VIX9D, and VIX1D from Yahoo Finance."""
    out: Dict[str, Optional[float]] = {"vix_spot": None, "vix9d": None, "vix1d": None}
    for key, ticker in [("vix_spot", "^VIX"), ("vix9d", "^VIX9D"), ("vix1d", "^VIX1D")]:
        try:
            h = yf.Ticker(ticker).history(period="5d")["Close"].dropna()
            if not h.empty:
                out[key] = float(h.iloc[-1])
        except Exception as exc:
            _log_fetch_error(f"Yahoo:{ticker}", exc)
    return out

# ---- Gold ----
def get_gold() -> Dict[str, Optional[float]]:
    """Gold continuous contract (GC=F) price and daily % change from Yahoo Finance."""
    out: Dict[str, Optional[float]] = {"price": None, "pct_chg": None}
    try:
        h = yf.Ticker("GC=F").history(period="10d")["Close"].dropna()
        if not h.empty:
            out["price"] = float(h.iloc[-1])
        if len(h) >= 2:
            out["pct_chg"] = float((h.iloc[-1] / h.iloc[-2] - 1.0) * 100.0)
    except Exception as exc:
        _log_fetch_error("Yahoo:GC=F", exc)
    return out

# ---- EM FX stress ----
def get_em_fx_daily_pct() -> Dict[str, Optional[float]]:
    """USD/TRY and USD/BRL daily % change. EM weakness = global dollar shortage signal."""
    out: Dict[str, Optional[float]] = {"usdtry": None, "usdbrl": None}
    for key, ticker in [("usdtry", "USDTRY=X"), ("usdbrl", "USDBRL=X")]:
        try:
            h = yf.Ticker(ticker).history(period="10d")["Close"].dropna()
            if len(h) >= 2:
                out[key] = float((h.iloc[-1] / h.iloc[-2] - 1.0) * 100.0)
        except Exception as exc:
            _log_fetch_error(f"Yahoo:{ticker}", exc)
    return out

# ---- Fed balance sheet WoW delta ----
def get_fed_bs_wow_delta() -> Optional[float]:
    """WoW change in Fed total assets (WALCL, millions USD). Negative = QT/drain."""
    if not fred:
        return None
    try:
        s = fred.get_series("WALCL", observation_start=recent_days(30)).dropna()
        if len(s) < 2:
            return None
        return (float(s.iloc[-1]) - float(s.iloc[-2])) * 1e6  # millions → dollars
    except Exception as exc:
        _log_fetch_error("FRED:WALCL", exc)
        return None

# ---- RRP WoW velocity ----
def get_rrp_wow_delta() -> Optional[float]:
    """WoW change in ON RRP (RRPONTSYD, billions USD). Large negative = cash draining."""
    if not fred:
        return None
    try:
        s = fred.get_series("RRPONTSYD", observation_start=recent_days(20)).dropna()
        if len(s) < 2:
            return None
        return (float(s.iloc[-1]) - float(s.iloc[-2])) * 1e9  # billions → dollars
    except Exception as exc:
        _log_fetch_error("FRED:RRPONTSYD(wow)", exc)
        return None

# ---- TGA WoW delta ----
def get_tga_wow_delta() -> Optional[float]:
    """WoW change in TGA (WTREGEN, millions USD). Large rise = reserve drain building."""
    if not fred:
        return None
    try:
        s = fred.get_series("WTREGEN", observation_start=recent_days(30)).dropna()
        if len(s) < 2:
            return None
        return (float(s.iloc[-1]) - float(s.iloc[-2])) * 1e6  # millions → dollars
    except Exception as exc:
        _log_fetch_error("FRED:WTREGEN(wow)", exc)
        return None

# ---- FRA-OIS proxy ----
def get_sofr90_effr_spread_bps() -> Optional[float]:
    """90-day SOFR compounded avg minus EFFR (bps). Proxy for FRA-OIS bank funding stress."""
    sofr90 = get_fred_value("SOFR90DAYAVG")
    effr   = get_fred_value("EFFR")
    if sofr90 is None or effr is None:
        return None
    return float((sofr90 - effr) * 100.0)

# ---- Equity breadth ----
def get_equity_breadth() -> Dict[str, Optional[float]]:
    """
    Breadth via RSP/SPY (equal- vs cap-weight S&P 500) and IWM/SPY (small/large cap).
    NYSE tick A/D is not available on free data feeds; these ETF ratios are the standard proxy.
    """
    out: Dict[str, Optional[float]] = {
        "rsp_spy_ratio": None,
        "rsp_spy_1m_pct": None,
        "iwm_spy_1m_pct": None,
    }

    def _hist(ticker: str) -> Optional[pd.Series]:
        try:
            h = yf.Ticker(ticker).history(period="30d")["Close"].dropna()
            return h if not h.empty else None
        except Exception as exc:
            _log_fetch_error(f"Yahoo:{ticker}(breadth)", exc)
            return None

    spy = _hist("SPY")
    if spy is None or len(spy) < 2:
        return out
    for key_ratio, key_pct, ticker in [
        ("rsp_spy_ratio", "rsp_spy_1m_pct", "RSP"),
        (None,            "iwm_spy_1m_pct", "IWM"),
    ]:
        h = _hist(ticker)
        if h is None or len(h) < 2:
            continue
        r_now  = float(h.iloc[-1]) / float(spy.iloc[-1])
        r_prev = float(h.iloc[0])  / float(spy.iloc[0])
        if key_ratio:
            out[key_ratio] = r_now
        out[key_pct] = (r_now / r_prev - 1.0) * 100.0
    return out

# ---- SPY put/call ratio ----
def get_spy_pcr() -> Optional[float]:
    """SPY front-month put/call volume ratio from yfinance options chain."""
    try:
        spy   = yf.Ticker("SPY")
        dates = spy.options
        if not dates:
            return None
        chain = spy.option_chain(dates[0])
        put_v  = chain.puts["volume"].dropna().sum()
        call_v = chain.calls["volume"].dropna().sum()
        return float(put_v / call_v) if call_v > 0 else None
    except Exception as exc:
        _log_fetch_error("Yahoo:SPY_PCR", exc)
        return None

# ---- JGB velocity ----
def get_jgb_10y_mom_bps() -> Optional[float]:
    """JGB 10Y 30-day change in bps using daily stooq data.
    Falls back to FRED monthly (coarse but better than nothing)."""
    s = _fetch_stooq_jgb10y(days_back=40)
    if s is not None and len(s) >= 2:
        return (float(s.iloc[-1]) - float(s.iloc[0])) * 100.0
    # Fallback: FRED monthly — MoM (stale, ~6 week lag)
    if not fred:
        return None
    try:
        fs = fred.get_series("IRLTLT01JPM156N", observation_start=recent_days(90)).dropna()
        if len(fs) >= 2:
            _stale_metrics.add("JGB 10Y velocity (MoM bps)")
            return (float(fs.iloc[-1]) - float(fs.iloc[-2])) * 100.0
    except Exception as exc:
        _log_fetch_error("FRED:IRLTLT01JPM156N(jgb_mom)", exc)
    return None

# ---- Nikkei 225 ----
def get_nikkei_daily_pct() -> Optional[float]:
    """Nikkei 225 daily % change. Falls when yen surges — carry unwind confirmation."""
    try:
        h = yf.Ticker("^N225").history(period="10d")["Close"].dropna()
        if len(h) >= 2:
            return float((h.iloc[-1] / h.iloc[-2] - 1.0) * 100.0)
    except Exception as exc:
        _log_fetch_error("Yahoo:^N225", exc)
    return None

# ---- EUR/JPY ----
def get_eurjpy_daily_pct() -> Optional[float]:
    """EUR/JPY daily % change. Yen strengthening vs EUR as well as USD = systemic carry unwind."""
    try:
        h = yf.Ticker("EURJPY=X").history(period="10d")["Close"].dropna()
        if len(h) >= 2:
            return float((h.iloc[-1] / h.iloc[-2] - 1.0) * 100.0)
    except Exception as exc:
        _log_fetch_error("Yahoo:EURJPY=X", exc)
    return None

def get_tga_daily() -> Optional[float]:
    try:
        r = _session.get(
            f"{FISCAL_DATA_BASE}/accounting/dts/dts_table_1/",
            params={
                "filter": "account_type:eq:Treasury General Account,is_parent_account:eq:true",
                "fields": "record_date,close_today_bal",
                "sort": "-record_date",
                "page[size]": "5",
            },
            timeout=HTTP_TIMEOUT,
        )
        if r.status_code != 200:
            return None
        data = r.json().get("data", [])
        if not data:
            return None
        raw = data[0].get("close_today_bal")
        return float(raw) * 1e6 if raw is not None else None
    except Exception as exc:
        _log_fetch_error("FiscalData:TGA_daily", exc)
        return None


def get_sofr_policy_slope_bps() -> Optional[float]:
    """SOFR 180-day avg minus EFFR in bps. Negative = rate cuts priced into the curve."""
    sofr180 = get_fred_value("SOFR180DAYAVG", lookback_days=10)
    effr    = get_fred_value("EFFR", lookback_days=10)
    if sofr180 is None or effr is None:
        return None
    return (sofr180 - effr) * 100.0


def get_cme_fedwatch_net_cuts() -> Optional[float]:
    """CME FedWatch probability-weighted net rate change (bps) across next 3 FOMC meetings."""
    try:
        r = _session.get(
            "https://www.cmegroup.com/CmeWS/mvc/MeetingProbs/GetLatestProbs.json",
            params={"tc": "ZQ"},
            headers={"Referer": "https://www.cmegroup.com/"},
            timeout=HTTP_TIMEOUT,
        )
        if r.status_code != 200:
            return None
        meetings = r.json().get("meetingProbs", r.json().get("probabilities", []))
        if not meetings:
            return None
        total = 0.0
        counted = 0
        for mtg in meetings[:3]:
            probs = mtg.get("probs") or mtg.get("probabilities") or {}
            if isinstance(probs, list):
                probs = {p.get("label", p.get("change", "0")): p.get("probability", p.get("prob", 0)) for p in probs}
            for delta_str, prob_val in probs.items():
                try:
                    total += float(str(delta_str).replace("+", "")) * float(prob_val) / 100.0
                    counted += 1
                except Exception:
                    continue
        return total if counted > 0 else None
    except Exception as exc:
        _log_fetch_error("CMEGroup:FedWatch", exc)
        return None


_COT_CONTRACTS = {
    "10Y_Treas": "10-YEAR U.S. TREASURY",
    "JPY":       "JAPANESE YEN",
    "SP500":     "E-MINI S&P 500",
    "Gold":      "GOLD",
    "EUR":       "EURO FX",
}


_COT_KW_PAT = re.compile(r"[^A-Za-z0-9 \-]")

def _fetch_cot_series(keyword: str, weeks: int = 156) -> List[float]:
    """Net non-commercial (speculative) position history for a contract keyword."""
    safe_kw = _COT_KW_PAT.sub("", keyword)[:64]
    since   = (_today() - dt.timedelta(weeks=weeks)).isoformat()
    nets    = []
    offset  = 0
    page    = 500
    try:
        while True:
            r = _session.get(
                f"{CFTC_BASE}/6dca-aqww.json",
                params={
                    "$where":  f"report_date_as_yyyy_mm_dd > '{since}' AND upper(market_and_exchange_names) like upper('%{safe_kw}%')",
                    "$order":  "report_date_as_yyyy_mm_dd ASC",
                    "$limit":  str(page),
                    "$offset": str(offset),
                },
                timeout=HTTP_TIMEOUT,
            )
            if r.status_code != 200:
                break
            batch = r.json()
            if not batch:
                break
            for row in batch:
                try:
                    lng = float(row.get("noncomm_positions_long_all") or 0)
                    sht = float(row.get("noncomm_positions_short_all") or 0)
                    nets.append(lng - sht)
                except Exception:
                    continue
            if len(batch) < page:
                break
            offset += page
        return nets
    except Exception as exc:
        _log_fetch_error(f"CFTC:COT:{keyword}", exc)
        return []


def get_cot_positioning() -> Dict[str, Dict[str, Optional[float]]]:
    out: Dict[str, Dict[str, Optional[float]]] = {}
    for key, kw in _COT_CONTRACTS.items():
        history = _fetch_cot_series(kw)
        if len(history) < 4:
            out[key] = {"net": None, "zscore": None}
        else:
            current = history[-1]
            out[key] = {"net": current, "zscore": _z_score(current, history[:-1])}
    return out


def get_treasury_auction_health() -> Dict[str, Dict[str, Optional[float]]]:
    """Latest auction BTC and indirect-bidder % for 2Y, 10Y, 30Y."""
    result: Dict[str, Dict[str, Optional[float]]] = {}
    for tenor, term in [("2Y", "2-Year"), ("10Y", "10-Year"), ("30Y", "30-Year")]:
        result[tenor] = {"btc": None, "indirect_pct": None, "date": None}
        for endpoint in [
            f"{FISCAL_DATA_BASE}/accounting/od/auction_data/",
            f"{FISCAL_DATA_BASE}/accounting/od/securities_auctions/",
        ]:
            try:
                r = _session.get(
                    endpoint,
                    params={
                        "filter": f"security_term:eq:{term}",
                        "sort": "-auction_date",
                        "page[size]": "1",
                    },
                    timeout=HTTP_TIMEOUT,
                )
                if r.status_code != 200:
                    continue
                data = r.json().get("data", [])
                if not data:
                    continue
                row = data[0]
                result[tenor]["date"] = row.get("auction_date") or row.get("issue_date")
                for f in ("bid_to_cover_ratio", "bid_to_cover", "bidToCover"):
                    if row.get(f) is not None:
                        result[tenor]["btc"] = _safe_float(row[f])
                        break
                for f in ("indirect_bid_pct_accepted", "indirect_accepted_pct",
                          "indirect_bid_pct", "indirectBidPct"):
                    if row.get(f) is not None:
                        result[tenor]["indirect_pct"] = _safe_float(row[f])
                        break
                break
            except Exception as exc:
                _log_fetch_error(f"FiscalData:auction/{tenor}", exc)
                continue
    return result


def get_credit_cliff_metrics() -> Dict[str, Optional[float]]:
    """BBB, B, CCC OAS and C&I loan tightening standards from FRED."""
    series = {
        "bbb_oas":    "BAMLC0A4CBBB",
        "b_oas":      "BAMLH0A2HYB",
        "ccc_oas":    "BAMLH0A3HYC",
        "bb_oas":     "BAMLH0A1HYBB",
        "ci_tight":   "DRTSCILM",
        "cc_tight":   "DRTSCLCC",
    }
    return {k: get_fred_value(v, lookback_days=90) for k, v in series.items()}


def get_ofr_fsi() -> Optional[float]:
    """OFR Financial Stress Index.
    FRED series OFRFSI was discontinued ~2024. Fetch directly from the OFR
    download CSV. Falls back to None — silent, no error logged for known outage."""
    try:
        resp = _session.get(
            "https://www.financialresearch.gov/financial-stress-index/data/fsi-data-download.csv",
            timeout=HTTP_TIMEOUT,
        )
        if not resp.ok:
            return None
        from io import StringIO
        df = pd.read_csv(StringIO(resp.text))
        # OFR CSV columns: Date, FSI (or similar)
        col_map = {c.strip().lower(): c for c in df.columns}
        date_col = col_map.get("date")
        fsi_col  = next((col_map[k] for k in col_map if "fsi" in k or "stress" in k), None)
        if date_col is None or fsi_col is None:
            return None
        df[date_col] = pd.to_datetime(df[date_col], errors="coerce")
        df = df.dropna(subset=[date_col, fsi_col]).sort_values(date_col)
        if df.empty:
            return None
        val = float(df[fsi_col].iloc[-1])
        _log_fetch_ok("OFR:FSI")
        return val
    except Exception as exc:
        _log_fetch_error("OFR:FSI", exc)
        return None

def get_anfci() -> Optional[float]:
    return get_fred_value("ANFCI", lookback_days=30)

def get_kcfsi() -> Optional[float]:
    return get_fred_value("KCFSI", lookback_days=30)


def get_initial_claims() -> Dict[str, Optional[float]]:
    return {
        "icsa":   get_fred_value("ICSA",   lookback_days=14),
        "ccsa":   get_fred_value("CCSA",   lookback_days=21),
        "ic4wma": get_fred_value("IC4WSA", lookback_days=14),
    }


def get_vol_risk_premium() -> Optional[float]:
    """VIX / 21-day realized vol of SPY. >2 = expensive protection; <1 = cheap."""
    try:
        h = yf.Ticker("SPY").history(period="30d")["Close"].dropna()
        if len(h) < 10:
            return None
        rets = h.pct_change().dropna()
        realized = float(rets.std() * math.sqrt(252) * 100)
        vix_h = yf.Ticker("^VIX").history(period="5d")["Close"].dropna()
        if vix_h.empty or realized == 0:
            return None
        return float(vix_h.iloc[-1]) / realized
    except Exception as exc:
        _log_fetch_error("Yahoo:VRP(SPY/VIX)", exc)
        return None


def get_skew_slope() -> Optional[float]:
    """SPX implied vol skew: IV of ~95% strike put minus ATM IV (approx from option chain)."""
    try:
        spx   = yf.Ticker("^SPX")
        dates = spx.options
        if not dates:
            return None
        chain = spx.option_chain(dates[0])
        puts  = chain.puts[["strike", "impliedVolatility"]].dropna()
        spot_h = yf.Ticker("^SPX").history(period="2d")["Close"].dropna()
        if spot_h.empty or puts.empty:
            return None
        spot  = float(spot_h.iloc[-1])
        atm   = puts.iloc[(puts["strike"] - spot).abs().argsort()[:1]]["impliedVolatility"].values[0]
        otm95 = puts.iloc[(puts["strike"] - spot * 0.95).abs().argsort()[:1]]["impliedVolatility"].values[0]
        return float((otm95 - atm) * 100)
    except Exception as exc:
        _log_fetch_error("Yahoo:SPX_skew_slope", exc)
        return None


def get_cip_proxy_bps() -> Optional[float]:
    """CIP deviation proxy using CME JPY futures (6J=F) as the 3-month USD/JPY forward.
    Formula: actual_fwd_premium_annualised - (US_3M - JP_3M) in bps.
    Negative = dollar cheaper in the forward market than IR parity predicts (dollar scarcity)."""
    try:
        # Spot USD/JPY (JPY=X is quoted as JPY per 1 USD on Yahoo)
        spot_h = yf.Ticker("JPY=X").history(period="5d", auto_adjust=False)["Close"].dropna()
        if spot_h.empty:
            return None
        usdjpy_spot = float(spot_h.iloc[-1])

        # CME JPY futures 6J=F — quoted as USD per JPY (e.g. 0.006399)
        # Convert: usdjpy_fwd = 1 / 6J=F price
        fwd_h = yf.Ticker("6J=F").history(period="5d", auto_adjust=False)["Close"].dropna()
        if fwd_h.empty:
            return None
        jpy_futures = float(fwd_h.iloc[-1])
        if jpy_futures <= 0:
            return None
        usdjpy_fwd = 1.0 / jpy_futures

        # Annualised forward premium (positive = USD appreciates in fwd mkt vs spot)
        # Nearest 6J contract is ~3 months out on average
        fwd_premium_pct = (usdjpy_fwd / usdjpy_spot - 1.0) * 4.0 * 100  # ×4 → annual %

        # Interest rate differential: CIP says fwd_premium ≈ r_USD - r_JPY
        us3m = get_fred_value("DTB3", lookback_days=10)
        jp3m = get_fred_value("IRSTCI01JPM156N", lookback_days=60)
        if us3m is None or jp3m is None:
            return None
        ir_diff = us3m - jp3m

        # CIP basis = actual fwd premium - IR differential
        # Negative = dollar cheaper in fwd mkt than IR parity predicts → dollar scarcity signal
        return (fwd_premium_pct - ir_diff) * 100  # % → bps
    except Exception as exc:
        _log_fetch_error("Yahoo:CIP_proxy(6J=F)", exc)
        return None


def get_wti_weekly_pct() -> Optional[float]:
    """WTI crude 5-day % change. Crash >10% = demand shock signal."""
    try:
        h = yf.Ticker("CL=F").history(period="10d")["Close"].dropna()
        if len(h) < 2:
            return None
        return float((h.iloc[-1] / h.iloc[-5 if len(h) >= 5 else 0] - 1.0) * 100)
    except Exception as exc:
        _log_fetch_error("Yahoo:CL=F(WTI)", exc)
        return get_fred_value("DCOILWTICO", lookback_days=10)


def get_copper_gold_ratio() -> Optional[float]:
    """Copper/Gold ratio (both in same unit basis). Falling = growth slowdown signal."""
    try:
        cu = yf.Ticker("HG=F").history(period="5d")["Close"].dropna()
        au = yf.Ticker("GC=F").history(period="5d")["Close"].dropna()
        if cu.empty or au.empty:
            return None
        return float(cu.iloc[-1]) / (float(au.iloc[-1]) / 400.0)
    except Exception as exc:
        _log_fetch_error("Yahoo:HG=F/GC=F(ratio)", exc)
        return None


def get_copper_gold_1m_pct() -> Optional[float]:
    """Copper/Gold ratio 1-month % change. Negative = growth pessimism building."""
    try:
        cu = yf.Ticker("HG=F").history(period="35d")["Close"].dropna()
        au = yf.Ticker("GC=F").history(period="35d")["Close"].dropna()
        if len(cu) < 5 or len(au) < 5:
            return None
        ratio_now  = float(cu.iloc[-1])  / float(au.iloc[-1])
        ratio_prev = float(cu.iloc[0])   / float(au.iloc[0])
        return (ratio_now / ratio_prev - 1.0) * 100
    except Exception as exc:
        _log_fetch_error("Yahoo:HG=F/GC=F(1m_pct)", exc)
        return None


def get_euro_hy_oas() -> Optional[float]:
    """ICE BofA Euro HY OAS (BAMLHE00EHYIOAS). Rising = European credit stress."""
    return get_fred_value("BAMLHE00EHYIOAS", lookback_days=60)


def get_emb_lqd_spread() -> Optional[float]:
    """EMB minus LQD 1-month return spread (%). EM sovereign underperformance = dollar shortage."""
    try:
        emb = yf.Ticker("EMB").history(period="35d")["Close"].dropna()
        lqd = yf.Ticker("LQD").history(period="35d")["Close"].dropna()
        if len(emb) < 5 or len(lqd) < 5:
            return None
        emb_ret = (float(emb.iloc[-1]) / float(emb.iloc[0]) - 1.0) * 100
        lqd_ret = (float(lqd.iloc[-1]) / float(lqd.iloc[0]) - 1.0) * 100
        return emb_ret - lqd_ret
    except Exception as exc:
        _log_fetch_error("Yahoo:EMB/LQD_spread", exc)
        return None










































































# ── Baltic Dry Index (BDRY ETF proxy) ────────────────────────────────────────
# BDI (Baltic Exchange) not available free on FRED/Yahoo. BDRY (Breakwave Dry
# Bulk Shipping ETF) is a tradeable proxy with high correlation to BDI.
def _get_bdry_series(days: int = 45) -> Optional[pd.Series]:
    try:
        h = yf.Ticker("BDRY").history(period=f"{days}d", auto_adjust=False)["Close"].dropna()
        return h if not h.empty else None
    except Exception:
        return None


def get_bdi() -> Optional[float]:
    s = _get_bdry_series(10)
    return float(s.iloc[-1]) if s is not None and len(s) else None


def get_bdi_1m_pct() -> Optional[float]:
    s = _get_bdry_series(45)
    if s is None or len(s) < 20:
        return None
    return (float(s.iloc[-1]) / float(s.iloc[-20]) - 1.0) * 100




# ── Cushing crude inventory (EIA API) ────────────────────────────────────────
# Requires free EIA_API_KEY — register at eia.gov/opendata/register.php
# Series: PET / W_EPC0_SAX_YCUOK_MBBL / weekly — Cushing OK ending crude stocks
EIA_BASE = "https://api.eia.gov/v2"


def _eia_key() -> str:
    """Env var takes priority; fall back to key stored in osint_config.json."""
    if EIA_API_KEY:
        return EIA_API_KEY
    try:
        return load_osint_config().get("sources", {}).get("cushing_eia", {}).get("api_key", "")
    except Exception:
        return ""


def _get_eia_cushing_series(n: int = 5) -> List[dict]:
    if not _eia_key():
        return []
    try:
        r = _session.get(
            f"{EIA_BASE}/petroleum/stoc/wstk/data/",
            params={
                "api_key":              _eia_key(),
                "facets[duoarea][]":    "Y35NY",
                "facets[product][]":    "EPC0",
                "frequency":            "weekly",
                "data[0]":              "value",
                "sort[0][column]":      "period",
                "sort[0][direction]":   "desc",
                "length":               str(n),
            },
            timeout=HTTP_TIMEOUT,
        )
        if r.status_code != 200:
            return []
        return r.json().get("response", {}).get("data", [])
    except Exception as exc:
        _log_fetch_error("EIA:Cushing_inventory", exc)
        return []


def get_cushing_inventory_mb() -> Optional[float]:
    rows = _get_eia_cushing_series(2)
    if not rows:
        return None
    try:
        return float(rows[0]["value"]) / 1000  # thousand bbls → million bbls
    except (KeyError, TypeError, ValueError):
        return None


def get_cushing_wow_delta() -> Optional[float]:
    rows = _get_eia_cushing_series(3)
    if len(rows) < 2:
        return None
    try:
        return (float(rows[0]["value"]) - float(rows[1]["value"])) / 1000
    except (KeyError, TypeError, ValueError):
        return None


def score_cushing(mb: Optional[float], wow_delta: Optional[float]) -> Signal:
    if mb is None:
        if not _eia_key():
            return Signal("N/A", "Cushing inventory: add EIA_API_KEY to .env or OSINT CONFIG tab (free: eia.gov/opendata/register.php)")
        return Signal("N/A", "Cushing inventory unavailable (EIA API error)")
    chg = f" ({wow_delta:+.1f}M bbl WoW)" if wow_delta is not None else ""
    if mb > 65:
        return Signal("AMBER", f"Cushing {mb:.1f}M bbl{chg} (>85% capacity -- price collapse risk)")
    if mb < 25:
        return Signal("RED",   f"Cushing {mb:.1f}M bbl{chg} (<33% capacity -- supply shock risk)")
    return Signal("GREEN", f"Cushing {mb:.1f}M bbl{chg}")


# ── DTS withholding tax receipts ─────────────────────────────────────────────
def _get_dts_withholding_raw(days: int = 25) -> List[float]:
    """Fetch daily withholding tax deposits from DTS. Returns list of values (millions)."""
    since = (_today() - dt.timedelta(days=days)).isoformat()
    for table in ("dts_table_3a", "dts_table_3"):
        try:
            r = _session.get(
                f"{FISCAL_DATA_BASE}/accounting/dts/{table}/",
                params={
                    "filter": (
                        "type_transaction_desc:eq:Taxes-Employment and Individual Income Taxes,"
                        f"record_date:gte:{since}"
                    ),
                    "fields": "record_date,today_deposit",
                    "sort": "record_date",
                    "page[size]": "50",
                },
                timeout=HTTP_TIMEOUT,
            )
            if r.status_code != 200:
                continue
            data = r.json().get("data", [])
            if not data:
                # some tables have different field names — try alternate filter
                r2 = _session.get(
                    f"{FISCAL_DATA_BASE}/accounting/dts/{table}/",
                    params={
                        "filter": f"record_date:gte:{since}",
                        "fields": "record_date,today_deposit,transaction_type",
                        "sort": "record_date",
                        "page[size]": "100",
                    },
                    timeout=HTTP_TIMEOUT,
                )
                if r2.status_code != 200:
                    continue
                data = [
                    row for row in r2.json().get("data", [])
                    if "employ" in str(row.get("transaction_type", "")).lower()
                    or "individual" in str(row.get("transaction_type", "")).lower()
                    or "withheld" in str(row.get("transaction_type", "")).lower()
                ]
            vals = []
            for row in data:
                raw = row.get("today_deposit")
                if raw is not None:
                    try:
                        vals.append(float(str(raw).replace(",", "")))
                    except (ValueError, TypeError):
                        pass
            if vals:
                return vals
        except Exception as exc:
            _log_fetch_error(f"FiscalData:DTS_withholding/{table}", exc)
            continue
    return []


def get_withholding_tax_wow_pct() -> Optional[float]:
    """Rolling 20-day sum of withheld tax WoW % change. Negative = employment contracting."""
    try:
        vals = _get_dts_withholding_raw(days=35)
        if len(vals) < 14:
            return None
        this_week  = sum(vals[-7:])
        prior_week = sum(vals[-14:-7])
        if prior_week == 0:
            return None
        return (this_week / prior_week - 1.0) * 100
    except Exception:
        return None




# ── Google Trends stress terms ───────────────────────────────────────────────
_TREND_TERMS = ["bank run", "margin call", "recession", "unemployment benefits", "mortgage rates"]
_GT_CACHE_PATH = Path(ROOT) / "data" / "google_trends_cache.json"
_GT_CACHE_TTL_HOURS = 12


def _save_gt_cache(data: dict) -> None:
    try:
        payload = {**data, "ts": dt.datetime.now(dt.timezone.utc).timestamp()}
        content = json.dumps(payload).encode()
        _GT_CACHE_PATH.write_bytes(content)
        sig = _sign_cache(content)
        if sig:
            _GT_CACHE_PATH.with_suffix(".sig").write_text(sig, encoding="ascii")
    except Exception:
        pass


def get_google_trends() -> Dict[str, Optional[float]]:
    """Z-score of latest week vs 52-week baseline for each enabled stress term. Cached per config TTL."""
    cfg     = load_osint_config()
    gt_cfg  = cfg.get("google_trends", {})
    if not gt_cfg.get("enabled", True):
        return {}
    ttl_hours   = float(gt_cfg.get("cache_hours", _GT_CACHE_TTL_HOURS))
    terms_cfg   = gt_cfg.get("terms", [])
    active_terms = [t["term"] for t in terms_cfg if t.get("enabled", True)] if terms_cfg else _TREND_TERMS

    out: Dict[str, Optional[float]] = {t.replace(" ", "_"): None for t in active_terms}

    # Check cache with configured TTL
    cached: dict = {}
    try:
        if _GT_CACHE_PATH.exists():
            content = _GT_CACHE_PATH.read_bytes()
            if not _verify_cache(content, _GT_CACHE_PATH.with_suffix(".sig")):
                _log_fetch_error("GT_CACHE:integrity", ValueError("HMAC mismatch — cache bypassed"))
            else:
                raw   = json.loads(content)
                age_h = (dt.datetime.now(dt.timezone.utc).timestamp() - raw.get("ts", 0)) / 3600
                if age_h < ttl_hours:
                    cached = {k: v for k, v in raw.items() if k != "ts"}
    except Exception:
        pass
    if cached:
        return {k: cached.get(k) for k in out}

    try:
        import time as _time
        import warnings
        from pytrends.request import TrendReq
        pytrends = TrendReq(hl="en-US", tz=360)
        for term in active_terms:
            key = term.replace(" ", "_")
            for _attempt in range(3):
                try:
                    pytrends.build_payload([term], timeframe="today 12-m", geo="US")
                    with warnings.catch_warnings():
                        warnings.simplefilter("ignore")
                        df = pytrends.interest_over_time()
                    if df.empty or term not in df.columns:
                        break
                    history = [float(x) for x in df[term].tolist()]
                    if len(history) >= 4:
                        out[key] = _z_score(history[-1], history[:-1])
                    _time.sleep(2.5)
                    break
                except Exception as exc:
                    exc_str = str(exc)
                    if "429" in exc_str or "too many" in exc_str.lower() or "rate" in exc_str.lower():
                        _backoff = 30 * (2 ** _attempt)  # 30s → 60s → 120s
                        _log_fetch_error(f"GoogleTrends:{term}:429_retry{_attempt}", exc)
                        _time.sleep(_backoff)
                    else:
                        _log_fetch_error(f"GoogleTrends:{term}", exc)
                        break
    except Exception as exc:
        _log_fetch_error("GoogleTrends:pytrends_import_or_init", exc)
    non_null = sum(1 for v in out.values() if v is not None)
    if non_null >= len(active_terms) // 2:
        _save_gt_cache(out)
    return out


def score_google_trends(scores: Dict[str, Optional[float]]) -> Signal:
    valid = {k: v for k, v in scores.items() if v is not None}
    if not valid:
        return Signal("N/A", "Google Trends unavailable (pytrends not installed or rate-limited)")
    # Build per-term threshold lookup from config
    cfg_terms = load_osint_config().get("google_trends", {}).get("terms", [])
    thresh: Dict[str, Tuple[float, float]] = {
        t["term"].replace(" ", "_"): (float(t.get("red_z", 2.0)), float(t.get("amber_z", 1.5)))
        for t in cfg_terms
    }
    _rank = {"RED": 3, "AMBER": 2, "GREEN": 1}
    worst_sig, worst_k, worst_z = "GREEN", next(iter(valid)), next(iter(valid.values()))
    for k, z in valid.items():
        red_z, amber_z = thresh.get(k, (2.0, 1.5))
        sig = "RED" if z > red_z else ("AMBER" if z > amber_z else "GREEN")
        if _rank[sig] > _rank[worst_sig]:
            worst_sig, worst_k, worst_z = sig, k, z
    label = worst_k.replace("_", " ")
    note  = "extreme spike" if worst_sig == "RED" else "elevated" if worst_sig == "AMBER" else "normal"
    return Signal(worst_sig, f"GT '{label}' z={worst_z:.1f} ({note})")


# ── CFPB bank complaint surge ────────────────────────────────────────────────
CFPB_BASE = "https://api.consumerfinance.gov/data/complaints"
# CFPB Elasticsearch search API — tries both known endpoint paths
_CFPB_PATHS = [
    "/",
    ".json",
]


def _cfpb_count(product: str, date_min: str, date_max: str) -> Optional[int]:
    params = {
        "product": product,
        "date_received_min": date_min,
        "date_received_max": date_max,
        "format": "json",
        "size": "0",
        "no_aggs": "false",
    }
    headers = {"Accept": "application/json", "User-Agent": _next_ua()}
    for suffix in _CFPB_PATHS:
        try:
            r = _session.get(f"{CFPB_BASE}{suffix}", params=params,
                             headers=headers, timeout=HTTP_TIMEOUT)
            if r.status_code != 200:
                continue
            ct = r.headers.get("content-type", "")
            if "json" not in ct:
                continue
            j = r.json()
            # Try multiple response shapes
            total = (j.get("hits", {}).get("total") or
                     j.get("hits", {}).get("total", {}).get("value") or
                     j.get("total", {}).get("value") or
                     j.get("count") or 0)
            if isinstance(total, dict):
                total = total.get("value", 0)
            return int(total or 0)
        except Exception as exc:
            _log_fetch_error(f"CFPB:complaint_count/{suffix}", exc)
            continue
    return None


def get_cfpb_wow_pct() -> Optional[float]:
    """WoW % change in checking/savings account complaints — depositor stress proxy."""
    today_s      = _today().isoformat()
    week_ago     = (_today() - dt.timedelta(days=7)).isoformat()
    two_weeks    = (_today() - dt.timedelta(days=14)).isoformat()
    this_week    = _cfpb_count("Checking or savings account", week_ago,    today_s)
    prior_week   = _cfpb_count("Checking or savings account", two_weeks,   week_ago)
    if this_week is None or prior_week is None or prior_week == 0:
        return None
    return (this_week / prior_week - 1.0) * 100




# ── BTC perpetual funding rate ───────────────────────────────────────────────
BINANCE_FAPI = "https://fapi.binance.com/fapi/v1"


def get_btc_funding_rate_ann_bps() -> Optional[float]:
    """Latest 8h BTC perp funding rate annualised in bps. Source: Binance public REST."""
    try:
        r = _session.get(
            f"{BINANCE_FAPI}/fundingRate",
            params={"symbol": "BTCUSDT", "limit": "1"},
            timeout=HTTP_TIMEOUT,
        )
        if r.status_code != 200:
            return None
        data = r.json()
        if not data:
            return None
        rate_8h = float(data[0].get("fundingRate", 0))
        # 3 fundings/day × 365 days × 100 (fraction→%) × 100 (%→bps)
        return rate_8h * 3 * 365 * 100 * 100
    except Exception as exc:
        _log_fetch_error("Binance:BTC_funding", exc)
        return None




# ── Zillow ZORI rent vs CPI shelter ──────────────────────────────────────────
ZILLOW_ZORI_URL = (
    "https://files.zillowstatic.com/research/public_csvs/zori/"
    "Metro_zori_uc_sfrcondomfr_sm_sa_month.csv"
)
_ZILLOW_CACHE = Path(ROOT) / "data" / "zillow_cache.csv"
_ZILLOW_CACHE_DAYS = 7


def get_zillow_rent_yoy() -> Optional[float]:
    """US national ZORI YoY %. Leads CPI Shelter by 12-18 months. Free CSV."""
    try:
        use_cache = (
            _ZILLOW_CACHE.exists()
            and (_today() - dt.date.fromtimestamp(_ZILLOW_CACHE.stat().st_mtime)).days < _ZILLOW_CACHE_DAYS
        )
        if use_cache:
            cached_bytes = _ZILLOW_CACHE.read_bytes()
            if not _verify_cache(cached_bytes, _ZILLOW_CACHE.with_suffix(".sig")):
                _log_fetch_error("ZILLOW_CACHE:integrity", ValueError("HMAC mismatch — cache bypassed"))
                use_cache = False
        if use_cache:
            _stale_metrics.add("Zillow rent vs CPI shelter lead")
            df = pd.read_csv(_ZILLOW_CACHE)
        else:
            df = pd.read_csv(ZILLOW_ZORI_URL)
            df.to_csv(_ZILLOW_CACHE, index=False)
            sig = _sign_cache(_ZILLOW_CACHE.read_bytes())
            if sig:
                _ZILLOW_CACHE.with_suffix(".sig").write_text(sig, encoding="ascii")
        # Search all early text columns for the "United States" national row
        us_row = pd.DataFrame()
        for col in ["RegionName", "region_name", "Name"] + list(df.columns[:5]):
            if col in df.columns:
                us_row = df[df[col].astype(str).str.strip().str.lower() == "united states"]
                if not us_row.empty:
                    break
        if us_row.empty:
            return None
        # date columns start after the first few metadata columns — find them
        date_cols = [c for c in df.columns if re.match(r"\d{4}-\d{2}", str(c))]
        if len(date_cols) < 13:
            return None
        vals = us_row[date_cols].iloc[0].dropna().values
        if len(vals) < 13:
            return None
        current = float(vals[-1])
        year_ago = float(vals[-13])
        if year_ago == 0:
            return None
        return (current / year_ago - 1.0) * 100
    except Exception as exc:
        _log_fetch_error("Zillow:ZORI_CSV", exc)
        return None


def get_cpi_shelter_yoy() -> Optional[float]:
    """CPI Shelter YoY % from FRED (CUSR0000SEHA is level — compute YoY)."""
    if fred is None:
        return None
    try:
        s = fred.get_series("CUSR0000SEHA",
                            observation_start=(_today() - dt.timedelta(days=430)).isoformat())
        s = s.dropna()
        if len(s) < 13:
            return None
        return (float(s.iloc[-1]) / float(s.iloc[-13]) - 1.0) * 100
    except Exception as exc:
        _log_fetch_error("FRED:CUSR0000SEHA(shelter)", exc)
        return None




# ── EDGAR going concern count ────────────────────────────────────────────────
EDGAR_EFTS = "https://efts.sec.gov/LATEST/search-index"


def _edgar_gc_count(start_date: str, end_date: str) -> Optional[int]:
    try:
        r = _session.get(
            EDGAR_EFTS,
            params={
                "q":         '"going concern"',
                "forms":     "10-K,10-Q",
                "dateRange": "custom",
                "startdt":   start_date,
                "enddt":     end_date,
            },
            timeout=HTTP_TIMEOUT,
        )
        if r.status_code != 200:
            return None
        j = r.json()
        total = (j.get("hits", {}).get("total", {}) or {})
        if isinstance(total, dict):
            return int(total.get("value", 0) or 0)
        return int(total or 0)
    except Exception as exc:
        _log_fetch_error("EDGAR:going_concern_count", exc)
        return None


def get_edgar_going_concern() -> Dict[str, Optional[float]]:
    """30-day count + prior-year same window (YoY) + 12-month average for z-score baseline."""
    end   = _today().isoformat()
    start = (_today() - dt.timedelta(days=30)).isoformat()
    count_30d = _edgar_gc_count(start, end)
    time.sleep(0.5)
    # Prior-year same 30-day window — controls for Q1/Q4 seasonal audit spikes
    py_end   = (_today() - dt.timedelta(days=365)).isoformat()
    py_start = (_today() - dt.timedelta(days=395)).isoformat()
    count_prior_year = _edgar_gc_count(py_start, py_end)
    time.sleep(0.5)
    # 12 monthly buckets for z-score baseline
    monthly = []
    for i in range(2, 14):
        m_end   = (_today() - dt.timedelta(days=30 * (i - 1))).isoformat()
        m_start = (_today() - dt.timedelta(days=30 * i)).isoformat()
        c = _edgar_gc_count(m_start, m_end)
        if c is not None:
            monthly.append(c)
        time.sleep(0.5)
    avg_12m = (sum(monthly) / len(monthly)) if monthly else None
    return {"count_30d": count_30d, "avg_12m": avg_12m, "count_prior_year": count_prior_year}




def get_auction_tail_bps() -> Dict[str, Optional[float]]:
    """Latest auction tail (high yield − when-issued yield) in bps for 2Y, 10Y, 30Y."""
    result: Dict[str, Optional[float]] = {"2Y": None, "10Y": None, "30Y": None}
    for tenor, term in [("2Y", "2-Year"), ("10Y", "10-Year"), ("30Y", "30-Year")]:
        for endpoint in [
            f"{FISCAL_DATA_BASE}/accounting/od/auction_data/",
            f"{FISCAL_DATA_BASE}/accounting/od/securities_auctions/",
        ]:
            try:
                r = _session.get(endpoint, params={
                    "filter": f"security_term:eq:{term}",
                    "sort": "-auction_date",
                    "page[size]": "1",
                }, timeout=HTTP_TIMEOUT)
                if r.status_code != 200:
                    continue
                data = r.json().get("data", [])
                if not data:
                    continue
                row = data[0]
                high: Optional[float] = None
                wi:   Optional[float] = None
                for f in ("high_yield", "high_rate", "highYield", "highRate"):
                    if row.get(f) is not None:
                        high = _safe_float(row[f])
                        break
                for f in ("when_issued_yield", "when_issued_rate", "whenIssuedYield",
                          "when_issued", "wi_yield"):
                    if row.get(f) is not None:
                        wi = _safe_float(row[f])
                        break
                if high is not None and wi is not None:
                    result[tenor] = (high - wi) * 100  # % → bps
                break
            except Exception as exc:
                _log_fetch_error(f"FiscalData:auction_tail/{tenor}", exc)
                continue
    return result




def get_congressional_trading_clusters() -> Dict[str, Any]:
    """
    Fetch 30d congressional trades from Senate + House Stock Watcher (both public, no key).
    Detects clusters: ≥4 different members buying/selling the same ticker within 10 days.
    Returns cluster_count, top_tickers, sell_dominated, raw_count.
    """
    result: Dict[str, Any] = {
        "cluster_count": None, "top_tickers": [], "sell_dominated": False, "raw_count": 0
    }
    cutoff = (_today() - dt.timedelta(days=30)).isoformat()[:10]
    raw: List[Dict[str, Any]] = []

    sources = [
        ("https://senatestockwatcher.com/api/senate_trading_data",
         "senator",  "ticker", "transaction_date", "type"),
        ("https://housestockwatcher.com/api/data",
         "representative", "ticker", "transaction_date", "transaction"),
    ]
    for url, name_field, ticker_field, date_field, type_field in sources:
        try:
            r = _session.get(url, timeout=HTTP_TIMEOUT + 8)
            if r.status_code != 200:
                continue
            data = r.json()
            trades = data if isinstance(data, list) else data.get("data", [])
            for t in trades:
                date_val = (t.get(date_field) or "")[:10]
                if date_val < cutoff:
                    continue
                raw.append({
                    "member":  t.get(name_field, ""),
                    "ticker":  (t.get(ticker_field) or "").upper().strip(),
                    "date":    date_val,
                    "tx_type": (t.get(type_field) or "").upper(),
                })
        except Exception as exc:
            _log_fetch_error(f"CongressTrades:{url[:40]}", exc)

    result["raw_count"] = len(raw)
    if not raw:
        return result

    # Cluster detection: per ticker, count distinct members per direction
    from collections import defaultdict as _dd
    buy_members:  Dict[str, set] = _dd(set)
    sell_members: Dict[str, set] = _dd(set)
    for t in raw:
        tk = t["ticker"]
        if not tk or tk in ("", "--", "N/A"):
            continue
        tx = t["tx_type"]
        member = t["member"]
        if any(w in tx for w in ("PURCHASE", "BUY", "FULL")):
            buy_members[tk].add(member)
        elif any(w in tx for w in ("SALE", "SELL", "EXCHANGE")):
            sell_members[tk].add(member)

    buy_clusters  = {tk: len(m) for tk, m in buy_members.items()  if len(m) >= 4}
    sell_clusters = {tk: len(m) for tk, m in sell_members.items() if len(m) >= 4}
    all_clusters  = {**buy_clusters, **sell_clusters}

    result["cluster_count"] = len(all_clusters)
    result["sell_dominated"] = len(sell_clusters) > len(buy_clusters)
    result["top_tickers"] = sorted(
        all_clusters, key=lambda k: all_clusters[k], reverse=True
    )[:5]
    _log_fetch_ok("CongressTrades:clusters")
    return result




_HAWKISH_WORDS = [
    "persistent inflation", "further firming", "insufficiently restrictive",
    "tightening", "above-target", "price stability", "upside risk",
    "hike", "reduce inflation", "overshoot", "restrictive stance",
]
_DOVISH_WORDS = [
    "cooling", "easing", "modestly below", "room to cut",
    "below target", "downside risk", "labor market slowing",
    "gradual reduction", "rate cut", "accommodative",
]
_FOMC_CACHE: Dict[str, Any] = {}


def get_fomc_nlp_score() -> Dict[str, Any]:
    """Fetch latest FOMC statement HTML, run VADER + keyword bias."""
    result: Dict[str, Any] = {"score": None, "doc_date": None, "excerpt": ""}
    if _vader is None:
        result["doc_date"] = "vader_missing"
        return result
    if _FOMC_CACHE.get("score") is not None:
        return _FOMC_CACHE
    try:
        cal_r = _session.get(
            "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm",
            timeout=15,
        )
        urls = re.findall(
            r'href="(/monetarypolicy/(?:files/)?monetary\d{8}[^"]*\.htm)"',
            cal_r.text,
        )
        if not urls:
            return result
        doc_url = "https://www.federalreserve.gov" + urls[0]
        doc_r   = _session.get(doc_url, timeout=15)
        m_date  = re.search(r"(\d{8})", urls[0])
        result["doc_date"] = m_date.group(1) if m_date else "unknown"

        from html.parser import HTMLParser

        class _TextExtractor(HTMLParser):
            def __init__(self):
                super().__init__()
                self.parts: List[str] = []
                self._in = False
            def handle_starttag(self, tag, attrs):  # noqa: ARG002
                self._in = tag in ("p", "div", "li")
            def handle_endtag(self, tag):
                if tag in ("p", "div", "li"):
                    self._in = False
            def handle_data(self, data):
                if self._in:
                    s = data.strip()
                    if len(s) > 25:
                        self.parts.append(s)

        ex = _TextExtractor()
        ex.feed(doc_r.text)
        sentences = [s for s in ex.parts if len(s) > 20][:120]
        if not sentences:
            return result

        bias = 0
        for sent in sentences:
            sl = sent.lower()
            bias += sum(1 for w in _HAWKISH_WORDS if w in sl)
            bias -= sum(1 for w in _DOVISH_WORDS  if w in sl)

        sample  = " ".join(sentences[:60])
        vader_c = _vader.polarity_scores(sample)["compound"]
        norm_b  = max(-1.0, min(1.0, bias / 10.0))
        combined = 0.6 * norm_b + 0.4 * vader_c
        result["score"]   = round(combined, 3)
        result["excerpt"] = sentences[0][:100] if sentences else ""
        _FOMC_CACHE.update(result)
    except Exception as exc:
        _log_fetch_error("FederalReserve:FOMC_NLP", exc)
    return result




_FINRA_BASKET = {
    "AAPL", "MSFT", "AMZN", "NVDA", "GOOGL", "META", "TSLA",
    "JPM", "UNH", "V", "XOM", "MA", "HD", "CVX", "ABBV", "MRK", "LLY",
    "PG", "AVGO", "KO", "PEP", "COST", "BAC", "MCD", "WMT", "CRM", "ACN",
    "ORCL", "NFLX", "ADBE", "TXN", "INTC", "AMD", "QCOM", "AMAT", "INTU",
    "AMGN", "GILD", "REGN", "BMY", "PFE", "JNJ", "ABT", "UPS", "CAT",
    "DE", "HON", "RTX",
}


def get_finra_short_ratio() -> Dict[str, Any]:
    """Download FINRA REGSHO CNMSshvol file; compute short/total ratio for S&P basket."""
    result: Dict[str, Any] = {"ratio": None, "date": None}
    for delta in range(1, 8):
        day = _today() - dt.timedelta(days=delta)
        if day.weekday() >= 5:
            continue
        ds  = day.strftime("%Y%m%d")
        url = f"https://cdn.finra.org/equity/regsho/daily/CNMSshvol{ds}.txt"
        try:
            r = _session.get(url, timeout=HTTP_TIMEOUT)
            if r.status_code != 200:
                continue
            total_short = 0.0
            total_vol   = 0.0
            for line in r.text.strip().splitlines()[1:]:
                parts = line.split("|")
                if len(parts) < 4:
                    continue
                sym  = parts[0].strip()
                svol = _safe_float(parts[1]) or 0.0
                tvol = _safe_float(parts[3]) or 0.0
                if sym in _FINRA_BASKET and tvol > 0:
                    total_short += svol
                    total_vol   += tvol
            if total_vol > 0:
                result["ratio"] = total_short / total_vol
                result["date"]  = day.isoformat()
            break
        except Exception as exc:
            _log_fetch_error(f"FINRA:REGSHO:{ds}", exc)
            continue
    return result


def get_finra_ats_dark_pool_share() -> Optional[float]:
    """
    ATS (dark pool) % of total US equity volume. FINRA OTC Transparency weekly data.

    Published weekly with ~1-week lag. Returns share as fraction (0.0–1.0) or None.
    Tries the FINRA OTC Transparency API; returns None if endpoint is unavailable.
    """
    today = _today()
    # Last completed trading week ends on Friday; lag back one more week for FINRA publication
    days_since_fri = (today.weekday() - 4) % 7   # 0 on Friday, 1 on Saturday, …
    week_end   = today - dt.timedelta(days=days_since_fri + 7)  # prior Friday
    week_start = week_end - dt.timedelta(days=4)                 # prior Monday

    candidates = [
        ("https://otctransparency.finra.org/otctransparency/api/ats-data/detail",
         {"tierCategory": "S1", "startDate": week_start.isoformat(), "endDate": week_end.isoformat()}),
        ("https://otctransparency.finra.org/otctransparency/api/ats-data/detail",
         {"tierCategory": "S1", "weekDate": week_end.isoformat()}),
        ("https://otctransparency.finra.org/api/ats-data/detail",
         {"tierCategory": "S1", "startDate": week_start.isoformat(), "endDate": week_end.isoformat()}),
    ]
    for url, params in candidates:
        try:
            r = _session.get(url, params=params, timeout=HTTP_TIMEOUT)
            if r.status_code != 200:
                continue
            data = r.json()
            rows = data if isinstance(data, list) else data.get("data", data.get("results", []))
            if not isinstance(rows, list) or not rows:
                continue
            # Sum ATS shares and total market shares across all ATS entries for the week
            total_ats = total_mkt = 0.0
            for row in rows:
                ats = _safe_float(row.get("atsShareQuantity") or row.get("totalShares")
                                  or row.get("shareVolume"))
                mkt = _safe_float(row.get("totalMarketShareQuantity")
                                  or row.get("totalMarketShares"))
                if ats:
                    total_ats += ats
                if mkt:
                    total_mkt += mkt
            if total_mkt > 0:
                _log_fetch_ok("FINRA:ATS_dark_pool")
                return total_ats / total_mkt
            # Fallback: try direct pct field
            for row in rows:
                pct = _safe_float(row.get("atsMarketSharePct") or row.get("marketShare")
                                  or row.get("sharePct"))
                if pct is not None:
                    _log_fetch_ok("FINRA:ATS_dark_pool_pct")
                    return pct / 100 if pct > 1.0 else pct
        except Exception as exc:
            _log_fetch_error("FINRA:ATS_dark_pool", exc)
    return None


def get_insider_cluster_count() -> Dict[str, Any]:
    """EDGAR EFTS: Form 4 filings last 14d — find companies with ≥3 insider disposals."""
    result: Dict[str, Any] = {"cluster_count": None, "companies": []}
    start_dt = (_today() - dt.timedelta(days=14)).isoformat()
    end_dt   = _today().isoformat()
    try:
        r = _session.get(
            "https://efts.sec.gov/LATEST/search-index",
            params={
                "q":         "\"disposal\" OR \"disposed of\"",
                "dateRange": "custom",
                "startdt":   start_dt,
                "enddt":     end_dt,
                "forms":     "4",
            },
            headers={"User-Agent": _next_identified_ua()},
            timeout=15,
        )
        if r.status_code != 200:
            r = _session.get(
                "https://efts.sec.gov/LATEST/search-index",
                params={"forms": "4", "dateRange": "custom",
                        "startdt": start_dt, "enddt": end_dt},
                headers=headers,
                timeout=15,
            )
        if r.status_code != 200:
            return result
        hits = r.json().get("hits", {}).get("hits", [])
        company_filers: Dict[str, set] = {}
        for f in hits:
            src    = f.get("_source", {})
            entity = (src.get("entity_name") or src.get("company_name") or
                      src.get("issuerName") or "")
            filer  = (src.get("display_names") or [""])[0]
            if entity:
                company_filers.setdefault(entity, set()).add(filer)
        clusters = {co: len(ins) for co, ins in company_filers.items() if len(ins) >= 3}
        result["cluster_count"] = len(clusters)
        result["companies"] = sorted(clusters.keys(),
                                     key=lambda c: clusters[c], reverse=True)[:5]
    except Exception as exc:
        _log_fetch_error("EDGAR:Form4_insider_clusters", exc)
    return result




WATCH_ACCOUNTS = ["ryancohen", "TheRoaringKitty", "michaeljburry"]
_NITTER_INSTANCES = [
    "https://nitter.net",
    "https://nitter.poast.org",
    "https://nitter.catsarch.com",
    "https://nitter.privacydev.net",
]


def _pick_nitter_instance() -> str:
    """Return healthiest Nitter instance from nitter_health table; fall back to first in list."""
    try:
        with db_connect() as con:
            row = con.execute(
                "SELECT instance FROM nitter_health WHERE fail_count <= 5 "
                "ORDER BY fail_count ASC, last_ok_at DESC LIMIT 1"
            ).fetchone()
        if row:
            return row[0]
    except Exception:
        pass
    return _NITTER_INSTANCES[0]


def _record_nitter_result(instance: str, ok: bool) -> None:
    """Update nitter_health after a fetch attempt."""
    try:
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        with db_connect() as con:
            if ok:
                con.execute(
                    "INSERT INTO nitter_health (instance, last_ok_at, fail_count, updated_at) "
                    "VALUES (?,?,0,?) ON CONFLICT(instance) DO UPDATE SET "
                    "last_ok_at=excluded.last_ok_at, fail_count=0, updated_at=excluded.updated_at",
                    (instance, now, now),
                )
            else:
                con.execute(
                    "INSERT INTO nitter_health (instance, fail_count, updated_at) "
                    "VALUES (?,1,?) ON CONFLICT(instance) DO UPDATE SET "
                    "fail_count=fail_count+1, updated_at=excluded.updated_at",
                    (instance, now),
                )
    except Exception:
        pass


def _fetch_nitter_rss(username: str) -> List[Dict[str, str]]:
    try:
        import feedparser as _fp
    except ImportError:
        return []
    preferred = _pick_nitter_instance()
    ordered   = [preferred] + [b for b in _NITTER_INSTANCES if b != preferred]
    for base in ordered:
        try:
            r = _session.get(f"{base}/{username}/rss", timeout=10)
            if r.status_code != 200:
                _record_nitter_result(base, ok=False)
                continue
            feed = _fp.parse(r.text)
            posts = []
            for entry in (feed.entries or [])[:20]:
                posts.append({
                    "author":    username,
                    "tweet_id":  entry.get("id", ""),
                    "text":      re.sub(r"<[^>]+>", " ", str(entry.get("summary") or entry.get("title") or "")).strip(),
                    "posted_at": entry.get("published", ""),
                })
            if posts:
                _record_nitter_result(base, ok=True)
                return posts
            _record_nitter_result(base, ok=False)
        except Exception as exc:
            _record_nitter_result(base, ok=False)
            _log_fetch_error(f"Nitter:{base}/{username}", exc)
            continue
    return []


def get_twitter_watch_posts() -> Dict[str, Any]:
    """Fetch nitter RSS for watch accounts; store in DB; return 24h count + VADER."""
    result: Dict[str, Any] = {"new_24h": 0, "vader_compound": None, "latest_author": None}
    texts_24h: List[str] = []
    cutoff = _today() - dt.timedelta(days=1)
    try:
        con = db_connect()
        con.execute("""
            CREATE TABLE IF NOT EXISTS tweet_watch (
              tw_id       INTEGER PRIMARY KEY AUTOINCREMENT,
              author      TEXT NOT NULL,
              tweet_id    TEXT UNIQUE,
              text        TEXT,
              posted_at   TEXT,
              fetched_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
              vader_score REAL
            )
        """)
        for username in WATCH_ACCOUNTS:
            posts = _fetch_nitter_rss(username)
            for p in posts:
                vader_s = _sentiment_compound(p["text"])
                try:
                    con.execute(
                        "INSERT OR IGNORE INTO tweet_watch "
                        "(author, tweet_id, text, posted_at, vader_score) VALUES (?,?,?,?,?)",
                        (p["author"], p["tweet_id"], p["text"], p["posted_at"], vader_s),
                    )
                except Exception:
                    pass
                try:
                    import email.utils as _eu
                    pd_obj = _eu.parsedate_to_datetime(p["posted_at"])
                    if pd_obj.date() >= cutoff:
                        result["new_24h"] += 1
                        result["latest_author"] = username
                        texts_24h.append(p["text"])
                except Exception:
                    pass
        con.commit()
        con.close()
        if texts_24h:
            result["vader_compound"] = _sentiment_compound(" ".join(texts_24h))
    except Exception as exc:
        _log_fetch_error("Nitter:tweet_watch_db", exc)
    return result




def get_eia_grid_demand() -> Dict[str, Any]:
    """7-day electricity demand vs YoY baseline (CISO + PJM + MISO) via EIA API."""
    result: Dict[str, Any] = {"yoy_pct": None, "note": ""}
    if not EIA_API_KEY:
        result["note"] = "EIA_API_KEY not set"
        return result
    try:
        def _fetch_mwh(start: dt.date, end: dt.date) -> Optional[float]:
            total = 0.0
            found = 0
            for region in ("CISO", "PJM", "MISO"):
                try:
                    r = _session.get(
                        "https://api.eia.gov/v2/electricity/rto/region-data/data/",
                        params={
                            "api_key": EIA_API_KEY,
                            "frequency": "hourly",
                            "data[0]": "value",
                            "facets[type][]": "D",
                            "facets[respondent][]": region,
                            "sort[0][column]": "period",
                            "sort[0][direction]": "desc",
                            "start": start.strftime("%Y-%m-%dT00"),
                            "end":   end.strftime("%Y-%m-%dT23"),
                            "length": "500",
                        },
                        timeout=15,
                    )
                    if r.status_code != 200:
                        continue
                    vals = [_safe_float(row.get("value")) for row in
                            r.json().get("response", {}).get("data", [])]
                    vals = [v for v in vals if v is not None and v > 0]
                    if vals:
                        total += sum(vals)
                        found += 1
                except Exception:
                    continue
            return total if found > 0 else None

        recent = _fetch_mwh(_today() - dt.timedelta(days=7),   _today())
        prior  = _fetch_mwh(_today() - dt.timedelta(days=372), _today() - dt.timedelta(days=365))
        if recent is not None and prior is not None and prior > 0:
            result["yoy_pct"] = (recent - prior) / prior * 100
            result["note"]    = f"CISO+PJM+MISO 7d Δ{result['yoy_pct']:+.1f}%"
    except Exception as e:
        result["note"] = str(e)[:80]
    return result




_REDDIT_SUBS = [
    ("wallstreetbets", 0.40),
    ("Superstonk",     0.30),
    ("stocks",         0.20),
    ("economics",      0.10),
]
_reddit_hist: List[float] = []


def get_reddit_sentiment() -> Dict[str, Any]:
    """Pull last 100 posts from 4 finance subreddits; return weighted VADER compound."""
    result: Dict[str, Any] = {"compound": None, "z_score": None, "post_count": 0}
    weighted = 0.0
    total_w  = 0.0
    total_p  = 0
    try:
        for sub, weight in _REDDIT_SUBS:
            r = _session.get(
                f"https://www.reddit.com/r/{sub}/new.json",
                params={"limit": 100, "raw_json": 1},
                headers={"User-Agent": _next_identified_ua()},
                timeout=10,
            )
            if r.status_code != 200:
                continue
            posts = r.json().get("data", {}).get("children", [])
            texts = [
                f"{p['data'].get('title','')} {p['data'].get('selftext','')}".strip()[:500]
                for p in posts
            ]
            if not texts:
                continue
            c = _sentiment_compound(" ".join(texts[:40]))
            if c is None:
                continue
            weighted += c * weight
            total_w  += weight
            total_p  += len(texts)
        if total_w > 0:
            composite = weighted / total_w
            result["compound"]   = composite
            result["post_count"] = total_p
            _reddit_hist.append(composite)
            if len(_reddit_hist) > 90:
                _reddit_hist.pop(0)
            result["z_score"] = _z_score(composite, _reddit_hist[:-1]) if len(_reddit_hist) >= 4 else None
    except Exception as exc:
        _log_fetch_error("Reddit:financial_sentiment", exc)
    return result




_AIS_CHOKEPOINTS = {
    "malacca": {"lat": (1.0, 3.5), "lon": (102.5, 105.5)},
    "la_lb":   {"lat": (32.5, 34.5), "lon": (-119.0, -117.0)},
}


async def _collect_ais_async(api_key: str, duration_s: int = 30) -> Dict[str, int]:
    counts: Dict[str, int] = {cp: 0 for cp in _AIS_CHOKEPOINTS}
    try:
        import websockets as _ws
        import asyncio as _aio
        seen: set = set()
        sub_msg = {
            "APIKey": api_key,
            "BoundingBoxes": [
                [[box["lat"][0], box["lon"][0]], [box["lat"][1], box["lon"][1]]]
                for box in _AIS_CHOKEPOINTS.values()
            ],
        }
        async with _ws.connect("wss://stream.aisstream.io/v0/stream") as ws:
            await ws.send(json.dumps(sub_msg))
            deadline = _aio.get_event_loop().time() + duration_s
            while _aio.get_event_loop().time() < deadline:
                try:
                    msg  = await _aio.wait_for(ws.recv(), timeout=5)
                    data = json.loads(msg)
                    mmsi = data.get("MetaData", {}).get("MMSI") or ""
                    lat  = data.get("MetaData", {}).get("latitude")
                    lon  = data.get("MetaData", {}).get("longitude")
                    if mmsi and lat is not None and lon is not None and mmsi not in seen:
                        seen.add(mmsi)
                        for cp, box in _AIS_CHOKEPOINTS.items():
                            if (box["lat"][0] <= lat <= box["lat"][1] and
                                    box["lon"][0] <= lon <= box["lon"][1]):
                                counts[cp] += 1
                except Exception:
                    continue
    except Exception:
        pass
    return counts


def get_ais_vessel_count() -> Dict[str, Any]:
    """30-second AIS sampling window; persist to DB; ratio vs 30d median."""
    result: Dict[str, Any] = {"counts": {}, "ratios": {}, "note": ""}
    if not _AIS_API_KEY:
        result["note"] = "AIS_API_KEY not set (aisstream.io free)"
        return result
    try:
        import asyncio as _aio
        loop   = _aio.new_event_loop()
        counts = loop.run_until_complete(_collect_ais_async(_AIS_API_KEY, 30))
        loop.close()
        result["counts"] = counts
        con = db_connect()
        con.execute("""
            CREATE TABLE IF NOT EXISTS ais_snapshots (
              snap_id      INTEGER PRIMARY KEY AUTOINCREMENT,
              snap_date    DATE NOT NULL,
              chokepoint   TEXT NOT NULL,
              vessel_count INTEGER,
              created_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
              UNIQUE(snap_date, chokepoint)
            )
        """)
        for cp, cnt in counts.items():
            con.execute("""
                INSERT INTO ais_snapshots (snap_date, chokepoint, vessel_count) VALUES (?,?,?)
                ON CONFLICT(snap_date, chokepoint) DO UPDATE SET vessel_count=excluded.vessel_count
            """, (_today().isoformat(), cp, cnt))
        for cp, cnt in counts.items():
            rows = con.execute("""
                SELECT vessel_count FROM ais_snapshots
                WHERE chokepoint=? AND snap_date < ? ORDER BY snap_date DESC LIMIT 30
            """, (cp, _today().isoformat())).fetchall()
            hist = sorted([r[0] for r in rows if r[0] is not None])
            if hist:
                median = hist[len(hist) // 2]
                result["ratios"][cp] = cnt / median if median > 0 else None
        con.commit()
        con.close()
    except Exception as e:
        result["note"] = str(e)[:80]
    return result




_CPI_BLS_SERIES = {
    "eggs":        "APU0000702111",
    "chicken":     "APU0000703112",
    "ground_beef": "APU0000702421",
    "bread":       "APU0000FS1101",
    "whole_milk":  "APU0000FF1101",
}


def get_cpi_basket_yoy() -> Dict[str, Any]:
    """BLS retail food prices + EIA gasoline YoY basket.
    Uses v2 API (with registered key) for server-side pct_change; falls back to v1 manual calc."""
    result: Dict[str, Any] = {"yoy_pct": None, "note": "", "n_items": 0}
    yoy_changes: List[float] = []
    # v2 requires a key; batch size is 25 (vs 3 for v1)
    use_v2 = bool(_BLS_API_KEY)
    endpoint = (
        "https://api.bls.gov/publicAPI/v2/timeseries/data/"
        if use_v2 else
        "https://api.bls.gov/publicAPI/v1/timeseries/data/"
    )
    batch_sz = 25 if use_v2 else 3
    try:
        series_ids = list(_CPI_BLS_SERIES.values())
        for i in range(0, len(series_ids), batch_sz):
            batch   = series_ids[i:i + batch_sz]
            payload: Dict[str, Any] = {
                "seriesid":  batch,
                "startyear": str(_today().year - 1),
                "endyear":   str(_today().year),
            }
            if _BLS_API_KEY:
                payload["registrationkey"] = _BLS_API_KEY
            if use_v2:
                payload["calculations"] = True   # adds net_change + pct_change to each datapoint
            try:
                r = _session.post(
                    endpoint,
                    json=payload,
                    headers={"Content-Type": "application/json"},
                    timeout=15,
                )
                if r.status_code != 200:
                    _log_fetch_error("BLS:CPI_basket", Exception(f"HTTP {r.status_code}"))
                    continue
                for series in r.json().get("Results", {}).get("series", []):
                    pts = series.get("data", [])
                    if not pts:
                        continue
                    # v2: prefer server-computed pct_change (12M net)
                    calcs = pts[0].get("calculations", {})
                    pct = _safe_float((calcs.get("pct_changes") or {}).get("12"))
                    if pct is not None:
                        yoy_changes.append(pct)
                        continue
                    # v1 fallback: manual 12-month calc
                    cur = _safe_float(pts[0].get("value"))
                    yr  = _safe_float(pts[12].get("value")) if len(pts) > 12 else None
                    if cur and yr and yr > 0:
                        yoy_changes.append((cur - yr) / yr * 100)
            except Exception as exc:
                _log_fetch_error("BLS:CPI_basket_batch", exc)
        # Add EIA gasoline YoY
        if EIA_API_KEY:
            try:
                r = _session.get(
                    "https://api.eia.gov/v2/petroleum/pri/gnd/data/",
                    params={
                        "api_key": EIA_API_KEY,
                        "frequency": "weekly",
                        "data[0]": "value",
                        "facets[product][]": "EPM0",
                        "facets[duoarea][]": "NUS",
                        "sort[0][column]": "period",
                        "sort[0][direction]": "desc",
                        "length": "56",
                    },
                    timeout=15,
                )
                if r.status_code == 200:
                    pts = r.json().get("response", {}).get("data", [])
                    cur_g = _safe_float(pts[0].get("value")) if pts else None
                    yr_g  = _safe_float(pts[52].get("value")) if len(pts) >= 53 else None
                    if cur_g and yr_g and yr_g > 0:
                        yoy_changes.append((cur_g - yr_g) / yr_g * 100)
            except Exception:
                pass
        if yoy_changes:
            result["yoy_pct"] = sum(yoy_changes) / len(yoy_changes)
            result["n_items"] = len(yoy_changes)
            result["note"]    = f"{len(yoy_changes)}-item basket"
    except Exception as e:
        result["note"] = str(e)[:80]
    return result




def get_underwear_index() -> Dict[str, Any]:
    """Read HBI quarterly revenue YoY from sec_financials DB (run sec_scraper.py for HBI)."""
    result: Dict[str, Any] = {"yoy_pct": None, "note": ""}
    try:
        con = db_connect()
        tbl = con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='sec_financials'"
        ).fetchone()
        if not tbl:
            result["note"] = "sec_financials not found — run sec_scraper.py"
            con.close()
            return result
        rows = con.execute("""
            SELECT sf.period_end, sf.value_num
            FROM sec_financials sf
            JOIN sec_filings fil ON sf.filing_id = fil.filing_id
            WHERE fil.ticker = 'HBI'
              AND sf.concept = 'revenue'
              AND sf.form_type IN ('10-Q', '10-K')
              AND (sf.fiscal_period IS NULL OR sf.fiscal_period NOT LIKE 'FY%')
            ORDER BY sf.period_end DESC
            LIMIT 8
        """).fetchall()
        con.close()
        if len(rows) < 5:
            result["note"] = f"Insufficient HBI data ({len(rows)} qtrs) — run sec_scraper.py"
            return result
        cur_rev = rows[0][1]
        yr_rev  = rows[4][1]
        if cur_rev and yr_rev and yr_rev > 0:
            result["yoy_pct"] = (cur_rev - yr_rev) / yr_rev * 100
            result["note"]    = f"HBI Q rev ${cur_rev/1e9:.2f}B vs ${yr_rev/1e9:.2f}B YoY"
    except Exception as e:
        result["note"] = str(e)[:80]
    return result




_steam_hist: List[float] = []


def get_steam_players() -> Optional[float]:
    """Fetch total Steam concurrent players (appid=0 = platform total)."""
    try:
        r = _session.get(
            "https://api.steampowered.com/ISteamUserStats/GetNumberOfCurrentPlayers/v1/",
            params={"appid": 0},
            timeout=10,
        )
        if r.status_code == 200:
            cnt = _safe_float(r.json().get("response", {}).get("player_count"))
            return cnt if cnt and cnt > 0 else None
    except Exception as exc:
        _log_fetch_error("Steam:concurrent_players", exc)
    return None


def score_steam_players(count: Optional[float]) -> Signal:
    if count is None:
        return Signal("N/A", "Steam player count unavailable")
    _steam_hist.append(count)
    if len(_steam_hist) > 90:
        _steam_hist.pop(0)
    z = _z_score(count, _steam_hist[:-1]) if len(_steam_hist) >= 4 else None
    detail = f"Steam concurrent {count / 1e6:.2f}M players"
    if z is not None:
        detail += f" (z={z:+.1f})"
        if z > 3.5:
            return Signal("RED",   detail + " [extreme spike — stay-home signal]")
        if z > 2.5:
            return Signal("AMBER", detail + " [above-normal]")
    return Signal("GREEN", detail)


def get_bee_colony_loss() -> Dict[str, Any]:
    """Annual honey bee colony loss count from USDA NASS QuickStats API."""
    result: Dict[str, Any] = {"loss_count": None, "year": None, "note": ""}
    if not _NASS_API_KEY:
        result["note"] = "NASS_API_KEY not set (quickstats.nass.usda.gov/api/)"
        return result
    try:
        r = _session.get(
            "https://quickstats.nass.usda.gov/api/api_GET/",
            params={
                "key":              _NASS_API_KEY,
                "source_desc":      "SURVEY",
                "sector_desc":      "ANIMALS & PRODUCTS",
                "group_desc":       "SPECIALTY",
                "commodity_desc":   "HONEY",
                "statisticcat_desc":"COLONIES, LOST",
                "freq_desc":        "ANNUAL",
                "agg_level_desc":   "NATIONAL",
                "format":           "JSON",
            },
            timeout=15,
        )
        if r.status_code != 200:
            result["note"] = f"NASS API HTTP {r.status_code}"
            return result
        records = r.json().get("data", [])
        if not records:
            result["note"] = "No colony loss records returned"
            return result
        records.sort(key=lambda x: x.get("year", "0"), reverse=True)
        rec = records[0]
        val = _safe_float(rec.get("Value", "").replace(",", ""))
        if val is not None:
            result["loss_count"] = val
            result["year"]       = rec.get("year")
            result["note"]       = f"{val:,.0f} colonies lost ({rec.get('year')})"
    except Exception as e:
        result["note"] = str(e)[:80]
    return result




def get_fdic_failures_90d() -> Optional[int]:
    """FDIC bank closure count last 90 days via BankFind Suite REST API. No auth."""
    cutoff = (_today() - dt.timedelta(days=90)).strftime("%Y-%m-%d")
    try:
        r = _session.get(
            "https://banks.data.fdic.gov/api/failures",
            params={"filters": f"FAILDATE:[{cutoff} TO *]",
                    "fields": "CERT,NAME,FAILDATE", "limit": "100"},
            timeout=HTTP_TIMEOUT,
        )
        if r.status_code == 200:
            return int(r.json().get("meta", {}).get("total", 0))
    except Exception as exc:
        _log_fetch_error("FDIC:bank_failures", exc)
    return None




def get_cnn_fear_greed() -> Optional[float]:
    """CNN Fear & Greed equity composite (0-100) from scrapeable dataviz endpoint."""
    try:
        date_str = _today().strftime("%Y-%m-%d")
        r = _session.get(
            f"https://production.dataviz.cnn.io/index/fearandgreed/graphdata/{date_str}",
            timeout=HTTP_TIMEOUT,
        )
        if r.status_code == 200:
            score = r.json().get("fear_and_greed", {}).get("score")
            if score is not None:
                return float(score)
    except Exception as exc:
        _log_fetch_error("CNN:fear_and_greed", exc)
    return None




def get_crypto_fear_greed() -> Optional[float]:
    """Crypto Fear & Greed index (0-100) from alternative.me. No auth, no key."""
    try:
        r = _session.get(
            "https://api.alternative.me/fng/?limit=1&format=json",
            timeout=HTTP_TIMEOUT,
        )
        if r.status_code == 200:
            data = r.json().get("data", [])
            if data:
                return float(data[0]["value"])
    except Exception as exc:
        _log_fetch_error("Alternative.me:crypto_fear_greed", exc)
    return None




def get_defi_tvl_wow_pct() -> Optional[float]:
    """DeFiLlama total TVL WoW % change. Completely free, no auth."""
    try:
        r = _session.get("https://api.llama.fi/v2/historicalChainTvl", timeout=HTTP_TIMEOUT)
        if r.status_code == 200:
            data = r.json()
            if len(data) >= 8:
                latest   = float(data[-1]["tvl"])
                week_ago = float(data[-8]["tvl"])
                if week_ago > 0:
                    return (latest - week_ago) / week_ago * 100
    except Exception as exc:
        _log_fetch_error("DeFiLlama:TVL_wow", exc)
    return None




def get_mempool_fee_rate() -> Optional[float]:
    """BTC mempool fastest-fee in sat/vB from mempool.space. No key, no rate limit."""
    try:
        r = _session.get(
            "https://mempool.space/api/v1/fees/recommended",
            timeout=HTTP_TIMEOUT,
        )
        if r.status_code == 200:
            return float(r.json().get("fastestFee", 0))
    except Exception as exc:
        _log_fetch_error("mempool.space:fee_rate", exc)
    return None




_stocktwits_hist: List[float] = []


def get_stocktwits_gme_sentiment() -> Optional[float]:
    """StockTwits GME stream bullish% from latest 30 messages. No auth required."""
    try:
        r = _session.get(
            "https://api.stocktwits.com/api/2/streams/symbol/GME.json",
            timeout=HTTP_TIMEOUT,
        )
        if r.status_code == 200:
            messages = r.json().get("messages", [])
            sentiments = [
                m.get("entities", {}).get("sentiment", {}).get("basic")
                for m in messages
                if m.get("entities", {}).get("sentiment")
            ]
            if sentiments:
                bull_pct = sentiments.count("Bullish") / len(sentiments) * 100
                _stocktwits_hist.append(bull_pct)
                if len(_stocktwits_hist) > 14:
                    _stocktwits_hist.pop(0)
                return bull_pct
    except Exception as exc:
        _log_fetch_error("StockTwits:GME_sentiment", exc)
    return None


def score_stocktwits_gme(bull_pct: Optional[float]) -> Signal:
    if bull_pct is None:
        return Signal("N/A", "StockTwits GME sentiment unavailable")
    ma = mean(_stocktwits_hist) if _stocktwits_hist else bull_pct
    if bull_pct < 20:
        return Signal("RED",   f"StockTwits GME: {bull_pct:.0f}% bullish — extreme bearish positioning")
    if bull_pct < 35:
        return Signal("AMBER", f"StockTwits GME: {bull_pct:.0f}% bullish (14d avg {ma:.0f}%)")
    if bull_pct > 80:
        return Signal("AMBER", f"StockTwits GME: {bull_pct:.0f}% bullish — crowded (reversal risk)")
    return Signal("GREEN",     f"StockTwits GME: {bull_pct:.0f}% bullish (14d avg {ma:.0f}%)")


def _get_wiki_views(article: str, days: int = 14) -> Optional[List[int]]:
    """Fetch daily Wikipedia page views. No auth, no key."""
    end   = _today()
    start = _today() - dt.timedelta(days=days)
    url = (
        f"https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article"
        f"/en.wikipedia/all-access/all-agents/{article}/daily"
        f"/{start.strftime('%Y%m%d')}/{end.strftime('%Y%m%d')}"
    )
    try:
        r = _session.get(url, timeout=HTTP_TIMEOUT)
        if r.status_code == 200:
            return [x["views"] for x in r.json().get("items", [])]
    except Exception as exc:
        _log_fetch_error(f"Wikipedia:{article}_views", exc)
    return None


def get_wiki_stress_views_wow() -> Optional[float]:
    """Combined Wikipedia views WoW% for Financial_crisis + Bank_run + Recession."""
    articles = ["Financial_crisis", "Bank_run", "Recession"]
    this_wk = last_wk = found = 0
    for art in articles:
        views = _get_wiki_views(art, days=14)
        if views and len(views) >= 14:
            this_wk += sum(views[7:])
            last_wk  += sum(views[:7])
            found    += 1
    if found == 0 or last_wk == 0:
        return None
    return (this_wk - last_wk) / last_wk * 100




def get_wiki_gme_views_wow() -> Optional[float]:
    """Wikipedia 'GameStop' article views WoW % change."""
    views = _get_wiki_views("GameStop", days=14)
    if views and len(views) >= 14:
        this_wk = sum(views[7:])
        last_wk = sum(views[:7])
        if last_wk > 0:
            return (this_wk - last_wk) / last_wk * 100
    return None




def get_tsa_throughput_wow_pct() -> Optional[float]:
    """TSA checkpoint throughput WoW % (same-weekday comparison). Free CSV/HTML."""
    try:
        r = _session.get(
            "https://www.tsa.gov/travel/passenger-volumes",
            timeout=HTTP_TIMEOUT,
        )
        if r.status_code != 200:
            return None
        tables = pd.read_html(r.text)
        if not tables:
            return None
        df = tables[0]
        df.columns = [str(c) for c in df.columns]
        year_cols = [c for c in df.columns if c.isdigit() and int(c) >= 2023]
        if not year_cols:
            return None
        latest_col = max(year_cols)
        df[latest_col] = pd.to_numeric(
            df[latest_col].astype(str).str.replace(",", ""), errors="coerce"
        )
        valid = df[latest_col].dropna()
        if len(valid) >= 8:
            cur  = float(valid.iloc[-1])
            prev = float(valid.iloc[-8])   # same weekday prior week
            if prev > 0:
                return (cur - prev) / prev * 100
    except Exception as exc:
        _log_fetch_error("TSA:throughput_wow", exc)
    return None




def get_github_gme_commits() -> Optional[int]:
    """Count public GitHub commits across GameStop org repos in last 30 days."""
    since   = (_today() - dt.timedelta(days=30)).strftime("%Y-%m-%dT00:00:00Z")
    _gh_accept = "application/vnd.github+json"
    for org in ("GameStop", "gamestop-corp", "gamestop"):
        try:
            resp = _session.get(
                f"https://api.github.com/orgs/{org}/repos",
                headers={"Accept": _gh_accept},
                timeout=HTTP_TIMEOUT,
            )
            if resp.status_code != 200:
                continue
            total = 0
            for repo in resp.json()[:10]:
                c = _session.get(
                    f"https://api.github.com/repos/{org}/{repo['name']}/commits",
                    params={"since": since, "per_page": "100"},
                    headers={"Accept": _gh_accept},
                    timeout=HTTP_TIMEOUT,
                )
                if c.status_code == 200:
                    total += len(c.json())
            return total
        except Exception as exc:
            _log_fetch_error(f"GitHub:GME_commits/{org}", exc)
            continue
    return None   # org not found




# ── GME FTD: SEC semi-monthly fails-to-deliver data ──────────────────────────
def get_gme_ftd() -> Dict[str, Any]:
    """Latest GME FTD from SEC FINRA semi-monthly zip files.
    Publication lag is ~2 weeks; falls back across recent months automatically.
    Returns: {"ftd_shares": int|None, "notional": float|None, "settlement_date": str}
    """
    import zipfile, io

    today   = _today()

    # Candidate (year, month, half) tuples, newest first — look back ~2 months
    candidates: List[Tuple[int, int, str]] = []
    y, m = today.year, today.month
    for _ in range(4):
        candidates.append((y, m, "b"))
        candidates.append((y, m, "a"))
        m -= 1
        if m == 0:
            m, y = 12, y - 1

    for yr, mo, half in candidates:
        url = (f"https://www.sec.gov/files/data/fails-deliver-data/"
               f"cnsfails{yr:04d}{mo:02d}{half}.zip")
        try:
            resp = _session.get(url, headers={"User-Agent": _next_identified_ua()}, timeout=30)
            if resp.status_code != 200:
                continue
            with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
                names = zf.namelist()
                fname = next((n for n in names if n.lower().endswith(".txt")), names[0])
                txt   = zf.read(fname).decode("latin-1")

            gme_rows: List[List[str]] = []
            for line in txt.splitlines():
                parts = line.split("|")
                if len(parts) >= 5 and parts[2].strip().upper() == "GME":
                    gme_rows.append(parts)

            if not gme_rows:
                continue

            gme_rows.sort(key=lambda p: p[0])
            latest      = gme_rows[-1]
            settle_date = latest[0].strip()
            ftd_qty     = int(latest[3].strip())
            try:
                price = float(latest[5].strip()) if len(latest) > 5 else 0.0
            except (ValueError, IndexError):
                price = 0.0
            notional = ftd_qty * price

            _log_fetch_ok(f"SEC:FTD:{yr:04d}{mo:02d}{half}")
            return {"ftd_shares": ftd_qty, "notional": notional, "settlement_date": settle_date}

        except Exception as exc:
            _log_fetch_error(f"SEC:FTD:{yr:04d}{mo:02d}{half}", exc)
            continue

    return {"ftd_shares": None, "notional": None, "settlement_date": ""}




def get_cuts_priced_in() -> Optional[float]:
    """Number of 25bp cuts priced in over 3-month horizon via SOFR90DAYAVG vs EFFR."""
    effr    = get_fred_value("EFFR",          lookback_days=5)
    sofr_3m = get_fred_value("SOFR90DAYAVG",  lookback_days=5)
    if effr is None or sofr_3m is None:
        return None
    return (effr - sofr_3m) / 0.25   # negative of (sofr_3m - effr) / 0.25




def get_bank_stress_proxy() -> Dict[str, Optional[float]]:
    """XLF 30d implied vol / 30d realized vol ratio, plus FRED deposit flow."""
    result: Dict[str, Optional[float]] = {"iv_rv_ratio": None, "deposit_wow_pct": None}
    try:
        xlf = yf.Ticker("XLF")
        hist = xlf.history(period="45d", auto_adjust=True)["Close"].dropna()
        if len(hist) >= 20:
            rv_30d = hist.pct_change().dropna().tail(20).std() * (252 ** 0.5) * 100
            opts = xlf.options
            if opts:
                exp = opts[0]
                chain = xlf.option_chain(exp)
                atm_idx = (chain.calls["strike"] - float(hist.iloc[-1])).abs().idxmin()
                iv_30d = chain.calls.loc[atm_idx, "impliedVolatility"] * 100
                if rv_30d > 0:
                    result["iv_rv_ratio"] = iv_30d / rv_30d
    except Exception as exc:
        _log_fetch_error("Yahoo:XLF_IV_RV", exc)
    try:
        # FRED DPSACBW027SBOG: commercial bank deposits (weekly, SA, billions)
        # Fetch 60-day window to get at least 2 distinct weekly prints
        if fred:
            dep_series = fred.get_series("DPSACBW027SBOG", observation_start=recent_days(60))
            dep_cur, dep_prev = last_two_values(dep_series)
            if dep_cur is not None and dep_prev is not None and dep_prev != 0:
                result["deposit_wow_pct"] = (dep_cur / dep_prev - 1.0) * 100
    except Exception as exc:
        _log_fetch_error("FRED:DPSACBW027SBOG", exc)
    return result




_REVISION_SAMPLE = [
    "JPM", "BAC", "GS", "MS", "C", "WFC", "XOM", "CVX", "AAPL", "MSFT",
    "AMZN", "GOOGL", "META", "NVDA", "TSLA", "HD", "WMT", "PG", "JNJ", "UNH",
    "LLY", "ABBV", "MRK", "PFE", "TMO", "COST", "AVGO", "V", "MA", "PYPL",
    "NFLX", "DIS", "SBUX", "MCD", "NKE", "MMM", "HON", "CAT", "DE", "BA",
    "RTX", "LMT", "GE", "UPS", "FDX", "CSX", "NSC", "D", "SO", "NEE",
]


def get_earnings_revision_breadth() -> Optional[float]:
    """Fraction of S&P sample tickers with analyst mean target lower than prior month.

    Uses yfinance analyst_price_targets (no API key required).
    Returns fraction 0-1 with downward revisions; None if <20 tickers succeed.
    """
    downs, total = 0, 0
    for ticker in _REVISION_SAMPLE:
        try:
            t = yf.Ticker(ticker)
            tgt = t.analyst_price_targets
            if tgt is None or not hasattr(tgt, "mean") or not hasattr(tgt, "low"):
                continue
            cur = getattr(tgt, "mean", None)
            prev = getattr(tgt, "low", None)   # 'low' is the 12-month low target
            if cur is None or prev is None:
                continue
            total += 1
            # Use current price as reference; if mean target fell vs current, count
            price = t.info.get("currentPrice") or t.info.get("regularMarketPrice")
            if price and cur < float(price):
                downs += 1
        except Exception:
            continue
    if total < 20:
        return None
    return downs / total


# (url, credibility_weight) — primary sources 3x, aggregators 1x
_NEWS_RSS_FEEDS: list[tuple[str, float]] = [
    ("https://www.ft.com/rss/home/uk",                                                          3.0),
    ("https://feeds.a.dj.com/rss/RSSMarketsMain.xml",                                           3.0),
    ("https://www.wsj.com/xml/rss/3_7085.xml",                                                  3.0),
    ("https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=10000664",     2.0),
    ("https://www.marketwatch.com/rss/topstories",                                              1.5),
    ("https://finance.yahoo.com/rss/topfinstories",                                             1.0),
    ("https://www.investing.com/rss/news_285.rss",                                              1.0),
    ("https://rss.app/feeds/markets.xml",                                                       0.5),
]

_news_cache: Dict[str, Any] = {}   # keyed by date string

def get_financial_news_sentiment() -> Dict[str, Any]:
    """
    Aggregate RSS headlines from 8 financial feeds → compound sentiment score.
    Cached per calendar day. Returns dict with compound, n_headlines,
    top_bearish, top_bullish.
    """
    today_key = _today().isoformat()
    if _news_cache.get("date") == today_key and _news_cache.get("result"):
        return _news_cache["result"]

    try:
        import feedparser
    except ImportError:
        _log_fetch_error("NEWS_RSS:import", ImportError("pip install feedparser"))
        return {}

    headlines: list[tuple[str, float, float]] = []  # (text, compound, weight)
    seen_titles: set[str] = set()

    for url, weight in _NEWS_RSS_FEEDS:
        try:
            r = _session.get(url, timeout=HTTP_TIMEOUT)
            feed = feedparser.parse(r.text)
            for entry in feed.entries[:15]:
                title = entry.get("title", "").strip()
                if not title:
                    continue
                # dedup: normalize title to lower-alphanum fingerprint
                fp = "".join(c for c in title.lower() if c.isalnum())[:60]
                if fp in seen_titles:
                    continue
                seen_titles.add(fp)
                text = title + " " + entry.get("summary", "")[:200]
                score = _sentiment_compound(text.strip())
                if score is not None:
                    headlines.append((title, score, weight))
        except Exception as exc:
            _log_fetch_error(f"NEWS_RSS:{url[:40]}", exc)

    if not headlines:
        return {}

    total_weight = sum(w for _, _, w in headlines)
    compound = sum(s * w for _, s, w in headlines) / total_weight
    sorted_headlines = sorted(headlines, key=lambda x: x[1])
    result = {
        "compound":    round(compound, 4),
        "n_headlines": len(headlines),
        "top_bearish": [t for t, _, _ in sorted_headlines[:3]],
        "top_bullish": [t for t, _, _ in reversed(sorted_headlines[-3:])],
    }
    _news_cache["date"]   = today_key
    _news_cache["result"] = result
    _log_fetch_ok("NEWS_RSS:sentiment")
    return result


def get_edgar_auditor_surge() -> Dict[str, Any]:
    """
    Compare unique reporting entities in going-concern filings this 30d vs prior 30d.
    Uses EDGAR full-text search API — no metagoofil needed, structured data is richer.
    Returns new_entities, entity_count, entity_count_prior, top_new.
    """
    result: Dict[str, Any] = {
        "new_entities": [], "entity_count": None,
        "entity_count_prior": None, "top_new": [],
    }

    def _fetch_entities(date_start: str, date_end: str) -> set:
        try:
            r = _session.get(
                "https://efts.sec.gov/LATEST/search-index?q=%22going+concern%22"
                f"&dateRange=custom&startdt={date_start}&enddt={date_end}"
                "&forms=10-K,10-Q,8-K&hits.hits._source=file_date,entity_name",
                timeout=HTTP_TIMEOUT,
                headers={"User-Agent": _next_identified_ua()},
            )
            if r.status_code != 200:
                return set()
            hits = r.json().get("hits", {}).get("hits", [])
            return {h.get("_source", {}).get("entity_name", "") for h in hits
                    if h.get("_source", {}).get("entity_name")}
        except Exception as exc:
            _log_fetch_error("EDGAR:auditor_surge", exc)
            return set()

    today      = _today()
    now_end    = today.isoformat()
    now_start  = (today - dt.timedelta(days=30)).isoformat()
    prev_end   = (today - dt.timedelta(days=31)).isoformat()
    prev_start = (today - dt.timedelta(days=61)).isoformat()

    current_set = _fetch_entities(now_start, now_end)
    prior_set   = _fetch_entities(prev_start, prev_end)

    if not current_set and not prior_set:
        return result

    new_entities = sorted(current_set - prior_set)
    result["entity_count"]       = len(current_set)
    result["entity_count_prior"] = len(prior_set)
    result["new_entities"]       = new_entities
    result["top_new"]            = new_entities[:5]
    _log_fetch_ok("EDGAR:auditor_surge")
    return result


def get_ontherun_offtherun_spread() -> Optional[float]:
    """OTR/OFTR 10Y Treasury spread in bps via NY Fed TSS API.
    Tries two TSS endpoint paths; returns None when unavailable.
    Normal range: 1–3 bps. Widens sharply during settlement/liquidity stress."""
    start, end = _last_bdays(5)
    params = {"startDate": start, "endDate": end, "format": "json"}
    paths = [
        "/api/tss/results/search.json",
        "/api/tss/search.json",
    ]
    for path in paths:
        j = _nyf_json(path, params)
        if not j:
            continue
        rows = j.get("tss") or j.get("results") or j.get("data") or []
        if not isinstance(rows, list) or not rows:
            continue
        try:
            for row in reversed(rows):
                for fld in ("otrSpread", "otrOftrSpread", "spread",
                            "liquidityPremium", "otr_spread", "otr_oftr_spread"):
                    val = row.get(fld)
                    if val is not None:
                        v = float(val)
                        # Normalise: values < 1 assumed to be in percent, convert to bps
                        return round(v * 100 if abs(v) < 1 else v, 2)
        except Exception:
            continue
    _log_fetch_error("NYFed:OTR/OFTR", Exception("no data in TSS response"))
    return None


def score_edgar_auditor_surge(data: Dict[str, Any]) -> "Signal":
    n_cur  = data.get("entity_count")
    n_prev = data.get("entity_count_prior")
    new    = data.get("new_entities", [])
    top    = ", ".join(data.get("top_new", [])[:3])

    if n_cur is None:
        return Signal("N/A", "EDGAR entity surge: API unavailable")
    if n_prev and n_prev > 0:
        ratio = n_cur / n_prev
        detail = f"{n_cur} entities vs {n_prev} prior-30d ({ratio:.2f}x); new: {top or '—'}"
        if ratio > 1.5 or len(new) >= 8:
            return Signal("RED",   f"Going-concern entity surge {detail}")
        if ratio > 1.2 or len(new) >= 4:
            return Signal("AMBER", f"Going-concern entity uptick {detail}")
        return Signal("GREEN", f"Going-concern entities stable {detail}")
    detail = f"{n_cur} entities filing going-concern; {len(new)} new vs prior period"
    if n_cur > 60:
        return Signal("RED",   detail)
    if n_cur > 35:
        return Signal("AMBER", detail)
    return Signal("GREEN", detail)


def score_financial_news_sentiment(data: Dict[str, Any]) -> "Signal":
    n = data.get("n_headlines", 0)
    if n < 5:
        return Signal("N/A", "News RSS sentiment: insufficient headlines (<5)")
    compound = data.get("compound", 0.0)
    bears = "; ".join(data.get("top_bearish", [])[:2])[:100]
    bulls = "; ".join(data.get("top_bullish", [])[:2])[:100]
    if compound <= -0.25:
        return Signal("RED",   f"News sentiment bearish (compound={compound:.3f}): {bears}")
    if compound <= -0.10:
        return Signal("AMBER", f"News sentiment cautious (compound={compound:.3f}): {bears}")
    return Signal("GREEN", f"News sentiment neutral/positive (compound={compound:.3f}): {bulls}")



