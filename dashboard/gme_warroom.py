#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
GME War Room — market plumbing, options pressure, technical, social, and macro
signals specific to GameStop / Gameshire Hathaway thesis monitoring.

Persists to the shared marketwatcher.db in 3 dedicated tables:
  - gme_warroom_snapshots   (daily signal snapshots per category/metric)
  - gme_options_chain       (full GME options chain snapshots)
  - gme_ftd                 (SEC FTD data for GME)

Called by dashboard_app.py via run_warroom() (cached with st.cache_data).
"""
from __future__ import annotations

import datetime as dt
import io
import math
import sqlite3
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
import requests
import yfinance as yf

# ── Constants ─────────────────────────────────────────────────────────────────
GME_TICKER  = "GME"
EBAY_TICKER = "EBAY"
XRT_TICKER  = "XRT"
CHWY_TICKER = "CHWY"

ROOT    = Path(__file__).parent.parent   # dashboard/gme_warroom.py → project root
DB_PATH = ROOT / "marketwatcher.db"

# Callable alias so every call-site gets today's date, not the import-time date.
# (Streamlit keeps modules resident for the lifetime of the server process.)
_today       = dt.date.today
HTTP_TIMEOUT = 12

import os as _os
try:
    from dotenv import load_dotenv as _load_dotenv
    _load_dotenv(ROOT / ".env")
except ImportError:
    pass
_USER_AGENT = _os.getenv("APP_USER_AGENT", "MarketWatcher/1.0 research@example.com")

_session = requests.Session()
_session.headers.update({
    "User-Agent": _USER_AGENT,
    "Accept":     "application/json, text/plain, */*",
})

# ── Perfect Storm config ──────────────────────────────────────────────────────
PERFECT_STORM_WEIGHTS: Dict[str, float] = {
    "ma":        0.25,
    "plumbing":  0.25,
    "options":   0.15,
    "technical": 0.15,
    "social":    0.10,
    "macro":     0.10,
}

# (min_threshold, zone_label, hex_color) — first match wins descending
STORM_ZONES: List[Tuple[int, str, str]] = [
    (75, "CHAOS",    "#9333ea"),
    (50, "PRESSURE", "#ef4444"),
    (25, "BUILDING", "#f59e0b"),
    (0,  "CALM",     "#22c55e"),
]

# GME approximate BTC holdings (board disclosed March 2025); update on new purchases
GME_BTC_HOLDINGS = 4_710

# ── Scoring thresholds (named so intent survives calibration changes) ─────────
# M&A
_SC13D_RED          = 3       # >= 3 activist accumulation filings in 90d
_SC13D_AMBER        = 1
_EBAY_SC13_AMBER    = 5       # elevated cross-ownership activity
_NAV_PREMIUM_RED    = 500.0   # stock price > 500% above cash+BTC NAV/share
_NAV_PREMIUM_AMBER  = 200.0

# Plumbing — SEC FTD
_FTD_RED_RATIO      = 3.0     # FTD > 3× 30d average
_FTD_RED_ABS        = 1_000_000  # or absolute > 1M shares
_FTD_AMBER_RATIO    = 2.0
_FTD_AMBER_ABS      = 300_000
# Plumbing — FINRA REGSHO short volume
_SHORT_VOL_RED      = 60.0    # % of total daily volume
_SHORT_VOL_AMBER    = 50.0

# Options
_PC_RATIO_RED       = 2.0     # put/call OI > 2 = heavy defensive loading
_PC_RATIO_AMBER_HI  = 1.3
_PC_RATIO_AMBER_LO  = 0.5     # < 0.5 = call-heavy, gamma squeeze risk
_MAX_PAIN_AMBER_PCT = 15.0    # max pain > 15% away from spot
_GEX_RED            = -5e6    # negative GEX = dealers amplify moves
_IV_RANK_RED        = 80.0
_IV_RANK_AMBER      = 50.0

# Technical
_BB_SQUEEZE_WIDTH   = 0.05    # Bollinger band width < 5% of price = compression

# Social — Reddit Superstonk concurrent active users
_SS_ACTIVE_RED      = 5_000
_SS_ACTIVE_AMBER    = 2_000
# Social — VADER sentiment
_VADER_BULLISH      =  0.5
_VADER_BEARISH      = -0.3

# DFV alert window
_DFV_ALERT_HOURS    = 48

# ── Signal type ───────────────────────────────────────────────────────────────
@dataclass
class GmeSignal:
    level:  str                  # "RED" | "AMBER" | "GREEN" | "N/A"
    detail: str                  # human-readable explanation
    value:  Optional[float] = None  # raw numeric for charting/DB storage

def _na(reason: str = "") -> GmeSignal:
    return GmeSignal("N/A", reason or "data unavailable")


# ── Database layer ────────────────────────────────────────────────────────────
def db_connect() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH)
    con.execute("PRAGMA foreign_keys=ON")
    con.row_factory = sqlite3.Row
    return con

def db_init() -> None:
    schema = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS gme_warroom_snapshots (
  snap_id    INTEGER PRIMARY KEY AUTOINCREMENT,
  snap_date  DATE    NOT NULL,
  category   TEXT    NOT NULL,
  metric     TEXT    NOT NULL,
  signal     TEXT    CHECK(signal IN ('GREEN','AMBER','RED','N/A')) NOT NULL,
  value_num  REAL,
  detail     TEXT,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(snap_date, category, metric)
);
CREATE INDEX IF NOT EXISTS idx_gws_cat_date
  ON gme_warroom_snapshots(category, snap_date);

CREATE TABLE IF NOT EXISTS gme_options_chain (
  chain_id      INTEGER PRIMARY KEY AUTOINCREMENT,
  snap_date     DATE NOT NULL,
  expiry        DATE NOT NULL,
  option_type   TEXT CHECK(option_type IN ('call','put')) NOT NULL,
  strike        REAL NOT NULL,
  open_interest INTEGER,
  volume        INTEGER,
  implied_vol   REAL,
  bid           REAL,
  ask           REAL,
  created_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(snap_date, expiry, option_type, strike)
);
CREATE INDEX IF NOT EXISTS idx_goc_date_expiry
  ON gme_options_chain(snap_date, expiry);

CREATE TABLE IF NOT EXISTS gme_ftd (
  ftd_id      INTEGER PRIMARY KEY AUTOINCREMENT,
  settle_date DATE NOT NULL,
  symbol      TEXT NOT NULL,
  quantity    INTEGER,
  price       REAL,
  created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(settle_date, symbol)
);
CREATE INDEX IF NOT EXISTS idx_gftd_settle
  ON gme_ftd(settle_date, symbol);
"""
    with db_connect() as con:
        con.executescript(schema)


