#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
alerts.py — post-scan alert dispatcher.

Called by market_dashboard.main() after every successful _run().
Dispatches via configured channels:
  - SMTP email (requires SMTP_HOST / SMTP_USER / SMTP_PASS)
  - Windows desktop toast (requires winotify)

All channels are optional and fail silently so a broken alert config
never blocks the next scheduled scan.

Required env vars to enable alerts:
  ALERT_ENABLED=1
  ALERT_SCORE_THRESHOLD=3   (RED count that triggers, default 3)

Email-specific:
  ALERT_EMAIL_TO=you@example.com
  SMTP_HOST=smtp.gmail.com
  SMTP_PORT=587              (default)
  SMTP_USER=sender@gmail.com
  SMTP_PASS=app_password
  SMTP_FROM=sender@gmail.com (defaults to SMTP_USER)
"""
from __future__ import annotations

import os
import sqlite3
import smtplib
import textwrap
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from typing import Any

from dotenv import load_dotenv
load_dotenv()

# ── env helpers ───────────────────────────────────────────────────────────────

def _env(key: str, default: str = "") -> str:
    return os.environ.get(key, default).strip()

def _enabled() -> bool:
    return _env("ALERT_ENABLED") == "1"

def _threshold() -> int:
    try:
        return int(_env("ALERT_SCORE_THRESHOLD", "3"))
    except ValueError:
        return 3


# ── DB query ──────────────────────────────────────────────────────────────────

def _get_todays_signals(db_path: str) -> list[dict[str, Any]]:
    """Return all observations from today's latest run, ordered RED first."""
    try:
        con = sqlite3.connect(db_path)
        con.row_factory = sqlite3.Row
        try:
            rows = con.execute("""
                SELECT m.name AS metric_name, o.signal AS signal_level, o.details
                FROM observations o
                JOIN metrics m ON m.metric_id = o.metric_id
                JOIN runs r    ON r.run_id    = o.run_id
                WHERE r.run_id = (SELECT run_id FROM runs ORDER BY created_at DESC LIMIT 1)
                ORDER BY
                    CASE o.signal
                        WHEN 'RED'   THEN 0
                        WHEN 'AMBER' THEN 1
                        WHEN 'GREEN' THEN 2
                        ELSE 3
                    END,
                    m.name
            """).fetchall()
            return [dict(r) for r in rows]
        finally:
            con.close()
    except Exception as exc:
        print(f"[alerts] DB query failed: {exc}")
        return []


def check_alert_conditions(db_path: str) -> tuple[bool, list[dict[str, Any]]]:
    """
    Return (should_alert, signals).
    should_alert is True when RED count >= threshold.
    """
    signals = _get_todays_signals(db_path)
    reds    = [s for s in signals if s["signal_level"] == "RED"]
    return len(reds) >= _threshold(), signals


# ── message builders ──────────────────────────────────────────────────────────

def _build_subject(run_meta: dict[str, Any]) -> str:
    reds   = run_meta.get("metrics_red",   0)
    ambers = run_meta.get("metrics_amber", 0)
    date   = run_meta.get("run_date", "")
    return f"[MarketWatcher] {reds}🔴 {ambers}🟠 — {date}"


def _build_plain(run_meta: dict[str, Any], signals: list[dict[str, Any]]) -> str:
    reds   = [s for s in signals if s["signal_level"] == "RED"]
    ambers = [s for s in signals if s["signal_level"] == "AMBER"]

    lines = [
        f"MarketWatcher scan — {run_meta.get('run_date', '')}",
        f"RED: {len(reds)}  AMBER: {len(ambers)}  "
        f"GREEN: {run_meta.get('metrics_green', 0)}  "
        f"N/A: {run_meta.get('metrics_na', 0)}",
        "",
    ]

    if reds:
        lines.append("── RED signals ──────────────────────────────")
        for s in reds:
            detail = textwrap.shorten(s.get("details", ""), width=120, placeholder="…")
            lines.append(f"  🔴 {s['metric_name']}: {detail}")
        lines.append("")

    if ambers:
        lines.append("── AMBER signals ────────────────────────────")
        for s in ambers[:10]:
            detail = textwrap.shorten(s.get("details", ""), width=120, placeholder="…")
            lines.append(f"  🟠 {s['metric_name']}: {detail}")
        if len(ambers) > 10:
            lines.append(f"  … and {len(ambers) - 10} more")
        lines.append("")

    lines.append(f"Duration: {run_meta.get('duration_s', '?')}s")
    return "\n".join(lines)


