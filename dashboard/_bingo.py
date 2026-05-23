"""Gameshire Bingo auto-check engine and trigger persistence."""
import email.utils
import json
import os
import sqlite3

import requests
import datetime as dt
from datetime import datetime

import pandas as pd
import streamlit as st

try:
    import yfinance as _yf
    _YF_AVAILABLE = True
except ImportError:
    _yf = None  # type: ignore[assignment]
    _YF_AVAILABLE = False

try:
    from fredapi import Fred as _Fred
    _FRED_AVAILABLE = True
except ImportError:
    _Fred = None  # type: ignore[assignment]
    _FRED_AVAILABLE = False

_APP_ROOT      = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DB_PATH       = os.path.join(_APP_ROOT, "marketwatcher.db")
_TRIGGERS_PATH = os.path.join(_APP_ROOT, "data", "bingo_triggers.json")
_USER_AGENT    = os.getenv("APP_USER_AGENT", "MarketWatcher/1.0 research@example.com")


def _has_table(con: sqlite3.Connection, name: str) -> bool:
    row = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


# ── Gameshire Bingo auto-check engine ────────────────────────────────────────

BINGO_SQUARES = [
    # Row 0
    ("warchest_deploy",   "Warchest deployed\nfor acquisition",         "capital",        "RC puts $1B+ into a single asset or company",                     False),
    ("btc_20k",           "BTC treasury\nhits 20,000 units",            "capital",        "From 4,710 → 20K units in treasury",                              True),
    ("dfv_returns",       "DFV / RoaringKitty\nreturns publicly",       "meme",           "New post or position reveal from TheRoaringKitty",                True),
    ("burry_loads_gme",   "Dr. Burry files\n13F with GME",              "catalyst",       "Scion Asset Mgmt 13F-HR lists GME position",                      True),
    ("buyback_500m",      "Share buyback\nprogram >$500M",              "capital",        "Board-authorized buyback — shares outstanding decreases",          True),
    # Row 1
    ("gme_acquires",      "GME acquires\na company",                    "transformation", "8-K acquisition announcement filed with SEC",                     True),
    ("rc_tweet_15pct",    "RC tweet moves\nstock >15% intraday",        "meme",           "ryancohen posts + GME closes >15% that day",                      True),
    ("holding_co",        "GME restructures\nas holding company",       "transformation", "8-K or proxy filing announces holding company structure",          True),
    ("revenue_yoy_pos",   "Revenue grows\nYoY for 2 qtrs",             "catalyst",       "Two consecutive quarters of positive revenue YoY",                 True),
    ("institutional_13g", "Major institution\nfiles 13G/13D on GME",   "catalyst",       "New >5% institutional holder appears in EDGAR",                   True),
    # Row 2
    ("sp500_inclusion",   "S&P 500\ninclusion",                         "catalyst",       "GME added to S&P 500 index",                                      False),
    ("new_biz_unit",      "New non-retail\nbusiness announced",         "transformation", "Press release / 8-K for new business beyond game retail",         True),
    ("FREE",              "⭐  FREE\nRC ignores analysts",               "meme",           "Confirmed. True since 2021.",                                      True),
    ("rc_capital_sec",    "RC Capital Mgmt\nregisters with SEC",        "transformation", "Cohen registers investment adviser on IAPD/EDGAR",                True),
    ("cnbc_serious",      "CNBC does a\nserious GME segment",           "meme",           "Not mocking. Actual thesis coverage.",                             False),
    # Row 3
    ("yen_unwind_r2",     "Yen carry unwind\nround 2",                  "macro",          "USD/JPY RED signal + VIX RED same day in observations DB",        True),
    ("fed_emergency_cut", "Fed emergency\nrate cut",                    "macro",          "EFFR drops on non-scheduled FOMC meeting date",                   True),
    ("short_squeeze",     "Short squeeze\n>40% single day",             "meme",           "GME daily return exceeds +40% in Yahoo Finance history",          True),
    ("gme_100",           "GME stock\nhits $100",                       "catalyst",       "Any closing price ≥ $100 in Yahoo Finance history",               True),
    ("chewy_exit",        "RC-style exit\non portfolio co",             "transformation", "RC/company announces sale of a built portfolio company",           False),
    # Row 4
    ("burry_shorts_mkt",  "Burry tweets\nmarket top warning",           "macro",          "@michaeljburry bearish post (VADER < -0.5)",                      True),
    ("gme_fintech",       "GME acquires\nfintech/crypto co",            "transformation", "8-K acquisition with 'financial', 'crypto', or 'digital' in name", True),
    ("3_beat_consensus",  "3 straight qtrs\nbeating EPS est.",          "catalyst",       "EPS > analyst estimate 3 qtrs running (Yahoo Finance)",           True),
    ("store_count_500",   "Store count\ndrops below 500",               "transformation", "Sec filing or press release cites <500 active store locations",    False),
    ("btc_150k",          "BTC hits\n$150,000",                         "macro",          "BTC-USD closing price ≥ $150,000 in Yahoo Finance history",       True),
]
# last field: auto_trackable = True/False