def db_save_snapshot(category: str, metric: str, sig: GmeSignal) -> None:
    with db_connect() as con:
        con.execute("""
            INSERT INTO gme_warroom_snapshots
              (snap_date, category, metric, signal, value_num, detail)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(snap_date, category, metric) DO UPDATE SET
              signal    = excluded.signal,
              value_num = excluded.value_num,
              detail    = excluded.detail
        """, (_today().isoformat(), category, metric,
              sig.level, sig.value, sig.detail))


def db_load_history(category: str, metric: str, days: int = 90) -> pd.DataFrame:
    cutoff = (_today() - dt.timedelta(days=days)).isoformat()
    with db_connect() as con:
        return pd.read_sql_query(
            """SELECT snap_date, signal, value_num
               FROM gme_warroom_snapshots
               WHERE category=? AND metric=? AND snap_date>=?
               ORDER BY snap_date""",
            con, params=(category, metric, cutoff),
        )


def db_load_ftd(symbol: str = "GME", days: int = 90) -> pd.DataFrame:
    cutoff = (_today() - dt.timedelta(days=days)).isoformat()
    with db_connect() as con:
        return pd.read_sql_query(
            """SELECT settle_date, quantity, price
               FROM gme_ftd
               WHERE symbol=? AND settle_date>=?
               ORDER BY settle_date""",
            con, params=(symbol, cutoff),
        )


def _tbl_exists(con: sqlite3.Connection, tbl: str) -> bool:
    return bool(con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (tbl,)
    ).fetchone())


# ── M&A / NAV Tracker ────────────────────────────────────────────────────────
def _edgar_count(ticker: str, form_types: str, days: int = 90) -> Optional[int]:
    """Count recent EDGAR full-text search hits for a ticker + form type(s)."""
    cutoff = (_today() - dt.timedelta(days=days)).strftime("%Y-%m-%d")
    try:
        r = _session.get(
            "https://efts.sec.gov/LATEST/search-index",
            params={
                "q":         f'"{ticker}"',
                "dateRange": "custom",
                "startdt":   cutoff,
                "enddt":     _today().strftime("%Y-%m-%d"),
                "forms":     form_types,
            },
            timeout=HTTP_TIMEOUT,
        )
        if r.status_code == 200:
            return int(r.json().get("hits", {}).get("total", {}).get("value", 0))
    except Exception:
        pass  # network / JSON parse error — caller treats None as unavailable
    return None


def _gme_nav_vs_price() -> Optional[Dict[str, Any]]:
    """Estimate GME intrinsic NAV per share: (cash + BTC treasury) / shares."""
    try:
        info   = yf.Ticker(GME_TICKER).info
        price  = info.get("currentPrice") or info.get("regularMarketPrice")
        cash   = info.get("totalCash")
        shares = info.get("sharesOutstanding")
        if not (price and cash and shares):
            return None
        btc_price = 0.0
        try:
            btc_price = float(yf.Ticker("BTC-USD").fast_info.last_price or 0)
        except Exception:
            pass  # BTC price unavailable — NAV calculated without treasury component
        btc_value = GME_BTC_HOLDINGS * btc_price
        nav_ps    = (cash + btc_value) / shares
        premium   = (price - nav_ps) / nav_ps * 100 if nav_ps > 0 else None
        return {
            "price":       float(price),
            "nav_ps":      nav_ps,
            "premium_pct": premium,
            "cash":        float(cash),
            "btc_value":   btc_value,
            "shares":      int(shares),
        }
    except Exception:
        return None  # yfinance outage or missing balance sheet fields


def fetch_ma_data() -> Dict[str, Any]:
    return {
        "gme_13d":    _edgar_count("GME",  "SC 13D",          days=90),
        "gme_sc13":   _edgar_count("GME",  "SC 13D,SC 13G",   days=90),
        "ebay_sc13":  _edgar_count("EBAY", "SC 13D,SC 13G",   days=90),
        "nav":        _gme_nav_vs_price(),
    }