def _build_html(run_meta: dict[str, Any], signals: list[dict[str, Any]]) -> str:
    reds   = [s for s in signals if s["signal_level"] == "RED"]
    ambers = [s for s in signals if s["signal_level"] == "AMBER"]

    def _row(emoji: str, name: str, detail: str, color: str) -> str:
        safe_name   = name.replace("&", "&amp;").replace("<", "&lt;")
        safe_detail = textwrap.shorten(detail, width=200, placeholder="…") \
                             .replace("&", "&amp;").replace("<", "&lt;")
        return (
            f'<tr style="background:{color}">'
            f'<td style="padding:4px 8px;white-space:nowrap">{emoji} <b>{safe_name}</b></td>'
            f'<td style="padding:4px 8px;color:#555">{safe_detail}</td>'
            f'</tr>'
        )

    red_rows   = "".join(_row("🔴", s["metric_name"], s.get("details",""), "#fff0f0") for s in reds)
    amber_rows = "".join(_row("🟠", s["metric_name"], s.get("details",""), "#fffbe6") for s in ambers[:10])
    amber_overflow = (
        f'<tr><td colspan="2" style="padding:4px 8px;color:#888">'
        f'… and {len(ambers)-10} more AMBER signals</td></tr>'
        if len(ambers) > 10 else ""
    )

    return f"""<!DOCTYPE html>
<html><body style="font-family:monospace;font-size:13px">
<h2 style="margin-bottom:4px">MarketWatcher — {run_meta.get("run_date","")}</h2>
<p style="margin-top:0;color:#555">
  🔴 {len(reds)} RED &nbsp;|&nbsp; 🟠 {len(ambers)} AMBER &nbsp;|&nbsp;
  🟢 {run_meta.get("metrics_green",0)} GREEN &nbsp;|&nbsp;
  ⚪ {run_meta.get("metrics_na",0)} N/A
</p>
<table style="border-collapse:collapse;width:100%;max-width:900px">
{red_rows}{amber_rows}{amber_overflow}
</table>
<p style="color:#aaa;font-size:11px">
  Scan completed in {run_meta.get("duration_s","?")}s
</p>
</body></html>"""


# ── delivery channels ─────────────────────────────────────────────────────────

def send_email_alert(run_meta: dict[str, Any], signals: list[dict[str, Any]]) -> None:
    """Send alert email via SMTP. Silently skips if SMTP_HOST not configured."""
    host = _env("SMTP_HOST")
    if not host:
        return

    to_addr   = _env("ALERT_EMAIL_TO")
    smtp_user = _env("SMTP_USER")
    smtp_pass = _env("SMTP_PASS")
    from_addr = _env("SMTP_FROM") or smtp_user
    port      = int(_env("SMTP_PORT", "587"))

    if not (to_addr and smtp_user and smtp_pass):
        print("[alerts] SMTP configured but ALERT_EMAIL_TO / SMTP_USER / SMTP_PASS missing — skipping email")
        return

    subject = _build_subject(run_meta)
    plain   = _build_plain(run_meta, signals)
    html    = _build_html(run_meta, signals)

    msg                    = MIMEMultipart("alternative")
    msg["Subject"]         = subject
    msg["From"]            = from_addr
    msg["To"]              = to_addr
    msg.attach(MIMEText(plain, "plain", "utf-8"))
    msg.attach(MIMEText(html,  "html",  "utf-8"))

    try:
        with smtplib.SMTP(host, port, timeout=15) as s:
            s.ehlo()
            s.starttls()
            s.login(smtp_user, smtp_pass)
            s.sendmail(from_addr, [to_addr], msg.as_string())
        print(f"[alerts] Email sent → {to_addr}")
    except Exception as exc:
        print(f"[alerts] Email failed: {exc}")


def send_windows_toast(run_meta: dict[str, Any]) -> None:
    """Send Windows desktop notification via winotify (if installed)."""
    try:
        from winotify import Notification, audio  # type: ignore[import]
    except ImportError:
        return

    reds   = run_meta.get("metrics_red",   0)
    ambers = run_meta.get("metrics_amber", 0)
    date   = run_meta.get("run_date", "today")

    toast = Notification(
        app_id    = "MarketWatcher",
        title     = f"MarketWatcher — {reds}🔴 {ambers}🟠",
        msg       = f"Scan complete ({date}): {reds} RED, {ambers} AMBER signals.",
        duration  = "long",
    )
    toast.set_audio(audio.Default, loop=False)
    try:
        toast.show()
        print("[alerts] Windows toast sent")
    except Exception as exc:
        print(f"[alerts] Toast failed: {exc}")


# ── main entry point ──────────────────────────────────────────────────────────

def dispatch_alerts(run_meta: dict[str, Any], db_path: str) -> None:
    """
    Called from market_dashboard.main() after every scan.
    Fires configured alert channels only when RED count >= threshold.
    Never raises — all failures are printed and swallowed.
    """
    if not _enabled():
        return

    try:
        should_alert, signals = check_alert_conditions(db_path)
        if not should_alert:
            return

        send_email_alert(run_meta, signals)
        send_windows_toast(run_meta)

    except Exception as exc:
        print(f"[alerts] Unexpected error in dispatch_alerts: {exc}")
