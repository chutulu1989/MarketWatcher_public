"""
Quick health check for all MarketWatcher data source endpoints.
Reads METRIC_META from market_dashboard.py, extracts base domains,
HEAD-probes each, checks fetch_errors table for last 24h failures.

Usage:
    python tools/scraper_health.py
    python tools/scraper_health.py --json       # machine-readable output
    python tools/scraper_health.py --fix-hints  # print fix suggestions
"""
import argparse
import json
import os
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import requests
from requests.adapters import HTTPAdapter

ROOT     = Path(__file__).parent.parent
DB_PATH  = ROOT / "marketwatcher.db"
sys.path.insert(0, str(ROOT))

# Source → canonical URL mapping for health checks
# Derived from fetchers.py base URLs — update when endpoints change
SOURCE_URLS = {
    "NY Fed":          "https://markets.newyorkfed.org",
    "FRED":            "https://fred.stlouisfed.org",
    "fiscaldata.gov":  "https://api.fiscaldata.treasury.gov/services/api/v1",
    "CFTC Socrata":    "https://publicreporting.cftc.gov",
    "EDGAR":           "https://efts.sec.gov",
    "Yahoo Finance":   "https://query1.finance.yahoo.com",
    "Stooq":           "https://stooq.com",
    "CNBC RSS":        "https://search.cnbc.com",
    "Reuters RSS":     "https://feeds.reuters.com",
    "Capitol Trades":  "https://senatestockwatcher.com",
    "House Watcher":   "https://housestockwatcher.com",
    "Wikimedia":       "https://wikimedia.org/api/rest_v1",
    "mempool.space":   "https://mempool.space/api",
    "DeFiLlama":       "https://api.llama.fi",
    "BLS":             "https://api.bls.gov",
    "CoinGecko":       "https://api.coingecko.com/api/v3",
    "Google Trends":   "https://trends.google.com",
    "TSA":             "https://www.tsa.gov",
    "AIS":             "https://aisstream.io",
}

STATUS_OK    = "OK"
STATUS_SLOW  = "SLOW"
STATUS_DOWN  = "DOWN"
STATUS_ERROR = "ERROR"


def _probe(name: str, url: str, timeout: int = 8) -> dict:
    session = requests.Session()
    session.headers["User-Agent"] = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    )
    session.mount("https://", HTTPAdapter(max_retries=0))
    t0 = time.monotonic()
    try:
        resp = session.get(url, timeout=timeout, allow_redirects=True)
        latency_ms = int((time.monotonic() - t0) * 1000)
        if resp.status_code in (200, 201, 204, 206, 301, 302, 304):
            status = STATUS_SLOW if latency_ms > 2000 else STATUS_OK
        elif resp.status_code in (403, 401):
            status = STATUS_ERROR
        elif resp.status_code == 429:
            status = STATUS_ERROR
        elif resp.status_code >= 500:
            status = STATUS_DOWN
        else:
            status = STATUS_ERROR
        return {
            "name": name, "url": url, "status": status,
            "http": resp.status_code, "latency_ms": latency_ms,
            "error": None,
        }
    except requests.exceptions.ConnectionError:
        return {"name": name, "url": url, "status": STATUS_DOWN,
                "http": None, "latency_ms": None, "error": "ConnectionError"}
    except requests.exceptions.Timeout:
        return {"name": name, "url": url, "status": STATUS_DOWN,
                "http": None, "latency_ms": timeout * 1000, "error": "Timeout"}
    except Exception as exc:
        return {"name": name, "url": url, "status": STATUS_ERROR,
                "http": None, "latency_ms": None, "error": str(exc)}


def _recent_errors(source: str) -> int:
    """Count fetch_errors for a source in the last 24h from DB."""
    if not DB_PATH.exists():
        return 0
    try:
        con = sqlite3.connect(str(DB_PATH))
        row = con.execute(
            "SELECT COUNT(*) FROM fetch_errors "
            "WHERE source LIKE ? AND created_at >= datetime('now','-1 day')",
            (f"%{source}%",)
        ).fetchone()
        con.close()
        return row[0] if row else 0
    except Exception:
        return 0


