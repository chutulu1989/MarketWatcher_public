"""
Diagnose why a MarketWatcher scraper endpoint is getting blocked or failing.

Usage:
    python tools/diagnose_scraper.py --url https://markets.newyorkfed.org
    python tools/diagnose_scraper.py --url https://fred.stlouisfed.org --save

Runs:
  1. wafw00f  — WAF detection
  2. Header probe — CF-RAY, x-amz-*, x-ratelimit-*, x-cache
  3. TLS / redirect chain
  4. Rate-limit headers
Writes results to tools/scraper_diagnostics.json when --save is used.
"""
import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

TOOLS_DIR = Path(__file__).parent
DIAG_FILE = TOOLS_DIR / "scraper_diagnostics.json"

# Rate-limit / CDN / WAF header signatures
_CLOUDFLARE   = {"cf-ray", "cf-cache-status", "cf-request-id"}
_AKAMAI       = {"x-akamai-transformed", "x-check-cacheable", "x-true-cache-key"}
_AWS_CF       = {"x-amz-cf-id", "x-amz-cf-pop"}
_FASTLY       = {"x-served-by", "x-cache-hits", "x-fastly-request-id"}
_RATE_LIMIT   = {"x-ratelimit-limit", "x-ratelimit-remaining", "retry-after",
                 "x-rate-limit-limit", "ratelimit-limit"}

def _probe_headers(url: str) -> dict:
    session = requests.Session()
    session.headers["User-Agent"] = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    )
    session.mount("https://", HTTPAdapter(max_retries=Retry(total=1)))
    try:
        resp = session.get(url, timeout=12, allow_redirects=True)
    except Exception as exc:
        return {"error": str(exc)}

    lower_hdrs = {k.lower(): v for k, v in resp.headers.items()}
    cdn = []
    if any(h in lower_hdrs for h in _CLOUDFLARE): cdn.append("Cloudflare")
    if any(h in lower_hdrs for h in _AKAMAI):     cdn.append("Akamai")
    if any(h in lower_hdrs for h in _AWS_CF):     cdn.append("AWS CloudFront")
    if any(h in lower_hdrs for h in _FASTLY):     cdn.append("Fastly")

    rl = {k: lower_hdrs[k] for k in _RATE_LIMIT if k in lower_hdrs}

    redirect_chain = [r.url for r in resp.history] + [resp.url]

    return {
        "status":          resp.status_code,
        "cdn":             cdn or ["None detected"],
        "rate_limit_hdrs": rl,
        "redirect_chain":  redirect_chain,
        "server":          lower_hdrs.get("server", "—"),
        "content_type":    lower_hdrs.get("content-type", "—"),
        "tls":             urlparse(resp.url).scheme == "https",
        "hsts":            "strict-transport-security" in lower_hdrs,
    }


def _run_wafw00f(url: str) -> str:
    try:
        result = subprocess.run(
            ["wafw00f", url, "-a"],
            capture_output=True, text=True, timeout=30
        )
        return result.stdout.strip() or result.stderr.strip() or "No output"
    except FileNotFoundError:
        return "wafw00f not found — pip install wafw00f"
    except subprocess.TimeoutExpired:
        return "wafw00f timed out"
    except Exception as exc:
        return f"wafw00f error: {exc}"


def _recommend(probe: dict) -> str:
    if "error" in probe:
        return f"Connection failed: {probe['error']}"
    status = probe.get("status", 0)
    cdn    = probe.get("cdn", [])
    rl     = probe.get("rate_limit_hdrs", {})

    if status == 200:
        if rl:
            return f"OK but rate-limited. Headers: {list(rl.keys())}. Slow down requests or rotate IPs (USE_TOR=1)."
        return "OK — standard session should work. No bypass needed."
    if status == 403:
        if "Cloudflare" in cdn:
            return "Cloudflare 403 — rotate User-Agent, add Referer header, consider USE_TOR=1 with circuit renewal."
        return "403 — check if API key required, or try adding Accept/Referer headers."
    if status == 429:
        retry = probe["rate_limit_hdrs"].get("retry-after", "unknown")
        return f"Rate limited (429). Retry-After: {retry}. Use USE_TOR=1 for automatic circuit renewal on 429."
    if status in (301, 302):
        return f"Redirected to {probe['redirect_chain'][-1]} — update endpoint URL in fetchers.py."
    return f"HTTP {status} — investigate manually."


def main():
    parser = argparse.ArgumentParser(description="Diagnose a scraper endpoint")
    parser.add_argument("--url",  required=True, help="URL to diagnose")
    parser.add_argument("--save", action="store_true", help="Append to scraper_diagnostics.json")
    args = parser.parse_args()

    print(f"\n[*] Diagnosing: {args.url}")
    print("=" * 64)

    print("[*] Header probe...")
    probe = _probe_headers(args.url)

    print("[*] WAF detection (wafw00f)...")
    waf = _run_wafw00f(args.url)

    rec = _recommend(probe)

    print(f"\n  URL            : {args.url}")
    print(f"  Status         : {probe.get('status', 'ERROR')}")
    print(f"  CDN / Proxy    : {', '.join(probe.get('cdn', ['—']))}")
    print(f"  Server         : {probe.get('server', '—')}")
    print(f"  TLS            : {'Yes' if probe.get('tls') else 'No'}")
    print(f"  HSTS           : {'Yes' if probe.get('hsts') else 'No'}")
    if probe.get("rate_limit_hdrs"):
        print(f"  Rate-limit hdrs: {probe['rate_limit_hdrs']}")
    if len(probe.get("redirect_chain", [])) > 1:
        print(f"  Redirects      : {' -> '.join(probe['redirect_chain'])}")
    print(f"\n  WAF:\n{waf}\n")
    print(f"  RECOMMENDATION : {rec}")
    print("=" * 64)

    if args.save:
        history = []
        if DIAG_FILE.exists():
            try:
                history = json.loads(DIAG_FILE.read_text(encoding="utf-8"))
            except Exception:
                pass
        history.append({
            "ts":  datetime.now(timezone.utc).isoformat(),
            "url": args.url,
            "probe": probe,
            "waf":   waf,
            "recommendation": rec,
        })
        DIAG_FILE.write_text(json.dumps(history, indent=2), encoding="utf-8")
        print(f"[+] Saved to {DIAG_FILE}")


if __name__ == "__main__":
    main()