BINGO_GRID = [BINGO_SQUARES[i*5:(i+1)*5] for i in range(5)]


@st.cache_data(ttl=3600, show_spinner=False)
def _run_bingo_auto_checks() -> dict:
    """
    Run all auto-detectable bingo checks.
    Returns {sq_id: {"triggered": bool, "evidence": str, "source": str}}.
    Cached 1 hour.
    """
    results: dict = {}

    def _set(sq_id, triggered, evidence, source="auto"):
        results[sq_id] = {"triggered": bool(triggered), "evidence": evidence, "source": source}

    def _db():
        return sqlite3.connect(_DB_PATH) if os.path.exists(_DB_PATH) else None

    def _edgar_search(q, forms, startdt="2024-01-01", entity=None):
        params = {"q": q, "forms": forms, "dateRange": "custom",
                  "startdt": startdt, "enddt": str(datetime.today().date())}
        if entity:
            params["entity"] = entity
        r = requests.get("https://efts.sec.gov/LATEST/search-index",
                         params=params, headers={"User-Agent": _USER_AGENT}, timeout=12)
        return r.json().get("hits", {}).get("hits", []) if r.status_code == 200 else []

    # ── individual check functions ────────────────────────────────────────────

    def _chk_btc_20k():
        try:
            con = _db()
            if con:
                row = con.execute(
                    "SELECT MAX(CAST(value_raw AS REAL)) FROM sec_financials sf "
                    "JOIN sec_filings fil ON sf.filing_id=fil.filing_id "
                    "WHERE fil.ticker='GME' AND sf.concept='btc_units'"
                ).fetchone()
                con.close()
                units = row[0] if row and row[0] else 0
                _set("btc_20k", units >= 20000,
                     f"Max btc_units in DB: {units:,.0f}" if units else "btc_units not found in DB",
                     "sec_financials")
        except Exception as e:
            _set("btc_20k", False, f"DB error: {e}", "sec_financials")

    def _chk_revenue_yoy_pos():
        try:
            con = _db()
            if con:
                rows = con.execute(
                    "SELECT fil.period_of_report, sf.value_raw "
                    "FROM sec_financials sf "
                    "JOIN sec_filings fil ON sf.filing_id=fil.filing_id "
                    "WHERE fil.ticker='GME' AND sf.concept='revenue' AND fil.form_type='10-Q' "
                    "ORDER BY fil.period_of_report"
                ).fetchall()
                con.close()
                if len(rows) >= 6:
                    positives = 0
                    for i in range(4, len(rows)):
                        cur = float(rows[i][1] or 0)
                        yr  = float(rows[i-4][1] or 0)
                        if cur > yr:
                            positives += 1
                        else:
                            positives = 0
                    triggered = positives >= 2
                    latest_rev   = float(rows[-1][1] or 0) / 1e9
                    prior_yr_rev = float(rows[-5][1] or 0) / 1e9
                    yoy = (latest_rev - prior_yr_rev) / prior_yr_rev * 100 if prior_yr_rev else 0
                    _set("revenue_yoy_pos", triggered,
                         f"Latest QtrRevenue ${latest_rev:.2f}B vs YoY ${prior_yr_rev:.2f}B ({yoy:+.1f}%) — {positives} consecutive positive",
                         "sec_financials")
        except Exception as e:
            _set("revenue_yoy_pos", False, f"DB error: {e}", "sec_financials")

    def _chk_buyback_500m():
        try:
            con = _db()
            if con:
                rows = con.execute(
                    "SELECT fil.period_of_report, sf.value_raw "
                    "FROM sec_financials sf "
                    "JOIN sec_filings fil ON sf.filing_id=fil.filing_id "
                    "WHERE fil.ticker='GME' AND sf.concept='shares_outstanding' "
                    "ORDER BY fil.period_of_report"
                ).fetchall()
                con.close()
                if len(rows) >= 2:
                    first = float(rows[0][1] or 0)
                    last  = float(rows[-1][1] or 0)
                    delta = first - last
                    triggered = delta > 5_000_000
                    _set("buyback_500m", triggered,
                         f"Shares: {first/1e6:.1f}M → {last/1e6:.1f}M (Δ{delta/1e6:+.1f}M). Buyback needs >5M reduction.",
                         "sec_financials")
        except Exception as e:
            _set("buyback_500m", False, f"DB error: {e}", "sec_financials")

    def _chk_dfv_returns():
        try:
            con = _db()
            if con and _has_table(con, "tweet_watch"):
                rows = con.execute(
                    "SELECT author, text, posted_at FROM tweet_watch "
                    "WHERE author='TheRoaringKitty' ORDER BY fetched_at DESC LIMIT 5"
                ).fetchall()
                con.close()
                triggered = len(rows) > 0
                sample = rows[0][1][:80] if rows else "No posts found"
                _set("dfv_returns", triggered,
                     f"{len(rows)} post(s) in tweet_watch: \"{sample}\"", "tweet_watch")
            else:
                if con: con.close()
                _set("dfv_returns", False,
                     "tweet_watch table empty — run market_dashboard.py to populate", "tweet_watch")
        except Exception as e:
            _set("dfv_returns", False, f"DB error: {e}", "tweet_watch")

    def _chk_rc_tweet_15pct():
        try:
            con = _db()
            rc_dates = []
            if con and _has_table(con, "tweet_watch"):
                rows = con.execute(
                    "SELECT posted_at FROM tweet_watch WHERE author='ryancohen'"
                ).fetchall()
                con.close()
                for (pa,) in rows:
                    try:
                        rc_dates.append(email.utils.parsedate_to_datetime(pa).date())
                    except Exception:
                        pass
            elif con:
                con.close()
            triggered = False
            evidence  = f"{len(rc_dates)} RC posts found in tweet_watch"
            if rc_dates:
                try:
                    if _yf is None: raise RuntimeError("yfinance unavailable")
                    h = _yf.Ticker("GME").history(start="2024-01-01", auto_adjust=False)
                    h["ret"] = h["Close"].pct_change() * 100
                    for d in rc_dates:
                        match = h[pd.DatetimeIndex(h.index).date == d]
                        if not match.empty and float(match["ret"].iloc[0]) >= 15:
                            triggered = True
                            evidence  = f"RC posted {d}; GME +{float(match['ret'].iloc[0]):.1f}% that day"
                            break
                    if not triggered:
                        evidence = f"{len(rc_dates)} RC posts — no single day >15% match found yet"
                except Exception as e:
                    evidence = f"RC posts found; Yahoo check failed: {e}"
            _set("rc_tweet_15pct", triggered, evidence, "tweet_watch+Yahoo")
        except Exception as e:
            _set("rc_tweet_15pct", False, f"Error: {e}", "tweet_watch+Yahoo")

    def _chk_burry_loads_gme():
        try:
            hits = _edgar_search('"GameStop" "Scion"', "13F-HR")
            triggered = len(hits) > 0
            evidence  = (f"{len(hits)} Scion 13F filing(s) mentioning GameStop found in EDGAR"
                         if hits else "No Scion 13F with GME found in EDGAR")
            _set("burry_loads_gme", triggered, evidence, "EDGAR EFTS")
        except Exception as e:
            _set("burry_loads_gme", False, f"EDGAR error: {e}", "EDGAR EFTS")

    def _chk_institutional_13g():
        try:
            hits = _edgar_search('"GameStop"', "SC 13G,SC 13D")
            triggered = len(hits) > 0
            filers = list({h.get("_source", {}).get("entity_name", "")
                           for h in hits[:5] if h.get("_source", {}).get("entity_name")})
            evidence = (f"{len(hits)} 13G/13D filing(s) on GME since 2024. Filers: {', '.join(filers[:3])}"
                        if hits else "No 13G/13D on GME found since 2024")
            _set("institutional_13g", triggered, evidence, "EDGAR EFTS")
        except Exception as e:
            _set("institutional_13g", False, f"EDGAR error: {e}", "EDGAR EFTS")

    def _chk_gme_acquires():
        try:
            hits = _edgar_search('"acquisition" OR "merger" OR "definitive agreement"',
                                 "8-K", entity="GameStop")
            triggered = len(hits) > 0
            evidence  = (f"{len(hits)} GME 8-K(s) with acquisition language found"
                         if hits else "No GME acquisition 8-K found")
            _set("gme_acquires", triggered, evidence, "EDGAR EFTS")
        except Exception as e:
            _set("gme_acquires", False, f"EDGAR error: {e}", "EDGAR EFTS")

    def _chk_gme_fintech():
        try:
            hits = _edgar_search('"acquisition" "financial" OR "crypto" OR "digital assets"',
                                 "8-K", entity="GameStop")
            triggered = len(hits) > 0
            evidence  = (f"{len(hits)} GME 8-K(s) with fintech/crypto acquisition language"
                         if hits else "No fintech/crypto acquisition 8-K found")
            _set("gme_fintech", triggered, evidence, "EDGAR EFTS")
        except Exception as e:
            _set("gme_fintech", False, f"EDGAR error: {e}", "EDGAR EFTS")

    def _chk_holding_co():
        try:
            hits = _edgar_search('"holding company" OR "restructuring" OR "investment company"',
                                 "8-K", entity="GameStop")
            triggered = len(hits) > 0
            evidence  = (f"{len(hits)} GME 8-K(s) with holding company / restructuring language"
                         if hits else "No restructuring 8-K found")
            _set("holding_co", triggered, evidence, "EDGAR EFTS")
        except Exception as e:
            _set("holding_co", False, f"EDGAR error: {e}", "EDGAR EFTS")

    def _chk_rc_capital_sec():
        try:
            r = requests.get(
                "https://efts.sec.gov/LATEST/search-index",
                params={"q": '"Ryan Cohen" OR "RC Capital"', "forms": "ADV"},
                headers={"User-Agent": _USER_AGENT}, timeout=12,
            )
            hits = r.json().get("hits", {}).get("hits", []) if r.status_code == 200 else []
            triggered = len(hits) > 0
            evidence  = (f"{len(hits)} ADV filing(s) for RC Capital / Ryan Cohen on EDGAR"
                         if hits else "No RC Capital ADV filing found")
            _set("rc_capital_sec", triggered, evidence, "EDGAR EFTS")
        except Exception as e:
            _set("rc_capital_sec", False, f"EDGAR error: {e}", "EDGAR EFTS")

    def _chk_new_biz_unit():
        try:
            hits = _edgar_search('"new business" OR "new segment" OR "digital" OR "financial services"',
                                 "8-K", startdt="2025-01-01", entity="GameStop")
            triggered = len(hits) > 0
            evidence  = (f"{len(hits)} GME 8-K(s) since 2025 with new business language"
                         if hits else "No new business 8-K found since 2025")
            _set("new_biz_unit", triggered, evidence, "EDGAR EFTS")
        except Exception as e:
            _set("new_biz_unit", False, f"EDGAR error: {e}", "EDGAR EFTS")

    def _chk_yen_unwind_r2():
        try:
            con = _db()
            if con and _has_table(con, "observations"):
                rows = con.execute("""
                    SELECT r.run_date
                    FROM observations o1
                    JOIN observations o2 ON o1.run_id = o2.run_id
                    JOIN runs r ON r.run_id = o1.run_id
                    JOIN metrics m1 ON m1.metric_id = o1.metric_id
                    JOIN metrics m2 ON m2.metric_id = o2.metric_id
                    WHERE m1.name LIKE '%JPY%' AND o1.signal = 'RED'
                      AND m2.name LIKE '%VIX%' AND o2.signal = 'RED'
                      AND r.run_date >= '2024-09-01'
                    ORDER BY r.run_date DESC LIMIT 3
                """).fetchall()
                con.close()
                triggered = len(rows) > 0
                dates_str = ", ".join(str(r[0]) for r in rows[:3])
                evidence  = (f"USD/JPY RED + VIX RED on same run: {dates_str}"
                             if rows else "No co-occurring USD/JPY RED + VIX RED found (post Aug 2024)")
                _set("yen_unwind_r2", triggered, evidence, "observations DB")
            else:
                if con: con.close()
                _set("yen_unwind_r2", False, "observations table not populated yet", "observations DB")
        except Exception as e:
            _set("yen_unwind_r2", False, f"DB error: {e}", "observations DB")

    def _chk_fed_emergency_cut():
        try:
            _fr = _Fred(api_key=os.getenv("FRED_API_KEY", "")) if _Fred else None
            if _fr is None: raise RuntimeError("fredapi unavailable")
            effr = _fr.get_series("EFFR", observation_start="2024-01-01")
            delta: pd.Series = effr.diff().dropna().astype(float)
            big_cuts = delta[delta <= -0.40]
            triggered = len(big_cuts) > 0
            evidence  = (f"EFFR dropped ≥40bps on: {', '.join(str(d.date()) for d in big_cuts.index[:3])}"
                         if triggered else "No EFFR emergency cut detected since 2024")
            _set("fed_emergency_cut", triggered, evidence, "FRED EFFR")
        except Exception as e:
            _set("fed_emergency_cut", False, f"FRED error: {e}", "FRED EFFR")

    def _chk_short_squeeze():
        try:
            if _yf is None: raise RuntimeError("yfinance unavailable")
            h = _yf.Ticker("GME").history(start="2024-01-01", auto_adjust=False)
            daily_ret = h["Close"].pct_change() * 100
            big_days  = daily_ret[daily_ret >= 40]
            triggered = len(big_days) > 0
            evidence  = (f"GME +40%+ days since 2024: {', '.join(str(d.date()) for d in big_days.index[:3])}"
                         if triggered else "No GME +40% single-day close since 2024")
            _set("short_squeeze", triggered, evidence, "Yahoo Finance")
        except Exception as e:
            _set("short_squeeze", False, f"Yahoo error: {e}", "Yahoo Finance")

    def _chk_gme_100():
        try:
            if _yf is None: raise RuntimeError("yfinance unavailable")
            h = _yf.Ticker("GME").history(start="2024-01-01", auto_adjust=False)
            highs = h["Close"][h["Close"] >= 100]
            triggered = len(highs) > 0
            evidence  = (f"GME closed ≥$100 on: {', '.join(str(d.date()) for d in highs.index[:3])}"
                         if triggered else f"GME max close since 2024: ${h['Close'].max():.2f}")
            _set("gme_100", triggered, evidence, "Yahoo Finance")
        except Exception as e:
            _set("gme_100", False, f"Yahoo error: {e}", "Yahoo Finance")

    def _chk_btc_150k():
        try:
            if _yf is None: raise RuntimeError("yfinance unavailable")
            h = _yf.Ticker("BTC-USD").history(start="2024-01-01", auto_adjust=False)
            highs = h["Close"][h["Close"] >= 150000]
            triggered = len(highs) > 0
            evidence  = (f"BTC closed ≥$150K on: {', '.join(str(d.date()) for d in highs.index[:3])}"
                         if triggered else f"BTC max close since 2024: ${h['Close'].max():,.0f}")
            _set("btc_150k", triggered, evidence, "Yahoo Finance")
        except Exception as e:
            _set("btc_150k", False, f"Yahoo error: {e}", "Yahoo Finance")

    def _chk_burry_shorts_mkt():
        try:
            con = _db()
            if con and _has_table(con, "tweet_watch"):
                rows = con.execute(
                    "SELECT text, vader_score, posted_at FROM tweet_watch "
                    "WHERE author='michaeljburry' AND vader_score < -0.5 "
                    "ORDER BY fetched_at DESC LIMIT 3"
                ).fetchall()
                con.close()
                triggered = len(rows) > 0
                evidence  = (f"{len(rows)} bearish Burry posts (VADER<-0.5): \"{rows[0][0][:70]}\""
                             if rows else "No bearish Burry posts found in tweet_watch")
                _set("burry_shorts_mkt", triggered, evidence, "tweet_watch")
            else:
                if con: con.close()
                _set("burry_shorts_mkt", False, "tweet_watch table empty", "tweet_watch")
        except Exception as e:
            _set("burry_shorts_mkt", False, f"DB error: {e}", "tweet_watch")

    def _chk_3_beat_consensus():
        try:
            if _yf is None: raise RuntimeError("yfinance unavailable")
            h = _yf.Ticker("GME")
            cal = h.earnings_dates
            if cal is not None and not cal.empty and "EPS Estimate" in cal.columns:
                cal = cal.dropna(subset=["EPS Estimate", "Reported EPS"])
                cal["beat"] = cal["Reported EPS"] > cal["EPS Estimate"]
                recent = cal.sort_index(ascending=False).head(6)
                consec = 0
                for beat in recent["beat"]:
                    if beat:
                        consec += 1
                    else:
                        break
                triggered = consec >= 3
                evidence  = (f"{consec} consecutive EPS beats (need 3). "
                             f"Recent: {recent['Reported EPS'].head(3).tolist()} "
                             f"vs est {recent['EPS Estimate'].head(3).tolist()}")
            else:
                triggered = False
                evidence  = "Earnings estimate data unavailable via Yahoo"
            _set("3_beat_consensus", triggered, evidence, "Yahoo Finance")
        except Exception as e:
            _set("3_beat_consensus", False, f"Yahoo error: {e}", "Yahoo Finance")

    # ── dispatch ──────────────────────────────────────────────────────────────
    _set("FREE", True, "Confirmed. Has been true since 2021.", "manual")

    _chk_btc_20k()
    _chk_revenue_yoy_pos()
    _chk_buyback_500m()
    _chk_dfv_returns()
    _chk_rc_tweet_15pct()
    _chk_burry_loads_gme()
    _chk_institutional_13g()
    _chk_gme_acquires()
    _chk_gme_fintech()
    _chk_holding_co()
    _chk_rc_capital_sec()
    _chk_new_biz_unit()
    _chk_yen_unwind_r2()
    _chk_fed_emergency_cut()
    _chk_short_squeeze()
    _chk_gme_100()
    _chk_btc_150k()
    _chk_burry_shorts_mkt()
    _chk_3_beat_consensus()

    return results


def _load_bingo_triggers() -> dict:
    """Persist trigger history to JSON so catalyst dates survive session resets."""
    try:
        if os.path.exists(_TRIGGERS_PATH):
            return json.loads(open(_TRIGGERS_PATH, encoding="utf-8").read())
    except Exception:
        pass
    return {}


def _save_bingo_triggers(triggers: dict):
    try:
        os.makedirs(os.path.dirname(_TRIGGERS_PATH), exist_ok=True)
        open(_TRIGGERS_PATH, "w", encoding="utf-8").write(json.dumps(triggers, indent=2))
    except Exception:
        pass