def score_ma(data: Dict[str, Any]) -> Tuple[int, Dict[str, GmeSignal]]:
    sigs:  Dict[str, GmeSignal] = {}
    score: int = 0

    # SC 13D (activist / accumulation filings)
    n13d = data.get("gme_13d")
    if n13d is None:
        sigs["GME SC 13D filings (90d)"] = _na("EDGAR unavailable")
    elif n13d >= _SC13D_RED:
        sigs["GME SC 13D filings (90d)"] = GmeSignal(
            "RED", f"{n13d} activist/accumulation filings", float(n13d))
        score += 40
    elif n13d >= _SC13D_AMBER:
        sigs["GME SC 13D filings (90d)"] = GmeSignal(
            "AMBER", f"{n13d} SC 13D filing(s)", float(n13d))
        score += 20
    else:
        sigs["GME SC 13D filings (90d)"] = GmeSignal(
            "GREEN", "No recent SC 13D activity", 0.0)

    # eBay ownership changes (M&A watch proxy)
    ebay = data.get("ebay_sc13")
    if ebay is None:
        sigs["EBAY ownership changes (90d)"] = _na("EDGAR unavailable")
    elif ebay >= _EBAY_SC13_AMBER:
        sigs["EBAY ownership changes (90d)"] = GmeSignal(
            "AMBER", f"{ebay} SC 13 filings (elevated activity)", float(ebay))
        score += 15
    else:
        sigs["EBAY ownership changes (90d)"] = GmeSignal(
            "GREEN", f"{ebay or 0} SC 13 filings", float(ebay or 0))

    # NAV vs market price premium
    nav = data.get("nav")
    if nav is None:
        sigs["GME NAV premium"] = _na("price/balance sheet unavailable")
    else:
        prem   = nav.get("premium_pct")
        nav_ps = nav.get("nav_ps", 0.0)
        price  = nav.get("price", 0.0)
        if prem is None:
            sigs["GME NAV premium"] = _na("NAV calc failed")
        elif prem > _NAV_PREMIUM_RED:
            sigs["GME NAV premium"] = GmeSignal(
                "RED",
                f"Price ${price:.2f} vs NAV ${nav_ps:.2f} (+{prem:.0f}% premium)",
                prem)
            score += 30
        elif prem > _NAV_PREMIUM_AMBER:
            sigs["GME NAV premium"] = GmeSignal(
                "AMBER",
                f"Price ${price:.2f} vs NAV ${nav_ps:.2f} (+{prem:.0f}% premium)",
                prem)
            score += 15
        elif prem < 0:
            sigs["GME NAV premium"] = GmeSignal(
                "GREEN",
                f"Price ${price:.2f} below NAV ${nav_ps:.2f} ({prem:.0f}%)",
                prem)
        else:
            sigs["GME NAV premium"] = GmeSignal(
                "GREEN",
                f"Price ${price:.2f} vs NAV ${nav_ps:.2f} (+{prem:.0f}%)",
                prem)

    return min(score, 100), sigs


# ── Market Plumbing (FTD + short volume) ─────────────────────────────────────
def _fetch_sec_ftd_file(period_code: str) -> Optional[pd.DataFrame]:
    """
    Download and parse one SEC FTD ZIP.
    period_code examples: '202504a', '202504b', '202505a'
    """
    url = (f"https://www.sec.gov/files/data/fails-deliver-data/"
           f"cnsfails{period_code}.zip")
    try:
        r = _session.get(url, timeout=30)
        if r.status_code != 200:
            return None
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            with z.open(z.namelist()[0]) as f:
                df = pd.read_csv(f, sep="|", dtype=str, on_bad_lines="skip")
        df.columns = [c.strip() for c in df.columns]
        return df
    except Exception:
        return None  # network error or malformed ZIP


def _ingest_ftd(df: pd.DataFrame) -> None:
    """Persist GME rows from a parsed FTD DataFrame into gme_ftd."""
    sym_col  = next((c for c in df.columns
                     if c.upper() in ("SYMBOL", "ISSUER SYMBOL")), None)
    if sym_col is None:
        return
    gme = df[df[sym_col].str.upper().str.strip() == "GME"].copy()
    if gme.empty:
        return
    date_col = next((c for c in df.columns
                     if "DATE" in c.upper() or "SETTLEMENT" in c.upper()), None)
    qty_col  = next((c for c in df.columns
                     if "QUANTITY" in c.upper() or "FAILS" in c.upper()), None)
    px_col   = next((c for c in df.columns if c.upper() == "PRICE"), None)
    if not (date_col and qty_col):
        return
    with db_connect() as con:
        for _, row in gme.iterrows():
            try:
                settle_date = str(row[date_col]).strip()
                qty         = int(str(row[qty_col]).replace(",", "").strip())
                price       = float(row[px_col]) if px_col and row[px_col] else None
                con.execute(
                    "INSERT OR IGNORE INTO gme_ftd"
                    " (settle_date, symbol, quantity, price)"
                    " VALUES (?, 'GME', ?, ?)",
                    (settle_date, qty, price),
                )
            except Exception:
                continue  # malformed row — skip and persist the rest


def _fetch_and_ingest_ftds() -> None:
    """Try current and prior month FTD ZIP files; persist GME rows to DB."""
    today       = _today()
    year, month = today.year, today.month
    prior_month = month - 1 if month > 1 else 12
    prior_year  = year     if month > 1 else year - 1
    for code in [
        f"{year}{month:02d}b",
        f"{year}{month:02d}a",
        f"{prior_year}{prior_month:02d}b",
        f"{prior_year}{prior_month:02d}a",
    ]:
        df = _fetch_sec_ftd_file(code)
        if df is not None:
            _ingest_ftd(df)


def _fetch_gme_short_vol() -> Optional[Dict[str, Any]]:
    """FINRA REGSHO daily flat file — try most recent available trading day."""
    for delta in range(1, 8):
        d = _today() - dt.timedelta(days=delta)
        if d.weekday() >= 5:
            continue
        url = (f"https://cdn.finra.org/equity/regsho/daily/"
               f"CNMSshvol{d.strftime('%Y%m%d')}.txt")
        try:
            r = _session.get(url, timeout=HTTP_TIMEOUT)
            if r.status_code != 200:
                continue
            for line in r.text.splitlines()[1:]:
                parts = line.split("|")
                if len(parts) < 3 or parts[0].upper() != "GME":
                    continue
                sv = int(parts[1]); tv = int(parts[2])
                return {
                    "short_vol":  sv,
                    "total_vol":  tv,
                    "short_pct":  sv / tv * 100 if tv else None,
                    "date":       d.isoformat(),
                }
        except Exception:
            continue  # network error for this date — try the next trading day
    return None


def fetch_plumbing_data() -> Dict[str, Any]:
    _fetch_and_ingest_ftds()
    return {
        "ftd_df":    db_load_ftd("GME", days=30),
        "short_vol": _fetch_gme_short_vol(),
    }


