"""NYSE market calendar helpers and sidebar market-clock HTML block."""
from __future__ import annotations
import sys
import datetime as dt
from datetime import date, datetime, timezone, timedelta

from dashboard._constants import OB
from dashboard._html import _html


_NYSE_HOLIDAYS: dict[date, str] = {
    # 2025
    date(2025,  1,  1): "New Year's Day",
    date(2025,  1, 20): "MLK Day",
    date(2025,  2, 17): "Presidents' Day",
    date(2025,  4, 18): "Good Friday",
    date(2025,  5, 26): "Memorial Day",
    date(2025,  6, 19): "Juneteenth",
    date(2025,  7,  4): "Independence Day",
    date(2025,  9,  1): "Labor Day",
    date(2025, 11, 27): "Thanksgiving",
    date(2025, 12, 25): "Christmas",
    # 2026
    date(2026,  1,  1): "New Year's Day",
    date(2026,  1, 19): "MLK Day",
    date(2026,  2, 16): "Presidents' Day",
    date(2026,  4,  3): "Good Friday",
    date(2026,  5, 25): "Memorial Day",
    date(2026,  6, 19): "Juneteenth",
    date(2026,  7,  3): "Independence Day (obs.)",
    date(2026,  9,  7): "Labor Day",
    date(2026, 11, 26): "Thanksgiving",
    date(2026, 12, 25): "Christmas",
}


def _third_friday(year: int, month: int) -> date:
    d = date(year, month, 1)
    return d + timedelta(days=(4 - d.weekday()) % 7 + 14)


def _calendar_flags(d: date) -> list[str]:
    """Return list of notable labels for the given date."""
    flags = []
    if d in _NYSE_HOLIDAYS:
        flags.append(f"⛔ {_NYSE_HOLIDAYS[d]}")
    tf = _third_friday(d.year, d.month)
    if d == tf:
        if d.month in (3, 6, 9, 12):
            flags.append("⚡ QUAD WITCHING")
        else:
            flags.append("⚡ MONTHLY OPEX")
    if d.month in (3, 6, 9, 12) and d == tf - timedelta(days=1):
        flags.append("◈ QUAD EVE")
    return flags


def _next_trading_day(d: date) -> date:
    """Return the next NYSE trading day after d."""
    nxt = d + timedelta(days=1)
    while nxt.weekday() >= 5 or nxt in _NYSE_HOLIDAYS:
        nxt += timedelta(days=1)
    return nxt


def _market_clock_html() -> str:
    """Return sidebar HTML block with live-ish NYSE market status."""
    try:
        from zoneinfo import ZoneInfo
        et_tz = ZoneInfo("America/New_York")
    except Exception:
        et_tz = timezone(timedelta(hours=-5))

    now   = datetime.now(et_tz)
    today = now.date()
    t     = now.time()

    _OPEN  = dt.time(9, 30)
    _CLOSE = dt.time(16,  0)
    _PRE   = dt.time( 4,  0)
    _AH    = dt.time(20,  0)

    def _hm(seconds: float) -> str:
        m = int(seconds // 60)
        h, m = divmod(m, 60)
        return f"{h}h {m:02d}m" if h else f"{m}m"

    holiday = _NYSE_HOLIDAYS.get(today)
    weekend = today.weekday() >= 5

    if holiday:
        status     = "CLOSED"
        detail     = holiday
        status_col = OB["amber"]
    elif weekend:
        ntd        = _next_trading_day(today)
        status     = "CLOSED"
        detail     = (f"Weekend — next: {ntd:%a %b %-d}"
                      if sys.platform != "win32"
                      else f"Weekend — next: {ntd.strftime('%a %b %d').lstrip('0')}")
        status_col = OB["text_dim"]
    elif _OPEN <= t < _CLOSE:
        close_dt   = now.replace(hour=16, minute=0, second=0, microsecond=0)
        status     = "OPEN"
        detail     = f"Closes in {_hm((close_dt - now).total_seconds())}"
        status_col = OB["green"]
    elif _PRE <= t < _OPEN:
        open_dt    = now.replace(hour=9, minute=30, second=0, microsecond=0)
        status     = "PRE-MKT"
        detail     = f"Opens in {_hm((open_dt - now).total_seconds())}"
        status_col = OB["amber"]
    elif _CLOSE <= t < _AH:
        status     = "AFTER-HRS"
        detail     = "Extended session active"
        status_col = OB["amber"]
    else:
        ntd        = _next_trading_day(today)
        status     = "CLOSED"
        detail     = (f"Next: {ntd:%a %b %-d}"
                      if sys.platform != "win32"
                      else f"Next: {ntd.strftime('%a %b %d')}")
        status_col = OB["text_dim"]

    flags      = _calendar_flags(today)
    flags_html = "".join(
        f'<div style="font-size:9px;color:{OB["amber"]};letter-spacing:.08em;'
        f'margin-top:3px;">{f}</div>'
        for f in flags
    )

    return _html(f"""
<div style="font-family:'Roboto Mono',monospace;background:{OB['bg_panel']};
            border-top:1px solid {OB['border']};padding:10px 12px 8px;margin:0 -1rem;">
  <div style="font-size:7.5px;color:{OB['text_dim']};letter-spacing:.22em;
              margin-bottom:6px;">NYSE MARKET CLOCK</div>
  <div style="font-size:18px;font-weight:700;color:{OB['text']};
              letter-spacing:.06em;line-height:1;">{now.strftime("%H:%M")} ET</div>
  <div style="font-size:9px;color:{OB['text_dim']};margin-top:1px;">
    {now.strftime("%a, %d %b %Y")}</div>
  <div style="margin-top:6px;display:flex;align-items:center;gap:6px;">
    <span style="font-size:10px;font-weight:700;color:{status_col};
                 letter-spacing:.1em;">{status}</span>
    <span style="font-size:8.5px;color:{OB['text_dim']};">{detail}</span>
  </div>
  {flags_html}
</div>""")