def _fix_hint(r: dict) -> str:
    if r["status"] == STATUS_OK:
        return ""
    http = r.get("http")
    err  = r.get("error", "")
    if err == "ConnectionError":
        return "DNS failure or host down — check network / VPN"
    if err == "Timeout":
        return "Host unreachable or very slow — increase HTTP_TIMEOUT or enable USE_TOR=1"
    if http == 403:
        return "Forbidden — check User-Agent, add Referer header, or rotate IP (USE_TOR=1)"
    if http == 429:
        return "Rate-limited — slow down calls or enable USE_TOR=1 for circuit renewal"
    if http and http >= 500:
        return "Server error — source may be temporarily down, retry later"
    return "Unknown — run diagnose_scraper.py --url for details"


def main():
    parser = argparse.ArgumentParser(description="MarketWatcher scraper health check")
    parser.add_argument("--json",       action="store_true", help="JSON output")
    parser.add_argument("--fix-hints",  action="store_true", help="Show fix suggestions")
    parser.add_argument("--threads",    type=int, default=8)
    parser.add_argument("--timeout",    type=int, default=8)
    args = parser.parse_args()

    if not args.json:
        print(f"\n[*] MarketWatcher Scraper Health Check — {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%MZ')}")
        print(f"[*] Probing {len(SOURCE_URLS)} sources with {args.threads} threads...")
        print("=" * 80)

    results = []
    with ThreadPoolExecutor(max_workers=args.threads) as pool:
        futures = {pool.submit(_probe, name, url, args.timeout): name
                   for name, url in SOURCE_URLS.items()}
        for fut in as_completed(futures):
            r = fut.result()
            r["db_errors_24h"] = _recent_errors(r["name"])
            r["fix"] = _fix_hint(r) if args.fix_hints else ""
            results.append(r)

    results.sort(key=lambda x: (
        {"OK": 0, "SLOW": 1, "ERROR": 2, "DOWN": 3}[x["status"]], x["name"]
    ))

    if args.json:
        print(json.dumps(results, indent=2))
        return

    # Table output
    col_w = {"name": 20, "status": 6, "http": 4, "latency": 8, "errs": 6}
    hdr = (f"  {'SOURCE':<{col_w['name']}}  {'STATUS':<{col_w['status']}}"
           f"  {'HTTP':<{col_w['http']}}  {'LATENCY':>{col_w['latency']}}"
           f"  {'24H_ERR':>{col_w['errs']}}")
    print(hdr)
    print("  " + "-" * (sum(col_w.values()) + 12))

    status_icon = {STATUS_OK: "OK  ", STATUS_SLOW: "SLOW", STATUS_ERROR: "ERR ", STATUS_DOWN: "DOWN"}
    for r in results:
        lat  = f"{r['latency_ms']}ms" if r["latency_ms"] else "—"
        http = str(r["http"]) if r["http"] else "—"
        errs = str(r["db_errors_24h"]) if r["db_errors_24h"] else "—"
        icon = status_icon[r["status"]]
        line = (f"  {r['name']:<{col_w['name']}}  {icon:<{col_w['status']}}"
                f"  {http:<{col_w['http']}}  {lat:>{col_w['latency']}}"
                f"  {errs:>{col_w['errs']}}")
        if r.get("error"):
            line += f"  [{r['error']}]"
        print(line)
        if args.fix_hints and r["fix"]:
            print(f"  {'':>{col_w['name']}}  → {r['fix']}")

    n_ok   = sum(1 for r in results if r["status"] == STATUS_OK)
    n_slow = sum(1 for r in results if r["status"] == STATUS_SLOW)
    n_bad  = sum(1 for r in results if r["status"] in (STATUS_DOWN, STATUS_ERROR))
    print("=" * 80)
    print(f"  {n_ok} OK  |  {n_slow} SLOW  |  {n_bad} DOWN/ERROR")
    print(f"\n  Tip: python tools/diagnose_scraper.py --url <URL>  for deep analysis")
    print(f"       python tools/fuzz_endpoints.py --base <URL>  to find API variants\n")


if __name__ == "__main__":
    main()