def score_plumbing(data: Dict[str, Any]) -> Tuple[int, Dict[str, GmeSignal]]:
    sigs:  Dict[str, GmeSignal] = {}
    score: int = 0

    ftd_df = data.get("ftd_df", pd.DataFrame())
    if ftd_df.empty:
        sigs["GME FTD (SEC)"] = _na("FTD data unavailable")
    else:
        qty = ftd_df["quantity"].dropna()
        if qty.empty:
            sigs["GME FTD (SEC)"] = _na("FTD qty empty")
        else:
            latest = float(qty.iloc[-1])
            avg    = float(qty.mean())
            ratio  = latest / avg if avg > 0 else 0.0
            if ratio > _FTD_RED_RATIO or latest > _FTD_RED_ABS:
                sigs["GME FTD (SEC)"] = GmeSignal(
                    "RED", f"FTD {latest:,.0f} ({ratio:.1f}x 30d avg)", latest)
                score += 40
            elif ratio > _FTD_AMBER_RATIO or latest > _FTD_AMBER_ABS:
                sigs["GME FTD (SEC)"] = GmeSignal(
                    "AMBER", f"FTD {latest:,.0f} ({ratio:.1f}x 30d avg)", latest)
                score += 20
            else:
                sigs["GME FTD (SEC)"] = GmeSignal(
                    "GREEN", f"FTD {latest:,.0f} ({ratio:.1f}x 30d avg)", latest)

    sv = data.get("short_vol")
    if sv is None:
        sigs["GME short volume %"] = _na("FINRA REGSHO unavailable")
    else:
        pct = sv.get("short_pct")
        d   = sv.get("date", "")
        if pct is None:
            sigs["GME short volume %"] = _na("REGSHO parse error")
        elif pct > _SHORT_VOL_RED:
            sigs["GME short volume %"] = GmeSignal(
                "RED", f"Short vol {pct:.1f}% on {d}", pct)
            score += 35
        elif pct > _SHORT_VOL_AMBER:
            sigs["GME short volume %"] = GmeSignal(
                "AMBER", f"Short vol {pct:.1f}% on {d}", pct)
            score += 15
        else:
            sigs["GME short volume %"] = GmeSignal(
                "GREEN", f"Short vol {pct:.1f}% on {d}", pct)

    return min(score, 100), sigs


# ── Options Pressure ──────────────────────────────────────────────────────────
def _compute_max_pain(calls: pd.DataFrame, puts: pd.DataFrame,
                      strikes: List[float]) -> Optional[float]:
    """Find strike minimising total ITM option-holder loss."""
    if not strikes:
        return None
    best_strike, best_pain = strikes[0], float("inf")
    for s in strikes:
        call_pain = float(calls[calls["strike"] <= s]["openInterest"].fillna(0).sum() * s)
        put_pain  = float(puts[puts["strike"] >= s]["openInterest"].fillna(0).sum() * s)
        if call_pain + put_pain < best_pain:
            best_pain, best_strike = call_pain + put_pain, s
    return best_strike


def _approx_gamma(oi: float, iv: float, S: float, K: float, t: float) -> float:
    """Black-Scholes gamma × OI for GEX calculation."""
    if t <= 0 or iv <= 0 or S <= 0 or K <= 0:
        return 0.0
    try:
        d1  = (math.log(S / K) + 0.5 * iv * iv * t) / (iv * math.sqrt(t))
        nd1 = math.exp(-0.5 * d1 * d1) / math.sqrt(2 * math.pi)
        return oi * nd1 / (S * iv * math.sqrt(t))
    except (ValueError, ZeroDivisionError, OverflowError):
        # Degenerate inputs (e.g. deep ITM/OTM with extreme IV) — contribute 0 GEX
        return 0.0


def fetch_options_data() -> Dict[str, Any]:
    try:
        ticker = yf.Ticker(GME_TICKER)
        exps   = ticker.options
        if not exps:
            return {"error": "no expirations returned"}
        spot = getattr(ticker.fast_info, "last_price", None)
        chains: List[Tuple[str, dt.date, pd.DataFrame, pd.DataFrame]] = []
        for exp in exps[:6]:
            try:
                chain    = ticker.option_chain(exp)
                exp_date = dt.date.fromisoformat(exp)
                with db_connect() as con:
                    for opt_type, df_leg in [("call", chain.calls), ("put", chain.puts)]:
                        for _, row in df_leg.iterrows():
                            try:
                                con.execute("""
                                    INSERT OR IGNORE INTO gme_options_chain
                                      (snap_date, expiry, option_type, strike,
                                       open_interest, volume, implied_vol, bid, ask)
                                    VALUES (?,?,?,?,?,?,?,?,?)
                                """, (
                                    _today().isoformat(), exp, opt_type,
                                    float(row.get("strike", 0) or 0),
                                    int(row.get("openInterest", 0) or 0),
                                    int(row.get("volume", 0) or 0),
                                    float(row.get("impliedVolatility", 0) or 0),
                                    float(row.get("bid", 0) or 0),
                                    float(row.get("ask", 0) or 0),
                                ))
                            except Exception:
                                continue  # bad row value — skip this strike
                chains.append((exp, exp_date, chain.calls, chain.puts))
            except Exception:
                continue  # yfinance failed for this expiry — try the next
        return {"spot": spot, "chains": chains, "exps": exps}
    except Exception as e:
        return {"error": str(e)}  # top-level yfinance failure — surface to scorer


