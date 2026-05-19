"""
fetchers/_osint.py -- OSINT/alt-data fetchers: Nitter/Twitter watch, EIA grid,
Reddit/StockTwits sentiment, AIS vessel counts, BLS CPI basket, Steam, bee colony,
FDIC failures, CNN/crypto fear-greed, DeFi TVL, mempool fees, Wikipedia views,
TSA throughput, GitHub GME commits, GME FTD, earnings revision breadth,
financial news RSS sentiment, EDGAR auditor surge, OTR/OFTR spread.
"""
from __future__ import annotations
import re, json, datetime as dt, math, zipfile, io
from pathlib import Path
from typing import Optional, Dict, Any, List, Tuple
from statistics import mean

import pandas as pd
import yfinance as yf

from db import (
    Signal, last_value, recent_days, _safe_float, _z_score,
    _log_fetch_error, _log_fetch_ok, db_connect,
)
from ._config import (
    _session, _stale_metrics, HTTP_TIMEOUT,
    ROOT, DATA_DIR, _today, _next_ua, _next_identified_ua,
    _vader, _sentiment_compound,
    _AIS_API_KEY, _NASS_API_KEY, _BLS_API_KEY, EIA_API_KEY,
    NYF_BASE, load_osint_config,
)
from ._rates import get_fred_value
from ._config import _nyf_json, _last_bdays

WATCH_ACCOUNTS = ["ryancohen", "TheRoaringKitty", "michaeljburry"]
_NITTER_INSTANCES = [
    "https://nitter.net",
    "https://nitter.poast.org",
    "https://nitter.catsarch.com",
    "https://nitter.privacydev.net",
]
_NITTER_EVICT_THRESHOLD = 5   # permanently skip instances at or above this fail count


def _nitter_dead_instances() -> frozenset[str]:
    """Return set of instances whose fail_count >= threshold (permanently evicted from rotation)."""
    try:
        with db_connect() as con:
            rows = con.execute(
                "SELECT instance FROM nitter_health WHERE fail_count >= ?",
                (_NITTER_EVICT_THRESHOLD,),
            ).fetchall()
        return frozenset(r[0] for r in rows)
    except Exception:
        return frozenset()


