"""Boot sequence — startup self-diagnosis terminal."""
from __future__ import annotations
import glob
import json
import os
import re
import subprocess
import sys
import time
import datetime as dt

import streamlit as st
from dashboard._constants import OB

_APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _build_boot_checks(
    db_ok: bool,
    api_keys: dict[str, bool],
    last_run_age: int | None,
    metric_count: int,
    test_results: list[tuple[str, int, int, float]],
) -> list[tuple[str, str, str]]:
    """Return (label, detail, level) rows for the boot terminal. Pure — no Streamlit calls."""
    data_ok = last_run_age is not None and last_run_age <= 1
    checks: list[tuple[str, str, str]] = [
        ("KERNEL INIT",       "OPENBRIDGE v2.1 LOADED",                           "ok"),
        ("SQLITE DATABASE",   "ONLINE" if db_ok else "NOT FOUND — run market_dashboard.py first",
                              "ok" if db_ok else "fail"),
        ("FRED API KEY",      "CONFIGURED" if api_keys["FRED_API_KEY"]   else "MISSING — FRED feeds degraded",
                              "ok" if api_keys["FRED_API_KEY"]   else "warn"),
        ("EIA API KEY",       "CONFIGURED" if api_keys["EIA_API_KEY"]    else "MISSING — Cushing N/A",
                              "ok" if api_keys["EIA_API_KEY"]    else "warn"),
        ("QUANDL API KEY",    "CONFIGURED" if api_keys["QUANDL_API_KEY"] else "MISSING — VIX fallback active",
                              "ok" if api_keys["QUANDL_API_KEY"] else "warn"),
        ("DATA CURRENCY",     (f"CURRENT (age={last_run_age}d)" if data_ok
                               else (f"STALE ({last_run_age}d) — RESCAN RECOMMENDED"
                                     if last_run_age is not None else "NO SCAN ON RECORD")),
                              "ok" if data_ok else ("warn" if last_run_age is not None else "fail")),
        ("METRICS LOADED",    f"{metric_count} OBSERVATIONS" if metric_count else "UNKNOWN",
                              "ok" if metric_count >= 40 else ("warn" if metric_count > 0 else "fail")),
    ]
    if test_results:
        checks.append(("──── TEST SUITE ────", "", "_sep"))
    for name, passed, failed, elapsed in test_results:
        if failed == 0 and passed > 0:
            level, detail = "ok",   f"{passed} PASSED  ({elapsed:.2f}s)"
        elif failed > 0:
            level, detail = "fail", f"{failed} FAILED  {passed} passed  ({elapsed:.2f}s)"
        else:
            level, detail = "warn", f"NO TESTS COLLECTED  ({elapsed:.2f}s)"
        checks.append((f"  {name}", detail, level))
    total_p = sum(r[1] for r in test_results)
    total_f = sum(r[2] for r in test_results)
    if test_results:
        suite_status = "ok" if total_f == 0 else "fail"
        checks.append(("  SUITE TOTAL",
                        f"{total_p} PASSED  {total_f} FAILED" if total_f else f"{total_p} PASSED  ALL GREEN",
                        suite_status))
    checks.append(("THREAT ENGINE",
                   "READY — FACTOR-WEIGHTED COMPOSITE ACTIVE" if total_f == 0 else "DEGRADED — FIX FAILING TESTS",
                   "ok" if total_f == 0 else "warn"))
    return checks


def _run_pytest_module(test_file: str) -> tuple[int, int, float]:
    """Run a single pytest file. Returns (passed, failed, elapsed_sec)."""
    t0 = time.monotonic()
    try:
        r = subprocess.run(
            [sys.executable, "-m", "pytest", test_file, "--tb=no"],
            capture_output=True, text=True, cwd=_APP_ROOT, timeout=30,
        )
        out = r.stdout + r.stderr
    except Exception:
        return 0, 1, time.monotonic() - t0
    elapsed = time.monotonic() - t0
    passed = failed = 0
    for line in out.splitlines():
        m = re.search(r"(\d+) passed", line)
        if m:
            passed = int(m.group(1))
        m = re.search(r"(\d+) failed", line)
        if m:
            failed = int(m.group(1))
        m = re.search(r"(\d+) error", line)
        if m:
            failed += int(m.group(1))
    return passed, failed, elapsed