def score_options(data: Dict[str, Any]) -> Tuple[int, Dict[str, GmeSignal]]:
    sigs:  Dict[str, GmeSignal] = {}
    score: int = 0

    if "error" in data:
        return 0, {"Options chain": _na(data["error"])}

    spot   = data.get("spot")
    chains = data.get("chains", [])
    if not chains or spot is None:
        return 0, {"Options chain": _na("chain unavailable")}

    exp_str, exp_date, calls, puts = chains[0]
    t = max((exp_date - _today()).days / 365.0, 1 / 365)

    all_strikes = sorted(set(
        list(calls["strike"].dropna()) + list(puts["strike"].dropna())
    ))

    # Max pain
    mp = _compute_max_pain(calls, puts, all_strikes)
    if mp is not None:
        dist_pct = (mp - spot) / spot * 100
        sigs["Max pain"] = GmeSignal(
            "AMBER" if abs(dist_pct) > _MAX_PAIN_AMBER_PCT else "GREEN",
            f"Max pain ${mp:.2f} vs spot ${spot:.2f} ({dist_pct:+.1f}%)",
            mp,
        )
        if abs(dist_pct) > _MAX_PAIN_AMBER_PCT:
            score += 10

    # Put/Call OI ratio
    call_oi = float(calls["openInterest"].fillna(0).sum())
    put_oi  = float(puts["openInterest"].fillna(0).sum())
    if call_oi > 0:
        pc = put_oi / call_oi
        if pc > _PC_RATIO_RED:
            sigs["Put/Call OI ratio"] = GmeSignal(
                "RED", f"P/C {pc:.2f} — heavy put loading", pc)
            score += 30
        elif pc > _PC_RATIO_AMBER_HI:
            sigs["Put/Call OI ratio"] = GmeSignal(
                "AMBER", f"P/C {pc:.2f} — put-heavy", pc)
            score += 15
        elif pc < _PC_RATIO_AMBER_LO:
            sigs["Put/Call OI ratio"] = GmeSignal(
                "AMBER", f"P/C {pc:.2f} — call-heavy (gamma squeeze risk)", pc)
            score += 20
        else:
            sigs["Put/Call OI ratio"] = GmeSignal("GREEN", f"P/C {pc:.2f}", pc)
    else:
        sigs["Put/Call OI ratio"] = _na("no call OI")

    # Gamma Exposure (GEX)
    gex = 0.0
    for _, row in calls.iterrows():
        oi = float(row.get("openInterest") or 0)
        iv = float(row.get("impliedVolatility") or 0)
        K  = float(row.get("strike") or 0)
        if oi and iv and K:
            gex += _approx_gamma(oi, iv, spot, K, t) * oi * spot * 100
    for _, row in puts.iterrows():
        oi = float(row.get("openInterest") or 0)
        iv = float(row.get("impliedVolatility") or 0)
        K  = float(row.get("strike") or 0)
        if oi and iv and K:
            gex -= _approx_gamma(oi, iv, spot, K, t) * oi * spot * 100
    gex_m = gex / 1e6
    if gex < _GEX_RED:
        sigs["GEX (gamma exposure)"] = GmeSignal(
            "RED", f"GEX {gex_m:.1f}M — negative, dealers amplify moves", gex_m)
        score += 25
    elif gex < 0:
        sigs["GEX (gamma exposure)"] = GmeSignal(
            "AMBER", f"GEX {gex_m:.1f}M — slightly negative", gex_m)
        score += 10
    else:
        sigs["GEX (gamma exposure)"] = GmeSignal(
            "GREEN", f"GEX {gex_m:.1f}M — positive, dealers stabilize", gex_m)

    # IV Rank (vs 30d history stored in DB)
    atm = calls[(calls["strike"] - spot).abs() < spot * 0.05]
    if not atm.empty:
        atm_iv = float(atm["impliedVolatility"].median() or 0)
        hist   = db_load_history("options", "ATM IV", days=30)
        db_save_snapshot("options", "ATM IV",
                         GmeSignal("GREEN", f"ATM IV {atm_iv:.1%}", atm_iv))
        iv_series = hist["value_num"].dropna()
        if len(iv_series) >= 5 and atm_iv:
            iv_min, iv_max = float(iv_series.min()), float(iv_series.max())
            ivr = (atm_iv - iv_min) / (iv_max - iv_min) * 100 \
                  if iv_max > iv_min else 50.0
            if ivr > _IV_RANK_RED:
                sigs["IV rank"] = GmeSignal(
                    "RED", f"IVR {ivr:.0f} — elevated (ATM IV {atm_iv:.1%})", ivr)
                score += 20
            elif ivr > _IV_RANK_AMBER:
                sigs["IV rank"] = GmeSignal(
                    "AMBER", f"IVR {ivr:.0f} (ATM IV {atm_iv:.1%})", ivr)
                score += 10
            else:
                sigs["IV rank"] = GmeSignal(
                    "GREEN", f"IVR {ivr:.0f} (ATM IV {atm_iv:.1%})", ivr)
        else:
            sigs["IV rank"] = _na("building IV history (<5d)")
    else:
        sigs["IV rank"] = _na("no near-money calls found")

    return min(score, 100), sigs


# ── Technical Structure ───────────────────────────────────────────────────────
def fetch_technical_data() -> Dict[str, Any]:
    try:
        df = yf.download(GME_TICKER, period="6mo", interval="1d",
                         auto_adjust=True, progress=False)
        if df is None or df.empty:
            return {"error": "yfinance returned empty dataframe"}
        # Flatten MultiIndex columns if present
        df.columns = [c[0] if isinstance(c, tuple) else c for c in df.columns]
        df = df.dropna(subset=["Close", "Volume"])
        return {"df": df}
    except Exception as e:
        return {"error": str(e)}  # yfinance outage — scorer returns N/A signals