def _pick_nitter_instance() -> str:
    """Return healthiest live Nitter instance; skip permanently-dead ones."""
    dead = _nitter_dead_instances()
    try:
        with db_connect() as con:
            row = con.execute(
                "SELECT instance FROM nitter_health WHERE fail_count < ? "
                "ORDER BY fail_count ASC, last_ok_at DESC LIMIT 1",
                (_NITTER_EVICT_THRESHOLD,),
            ).fetchone()
        if row:
            return row[0]
    except Exception:
        pass
    # Fall back to first instance not known-dead
    for inst in _NITTER_INSTANCES:
        if inst not in dead:
            return inst
    return _NITTER_INSTANCES[0]  # all evicted — last resort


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
    dead      = _nitter_dead_instances()
    ordered   = [preferred] + [b for b in _NITTER_INSTANCES if b != preferred and b not in dead]
    for base in ordered:
        try:
            r = _session.get(f"{base}/{username}/rss", timeout=10)
            if r.status_code != 200:
                _record_nitter_result(base, ok=False)
                continue
            feed  = _fp.parse(r.text)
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
            result["note"]    = f"CISO+PJM+MISO 7d D{result['yoy_pct']:+.1f}%"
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
    """BLS retail food prices + EIA gasoline YoY basket."""
    result: Dict[str, Any] = {"yoy_pct": None, "note": "", "n_items": 0}
    yoy_changes: List[float] = []
    use_v2   = bool(_BLS_API_KEY)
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
                payload["calculations"] = True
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
                    calcs = pts[0].get("calculations", {})
                    pct = _safe_float((calcs.get("pct_changes") or {}).get("12"))
                    if pct is not None:
                        yoy_changes.append(pct)
                        continue
                    cur = _safe_float(pts[0].get("value"))
                    yr  = _safe_float(pts[12].get("value")) if len(pts) > 12 else None
                    if cur and yr and yr > 0:
                        yoy_changes.append((cur - yr) / yr * 100)
            except Exception as exc:
                _log_fetch_error("BLS:CPI_basket_batch", exc)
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
                    pts   = r.json().get("response", {}).get("data", [])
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
            result["note"] = "sec_financials not found -- run sec_scraper.py"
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
            result["note"] = f"Insufficient HBI data ({len(rows)} qtrs) -- run sec_scraper.py"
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
    z      = _z_score(count, _steam_hist[:-1]) if len(_steam_hist) >= 4 else None
    detail = f"Steam concurrent {count / 1e6:.2f}M players"
    if z is not None:
        detail += f" (z={z:+.1f})"
        if z > 3.5:
            return Signal("RED",   detail + " [extreme spike -- stay-home signal]")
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
                "key":               _NASS_API_KEY,
                "source_desc":       "SURVEY",
                "sector_desc":       "ANIMALS & PRODUCTS",
                "group_desc":        "SPECIALTY",
                "commodity_desc":    "HONEY",
                "statisticcat_desc": "COLONIES, LOST",
                "freq_desc":         "ANNUAL",
                "agg_level_desc":    "NATIONAL",
                "format":            "JSON",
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
        return Signal("RED",   f"StockTwits GME: {bull_pct:.0f}% bullish -- extreme bearish positioning")
    if bull_pct < 35:
        return Signal("AMBER", f"StockTwits GME: {bull_pct:.0f}% bullish (14d avg {ma:.0f}%)")
    if bull_pct > 80:
        return Signal("AMBER", f"StockTwits GME: {bull_pct:.0f}% bullish -- crowded (reversal risk)")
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
            prev = float(valid.iloc[-8])
            if prev > 0:
                return (cur - prev) / prev * 100
    except Exception as exc:
        _log_fetch_error("TSA:throughput_wow", exc)
    return None


def get_github_gme_commits() -> Optional[int]:
    """Count public GitHub commits across GameStop org repos in last 30 days."""
    since      = (_today() - dt.timedelta(days=30)).strftime("%Y-%m-%dT00:00:00Z")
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
    return None


# GME FTD: SEC semi-monthly fails-to-deliver data
def get_gme_ftd() -> Dict[str, Any]:
    """Latest GME FTD from SEC FINRA semi-monthly zip files.
    Publication lag is ~2 weeks; falls back across recent months automatically."""
    today = _today()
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


_REVISION_SAMPLE = [
    "JPM", "BAC", "GS", "MS", "C", "WFC", "XOM", "CVX", "AAPL", "MSFT",
    "AMZN", "GOOGL", "META", "NVDA", "TSLA", "HD", "WMT", "PG", "JNJ", "UNH",
    "LLY", "ABBV", "MRK", "PFE", "TMO", "COST", "AVGO", "V", "MA", "PYPL",
    "NFLX", "DIS", "SBUX", "MCD", "NKE", "MMM", "HON", "CAT", "DE", "BA",
    "RTX", "LMT", "GE", "UPS", "FDX", "CSX", "NSC", "D", "SO", "NEE",
]


def get_earnings_revision_breadth() -> Optional[float]:
    """Fraction of S&P sample tickers with analyst mean target lower than prior month.
    Uses yfinance analyst_price_targets (no API key required)."""
    downs, total = 0, 0
    for ticker in _REVISION_SAMPLE:
        try:
            t   = yf.Ticker(ticker)
            tgt = t.analyst_price_targets
            if tgt is None or not hasattr(tgt, "mean") or not hasattr(tgt, "low"):
                continue
            cur  = getattr(tgt, "mean", None)
            prev = getattr(tgt, "low", None)
            if cur is None or prev is None:
                continue
            total += 1
            price = t.info.get("currentPrice") or t.info.get("regularMarketPrice")
            if price and cur < float(price):
                downs += 1
        except Exception:
            continue
    if total < 20:
        return None
    return downs / total


