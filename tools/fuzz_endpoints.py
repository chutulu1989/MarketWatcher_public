"""
Fuzz a base URL for undocumented API endpoints using the MarketWatcher wordlist.
Uses the shared _session (UA rotation, retry policy) from fetchers.py.

Usage:
    python tools/fuzz_endpoints.py --base https://markets.newyorkfed.org/api
    python tools/fuzz_endpoints.py --base https://markets.newyorkfed.org/api \\
        --wordlist tools/wordlists/api_paths.txt --threads 6 --timeout 8

Output: prints discovered endpoints + saves to tools/fuzz_results/<host>_<ts>.json
"""
import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

TOOLS_DIR   = Path(__file__).parent
RESULTS_DIR = TOOLS_DIR / "fuzz_results"
RESULTS_DIR.mkdir(exist_ok=True)

DEFAULT_WORDLIST = TOOLS_DIR / "wordlists" / "api_paths.txt"

UA_POOL = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64; rv:124.0) Gecko/20100101 Firefox/124.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_4) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Safari/605.1.15",
]


def _make_session(timeout: int) -> requests.Session:
    s = requests.Session()
    import random
    s.headers["User-Agent"] = random.choice(UA_POOL)
    s.headers["Accept"] = "application/json, text/plain, */*"
    adapter = HTTPAdapter(max_retries=Retry(total=1, backoff_factor=0.3,
                                            status_forcelist=[500, 502, 503]))
    s.mount("https://", adapter)
    s.mount("http://",  adapter)
    return s


def _probe(session: requests.Session, url: str, timeout: int) -> dict | None:
    try:
        resp = session.get(url, timeout=timeout, allow_redirects=True)
        if resp.status_code in (404, 400, 410):
            return None
        ct = resp.headers.get("content-type", "")
        is_json = "json" in ct
        size = len(resp.content)
        # Skip trivial non-JSON 200s (HTML pages, redirects to login, etc.)
        if resp.status_code == 200 and not is_json and size < 500:
            return None
        return {
            "url":    url,
            "status": resp.status_code,
            "size":   size,
            "ct":     ct,
            "is_json": is_json,
            "json_keys": (
                list(resp.json().keys())[:10]
                if is_json else []
            ),
        }
    except Exception:
        return None


def load_wordlist(path: Path) -> list[str]:
    lines = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            lines.append(line)
    return lines


def main():
    parser = argparse.ArgumentParser(description="Fuzz API endpoints")
    parser.add_argument("--base",      required=True, help="Base URL (no trailing slash)")
    parser.add_argument("--wordlist",  default=str(DEFAULT_WORDLIST))
    parser.add_argument("--threads",   type=int, default=4)
    parser.add_argument("--timeout",   type=int, default=8)
    parser.add_argument("--delay",     type=float, default=0.15,
                        help="Seconds between requests per thread")
    args = parser.parse_args()

    base = args.base.rstrip("/")
    wordlist = load_wordlist(Path(args.wordlist))
    host = urlparse(base).netloc

    print(f"[*] Fuzzing {base}")
    print(f"[*] Wordlist: {len(wordlist)} paths | Threads: {args.threads} | Timeout: {args.timeout}s")
    print("=" * 64)

    sessions = [_make_session(args.timeout) for _ in range(args.threads)]
    found = []

    def _worker(idx_path):
        i, path = idx_path
        url = base + path
        session = sessions[i % args.threads]
        time.sleep(args.delay * (i % args.threads))
        return _probe(session, url, args.timeout)

    with ThreadPoolExecutor(max_workers=args.threads) as pool:
        futures = {pool.submit(_worker, (i, p)): p for i, p in enumerate(wordlist)}
        done = 0
        for fut in as_completed(futures):
            done += 1
            result = fut.result()
            if result:
                found.append(result)
                tag = "JSON" if result["is_json"] else "   "
                keys = result["json_keys"][:5]
                print(f"  [{result['status']}] {tag} {result['url']}")
                if keys:
                    print(f"         keys: {keys}")
            if done % 20 == 0:
                print(f"  ... {done}/{len(wordlist)} checked, {len(found)} found", flush=True)

    print("=" * 64)
    print(f"[+] Done. {len(found)} endpoints discovered out of {len(wordlist)} paths.")

    if found:
        ts  = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        out = RESULTS_DIR / f"{host}_{ts}.json"
        out.write_text(json.dumps(found, indent=2), encoding="utf-8")
        print(f"[+] Results saved to {out}")
        print("\nTop hits:")
        for r in sorted(found, key=lambda x: (x["is_json"], x["status"]), reverse=True)[:10]:
            print(f"  {r['status']} {r['url']}  keys={r['json_keys'][:4]}")


if __name__ == "__main__":
    main()