def _compute_technicals(df: pd.DataFrame) -> Dict[str, Any]:
    close  = df["Close"].astype(float)
    volume = df["Volume"].astype(float)
    high   = df["High"].astype(float)
    low    = df["Low"].astype(float)
    out: Dict[str, Any] = {"spot": float(close.iloc[-1])}

    # Moving averages
    for n in [20, 50, 200]:
        out[f"ma{n}"] = float(close.rolling(n).mean().iloc[-1]) \
                        if len(close) >= n else None

    # OBV trend (5-bar)
    obv_sign = (close.diff() > 0).astype(float) * 2 - 1
    obv      = (volume * obv_sign).cumsum()
    out["obv_trend"]     = "up" if obv.iloc[-1] > obv.iloc[-5] else "down"
    out["price_trend_5"] = "up" if close.iloc[-1] > close.iloc[-5] else "down"

    # Bollinger Bands (20, 2σ)
    ma20 = close.rolling(20).mean()
    sd20 = close.rolling(20).std()
    if not ma20.isna().iloc[-1]:
        out["bb_upper"] = float((ma20 + 2 * sd20).iloc[-1])
        out["bb_lower"] = float((ma20 - 2 * sd20).iloc[-1])
        out["bb_width"] = (out["bb_upper"] - out["bb_lower"]) / out["spot"]
    else:
        out["bb_upper"] = out["bb_lower"] = out["bb_width"] = None

    # MACD (12/26/9)
    ema12  = close.ewm(span=12, adjust=False).mean()
    ema26  = close.ewm(span=26, adjust=False).mean()
    macd   = ema12 - ema26
    sig9   = macd.ewm(span=9, adjust=False).mean()
    out["macd"]      = float(macd.iloc[-1])
    out["macd_sig"]  = float(sig9.iloc[-1])
    out["macd_hist"] = float((macd - sig9).iloc[-1])

    # ATR (14)
    tr = pd.concat([
        high - low,
        (high - close.shift()).abs(),
        (low  - close.shift()).abs(),
    ], axis=1).max(axis=1)
    out["atr14"] = float(tr.rolling(14).mean().iloc[-1]) \
                   if len(tr) >= 14 else None

    # Ichimoku (9/26/52) — cloud is 26 bars ahead, so read iloc[-26]
    def _hl(n: int) -> pd.Series:
        return (high.rolling(n).max() + low.rolling(n).min()) / 2

    out["tenkan"]   = float(_hl(9).iloc[-1])  if len(high) >= 9  else None
    out["kijun"]    = float(_hl(26).iloc[-1]) if len(high) >= 26 else None
    if len(high) >= 52:
        out["senkou_a"] = float(((_hl(9) + _hl(26)) / 2).iloc[-26])
        out["senkou_b"] = float(_hl(52).iloc[-26])
    else:
        out["senkou_a"] = out["senkou_b"] = None

    return out


def score_technical(data: Dict[str, Any]) -> Tuple[int, Dict[str, GmeSignal]]:
    sigs:  Dict[str, GmeSignal] = {}
    score: int = 0

    if "error" in data:
        return 0, {"Technical": _na(data["error"])}

    tc   = _compute_technicals(data["df"])
    spot = tc["spot"]

    # Price vs 200MA
    ma200 = tc.get("ma200")
    if ma200:
        diff_pct = (spot / ma200 - 1) * 100
        if spot > ma200 * 1.05:
            sigs["Price vs 200MA"] = GmeSignal(
                "GREEN", f"${spot:.2f} > 200MA ${ma200:.2f} (+{diff_pct:.1f}%)", diff_pct)
        elif spot < ma200 * 0.95:
            sigs["Price vs 200MA"] = GmeSignal(
                "AMBER", f"${spot:.2f} < 200MA ${ma200:.2f} ({diff_pct:.1f}%)", diff_pct)
            score += 10
        else:
            sigs["Price vs 200MA"] = GmeSignal(
                "GREEN", f"${spot:.2f} near 200MA ${ma200:.2f}", diff_pct)

    # OBV vs price divergence
    if tc.get("obv_trend") and tc.get("price_trend_5"):
        if tc["obv_trend"] != tc["price_trend_5"]:
            sigs["OBV divergence"] = GmeSignal(
                "AMBER",
                f"Price {tc['price_trend_5']} but OBV {tc['obv_trend']} — divergence")
            score += 15
        else:
            sigs["OBV divergence"] = GmeSignal(
                "GREEN", f"OBV confirming price ({tc['obv_trend']})")

    # Bollinger Bands
    bb_u = tc.get("bb_upper"); bb_l = tc.get("bb_lower"); bw = tc.get("bb_width")
    if bb_u and bb_l and bw is not None:
        if spot > bb_u:
            sigs["Bollinger Bands"] = GmeSignal(
                "AMBER", f"${spot:.2f} above upper band ${bb_u:.2f}", bw)
            score += 20
        elif spot < bb_l:
            sigs["Bollinger Bands"] = GmeSignal(
                "RED", f"${spot:.2f} below lower band ${bb_l:.2f}", bw)
            score += 25
        elif bw < _BB_SQUEEZE_WIDTH:
            sigs["Bollinger Bands"] = GmeSignal(
                "AMBER", f"BB squeeze (width {bw:.1%}) — breakout imminent", bw)
            score += 15
        else:
            sigs["Bollinger Bands"] = GmeSignal(
                "GREEN", f"Within bands (width {bw:.1%})", bw)

    # MACD histogram
    macd_h = tc.get("macd_hist"); macd_v = tc.get("macd")
    if macd_h is not None:
        if macd_h > 0 and macd_v and macd_v > 0:
            sigs["MACD"] = GmeSignal(
                "GREEN", f"Bullish crossover (hist {macd_h:+.3f})", macd_h)
        elif macd_h > 0:
            sigs["MACD"] = GmeSignal(
                "AMBER", f"Hist positive, MACD still negative ({macd_h:+.3f})", macd_h)
            score += 5
        else:
            sigs["MACD"] = GmeSignal(
                "AMBER", f"Bearish (hist {macd_h:+.3f})", macd_h)
            score += 10

    # Ichimoku cloud
    sa = tc.get("senkou_a"); sb = tc.get("senkou_b")
    if sa is not None and sb is not None:
        cloud_top = max(sa, sb); cloud_bot = min(sa, sb)
        if spot > cloud_top:
            sigs["Ichimoku cloud"] = GmeSignal(
                "GREEN", f"Above cloud (top ${cloud_top:.2f})", spot)
        elif spot < cloud_bot:
            sigs["Ichimoku cloud"] = GmeSignal(
                "RED", f"Below cloud (bot ${cloud_bot:.2f})", spot)
            score += 20
        else:
            sigs["Ichimoku cloud"] = GmeSignal(
                "AMBER", f"Inside cloud ({cloud_bot:.2f}–{cloud_top:.2f})", spot)
            score += 10

    return min(score, 100), sigs