def render_boot_sequence() -> None:
    """Military terminal self-diagnosis on first open of the day. No-op if already run."""
    today = dt.date.today().isoformat()
    if st.session_state.get("_mw_booted") == today:
        return

    db_path       = os.path.join(_APP_ROOT, "marketwatcher.db")
    last_run_path = os.path.join(_APP_ROOT, ".last_run.json")
    tests_dir     = os.path.join(_APP_ROOT, "tests")

    db_ok = os.path.exists(db_path)
    api_keys = {k: bool(os.getenv(k, "")) for k in
                ("FRED_API_KEY", "EIA_API_KEY", "QUANDL_API_KEY")}

    last_run_age: int | None = None
    metric_count = 0
    try:
        lrj = json.loads(open(last_run_path, encoding="utf-8").read())
        run_str = lrj.get("run_date", "")
        if run_str:
            last_run_age = (dt.date.today() - dt.date.fromisoformat(run_str)).days
        metric_count = int(lrj.get("metrics_total", 0))
    except Exception:
        pass

    test_files = sorted(glob.glob(os.path.join(tests_dir, "test_*.py"))) if os.path.isdir(tests_dir) else []
    test_results: list[tuple[str, int, int, float]] = []
    for tf in test_files:
        passed, failed, elapsed = _run_pytest_module(tf)
        test_results.append((os.path.basename(tf), passed, failed, elapsed))

    SEP    = "─" * 60
    checks = _build_boot_checks(db_ok, api_keys, last_run_age, metric_count, test_results)

    STATUS = {
        "ok":   ("[  OK  ]",  OB["green"]),
        "warn": ("[ WARN ]",  OB["amber"]),
        "fail": ("[FAILED]",  OB["red"]),
        "_sep": ("",          OB["text_dim"]),
    }

    panel = st.empty()
    ph    = OB["phosphor"]
    dim   = OB["text_dim"]
    lbl   = OB["text_label"]
    bg_p  = OB["bg_panel"]

    def _draw(rows: list) -> None:
        body = "<br>".join(rows)
        panel.markdown(f"""
<div style="background:{OB['bg_app']};min-height:100vh;display:flex;flex-direction:column;
            justify-content:center;align-items:center;padding:40px 20px;">
  <div style="width:min(860px,96vw);">
    <div style="font-family:'Share Tech Mono','Roboto Mono',monospace;font-size:10px;
                color:{ph};letter-spacing:.25em;margin-bottom:18px;text-align:center;">
      ⬡ MARKETWATCHER · THREAT ASSESSMENT SYSTEM · STARTUP DIAGNOSTIC
    </div>
    <div style="font-family:'Share Tech Mono','Roboto Mono',monospace;font-size:12.5px;
                color:{OB['text']};line-height:2.1;background:{bg_p};
                border:1px solid {ph}44;border-top:2px solid {ph};
                padding:24px 32px;white-space:pre-wrap;">
      {body}
    </div>
    <div style="font-family:'Share Tech Mono',monospace;font-size:9px;color:{dim};
                letter-spacing:.16em;margin-top:10px;text-align:center;">
      CLASSIFICATION: UNCLASSIFIED // OPERATOR USE ONLY
    </div>
  </div>
</div>""", unsafe_allow_html=True)

    rows: list = []
    rows.append(f'<span style="color:{ph};">INITIALIZING SYSTEM...</span>')
    rows.append(f'<span style="color:{dim};">{SEP}</span>')
    _draw(rows)
    time.sleep(0.35)

    for label, detail, level in checks:
        if level == "_sep":
            rows.append(f'<span style="color:{dim};">{SEP}</span>')
            rows.append(f'<span style="color:{dim};">&nbsp;&nbsp;{label}</span>')
        else:
            tag, col = STATUS[level]
            rows.append(
                f'<span style="color:{col};font-weight:700;">{tag}</span>'
                f'<span style="color:{lbl};">&nbsp;{label:<26}</span>'
                f'<span style="color:{col};">{detail}</span>'
            )
        _draw(rows)
        time.sleep(0.18)

    rows.append(f'<span style="color:{dim};">{SEP}</span>')
    rows.append(f'<span style="color:{ph};">ALL CHECKS COMPLETE — LOADING DASHBOARD</span>')
    _draw(rows)
    time.sleep(0.35)

    for i in range(11):
        bar = "█" * i + "░" * (10 - i)
        rows[-1] = f'<span style="color:{ph};">LOADING  [{bar}]  {i*10:>3}%</span>'
        _draw(rows)
        time.sleep(0.07)

    st.session_state["_mw_booted"] = today
    panel.empty()
    st.rerun()
