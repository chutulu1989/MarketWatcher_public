"""
mitmproxy addon — captures financial API calls and logs them for stub generation.
Load via: mitmproxy --scripts tools/mitm_capture.py

Filters to domains relevant to MarketWatcher scrapers. Skips static assets.
Saves structured JSON to tools/captured_sessions/<timestamp>.json alongside
the raw .mitm flow file.
"""
import json
import os
import datetime
from mitmproxy import http

# Domains to capture (expand as needed)
TARGET_DOMAINS = {
    "markets.newyorkfed.org",
    "fred.stlouisfed.org",
    "api.stlouisfed.org",
    "fiscaldata.treasury.gov",
    "api.fiscaldata.treasury.gov",
    "sec.gov",
    "efts.sec.gov",
    "data.sec.gov",
    "publicreporting.cftc.gov",
    "api.cftc.gov",
    "eia.gov",
    "api.eia.gov",
    "quickstats.nass.usda.gov",
    "api.bls.gov",
    "capitoltrades.com",
    "www.capitoltrades.com",
    "api.capitoltrades.com",
    "finra.org",
    "api.finra.org",
    "newyorkfed.org",
}

SKIP_EXTENSIONS = {".js", ".css", ".png", ".jpg", ".jpeg", ".gif",
                   ".woff", ".woff2", ".ttf", ".ico", ".svg", ".map"}

_TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
_SESSION_DIR = os.path.join(_TOOLS_DIR, "captured_sessions")
os.makedirs(_SESSION_DIR, exist_ok=True)
_LOG_FILE = os.path.join(
    _SESSION_DIR,
    f"session_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
)
_captured: list = []


def _is_target(flow: http.HTTPFlow) -> bool:
    host = flow.request.pretty_host
    if not any(host == d or host.endswith("." + d) for d in TARGET_DOMAINS):
        return False
    path = flow.request.path.split("?")[0]
    if any(path.endswith(ext) for ext in SKIP_EXTENSIONS):
        return False
    return True


def _json_root_keys(content: bytes, ct: str) -> list:
    if "json" not in ct:
        return []
    try:
        data = json.loads(content)
        if isinstance(data, dict):
            return list(data.keys())[:20]
        if isinstance(data, list) and data and isinstance(data[0], dict):
            return list(data[0].keys())[:20]
    except Exception:
        pass
    return []


def response(flow: http.HTTPFlow) -> None:
    if not _is_target(flow):
        return
    ct = flow.response.headers.get("content-type", "")
    entry = {
        "ts":       datetime.datetime.utcnow().isoformat(),
        "method":   flow.request.method,
        "host":     flow.request.pretty_host,
        "path":     flow.request.path.split("?")[0],
        "params":   dict(flow.request.query),
        "status":   flow.response.status_code,
        "ct":       ct,
        "keys":     _json_root_keys(flow.response.content, ct),
        "size":     len(flow.response.content),
    }
    _captured.append(entry)
    # Flush after each capture so file is readable mid-session
    with open(_LOG_FILE, "w", encoding="utf-8") as f:
        json.dump(_captured, f, indent=2)
    print(f"[capture] {entry['status']} {entry['host']}{entry['path']} "
          f"params={list(entry['params'].keys())} keys={entry['keys'][:5]}")