# ── Social Sentiment ──────────────────────────────────────────────────────────
def _fetch_superstonk_stats() -> Optional[Dict[str, Any]]:
    """Reddit about.json — no auth required."""
    try:
        r = _session.get(
            "https://www.reddit.com/r/Superstonk/about.json",
            headers={"User-Agent": "MarketWatcher/1.0"},
            timeout=HTTP_TIMEOUT,
        )
        if r.status_code == 200:
            d = r.json().get("data", {})
            return {"subscribers": d.get("subscribers"),
                    "active":      d.get("active_user_count")}
    except Exception:
        pass  # network error or Reddit rate-limit
    return None


def _get_tweet_watch_sentiment() -> Optional[Dict[str, Any]]:
    """
    Read individual vader_score rows from tweet_watch (written by market_dashboard.py).
    Actual schema: vader_score REAL, fetched_at TIMESTAMP.
    Returns avg compound + count for the last 2 days.
    """
    try:
        with db_connect() as con:
            if not _tbl_exists(con, "tweet_watch"):
                return None
            rows = con.execute("""
                SELECT vader_score, author FROM tweet_watch
                WHERE fetched_at >= date('now', '-2 days')
                  AND vader_score IS NOT NULL
                ORDER BY fetched_at DESC
            """).fetchall()
            if not rows:
                return None
            scores  = [float(r[0]) for r in rows]
            authors = list({r[1] for r in rows})
            return {
                "compound": sum(scores) / len(scores),
                "count":    len(scores),
                "authors":  authors,
            }
    except Exception:
        pass  # DB read error — degrade gracefully rather than crash the War Room
    return None


def fetch_social_data() -> Dict[str, Any]:
    ss       = _fetch_superstonk_stats()
    tw       = _get_tweet_watch_sentiment()
    sub_hist = db_load_history("social", "Superstonk subscribers", days=30)
    return {"superstonk": ss, "tweet_sent": tw, "sub_hist": sub_hist}


def score_social(data: Dict[str, Any]) -> Tuple[int, Dict[str, GmeSignal]]:
    sigs:  Dict[str, GmeSignal] = {}
    score: int = 0

    ss = data.get("superstonk")
    if ss is None:
        sigs["Superstonk activity"] = _na("Reddit API unavailable")
    else:
        active = ss.get("active") or 0
        subs   = ss.get("subscribers") or 0
        db_save_snapshot("social", "Superstonk subscribers",
                         GmeSignal("GREEN", f"{subs:,} subscribers", float(subs)))
        if active > _SS_ACTIVE_RED:
            sigs["Superstonk activity"] = GmeSignal(
                "RED", f"{active:,} active users — very high engagement", float(active))
            score += 30
        elif active > _SS_ACTIVE_AMBER:
            sigs["Superstonk activity"] = GmeSignal(
                "AMBER", f"{active:,} active users", float(active))
            score += 15
        else:
            sigs["Superstonk activity"] = GmeSignal(
                "GREEN", f"{active:,} active / {subs:,} subs", float(active))

    tw = data.get("tweet_sent")
    if tw is None:
        sigs["RC/DFV tweet sentiment"] = _na("tweet_watch DB empty or stale — run market_dashboard.py")
    else:
        comp    = float(tw.get("compound") or 0)
        count   = tw.get("count", 0)
        authors = ", ".join(tw.get("authors", []))
        suffix  = f" ({count} posts, {authors})" if count else ""
        if comp > _VADER_BULLISH:
            sigs["RC/DFV tweet sentiment"] = GmeSignal(
                "GREEN", f"Compound {comp:.2f} bullish{suffix}", comp)
        elif comp < _VADER_BEARISH:
            sigs["RC/DFV tweet sentiment"] = GmeSignal(
                "AMBER", f"Compound {comp:.2f} bearish{suffix}", comp)
            score += 10
        else:
            sigs["RC/DFV tweet sentiment"] = GmeSignal(
                "GREEN", f"Compound {comp:.2f} neutral{suffix}", comp)

    return min(score, 100), sigs


# ── Macro Overlay ─────────────────────────────────────────────────────────────
_MACRO_METRICS = [
    "VIX curve (M1 vs M2)",
    "MOVE (Treasury vol)",
    "2s10s yield curve",
    "USD/JPY",
    "HY OAS",
    "Bank reserves (WRESBAL)",
]

def fetch_macro_score() -> Tuple[int, Dict[str, GmeSignal]]:
    """
    Reads the most recent signals for key macro metrics from the shared
    observations table written by market_dashboard.py.
    """
    sigs:  Dict[str, GmeSignal] = {}
    score: int = 0
    try:
        with db_connect() as con:
            if not _tbl_exists(con, "observations"):
                return 0, {"Macro": _na("observations table missing")}
            for metric in _MACRO_METRICS:
                row = con.execute("""
                    SELECT o.signal, o.details
                    FROM observations o
                    JOIN metrics m ON m.metric_id = o.metric_id
                    JOIN runs    r ON r.run_id    = o.run_id
                    WHERE m.name = ?
                    ORDER BY r.run_date DESC LIMIT 1
                """, (metric,)).fetchone()
                if row:
                    level, detail = str(row[0]), str(row[1] or "")
                    sigs[metric] = GmeSignal(level, detail)
                    if level == "RED":
                        score += 15
                    elif level == "AMBER":
                        score += 7
    except Exception as e:
        return 0, {"Macro": _na(f"DB error: {e}")}
    return min(score, 100), sigs


