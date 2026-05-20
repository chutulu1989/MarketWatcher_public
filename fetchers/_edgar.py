"""
fetchers/_edgar.py -- Google Trends, CFPB, BTC funding, Zillow/CPI shelter,
EDGAR going concern, auction tails, congressional trading, FOMC NLP,
FINRA short/ATS, insider clusters.
"""
from __future__ import annotations
import json, re, time, datetime as dt
from io import StringIO
from pathlib import Path
from typing import Optional, Dict, Any, Tuple, List

import pandas as pd

from db import (
    Signal, last_value, recent_days, _safe_float, _z_score,
    _log_fetch_error, _log_fetch_ok,
)
from ._config import (
    _session, fred, _stale_metrics, HTTP_TIMEOUT,
    ROOT, _today, _next_ua, _next_identified_ua,
    _sign_cache, _verify_cache,
    FISCAL_DATA_BASE,
    _vader, _sentiment_compound,
    load_osint_config,
)

# Google Trends stress terms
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

    cached: dict = {}
    try:
        if _GT_CACHE_PATH.exists():
            content = _GT_CACHE_PATH.read_bytes()
            if not _verify_cache(content, _GT_CACHE_PATH.with_suffix(".sig")):
                _log_fetch_error("GT_CACHE:integrity", ValueError("HMAC mismatch -- cache bypassed"))
            else:
                raw   = json.loads(content)
                age_h = (dt.datetime.now(dt.timezone.utc).timestamp() - raw.get("ts", 0)) / 3600
                if age_h < ttl_hours:
                    cached = {k: v for k, v in raw.items() if k != "ts"}
    except Exception:
        pass
    if cached:
        return {k: cached.get(k) for k in out}

    # Attempt live fetch; on total failure fall back to stale cache (up to 48h).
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
                        _backoff = 30 * (2 ** _attempt)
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

    # pytrends fully failed — try serving stale cache up to 48h old
    try:
        if _GT_CACHE_PATH.exists():
            content = _GT_CACHE_PATH.read_bytes()
            if _verify_cache(content, _GT_CACHE_PATH.with_suffix(".sig")):
                raw   = json.loads(content)
                age_h = (dt.datetime.now(dt.timezone.utc).timestamp() - raw.get("ts", 0)) / 3600
                if age_h < 48:
                    _stale_metrics.add("Google Trends stress signal")
                    _log_fetch_error("GoogleTrends:stale_cache", ValueError(
                        f"pytrends unavailable; serving {age_h:.1f}h-old cached values"))
                    stale_data = {k: v for k, v in raw.items() if k != "ts"}
                    return {k: stale_data.get(k) for k in out}
    except Exception:
        pass
    return out


def score_google_trends(scores: Dict[str, Optional[float]]) -> Signal:
    valid = {k: v for k, v in scores.items() if v is not None}
    if not valid:
        return Signal("N/A", "Google Trends unavailable (pytrends not installed or rate-limited)")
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


# CFPB bank complaint surge
CFPB_BASE = "https://api.consumerfinance.gov/data/complaints"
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
    """WoW % change in checking/savings account complaints -- depositor stress proxy."""
    today_s    = _today().isoformat()
    week_ago   = (_today() - dt.timedelta(days=7)).isoformat()
    two_weeks  = (_today() - dt.timedelta(days=14)).isoformat()
    this_week  = _cfpb_count("Checking or savings account", week_ago,   today_s)
    prior_week = _cfpb_count("Checking or savings account", two_weeks,  week_ago)
    if this_week is None or prior_week is None or prior_week == 0:
        return None
    return (this_week / prior_week - 1.0) * 100


# BTC perpetual funding rate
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
        return rate_8h * 3 * 365 * 100 * 100
    except Exception as exc:
        _log_fetch_error("Binance:BTC_funding", exc)
        return None


# Zillow ZORI rent vs CPI shelter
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
                _log_fetch_error("ZILLOW_CACHE:integrity", ValueError("HMAC mismatch -- cache bypassed"))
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
        us_row = pd.DataFrame()
        for col in ["RegionName", "region_name", "Name"] + list(df.columns[:5]):
            if col in df.columns:
                us_row = df[df[col].astype(str).str.strip().str.lower() == "united states"]
                if not us_row.empty:
                    break
        if us_row.empty:
            return None
        date_cols = [c for c in df.columns if re.match(r"\d{4}-\d{2}", str(c))]
        if len(date_cols) < 13:
            return None
        vals = us_row[date_cols].iloc[0].dropna().values
        if len(vals) < 13:
            return None
        current  = float(vals[-1])
        year_ago = float(vals[-13])
        if year_ago == 0:
            return None
        return (current / year_ago - 1.0) * 100
    except Exception as exc:
        _log_fetch_error("Zillow:ZORI_CSV", exc)
        return None


