"""
fetchers/_config.py — shared infrastructure for all fetcher submodules.

Imports, API keys, HTTP session, Tor routing, UA rotation, OSINT config,
cache signing, NY Fed helpers.  No get_*() functions live here.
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
# __file__ is MarketWatcher/fetchers/_config.py — go up two levels to reach project root
ROOT       = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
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
    """Session that injects a fresh browser UA on every request unless caller overrides it."""
    def request(self, method: str, url: str, **kwargs):  # type: ignore[override]
        headers: dict = dict(kwargs.pop("headers", None) or {})
        if "User-Agent" not in headers:
            headers["User-Agent"] = _next_ua()
        return super().request(method, url, headers=headers, **kwargs)


_retry_policy = _Retry(
    total=3,
    backoff_factor=0.5,
    status_forcelist=[500, 502, 503, 504],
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
        tmp = OSINT_CONFIG_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        import os as _os
        _os.replace(str(tmp), str(OSINT_CONFIG_PATH))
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