# ── Perfect Storm Index ───────────────────────────────────────────────────────
def compute_perfect_storm(
    ma_score:        int,
    plumbing_score:  int,
    options_score:   int,
    technical_score: int,
    social_score:    int,
    macro_score:     int,
) -> Dict[str, Any]:
    raw = (
        ma_score        * PERFECT_STORM_WEIGHTS["ma"]
        + plumbing_score  * PERFECT_STORM_WEIGHTS["plumbing"]
        + options_score   * PERFECT_STORM_WEIGHTS["options"]
        + technical_score * PERFECT_STORM_WEIGHTS["technical"]
        + social_score    * PERFECT_STORM_WEIGHTS["social"]
        + macro_score     * PERFECT_STORM_WEIGHTS["macro"]
    )
    index = min(int(raw), 100)

    zone_label, zone_color = "CALM", "#22c55e"
    for threshold, label, color in STORM_ZONES:
        if index >= threshold:
            zone_label, zone_color = label, color
            break

    return {
        "index": index,
        "zone":  zone_label,
        "color": zone_color,
        "component_scores": {
            "M&A / NAV":        ma_score,
            "Plumbing":         plumbing_score,
            "Options Pressure": options_score,
            "Technical":        technical_score,
            "Social Sentiment": social_score,
            "Macro Overlay":    macro_score,
        },
    }


# ── DFV / RoaringKitty alert ─────────────────────────────────────────────────
def get_dfv_new_posts(hours: int = _DFV_ALERT_HOURS) -> List[Dict[str, Any]]:
    """
    Return @TheRoaringKitty posts from the last `hours` hours, newest first.
    Uses posted_at (when tweet was actually published) not fetched_at.
    """
    import email.utils as _eu
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours)
    try:
        with db_connect() as con:
            if not _tbl_exists(con, "tweet_watch"):
                return []
            rows = con.execute("""
                SELECT tweet_id, text, posted_at, vader_score
                FROM tweet_watch
                WHERE author = 'TheRoaringKitty'
                ORDER BY fetched_at DESC
                LIMIT 40
            """).fetchall()
            recent: List[Dict[str, Any]] = []
            for row in rows:
                try:
                    posted = _eu.parsedate_to_datetime(str(row[2]))
                    if posted.tzinfo is None:
                        posted = posted.replace(tzinfo=dt.timezone.utc)
                    if posted >= cutoff:
                        recent.append({
                            "tweet_id":  str(row[0]),
                            "text":      str(row[1] or ""),
                            "posted_at": str(row[2]),
                            "vader":     float(row[3]) if row[3] is not None else None,
                        })
                except Exception:
                    continue  # unparseable posted_at date — skip this tweet
            return recent
    except Exception:
        return []  # DB read error — alert suppressed rather than crashing UI


# ── Main runner ───────────────────────────────────────────────────────────────
def run_warroom() -> Dict[str, Any]:
    """
    Fetch and score all 6 categories; persist snapshots to DB.
    Called by dashboard_app.py wrapped in st.cache_data(ttl=1800).
    Returns a single dict with all results for the UI to render.
    """
    db_init()

    ma_data        = fetch_ma_data()
    plumbing_data  = fetch_plumbing_data()
    options_data   = fetch_options_data()
    technical_data = fetch_technical_data()
    social_data    = fetch_social_data()

    ma_score,        ma_sigs        = score_ma(ma_data)
    plumbing_score,  plumbing_sigs  = score_plumbing(plumbing_data)
    options_score,   options_sigs   = score_options(options_data)
    technical_score, technical_sigs = score_technical(technical_data)
    social_score,    social_sigs    = score_social(social_data)
    macro_score,     macro_sigs     = fetch_macro_score()

    storm = compute_perfect_storm(
        ma_score, plumbing_score, options_score,
        technical_score, social_score, macro_score,
    )

    # Persist all signals to DB
    for cat, sigs in [
        ("ma",        ma_sigs),
        ("plumbing",  plumbing_sigs),
        ("options",   options_sigs),
        ("technical", technical_sigs),
        ("social",    social_sigs),
        ("macro",     macro_sigs),
    ]:
        for metric, sig in sigs.items():
            try:
                db_save_snapshot(cat, metric, sig)
            except Exception:
                pass  # non-critical — snapshot DB write failure doesn't abort the run

    # Raw FTD history for the UI chart panel
    ftd_hist = db_load_ftd("GME", days=90)

    return {
        "storm":     storm,
        "ma":        {"score": ma_score,        "signals": ma_sigs},
        "plumbing":  {"score": plumbing_score,  "signals": plumbing_sigs,
                      "ftd_hist": ftd_hist},
        "options":   {"score": options_score,   "signals": options_sigs,
                      "spot": options_data.get("spot"),
                      "chains": options_data.get("chains", [])},
        "technical": {"score": technical_score, "signals": technical_sigs,
                      "df": technical_data.get("df")},
        "social":    {"score": social_score,    "signals": social_sigs},
        "macro":     {"score": macro_score,     "signals": macro_sigs},
        "as_of":     _today().isoformat(),
    }


if __name__ == "__main__":
    import pprint
    result = run_warroom()
    storm  = result["storm"]
    print(f"\nPERFECT STORM INDEX: {storm['index']} — {storm['zone']}")
    for cat, label in [
        ("ma",        "M&A / NAV"),
        ("plumbing",  "Plumbing"),
        ("options",   "Options Pressure"),
        ("technical", "Technical"),
        ("social",    "Social Sentiment"),
        ("macro",     "Macro Overlay"),
    ]:
        s = result[cat]["score"]
        print(f"  {label:20s}: {s}/100")
        for metric, sig in result[cat]["signals"].items():
            print(f"    [{sig.level:5s}] {metric}: {sig.detail}")