_NEWS_RSS_FEEDS: list[tuple[str, float]] = [
    ("https://www.ft.com/rss/home/uk",                                                         3.0),
    ("https://feeds.a.dj.com/rss/RSSMarketsMain.xml",                                          3.0),
    ("https://www.wsj.com/xml/rss/3_7085.xml",                                                 3.0),
    ("https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=10000664",    2.0),
    ("https://www.marketwatch.com/rss/topstories",                                             1.5),
    ("https://finance.yahoo.com/rss/topfinstories",                                            1.0),
    ("https://www.investing.com/rss/news_285.rss",                                             1.0),
    ("https://rss.app/feeds/markets.xml",                                                      0.5),
]

_news_cache: Dict[str, Any] = {}


def get_financial_news_sentiment() -> Dict[str, Any]:
    """Aggregate RSS headlines from 8 financial feeds -> compound sentiment score.
    Cached per calendar day."""
    today_key = _today().isoformat()
    if _news_cache.get("date") == today_key and _news_cache.get("result"):
        return _news_cache["result"]

    try:
        import feedparser
    except ImportError:
        _log_fetch_error("NEWS_RSS:import", ImportError("pip install feedparser"))
        return {}

    headlines: list[tuple[str, float, float]] = []
    seen_titles: set[str] = set()

    for url, weight in _NEWS_RSS_FEEDS:
        try:
            r    = _session.get(url, timeout=HTTP_TIMEOUT)
            feed = feedparser.parse(r.text)
            for entry in feed.entries[:15]:
                title = entry.get("title", "").strip()
                if not title:
                    continue
                fp = "".join(c for c in title.lower() if c.isalnum())[:60]
                if fp in seen_titles:
                    continue
                seen_titles.add(fp)
                text  = title + " " + entry.get("summary", "")[:200]
                score = _sentiment_compound(text.strip())
                if score is not None:
                    headlines.append((title, score, weight))
        except Exception as exc:
            _log_fetch_error(f"NEWS_RSS:{url[:40]}", exc)

    if not headlines:
        return {}

    total_weight     = sum(w for _, _, w in headlines)
    compound         = sum(s * w for _, s, w in headlines) / total_weight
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
    """Compare unique reporting entities in going-concern filings this 30d vs prior 30d."""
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
    Normal range: 1-3 bps. Widens sharply during settlement/liquidity stress."""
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
                        return round(v * 100 if abs(v) < 1 else v, 2)
        except Exception:
            continue
    _log_fetch_error("NYFed:OTR/OFTR", Exception("no data in TSS response"))
    return None


def score_edgar_auditor_surge(data: Dict[str, Any]) -> Signal:
    n_cur  = data.get("entity_count")
    n_prev = data.get("entity_count_prior")
    new    = data.get("new_entities", [])
    top    = ", ".join(data.get("top_new", [])[:3])

    if n_cur is None:
        return Signal("N/A", "EDGAR entity surge: API unavailable")
    if n_prev and n_prev > 0:
        ratio  = n_cur / n_prev
        detail = f"{n_cur} entities vs {n_prev} prior-30d ({ratio:.2f}x); new: {top or '--'}"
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


def score_financial_news_sentiment(data: Dict[str, Any]) -> Signal:
    n = data.get("n_headlines", 0)
    if n < 5:
        return Signal("N/A", "News RSS sentiment: insufficient headlines (<5)")
    compound = data.get("compound", 0.0)
    bears    = "; ".join(data.get("top_bearish", [])[:2])[:100]
    bulls    = "; ".join(data.get("top_bullish", [])[:2])[:100]
    if compound <= -0.25:
        return Signal("RED",   f"News sentiment bearish (compound={compound:.3f}): {bears}")
    if compound <= -0.10:
        return Signal("AMBER", f"News sentiment cautious (compound={compound:.3f}): {bears}")
    return Signal("GREEN", f"News sentiment neutral/positive (compound={compound:.3f}): {bulls}")
