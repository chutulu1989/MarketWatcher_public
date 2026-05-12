"""
Convert a captured mitmproxy session JSON → Python fetcher stubs.

Usage:
    python tools/flow_to_fetcher.py                          # latest session
    python tools/flow_to_fetcher.py path/to/session.json     # specific file
    python tools/flow_to_fetcher.py --all                    # merge all sessions

Output: tools/generated_fetchers.py  (paste into fetchers.py and fill TODOs)
"""
import json
import os
import re
import sys
from pathlib import Path
from collections import defaultdict

TOOLS_DIR   = Path(__file__).parent
SESSION_DIR = TOOLS_DIR / "captured_sessions"
OUT_FILE    = TOOLS_DIR / "generated_fetchers.py"


def _slug(host: str, path: str) -> str:
    """Turn a host+path into a valid Python identifier."""
    combined = (host.split(".")[0] + "_" + path).lower()
    combined = re.sub(r"[^a-z0-9]+", "_", combined).strip("_")
    return combined[:60] or "endpoint"


def _dedupe(entries: list) -> list:
    """Deduplicate by (host, path) — keep highest-status entry."""
    seen = {}
    for e in entries:
        key = (e["host"], e["path"])
        if key not in seen or e["status"] < seen[key]["status"]:
            seen[key] = e
    return list(seen.values())


def _render_stub(e: dict) -> str:
    slug      = _slug(e["host"], e["path"])
    url       = f"https://{e['host']}{e['path']}"
    params    = e.get("params", {})
    keys      = e.get("keys", [])
    param_str = (
        "\n            ".join(f'"{k}": "{v}",' for k, v in params.items())
        if params else ""
    )
    param_block = (
        f"        params={{\n            {param_str}\n        }},\n"
        if param_str else ""
    )
    key_hint = f"# Response root keys: {keys}" if keys else ""

    return f'''
# Captured from {e["host"]} | status {e["status"]} | {e["ts"][:10]}
# {key_hint}
def get_{slug}() -> Optional[float]:
    try:
        r = _session.get(
            "{url}",
{param_block}            timeout=HTTP_TIMEOUT,
        )
        if r.status_code != 200:
            _log_fetch_error("TODO:{slug}", RuntimeError(f"HTTP {{r.status_code}}"))
            return None
        data = r.json()
        # TODO: extract value — available keys: {keys[:8]}
        return None
    except Exception as exc:
        _log_fetch_error("TODO:{slug}", exc)
        return None
'''


def load_sessions(paths: list[Path]) -> list:
    entries = []
    for p in paths:
        try:
            with open(p, encoding="utf-8") as f:
                entries.extend(json.load(f))
        except Exception as ex:
            print(f"[!] Could not read {p}: {ex}")
    return entries


def main():
    if "--all" in sys.argv:
        paths = sorted(SESSION_DIR.glob("*.json"))
    elif len(sys.argv) > 1 and sys.argv[1] != "--all":
        paths = [Path(sys.argv[1])]
    else:
        paths_sorted = sorted(SESSION_DIR.glob("*.json"))
        paths = [paths_sorted[-1]] if paths_sorted else []

    if not paths:
        print("[!] No session files found. Run start_proxy.sh first.")
        sys.exit(1)

    print(f"[*] Loading {len(paths)} session file(s)...")
    entries = load_sessions(paths)
    entries = [e for e in entries if e.get("status", 0) == 200]
    entries = _dedupe(entries)

    # Group by host for readability
    by_host = defaultdict(list)
    for e in entries:
        by_host[e["host"]].append(e)

    lines = [
        '"""',
        "Auto-generated fetcher stubs from mitmproxy capture.",
        "Search for TODO and fill in the value extraction.",
        "Then move each function into fetchers.py.",
        '"""',
        "from typing import Optional",
        "from fetchers import _session, HTTP_TIMEOUT, _log_fetch_error",
        "",
    ]
    total = 0
    for host, host_entries in sorted(by_host.items()):
        lines.append(f"\n# {'='*60}")
        lines.append(f"# {host.upper()}")
        lines.append(f"# {'='*60}")
        for e in sorted(host_entries, key=lambda x: x["path"]):
            lines.append(_render_stub(e))
            total += 1

    OUT_FILE.write_text("\n".join(lines), encoding="utf-8")
    print(f"[+] Generated {total} stubs → {OUT_FILE}")
    print(f"[*] Open tools/generated_fetchers.py, fill TODOs, paste into fetchers.py")


if __name__ == "__main__":
    main()