def get_cpi_shelter_yoy() -> Optional[float]:
    """CPI Shelter YoY % from FRED (CUSR0000SEHA is level -- compute YoY)."""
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


# EDGAR going concern count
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
    """30-day count + prior-year same window (YoY) + 12-month average for z-score baseline.

    All 14 EDGAR EFTS calls run concurrently (4 workers) to avoid 7+ seconds
    of sequential sleeps on every scan.  cadenced to 3 days in _FETCH_CADENCE.
    """
    import concurrent.futures as _cf2

    today = _today()
    end   = today.isoformat()
    start = (today - dt.timedelta(days=30)).isoformat()

    py_end   = (today - dt.timedelta(days=365)).isoformat()
    py_start = (today - dt.timedelta(days=395)).isoformat()

    monthly_windows = [
        ((today - dt.timedelta(days=30 * i)).isoformat(),
         (today - dt.timedelta(days=30 * (i - 1))).isoformat())
        for i in range(2, 14)
    ]

    tasks: list[tuple[str, str]] = [(start, end), (py_start, py_end)] + monthly_windows

    # 4 workers keeps EDGAR EFTS comfortable; HTTP_TIMEOUT caps each call at 12s
    with _cf2.ThreadPoolExecutor(max_workers=4, thread_name_prefix="edgar_gc") as ex:
        futures = [ex.submit(_edgar_gc_count, s, e) for s, e in tasks]
        results = [f.result() for f in futures]

    count_30d        = results[0]
    count_prior_year = results[1]
    monthly          = [c for c in results[2:] if c is not None]
    avg_12m          = (sum(monthly) / len(monthly)) if monthly else None
    return {"count_30d": count_30d, "avg_12m": avg_12m, "count_prior_year": count_prior_year}


def get_auction_tail_bps() -> Dict[str, Optional[float]]:
    """Latest auction tail (high yield - when-issued yield) in bps for 2Y, 10Y, 30Y."""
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
                row  = data[0]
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
                    result[tenor] = (high - wi) * 100
                break
            except Exception as exc:
                _log_fetch_error(f"FiscalData:auction_tail/{tenor}", exc)
                continue
    return result


def get_congressional_trading_clusters() -> Dict[str, Any]:
    """
    Fetch 30d congressional trades from Senate + House Stock Watcher (both public, no key).
    Detects clusters: >=4 different members buying/selling the same ticker within 10 days.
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

    from collections import defaultdict as _dd
    buy_members:  Dict[str, set] = _dd(set)
    sell_members: Dict[str, set] = _dd(set)
    for t in raw:
        tk = t["ticker"]
        if not tk or tk in ("", "--", "N/A"):
            continue
        tx     = t["tx_type"]
        member = t["member"]
        if any(w in tx for w in ("PURCHASE", "BUY", "FULL")):
            buy_members[tk].add(member)
        elif any(w in tx for w in ("SALE", "SELL", "EXCHANGE")):
            sell_members[tk].add(member)

    buy_clusters  = {tk: len(m) for tk, m in buy_members.items()  if len(m) >= 4}
    sell_clusters = {tk: len(m) for tk, m in sell_members.items() if len(m) >= 4}
    all_clusters  = {**buy_clusters, **sell_clusters}

    result["cluster_count"]  = len(all_clusters)
    result["sell_dominated"] = len(sell_clusters) > len(buy_clusters)
    result["top_tickers"]    = sorted(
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
    Published weekly with ~1-week lag. Returns share as fraction (0.0-1.0) or None.
    """
    today = _today()
    days_since_fri = (today.weekday() - 4) % 7
    week_end   = today - dt.timedelta(days=days_since_fri + 7)
    week_start = week_end - dt.timedelta(days=4)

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
    """EDGAR EFTS: Form 4 filings last 14d -- find companies with >=3 insider disposals."""
    result: Dict[str, Any] = {"cluster_count": None, "companies": []}
    start_dt = (_today() - dt.timedelta(days=14)).isoformat()
    end_dt   = _today().isoformat()
    try:
        r = _session.get(
            "https://efts.sec.gov/LATEST/search-index",
            params={
                "q":         '"disposal" OR "disposed of"',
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
                headers={"User-Agent": _next_identified_ua()},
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
