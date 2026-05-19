"""
MarketWatcher — OpenBridge military-grade stress dashboard
Run: streamlit run dashboard_app.py
"""
import email.utils
import re
import glob
import json
import sqlite3
import subprocess
import sys
import os
import time
import datetime as dt
from datetime import date, datetime, timezone

import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st
from dotenv import load_dotenv
load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"))

_GME_WARROOM_ENABLED = os.getenv("ENABLE_GME_WARROOM", "0").strip().lower() in ("1", "true", "yes")
try:
    if _GME_WARROOM_ENABLED:
        from dashboard import gme_warroom as _gwr
        _GWR_AVAILABLE = True
    else:
        _GWR_AVAILABLE = False
except Exception:
    _GWR_AVAILABLE = False

try:
    from dashboard import signal_views as _sv
    _SV_AVAILABLE = True
except Exception:
    _sv = None  # type: ignore[assignment]
    _SV_AVAILABLE = False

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

# ── Page config ──────────────────────────────────────────────────────────────
st.set_page_config(
    page_title="MKT-STRESS-MON",
    page_icon="⬡",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ── Paths ─────────────────────────────────────────────────────────────────────
# dashboard/app.py lives one level below the project root — resolve up.
_APP_ROOT        = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_OSINT_CFG_PATH  = os.path.join(_APP_ROOT, "osint_config.json")
_GT_CACHE_PATH   = os.path.join(_APP_ROOT, "data", "google_trends_cache.json")
_DB_PATH         = os.path.join(_APP_ROOT, "marketwatcher.db")
_TRIGGERS_PATH   = os.path.join(_APP_ROOT, "data", "bingo_triggers.json")
_USER_AGENT      = os.getenv("APP_USER_AGENT", "MarketWatcher/1.0 research@example.com")

# Ensure project root is importable (db.py, scorers.py, fetchers.py live there)
if _APP_ROOT not in sys.path:
    sys.path.insert(0, _APP_ROOT)

try:
    from db import _scrub_secrets as _scrub_secrets_db
except Exception:
    def _scrub_secrets_db(msg: str) -> str:  # type: ignore[misc]
        return msg

try:
    from scorers import score_joint_conditions as _score_joint_conditions
except Exception:
    def _score_joint_conditions(lookup):  # type: ignore[misc]
        return []

_OSINT_CFG_DEFAULT = {
    "google_trends": {
        "enabled": True,
        "cache_hours": 4,
        "terms": [
            {"term": "bank run",              "red_z": 2.0, "amber_z": 1.5, "enabled": True},
            {"term": "margin call",           "red_z": 2.0, "amber_z": 1.5, "enabled": True},
            {"term": "recession",             "red_z": 2.0, "amber_z": 1.5, "enabled": True},
            {"term": "unemployment benefits", "red_z": 1.8, "amber_z": 1.2, "enabled": True},
            {"term": "mortgage rates",        "red_z": 2.0, "amber_z": 1.5, "enabled": True},
        ],
    },
    "sources": {
        "bdry_bdi":    {"enabled": True,  "label": "Baltic Dry Index (BDRY proxy)"},
        "cushing_eia": {"enabled": True,  "label": "Cushing Crude Inventory", "api_key": ""},
        "withholding": {"enabled": True,  "label": "DTS Withholding Taxes"},
        "cfpb":        {"enabled": True,  "label": "CFPB Bank Complaints"},
        "btc_funding": {"enabled": True,  "label": "BTC Perp Funding Rate"},
        "zillow":      {"enabled": True,  "label": "Zillow Rent vs CPI Shelter"},
        "edgar_gc":    {"enabled": True,  "label": "EDGAR Going Concern Count"},
    },
}


def _load_osint_cfg() -> dict:
    try:
        if os.path.exists(_OSINT_CFG_PATH):
            cfg = json.loads(open(_OSINT_CFG_PATH, encoding="utf-8").read())
            for k, v in _OSINT_CFG_DEFAULT["sources"].items():
                cfg.setdefault("sources", {}).setdefault(k, v)
            cfg.setdefault("google_trends", _OSINT_CFG_DEFAULT["google_trends"])
            return cfg
    except Exception:
        pass
    return json.loads(json.dumps(_OSINT_CFG_DEFAULT))  # deep copy


def _save_osint_cfg(cfg: dict) -> bool:
    try:
        open(_OSINT_CFG_PATH, "w", encoding="utf-8").write(json.dumps(cfg, indent=2))
        return True
    except Exception:
        return False


# ── Color tokens ─────────────────────────────────────────────────────────────
OB = {
    "bg_app":      "#060d18",
    "bg_panel":    "#091522",
    "bg_surface":  "#0d1e30",
    "bg_raised":   "#112338",
    "border":      "#162f4a",
    "border_hi":   "#214666",
    "text":        "#c8dced",
    "text_dim":    "#4e7294",
    "text_label":  "#7aa0bc",
    "accent":      "#0e9bbf",
    "accent_hi":   "#12b8e0",
    "phosphor":    "#00ff88",   # classic military green phosphor
    "green":       "#00c97d",
    "green_bg":    "#001a0f",
    "amber":       "#ffb800",
    "amber_bg":    "#1c1100",
    "red":         "#ff3520",
    "red_bg":      "#1c0400",
    "na":          "#354e63",
    "na_bg":       "#080e16",
}

SIG_COLOR = {"GREEN": OB["green"], "AMBER": OB["amber"], "RED": OB["red"], "N/A": OB["na"]}
SIG_BG    = {"GREEN": OB["green_bg"], "AMBER": OB["amber_bg"], "RED": OB["red_bg"], "N/A": OB["na_bg"]}
SIG_RANK  = {"RED": 3, "AMBER": 2, "GREEN": 1, "N/A": 0}
SIG_PTS: dict[str, int] = {"RED": 100, "AMBER": 45, "GREEN": 0, "N/A": 0}

# (threshold, label, OB color key) — used by both header bar and SITREP
SCORE_THRESHOLDS: list[tuple[int, str, str]] = [
    (55, "CRITICAL", "red"),
    (30, "ELEVATED", "amber"),
    (10, "MODERATE", "amber"),
    (0,  "NOMINAL",  "green"),
]

# ── Category definitions ─────────────────────────────────────────────────────
CATEGORIES = {
    "FUNDING PLUMBING": [
        "RRP total & counterparties", "SOFR – EFFR spread",
        "Standing Repo Facility usage", "OBFR–EFFR spread",
        "TGA balance", "Bank reserves (WRESBAL)",
        "SOFR daily volume", "SOFR–BGCR spread", "BGCR–TGCR spread",
    ],
    "VOLATILITY / TAIL": [
        "VIX curve (M1 vs M2)", "VVIX (vol-of-VIX)", "SKEW (tail risk)",
        "MOVE (Treasury volatility)", "VIX front-end (VIX9D/VIX1D)",
        "MOVE/VIX ratio", "Vol risk premium (VIX/RV)",
        "SPX skew slope",
    ],
    "RATES / YIELD CURVE": [
        "2s10s yield curve", "3m10y yield curve", "10Y TIPS real yield",
        "10Y breakeven inflation", "30Y Mortgage–10Y spread",
        "TLT & UST10y intraday", "Rate expectations (SOFR/FedWatch)",
        "FRA-OIS proxy (SOFR90-EFFR)",
        "Cuts priced in (3M)",
    ],
    "CREDIT / SPREADS": [
        "HY OAS", "IG OAS (BAMLC0A0CM)", "Baa–10Y spread (credit risk)",
        "CP–T-bill spread (TED proxy)", "BBB OAS (fallen-angel cliff)",
        "CCC/BB OAS ratio", "C&I loan tightening", "Euro HY OAS",
        "FDIC bank failures (90d)", "Bank stress proxy (XLF IV/RV)",
    ],
    "JPY / CARRY": [
        "USD/JPY (carry proxy)", "Japan 10Y (JGB10)",
        "US10Y–JP10Y spread", "Nikkei 225 (carry proxy)",
        "EUR/JPY (broad yen signal)", "USD index (DTWEXBGS)",
        "JGB 10Y velocity (MoM bps)", "Cross-currency basis",
    ],
    "EQUITY BREADTH": [
        "Equity breadth (RSP/SPY & IWM/SPY)", "SPY put/call ratio",
    ],
    "MACRO INDICES": [
        "NFCI (financial conditions)",
        "Earnings revision breadth",
    ],
    "COMMODITIES": [
        "Gold vs real yields", "WTI crude 5d move",
        "Copper/Gold ratio", "EM FX stress (TRY/BRL)",
    ],
    "FED / LIQUIDITY": [
        "Fed balance sheet WoW delta",
        "TGA balance (daily)",
        "Fed securities lending",
    ],
    "TSY INTERNALS": [
        "Primary dealer net UST",
        "Auction health: 2Y", "Auction health: 10Y", "Auction health: 30Y",
        "Auction tail (2Y/10Y/30Y)",
        "FINRA ATS dark pool share",
        "UST repo fails",
        "OTR/OFTR 10Y spread",
    ],
    "CFTC COT": [
        "COT: 10Y Treasury spec net", "COT: JPY spec net",
        "COT: S&P 500 spec net", "COT: Gold spec net", "COT: EUR spec net",
    ],
    "ADVANCED": [
        "EMB–LQD 1M return spread",
        "CIP deviation (USD/JPY)",
        "Initial jobless claims",
    ],
    "OSINT / ALT DATA": [
        "Financial news sentiment (RSS)",
        "EDGAR going-concern entity surge",
        "Baltic Dry Index (BDI)",
        "Cushing crude inventory",
        "Withheld tax receipts WoW%",
        "SEC going concern filings (30d)",
    ],
    "CONTEXT SIGNALS": [
        "Congressional trading clusters",
        "Form 4 insider clusters",
    ],
}

# ── Permanent data-gap stubs (always N/A — no free public source) ─────────────
KNOWN_STUBS: frozenset[str] = frozenset({
    "Cross-currency basis",      # requires Bloomberg/Refinitiv
    "FINRA ATS dark pool share", # requires FINRA paid feed
    "Primary dealer net UST",    # NY Fed PD stats — intermittently available
})

# ── Display-only metrics — shown on grid but excluded from composite score ─────
# These are context signals or noisy indicators; their signal level is informational
# only and should not move the aggregate stress index.
COMPOSITE_EXCLUDED: frozenset[str] = frozenset({
    "Financial news sentiment (RSS)",   # NLP quality varies; display-only
    "Withheld tax receipts WoW%",       # macro economic; not market stress
    "Congressional trading clusters",   # context signal — lagged, display-only
    "Form 4 insider clusters",          # context signal — lagged, display-only
})

# ── Category weights for factor-weighted composite score ──────────────────────
# CONTEXT SIGNALS has weight 0 — metrics are COMPOSITE_EXCLUDED; listed here for
# completeness so any uncategorised future additions default to 1.0 not 0.
CATEGORY_WEIGHTS: dict[str, float] = {
    "FUNDING PLUMBING":    3.0,
    "CREDIT / SPREADS":    3.0,
    "RATES / YIELD CURVE": 2.0,
    "VOLATILITY / TAIL":   3.5,
    "JPY / CARRY":         1.5,
    "MACRO INDICES":       1.5,
    "CFTC COT":            1.0,
    "TSY INTERNALS":       1.0,
    "FED / LIQUIDITY":     1.0,
    "EQUITY BREADTH":      1.0,
    "COMMODITIES":         1.5,
    "ADVANCED":            1.0,
    "OSINT / ALT DATA":    0.3,
    "CONTEXT SIGNALS":     0.0,
}

# ── Expected max data age per metric type (days) ──────────────────────────────
METRIC_STALENESS: dict[str, int] = {
    "COT: 10Y Treasury spec net":    15,
    "COT: JPY spec net":             15,
    "COT: S&P 500 spec net":         15,
    "COT: Gold spec net":            15,
    "COT: EUR spec net":             15,
    "Fed balance sheet WoW delta":   7,
    "RRP weekly velocity":           7,
    "TGA weekly velocity":           7,
    "Bank reserves (WRESBAL)":       7,
    "NFCI (financial conditions)":   7,
    "STLFSI4 (financial stress)":    7,
    "C&I loan tightening":           7,
    "Initial jobless claims":        7,
    "USD/JPY (carry proxy)":         4,
    "VIX curve (M1 vs M2)":         4,
    "MOVE (Treasury volatility)":    4,
    "Gold vs real yields":           4,
    "Nikkei 225 (carry proxy)":      4,
    "SOFR – EFFR spread":            3,
    "RRP total & counterparties":    3,
    "TGA balance":                   3,
    "2s10s yield curve":             3,
    "3m10y yield curve":             3,
    "10Y TIPS real yield":           3,
    "10Y breakeven inflation":       3,
    "SOFR daily volume":                  2,
    "SOFR–BGCR spread":                  2,
    "BGCR–TGCR spread":                  2,
    "Auction tail (2Y/10Y/30Y)":         7,
    "Congressional trading clusters":    3,
    "FOMC tone (hawk/dove NLP)":         7,
    "FINRA short ratio (S&P basket)":    2,
    "Form 4 insider clusters":           2,
    "RC/DFV/Burry tweet watch":          1,
    "Power grid demand YoY (EIA)":       7,
    "Reddit fin sentiment (WSB/Stonk)":  1,
    "AIS vessel traffic (Malacca/LA)":   1,
    "Real-time CPI basket":              14,
    "Men's Underwear Index (HBI)":       90,
    "Steam concurrent players":          1,
    "Bee colony loss (USDA NASS)":       365,
    "KCFSI (Kansas City FSI)":           30,
    "FDIC bank failures (90d)":          1,
    "Financial news sentiment (RSS)":        1,
    "TSA throughput WoW%":               7,
}

# ── SEC filing registry ───────────────────────────────────────────────────────
SEC_ENTITIES = [
    {
        "callsign": "TARGET-GME",
        "name": "GameStop Corp.",
        "ticker": "GME",
        "role": "PRIMARY ASSET — MEME EQUITY / RYAN COHEN VEHICLE",
        "note": "All SEC filings, investor news releases, and EDGAR full-text search. "
                "Monitor 8-K for material events, 10-Q for cash / BTC treasury moves, SC 13D/13G for ownership changes.",
        "links": [
            ("ALL FILINGS",       "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=0001326380&owner=include&count=40&hidefilings=0"),
            ("10-K / 10-Q",       "https://www.sec.gov/edgar/search/?r=el#/dateRange=all&category=custom&ciks=0001326380&entityName=GameStop%2520Corp.&forms=10-K%252C10-Q"),
            ("8-K EVENTS",        "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=0001326380&type=8-K&dateb=&owner=include&count=40"),
            ("13D / 13G",         "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=GME&type=SC+13&dateb=&owner=include&count=40"),
            ("NEWS RELEASES",     "https://news.gamestop.com/overview/default.aspx"),
            ("INVESTOR RELATIONS","https://investor.gamestop.com/news-releases/default.aspx"),
        ],
    },
    {
        "callsign": "ACTOR-RC",
        "name": "Ryan Cohen / RC Ventures LLC",
        "ticker": "RC",
        "role": "CHAIRMAN — GME BOARD",
        "note": "RC Ventures LLC — beneficial ownership and 13D/13G filings for GME and other positions",
        "links": [
            ("RC VENTURES FILINGS", "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=0001766640&type=&dateb=&owner=include&count=40"),
            ("SC 13D / 13G",        "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=0001766640&type=SC+13&dateb=&owner=include&count=40"),
            ("EDGAR SEARCH",        "https://efts.sec.gov/LATEST/search-index?q=%22Ryan+Cohen%22&forms=SC+13D%2CSC+13G%2C4"),
        ],
    },
    {
        "callsign": "ACTOR-DFV",
        "name": "Keith Gill (DFV / Roaring Kitty)",
        "ticker": "—",
        "role": "RETAIL CATALYST — OPTIONS ACTIVIST",
        "note": "Filed 13D and Form 4 disclosures during GME short squeeze. Monitor for new position filings.",
        "links": [
            ("EDGAR NAME SEARCH",  "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&company=Keith+Gill&CIK=&type=&dateb=&owner=include&count=40"),
            ("EFTS FULL TEXT",     "https://efts.sec.gov/LATEST/search-index?q=%22Keith+Gill%22&forms=SC+13D%2CSC+13G%2C4"),
            ("GME 13D FILINGS",    "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=GME&type=SC+13D&dateb=&owner=include&count=40"),
        ],
    },
    {
        "callsign": "ACTOR-BURRY",
        "name": "Michael Burry / Scion Asset Mgmt",
        "ticker": "SCION",
        "role": "CONTRARIAN SHORT SELLER — 13F WATCHER",
        "note": "Quarterly 13F-HR discloses long equity positions. Known for concentrated high-conviction bets.",
        "links": [
            ("SCION 13F FILINGS",  "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&company=Scion+Asset&CIK=&type=13F&dateb=&owner=include&count=40"),
            ("EFTS FULL TEXT",     "https://efts.sec.gov/LATEST/search-index?q=%22Scion+Asset+Management%22&forms=13F-HR"),
            ("EDGAR SEARCH",       "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&company=Scion&CIK=&type=&dateb=&owner=include&count=40"),
        ],
    },
    {
        "callsign": "ACTOR-ICAHN",
        "name": "Carl Icahn / Icahn Capital Mgmt",
        "ticker": "IEP",
        "role": "ACTIVIST INVESTOR — CORPORATE RAIDER",
        "note": "Icahn Capital Management files quarterly 13F. Also watch IEP (Icahn Enterprises) 10-K for leverage and NAV.",
        "links": [
            ("ICAHN CAPITAL 13F",   "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&company=Icahn+Capital&CIK=&type=13F&dateb=&owner=include&count=40"),
            ("ICAHN ENTERPRISES",   "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=IEP&type=&dateb=&owner=include&count=40"),
            ("EFTS FULL TEXT",      "https://efts.sec.gov/LATEST/search-index?q=%22Icahn%22&forms=SC+13D%2CSC+13G%2C13F-HR"),
        ],
    },
    {
        "callsign": "ACTOR-CITADEL",
        "name": "Citadel LLC / Kenneth Griffin",
        "ticker": "—",
        "role": "MARKET MAKER — LARGEST US OPTIONS MM",
        "note": "Citadel Securities is the dominant US options market maker. 13F discloses equity long book. Watch for large put accumulation as dealer inventory stress signal.",
        "links": [
            ("CITADEL 13F",    "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&company=Citadel+Advisors&CIK=&type=13F&dateb=&owner=include&count=40"),
            ("GRIFFIN FORM 4", "https://efts.sec.gov/LATEST/search-index?q=%22Kenneth+Griffin%22&forms=4"),
            ("CITADEL SEC",    "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&company=Citadel&CIK=&type=&dateb=&owner=include&count=40"),
        ],
    },
    {
        "callsign": "ACTOR-BERKSHIRE",
        "name": "Berkshire Hathaway / Warren Buffett",
        "ticker": "BRK-B",
        "role": "SYSTEMIC LONG — CASH PILE INDICATOR",
        "note": "13F reveals equity repositioning. Cash pile size (from 10-K) is a forward market valuation signal — large cash = Buffett sees no value at current prices.",
        "links": [
            ("BRK 13F",         "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=BRKB&type=13F&dateb=&owner=include&count=40"),
            ("BRK 10-K (cash)", "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=BRKB&type=10-K&dateb=&owner=include&count=10"),
            ("BUFFETT FORM 4",  "https://efts.sec.gov/LATEST/search-index?q=%22Warren+Buffett%22&forms=4"),
        ],
    },
    {
        "callsign": "ACTOR-ARK",
        "name": "Cathie Wood / ARK Investment Mgmt",
        "ticker": "ARKK",
        "role": "RETAIL SENTIMENT PROXY — DISRUPTIVE TECH LONG",
        "note": "ARK publishes daily trade disclosures — real-time institutional retail sentiment. ARKK flows are a contra-indicator at extremes. Free daily trade feed.",
        "links": [
            ("ARK DAILY TRADES", "https://ark-funds.com/wp-content/uploads/funds-etf-csv/ARK_INNOVATION_ETF_ARKK_HOLDINGS.csv"),
            ("ARK 13F",          "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&company=ARK+Investment&CIK=&type=13F&dateb=&owner=include&count=40"),
            ("ARKK EDGAR",       "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=ARKK&type=&dateb=&owner=include&count=40"),
        ],
    },
    {
        "callsign": "ACTOR-PERSHING",
        "name": "Bill Ackman / Pershing Square Capital",
        "ticker": "PSH",
        "role": "MACRO ACTIVIST — CDS / TAIL HEDGE USER",
        "note": "Used CDS to profit from COVID crash and SVB. 13F shows equity longs; options/CDS positions disclosed separately. Watch for large put disclosures in SC 13D.",
        "links": [
            ("PERSHING 13F",  "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&company=Pershing+Square&CIK=&type=13F&dateb=&owner=include&count=40"),
            ("ACKMAN SC 13D", "https://efts.sec.gov/LATEST/search-index?q=%22Pershing+Square%22&forms=SC+13D,SC+13G"),
            ("ACKMAN FORM 4", "https://efts.sec.gov/LATEST/search-index?q=%22William+Ackman%22&forms=4"),
        ],
    },
]


# ── CSS ───────────────────────────────────────────────────────────────────────
def inject_css() -> None:
    st.markdown(f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Roboto+Mono:wght@300;400;500;700&family=Share+Tech+Mono&display=swap');

@keyframes blink {{
  0%,100% {{ opacity:1; box-shadow:0 0 8px var(--sc,#ff3520); }}
  50%      {{ opacity:.5; box-shadow:0 0 20px var(--sc,#ff3520); }}
}}
@keyframes scan {{
  0%   {{ transform:translateY(-100%); }}
  100% {{ transform:translateY(100vh); }}
}}
/* Scanline overlay */
.stApp::before {{
  content:'';
  position:fixed;
  inset:0;
  background:repeating-linear-gradient(
    0deg,
    transparent,
    transparent 3px,
    rgba(0,0,0,0.07) 3px,
    rgba(0,0,0,0.07) 4px
  );
  pointer-events:none;
  z-index:9999;
}}

html, body, .stApp {{ background:{OB['bg_app']} !important; }}

.main .block-container {{
  background:{OB['bg_app']} !important;
  color:{OB['text']} !important;
  font-family:'Roboto Mono',monospace;
  max-width:100% !important;
  padding:0 1.6rem 2rem !important;
}}

#MainMenu, footer, header, .stDeployButton,
[data-testid="stToolbar"],
[data-testid="stDecoration"] {{ display:none !important; }}

/* Inputs */
.stSelectbox > div > div,
.stMultiSelect > div > div {{
  background:{OB['bg_panel']} !important;
  border:1px solid {OB['border']} !important;
  color:{OB['text']} !important;
  font-family:'Roboto Mono',monospace !important;
  font-size:12px !important;
  border-radius:0 !important;
}}

/* Buttons */
.stButton > button {{
  background:{OB['bg_surface']} !important;
  border:1px solid {OB['border_hi']} !important;
  color:{OB['accent_hi']} !important;
  font-family:'Roboto Mono',monospace !important;
  font-size:11px !important;
  font-weight:700 !important;
  letter-spacing:.12em !important;
  border-radius:0 !important;
  padding:6px 18px !important;
  text-transform:uppercase !important;
  transition:all .15s !important;
}}
.stButton > button:hover {{
  background:{OB['border']} !important;
  border-color:{OB['accent']} !important;
  color:#fff !important;
  box-shadow:0 0 12px {OB['accent']}60 !important;
}}

/* Tabs */
.stTabs [data-baseweb="tab-list"] {{
  background:{OB['bg_panel']};
  border-bottom:1px solid {OB['border']};
  gap:0;
}}
.stTabs [data-baseweb="tab"] {{
  background:transparent;
  color:{OB['text_dim']};
  font-family:'Roboto Mono',monospace;
  font-size:10px;
  font-weight:700;
  letter-spacing:.14em;
  border-right:1px solid {OB['border']};
  border-radius:0;
  padding:8px 20px;
}}
.stTabs [aria-selected="true"] {{
  background:{OB['bg_surface']} !important;
  color:{OB['accent_hi']} !important;
  border-bottom:2px solid {OB['accent']} !important;
}}

/* Spinner */
.stSpinner > div {{ border-top-color:{OB['accent']} !important; }}

/* Scrollbar */
::-webkit-scrollbar       {{ width:4px; height:4px; }}
::-webkit-scrollbar-track {{ background:{OB['bg_app']}; }}
::-webkit-scrollbar-thumb {{ background:{OB['border_hi']}; }}
::-webkit-scrollbar-thumb:hover {{ background:{OB['accent']}; }}

/* Success / error messages */
.stSuccess, .stError {{ font-family:'Roboto Mono',monospace !important; border-radius:0 !important; }}

/* Sidebar */
[data-testid="stSidebar"] {{
  background:{OB['bg_panel']} !important;
  border-right:1px solid {OB['border']} !important;
}}
[data-testid="stSidebar"] > div:first-child {{
  padding-top:0 !important;
}}

/* Sidebar collapse button inside sidebar — hide it so the panel can't be lost */
[data-testid="stSidebarCollapseButton"] {{ display:none !important; }}

/* Force sidebar visible even if session state has it collapsed */
[data-testid="stSidebar"][aria-expanded="false"] {{
  transform:translateX(0) !important;
  min-width:244px !important;
  visibility:visible !important;
}}
[data-testid="stSidebar"] .stRadio > div {{
  gap:0;
}}
[data-testid="stSidebar"] .stRadio label {{
  font-family:'Roboto Mono',monospace !important;
  font-size:10.5px !important;
  font-weight:700 !important;
  letter-spacing:.12em !important;
  color:{OB['text_dim']} !important;
  padding:8px 6px 8px 0 !important;
  border-bottom:1px solid {OB['border']} !important;
  cursor:pointer;
  transition:color .12s;
}}
[data-testid="stSidebar"] .stRadio label:hover {{
  color:{OB['accent_hi']} !important;
}}
[data-testid="stSidebar"] .stRadio [aria-checked="true"] + label,
[data-testid="stSidebar"] .stRadio input:checked ~ label {{
  color:{OB['phosphor']} !important;
}}

/* Alert ticker */
@keyframes mw_scroll {{
  0%   {{ transform: translateX(0); }}
  100% {{ transform: translateX(-50%); }}
}}
.mw-ticker-wrap {{
  overflow: hidden;
  background: {OB['bg_panel']};
  border-bottom: 1px solid {OB['border']};
  padding: 5px 0;
  margin: 0 -1.6rem 0 -1.6rem;
}}
.mw-ticker-inner {{
  display: inline-flex;
  animation: mw_scroll 80s linear infinite;
  font-family: 'Roboto Mono', monospace;
  font-size: 10px;
  letter-spacing: .06em;
}}

/* DFV / RoaringKitty alert */
@keyframes dfv-pulse {{
  0%   {{ border-color: #9333ea; box-shadow: 0 0 0px #9333ea44; }}
  50%  {{ border-color: #c084fc; box-shadow: 0 0 14px #9333ea88; }}
  100% {{ border-color: #9333ea; box-shadow: 0 0 0px #9333ea44; }}
}}
.dfv-alert {{
  animation: dfv-pulse 2s ease-in-out infinite;
  background: #0d0818;
  border: 2px solid #9333ea;
  border-radius: 6px;
  padding: 12px 18px;
  margin-bottom: 12px;
  font-family: 'Roboto Mono', monospace;
}}
</style>""", unsafe_allow_html=True)


# ── Boot sequence ─────────────────────────────────────────────────────────────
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
    except Exception as exc:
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

    # ── Run actual pytest suite (blocking, before display loop) ───────────────
    test_files = sorted(glob.glob(os.path.join(tests_dir, "test_*.py"))) if os.path.isdir(tests_dir) else []
    test_results: list[tuple[str, int, int, float]] = []
    for tf in test_files:
        passed, failed, elapsed = _run_pytest_module(tf)
        test_results.append((os.path.basename(tf), passed, failed, elapsed))

    SEP = "─" * 60
    checks = _build_boot_checks(db_ok, api_keys, last_run_age, metric_count, test_results)

    STATUS = {
        "ok":   ("[  OK  ]",  OB["green"]),
        "warn": ("[ WARN ]",  OB["amber"]),
        "fail": ("[FAILED]",  OB["red"]),
        "_sep": ("",          OB["text_dim"]),
    }

    panel  = st.empty()
    ph     = OB["phosphor"]
    dim    = OB["text_dim"]
    lbl    = OB["text_label"]
    bg_p   = OB["bg_panel"]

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


# ── NYSE market calendar ──────────────────────────────────────────────────────
from datetime import timedelta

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
    # Also flag the day before quad-witching ("witch's eve")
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
        et_tz = timezone(timedelta(hours=-5))  # crude EST fallback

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
        detail     = f"Weekend — next: {ntd:%a %b %-d}" if sys.platform != "win32" else f"Weekend — next: {ntd.strftime('%a %b %d').lstrip('0')}"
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
        detail     = f"Next: {ntd:%a %b %-d}" if sys.platform != "win32" else f"Next: {ntd.strftime('%a %b %d')}"
        status_col = OB["text_dim"]

    flags     = _calendar_flags(today)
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
  <div style="font-size:18px;font-weight:700;color:{OB['text_fg']};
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


# ── Sidebar navigation ─────────────────────────────────────────────────────────
_NAV_SECTIONS = [
    "DASHBOARD",
    "SITREP / ANALYSIS",
    "ANALYTICS",
    "INTEL",
    "SYSTEM",
    "GAMESHIRE WAR ROOM",
]


def _render_sidebar(composite: str, w_score: int, counts: dict, latest_date) -> str:
    """Render sidebar threat panel + navigation. Returns selected section name."""
    # Sidebar is kept permanently visible via CSS in inject_css() — no runtime key needed.
    cc  = SIG_COLOR.get(composite, OB["na"])
    ts  = str(latest_date) if latest_date else "—"
    red_n   = counts.get("RED",   0)
    amber_n = counts.get("AMBER", 0)
    green_n = counts.get("GREEN", 0)
    dot_html = dot(composite, 14)

    with st.sidebar:
        st.markdown(_html(f"""
<div style="font-family:'Roboto Mono',monospace;background:{OB['bg_panel']};
            padding:14px 12px 10px;margin:-1rem -1rem 0;">
  <div style="font-size:8px;color:{OB['text_dim']};letter-spacing:.22em;
              margin-bottom:10px;">◈ MKT-STRESS-MON v2.1</div>
  <div style="display:flex;align-items:center;gap:10px;
              padding:10px 0;border-top:1px solid {OB['border']};
              border-bottom:1px solid {OB['border']};">
    {dot_html}
    <div>
      <div style="font-size:20px;font-weight:700;color:{cc};
                  letter-spacing:.04em;line-height:1.1;">{composite}</div>
      <div style="font-size:8px;color:{OB['text_dim']};letter-spacing:.1em;">
        SCORE: {w_score}/100</div>
    </div>
  </div>
  <div style="display:flex;justify-content:space-between;
              padding:8px 0;font-size:10px;
              border-bottom:1px solid {OB['border']};">
    <span style="color:{OB['red']};">RED: {red_n}</span>
    <span style="color:{OB['amber']};">AMBER: {amber_n}</span>
    <span style="color:{OB['green']};">GREEN: {green_n}</span>
  </div>
  <div style="font-size:8px;color:{OB['text_dim']};letter-spacing:.1em;
              padding:6px 0 10px;">SCAN: {ts}</div>
</div>"""), unsafe_allow_html=True)

        active = st.radio(
            "NAVIGATION",
            _NAV_SECTIONS,
            key="_mw_nav",
            label_visibility="collapsed",
        )

        st.markdown(_market_clock_html(), unsafe_allow_html=True)

    return active  # type: ignore[return-value]


# ── HTML helpers ──────────────────────────────────────────────────────────────
def _html(raw: str) -> str:
    """Strip blank lines — prevents CommonMark from exiting HTML block mode."""
    return "\n".join(line for line in raw.splitlines() if line.strip())


def _rgba(hex6: str, alpha: float) -> str:
    """Convert '#rrggbb' to 'rgba(r,g,b,a)' — Plotly rejects 8-digit hex."""
    h = hex6.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"rgba({r},{g},{b},{alpha})"


def badge(level: str, small: bool = True) -> str:
    c  = SIG_COLOR.get(level, OB["na"])
    bg = SIG_BG.get(level, OB["na_bg"])
    pad = "1px 5px" if small else "3px 10px"
    fs  = "9px"    if small else "10.5px"
    return (
        f'<span style="background:{bg};color:{c};border:1px solid {c}55;'
        f'padding:{pad};font-family:Roboto Mono,monospace;font-size:{fs};'
        f'font-weight:700;letter-spacing:.1em;border-radius:0;white-space:nowrap;">'
        f'{level}</span>'
    )


def dot(level: str, px: int = 10) -> str:
    c = SIG_COLOR.get(level, OB["na"])
    anim = f"animation:blink 1.2s ease-in-out infinite;--sc:{c};" if level == "RED" else ""
    return (
        f'<span style="display:inline-block;width:{px}px;height:{px}px;'
        f'border-radius:50%;background:{c};box-shadow:0 0 7px {c}80;'
        f'{anim}vertical-align:middle;flex-shrink:0;"></span>'
    )


def corners(color: str) -> str:
    s = f"position:absolute;width:9px;height:9px;border-color:{color};"
    return (
        f'<span style="{s}top:0;left:0;border-top:2px solid;border-left:2px solid;"></span>'
        f'<span style="{s}top:0;right:0;border-top:2px solid;border-right:2px solid;"></span>'
        f'<span style="{s}bottom:0;left:0;border-bottom:2px solid;border-left:2px solid;"></span>'
        f'<span style="{s}bottom:0;right:0;border-bottom:2px solid;border-right:2px solid;"></span>'
    )


def section_label(text: str) -> str:
    return (
        f'<div style="font-family:Roboto Mono,monospace;font-size:9px;font-weight:700;'
        f'color:{OB["text_dim"]};letter-spacing:.2em;margin:16px 0 8px;'
        f'padding-bottom:4px;border-bottom:1px solid {OB["border"]};">◈ {text}</div>'
    )


def _hrule() -> str:
    return f'<hr style="border:none;border-top:1px solid {OB["border"]};margin:8px 0;">'


# ── Fuzzy metric lookup ───────────────────────────────────────────────────────
def get_signal(name: str, lookup: dict) -> str:
    if name in lookup:
        return lookup[name]
    nl = name.lower()
    for k, v in lookup.items():
        if nl[:18] in k.lower() or k.lower()[:18] in nl:
            return v
    return "N/A"


def worst(signals: list[str]) -> str:
    return max(signals, key=lambda s: SIG_RANK.get(s, 0))


# ── Data loading ──────────────────────────────────────────────────────────────
@st.cache_data(ttl=60)
def load_data():
    # Primary: SQLite DB written by market_dashboard.py
    db_path = os.path.join(_APP_ROOT, "marketwatcher.db")
    if os.path.exists(db_path):
        try:
            con = sqlite3.connect(db_path, timeout=10)
            try:
                df = pd.read_sql_query("""
                    SELECT r.run_date AS Date, m.name AS Metric,
                           o.signal AS Signal, o.details AS Details,
                           o.is_stale AS IsStale, o.created_at AS FetchedAt
                    FROM observations o
                    JOIN runs r ON r.run_id = o.run_id
                    JOIN metrics m ON m.metric_id = o.metric_id
                    ORDER BY r.run_date, m.name
                """, con)
            finally:
                con.close()
            df["Date"] = pd.to_datetime(df["Date"]).dt.date
            if not df.empty:
                frames = {d: grp.reset_index(drop=True) for d, grp in df.groupby("Date")}
                return df, frames
        except Exception:
            pass
    # Fallback: CSV glob
    base = os.path.join(_APP_ROOT, "data")
    files = sorted(glob.glob(os.path.join(base, "*_market_snapshot.csv")))
    frames: dict = {}
    for f in files:
        m = re.search(r"(\d{8})_market_snapshot", f)
        if m:
            date = datetime.strptime(m.group(1), "%Y%m%d").date()
            df_f = pd.read_csv(f)
            df_f["Date"] = date
            frames[date] = df_f
    if not frames:
        return pd.DataFrame(), {}
    return pd.concat(frames.values(), ignore_index=True), frames


def get_signal_deltas(frames: dict) -> dict:
    """Compare latest run to prior run. Returns {metric: '→'|'↑'|'↓'}."""
    dates = sorted(frames.keys())
    if len(dates) < 2:
        return {}
    latest = dict(zip(frames[dates[-1]]["Metric"], frames[dates[-1]]["Signal"]))
    prior  = dict(zip(frames[dates[-2]]["Metric"], frames[dates[-2]]["Signal"]))
    rank   = SIG_RANK
    deltas = {}
    for m in latest:
        r_now  = rank.get(latest.get(m, "N/A"), 0)
        r_prev = rank.get(prior.get(m, "N/A"), 0)
        if r_now > r_prev:
            deltas[m] = "↑"   # deteriorating
        elif r_now < r_prev:
            deltas[m] = "↓"   # improving
        else:
            deltas[m] = "→"
    return deltas


# ── Analytics helpers ─────────────────────────────────────────────────────────
def _compute_score_history(all_df) -> dict:
    """Return {date: weighted_score_int} for every scan date in all_df."""
    sig_pts = SIG_PTS
    result = {}
    for date, grp in all_df.groupby("Date"):
        lk = dict(zip(grp["Metric"], grp["Signal"]))
        total_w = total_s = 0.0
        for cat, metrics in CATEGORIES.items():
            w = CATEGORY_WEIGHTS.get(cat, 1.0)
            if w == 0.0:
                continue
            for m in metrics:
                if m in KNOWN_STUBS or m in COMPOSITE_EXCLUDED:
                    continue
                total_w += w
                total_s += w * sig_pts.get(lk.get(m, "N/A"), 0)
        result[date] = int(total_s / max(total_w, 1))
    return result


def _compute_category_scores(latest_df) -> dict:
    """Return {cat: 0-100 score} for latest scan."""
    sig_pts = SIG_PTS
    lk = dict(zip(latest_df["Metric"], latest_df["Signal"]))
    result = {}
    for cat, metrics in CATEGORIES.items():
        pts = cnt = 0
        for m in metrics:
            if m in KNOWN_STUBS or m in COMPOSITE_EXCLUDED:
                continue
            pts += sig_pts.get(lk.get(m, "N/A"), 0)
            cnt += 1
        result[cat] = int(pts / max(cnt, 1))
    return result


def _compute_streaks(all_df) -> dict:
    """Return {metric: consecutive_scan_count} for current signal streak (RED/AMBER only)."""
    dates = sorted(all_df["Date"].unique())
    if not dates:
        return {}
    streaks = {}
    for m in all_df["Metric"].unique():
        sub = all_df[all_df["Metric"] == m].sort_values("Date")
        sig_by_date = dict(zip(sub["Date"], sub["Signal"]))
        current_sig = sig_by_date.get(dates[-1])
        if current_sig not in ("RED", "AMBER"):
            streaks[m] = 0
            continue
        count = 0
        for d in reversed(dates):
            if sig_by_date.get(d) == current_sig:
                count += 1
            else:
                break
        streaks[m] = count
    return streaks


def _compute_osint_market_divergence(
    latest_df: pd.DataFrame,
) -> tuple[list[tuple[str, str]], float, float]:
    """Compare OSINT/alt signals vs. core market signals.
    Returns (divergences_list, market_avg_rank, osint_avg_rank)."""
    lk = dict(zip(latest_df["Metric"], latest_df["Signal"]))
    rank = SIG_RANK
    market_cats = {"FUNDING PLUMBING", "CREDIT / SPREADS", "RATES / YIELD CURVE",
                   "VOLATILITY / TAIL", "JPY / CARRY", "EQUITY BREADTH"}
    osint_cats  = {"OSINT / ALT DATA", "ADVANCED", "CONTEXT SIGNALS"}

    def cat_avg(cats):
        scores = [rank.get(lk.get(m, "N/A"), 0)
                  for cat in cats for m in CATEGORIES.get(cat, [])
                  if m not in KNOWN_STUBS]
        return sum(scores) / max(len(scores), 1)

    market_avg = cat_avg(market_cats)
    osint_avg  = cat_avg(osint_cats)
    divergences = [
        (m, sig)
        for cat in osint_cats
        for m in CATEGORIES.get(cat, [])
        if m not in KNOWN_STUBS
        for sig in [lk.get(m, "N/A")]
        if sig in ("RED", "AMBER") and rank[sig] > market_avg
    ]
    return divergences, market_avg, osint_avg


# ── Scrolling alert ticker ────────────────────────────────────────────────────
def render_ticker(latest_df) -> None:
    alerts = latest_df[latest_df["Signal"].isin(["RED", "AMBER"])].copy()
    if alerts.empty:
        return
    alerts["_rank"] = alerts["Signal"].map({"RED": 0, "AMBER": 1})
    alerts = alerts.sort_values("_rank")
    items = []
    for _, row in alerts.iterrows():
        c   = SIG_COLOR[row["Signal"]]
        det = str(row.get("Details", ""))[:60]
        items.append(
            f'<span style="color:{c};margin:0 28px;white-space:nowrap;">'
            f'◈ {row["Metric"]}: {det}</span>'
        )
    content = "".join(items) * 2   # duplicate for seamless loop
    st.markdown(
        f'<div class="mw-ticker-wrap"><div class="mw-ticker-inner">{content}</div></div>',
        unsafe_allow_html=True,
    )


# ── System topbar ─────────────────────────────────────────────────────────────
def render_topbar(latest_date) -> None:
    utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%MZ")
    ts  = str(latest_date) if latest_date else "—"
    st.markdown(_html(f"""
<div style="background:{OB['bg_panel']};border-bottom:1px solid {OB['border']};
            padding:4px 20px;display:flex;justify-content:space-between;align-items:center;
            font-family:Roboto Mono,monospace;font-size:9px;color:{OB['text_dim']};
            letter-spacing:.12em;margin:0 -1.6rem 0 -1.6rem;">
  <span style="color:{OB['phosphor']};font-weight:700;">⬡ MKT-STRESS-MON v2.1</span>
  <span>SYS: <span style="color:{OB['green']};">NOMINAL</span>
    &nbsp;|&nbsp; DATA: <span style="color:{OB['text']};">{ts}</span>
    &nbsp;|&nbsp; {utc}
    &nbsp;|&nbsp; <span style="color:{OB['amber']};">CLASSIFICATION: UNCLASSIFIED</span>
  </span>
</div>"""), unsafe_allow_html=True)


# ── Systemic convergence alert ────────────────────────────────────────────────
_SYSTEMIC_CATS = ("FUNDING PLUMBING", "CREDIT / SPREADS", "RATES / YIELD CURVE", "VOLATILITY / TAIL")

def _check_systemic_convergence(lookup: dict) -> str | None:
    """Return alert string when ≥3 of the 4 core stress categories are RED."""
    red_cats = []
    for cat in _SYSTEMIC_CATS:
        metrics = CATEGORIES.get(cat, [])
        sigs = [lookup.get(m, "N/A") for m in metrics]
        if sigs.count("RED") >= 1:
            red_cats.append(cat)
    if len(red_cats) >= 3:
        labels = " · ".join(c.split(" /")[0] for c in red_cats)
        return f"SYSTEMIC STRESS: multi-category RED simultaneously — {labels}"
    return None


def _render_systemic_alert(msg: str) -> None:
    st.markdown(
        f'<div style="background:#ff000022;border:1.5px solid #ff4444;border-radius:6px;'
        f'padding:10px 16px;margin:8px 0;font-family:Roboto Mono,monospace;font-size:12px;'
        f'font-weight:700;color:#ff4444;letter-spacing:.05em;animation:pulse 1.5s infinite;">'
        f'⚠ {msg}</div>',
        unsafe_allow_html=True,
    )


# ── Header ────────────────────────────────────────────────────────────────────
def render_header(
    latest_date: dt.date | None,
    counts: dict[str, int],
    composite: str,
    weighted_score: int | None = None,
) -> None:
    red_n   = counts.get("RED",   0)
    amber_n = counts.get("AMBER", 0)
    green_n = counts.get("GREEN", 0)
    na_n    = counts.get("N/A",   0)
    total   = red_n + amber_n + green_n
    score   = weighted_score if weighted_score is not None else int((red_n * 100 + amber_n * 45) / max(total, 1))
    bar_c   = next(OB[col] for thr, _, col in SCORE_THRESHOLDS if score >= thr)
    cc      = SIG_COLOR.get(composite, OB["na"])
    ts      = latest_date.strftime("%Y-%m-%d") if latest_date else "—"
    dot_h   = dot(composite, 18)
    cors    = corners(cc)

    td = OB["text_dim"]
    counts_html = ""
    for lv, n in [("RED", red_n), ("AMBER", amber_n), ("GREEN", green_n), ("N/A", na_n)]:
        c = SIG_COLOR[lv]
        counts_html += (
            f'<div style="text-align:center;padding:0 4px;">'
            f'<div style="font-family:Roboto Mono,monospace;font-size:28px;font-weight:700;'
            f'color:{c};line-height:1;text-shadow:0 0 12px {c}60;">{n}</div>'
            f'<div style="font-family:Roboto Mono,monospace;font-size:8px;'
            f'color:{td};letter-spacing:.18em;margin-top:4px;">{lv}</div>'
            f'</div>'
        )

    st.markdown(_html(f"""
<div style="position:relative;background:{OB['bg_panel']};border:1px solid {OB['border']};
            border-top:3px solid {cc};padding:16px 24px 14px;margin:12px 0 10px;
            display:flex;align-items:center;justify-content:space-between;gap:32px;">
  {cors}
  <div style="flex:1;min-width:0;">
    <div style="font-family:Roboto Mono,monospace;font-size:8.5px;color:{OB['text_dim']};
                letter-spacing:.22em;margin-bottom:8px;">THREAT ASSESSMENT SYSTEM // MARKET STRESS MONITOR</div>
    <div style="display:flex;align-items:center;gap:12px;">
      {dot_h}
      <span style="font-family:Roboto Mono,monospace;font-size:26px;font-weight:700;
                   color:{cc};letter-spacing:.04em;text-shadow:0 0 16px {cc}50;">{composite}</span>
      <div>
        <div style="font-family:Roboto Mono,monospace;font-size:9px;color:{OB['text_dim']};letter-spacing:.14em;">COMPOSITE THREAT LEVEL</div>
        <div style="font-family:Roboto Mono,monospace;font-size:8px;color:{OB['text_dim']};letter-spacing:.1em;">LAST SCAN: {ts}</div>
      </div>
    </div>
  </div>
  <div style="display:flex;gap:4px;align-items:flex-end;border-left:1px solid {OB['border']};
              border-right:1px solid {OB['border']};padding:0 28px;">{counts_html}</div>
  <div style="min-width:200px;">
    <div style="display:flex;justify-content:space-between;margin-bottom:6px;">
      <span style="font-family:Roboto Mono,monospace;font-size:8px;color:{OB['text_dim']};letter-spacing:.16em;">STRESS INDEX</span>
      <span style="font-family:Roboto Mono,monospace;font-size:8px;color:{OB['text_dim']};">{score:02d} / 100</span>
    </div>
    <div style="background:{OB['bg_app']};height:8px;border:1px solid {OB['border']};">
      <div style="width:{score}%;height:100%;background:{bar_c};box-shadow:0 0 12px {bar_c}80;"></div>
    </div>
    <div style="display:flex;justify-content:space-between;margin-top:8px;">
      <span style="font-family:Roboto Mono,monospace;font-size:8px;color:{OB['green']};">▌ NOMINAL</span>
      <span style="font-family:Roboto Mono,monospace;font-size:8px;color:{OB['amber']};">▌ ELEVATED</span>
      <span style="font-family:Roboto Mono,monospace;font-size:8px;color:{OB['red']};">▌ CRITICAL</span>
    </div>
  </div>
</div>"""), unsafe_allow_html=True)


# ── Refresh button row ────────────────────────────────────────────────────────
def render_refresh_bar(latest_date) -> None:
    col1, col2, col3 = st.columns([1, 5, 1])
    with col1:
        if st.button("⟳  REFRESH DATA", key="refresh_btn"):
            script = os.path.join(_APP_ROOT, "market_dashboard.py")
            with st.spinner("EXECUTING MARKET SCAN..."):
                result = subprocess.run(
                    [sys.executable, script],
                    capture_output=True, text=True,
                    cwd=_APP_ROOT,
                )
            if result.returncode == 0:
                st.cache_data.clear()
                st.rerun()
            else:
                raw = result.stderr or result.stdout or "unknown error"
                err = re.sub(r"[^\x20-\x7E\n]", "", _scrub_secrets_db(raw))[:400]
                st.error(f"SCAN FAILED\n{err}")
    with col2:
        age = ""
        if latest_date:
            delta = (datetime.now().date() - latest_date).days
            age_color = OB["red"] if delta >= 2 else OB["amber"] if delta >= 1 else OB["green"]
            age = (
                f'<span style="font-family:Roboto Mono,monospace;font-size:9px;'
                f'color:{age_color};letter-spacing:.1em;">'
                f'DATA AGE: {delta}d &nbsp;|&nbsp; LAST SCAN: {latest_date}</span>'
            )
        st.markdown(age, unsafe_allow_html=True)


# ── Category grid ─────────────────────────────────────────────────────────────
def render_category_grid(latest_df, deltas: dict | None = None, streaks: dict | None = None) -> None:
    deltas  = deltas or {}
    streaks = streaks or {}
    lookup         = dict(zip(latest_df["Metric"], latest_df["Signal"]))
    details_lookup = dict(zip(latest_df["Metric"], latest_df["Details"]))
    fetched_lookup = dict(zip(latest_df["Metric"], latest_df["FetchedAt"])) if "FetchedAt" in latest_df.columns else {}

    cols = st.columns(4)
    for idx, (cat, metrics) in enumerate(CATEGORIES.items()):
        sigs = [get_signal(m, lookup) for m in metrics]
        w    = worst(sigs)
        bc   = SIG_COLOR.get(w, OB["na"])
        cors = corners(bc)

        rows = ""
        for m, sig in zip(metrics, sigs):
            short = (m[:26] + "…") if len(m) > 26 else m
            det   = details_lookup.get(m, "")

            if m in KNOWN_STUBS:
                rows += (
                    f'<div style="display:flex;justify-content:space-between;align-items:center;'
                    f'padding:3px 0;border-bottom:1px solid {OB["border"]}22;opacity:0.55;">'
                    f'<span style="font-family:Roboto Mono,monospace;font-size:8.5px;font-style:italic;'
                    f'color:{OB["text_label"]};overflow:hidden;white-space:nowrap;'
                    f'text-overflow:ellipsis;max-width:140px;">{short}</span>'
                    f'<span style="font-family:Roboto Mono,monospace;font-size:7px;font-weight:700;'
                    f'color:{OB["na"]};background:{OB["na_bg"]};padding:1px 4px;'
                    f'border:1px solid {OB["na"]}44;letter-spacing:.1em;">DATA-GAP</span>'
                    f'</div>'
                )
                continue

            if m in COMPOSITE_EXCLUDED:
                sig_c = SIG_COLOR.get(sig, OB["na"])
                rows += (
                    f'<div style="display:flex;justify-content:space-between;align-items:center;'
                    f'padding:3px 0;border-bottom:1px solid {OB["border"]}22;opacity:0.75;"'
                    f' title="{det}">'
                    f'<span style="font-family:Roboto Mono,monospace;font-size:8.5px;font-style:italic;'
                    f'color:{OB["text_dim"]};overflow:hidden;white-space:nowrap;'
                    f'text-overflow:ellipsis;max-width:140px;">{short}</span>'
                    f'<span style="display:flex;align-items:center;gap:3px;">'
                    f'{badge(sig)}'
                    f'<span style="font-family:Roboto Mono,monospace;font-size:6.5px;'
                    f'color:{OB["text_dim"]};letter-spacing:.08em;opacity:0.7;">ctx</span>'
                    f'</span>'
                    f'</div>'
                )
                continue

            delta = deltas.get(m, "")
            if delta == "↑":
                delta_html = f'<span style="color:{OB["red"]};font-size:9px;font-weight:700;">&thinsp;↑</span>'
            elif delta == "↓":
                delta_html = f'<span style="color:{OB["green"]};font-size:9px;font-weight:700;">&thinsp;↓</span>'
            else:
                delta_html = ""
            stale_lbl = get_staleness_label(m, fetched_lookup.get(m))
            stale_html = (
                f'<span style="font-family:Roboto Mono,monospace;font-size:7px;'
                f'color:{OB["text_dim"]};opacity:0.6;margin-left:2px;">{stale_lbl}</span>'
                if stale_lbl else ""
            )
            streak_n = streaks.get(m, 0)
            streak_html = (
                f'<span style="font-family:Roboto Mono,monospace;font-size:7px;'
                f'color:{SIG_COLOR.get(sig, OB["na"])};opacity:0.7;margin-left:2px;">'
                f'×{streak_n}d</span>'
                if streak_n >= 2 else ""
            )
            rows += (
                f'<div style="display:flex;justify-content:space-between;align-items:center;'
                f'padding:3px 0;border-bottom:1px solid {OB["border"]}22;" title="{det}">'
                f'<span style="font-family:Roboto Mono,monospace;font-size:8.5px;'
                f'color:{OB["text_label"]};overflow:hidden;white-space:nowrap;'
                f'text-overflow:ellipsis;max-width:140px;">{short}</span>'
                f'<span style="display:flex;align-items:center;gap:2px;">'
                f'{badge(sig)}{delta_html}{streak_html}{stale_html}</span>'
                f'</div>'
            )

        with cols[idx % 4]:
            st.markdown(_html(f"""
<div style="position:relative;background:{OB['bg_panel']};border:1px solid {bc}38;
            border-left:3px solid {bc};padding:10px 12px 8px;margin-bottom:10px;">
  {cors}
  <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:7px;">
    <span style="font-family:Roboto Mono,monospace;font-size:9px;font-weight:700;
                 color:{OB['text']};letter-spacing:.14em;">{cat}</span>
    <div style="display:flex;align-items:center;gap:5px;">{dot(w,8)}&nbsp;{badge(w)}</div>
  </div>
  {rows}
</div>"""), unsafe_allow_html=True)


# ── Signal history heatmap ────────────────────────────────────────────────────
def render_signal_history(all_df) -> None:
    st.markdown(section_label("SIGNAL HISTORY — ALL METRICS ACROSS ALL SCAN DATES"), unsafe_allow_html=True)
    pivot = (
        all_df.pivot_table(index="Metric", columns="Date", values="Signal", aggfunc="first")
        .fillna("N/A")
    )
    dates   = sorted(pivot.columns)
    metrics = list(pivot.index)
    num_map = {"RED": 3, "AMBER": 2, "GREEN": 1, "N/A": 0}
    z    = [[num_map.get(pivot.loc[m, d], 0) for d in dates] for m in metrics]
    text = [[pivot.loc[m, d] for d in dates] for m in metrics]
    colorscale = [
        [0.00, OB["na_bg"]], [0.25, OB["na_bg"]],
        [0.26, OB["green_bg"]], [0.50, OB["green"]],
        [0.51, OB["amber_bg"]], [0.75, OB["amber"]],
        [0.76, OB["red_bg"]], [1.00, OB["red"]],
    ]
    fig = go.Figure(go.Heatmap(
        z=z, x=[str(d) for d in dates], y=metrics,
        text=text, texttemplate="%{text}",
        colorscale=colorscale, zmin=0, zmax=3,
        showscale=False, xgap=1, ygap=1,
        hovertemplate="<b>%{y}</b><br>%{x}<br>%{text}<extra></extra>",
    ))
    fig.update_layout(
        paper_bgcolor=OB["bg_panel"], plot_bgcolor=OB["bg_panel"],
        font=dict(family="Roboto Mono, monospace", color=OB["text_dim"], size=9),
        margin=dict(l=250, r=20, t=10, b=60),
        height=max(300, len(metrics) * 18),
        xaxis=dict(tickangle=-45, tickfont=dict(size=9), linecolor=OB["border"], showgrid=False),
        yaxis=dict(tickfont=dict(size=9), autorange="reversed", linecolor=OB["border"], showgrid=False),
    )
    st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})


# ── Time series ───────────────────────────────────────────────────────────────
def render_timeseries(all_df) -> None:
    st.markdown(section_label("METRIC TIME SERIES"), unsafe_allow_html=True)
    metrics  = sorted(all_df["Metric"].unique())
    selected = st.selectbox("Metric", metrics, key="ts_select", label_visibility="collapsed")
    sub = all_df[all_df["Metric"] == selected].copy().sort_values("Date")
    sub["Value"] = pd.to_numeric(sub["Details"].str.extract(r"([-\d\.]+)")[0], errors="coerce")
    sub = sub.dropna(subset=["Value"])
    if sub.empty:
        st.markdown(
            f'<div style="color:{OB["text_dim"]};font-family:Roboto Mono,monospace;'
            f'font-size:11px;padding:16px;">NO NUMERIC DATA</div>', unsafe_allow_html=True)
        return
    pt_colors = [SIG_COLOR.get(s, OB["na"]) for s in sub["Signal"]]
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=sub["Date"].astype(str), y=sub["Value"],
        mode="lines+markers",
        line=dict(color=OB["accent"], width=1.5),
        marker=dict(size=8, color=pt_colors, line=dict(width=1.5, color=OB["bg_panel"])),
        hovertemplate="<b>%{x}</b><br>%{y}<extra></extra>",
    ))
    fig.update_layout(
        paper_bgcolor=OB["bg_panel"], plot_bgcolor=OB["bg_surface"],
        font=dict(family="Roboto Mono, monospace", color=OB["text_dim"], size=10),
        margin=dict(l=50, r=20, t=28, b=40), height=260, showlegend=False,
        title=dict(text=selected.upper(), x=0.01, xanchor="left",
                   font=dict(size=10, color=OB["text_label"])),
        xaxis=dict(showgrid=True, gridcolor=OB["border"], gridwidth=0.4,
                   zeroline=False, linecolor=OB["border"], tickangle=-30),
        yaxis=dict(showgrid=True, gridcolor=OB["border"], gridwidth=0.4,
                   zeroline=False, linecolor=OB["border"]),
    )
    st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})


# ── Factor-weighted composite score ──────────────────────────────────────────
def compute_weighted_score(latest_df, lookup: dict) -> int:
    sig_pts = SIG_PTS
    total_w = 0.0
    total_s = 0.0
    for cat, metrics in CATEGORIES.items():
        w = CATEGORY_WEIGHTS.get(cat, 1.0)
        if w == 0.0:
            continue
        for m in metrics:
            if m in KNOWN_STUBS or m in COMPOSITE_EXCLUDED:
                continue
            total_w += w
            total_s += w * sig_pts.get(get_signal(m, lookup), 0)
    return int(total_s / max(total_w, 1))


def get_staleness_label(metric: str, fetched_at) -> str:
    max_age = METRIC_STALENESS.get(metric)
    if max_age is None or not fetched_at:
        return ""
    try:
        ts = datetime.fromisoformat(str(fetched_at).replace("Z", "+00:00"))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        age_days = (datetime.now(timezone.utc) - ts).days
        if age_days >= 1:
            return f"{age_days}d"
    except Exception:
        pass
    return ""


# ── Analytics sub-renderers (called inside render_analytics column contexts) ──

def _chart_score_history(all_df: pd.DataFrame) -> None:
    st.markdown(
        f'<div style="font-family:Roboto Mono,monospace;font-size:8.5px;font-weight:700;'
        f'color:{OB["text_label"]};letter-spacing:.12em;margin:10px 0 4px;">'
        f'COMPOSITE STRESS SCORE — HISTORY</div>', unsafe_allow_html=True)
    score_hist = _compute_score_history(all_df)
    if not score_hist:
        st.markdown(
            f'<div style="color:{OB["text_dim"]};font-size:11px;'
            f'font-family:Roboto Mono,monospace;padding:12px;">'
            f'NO HISTORY — RUN MULTIPLE SCANS TO POPULATE</div>', unsafe_allow_html=True)
        return
    dates_sorted = sorted(score_hist.keys())
    scores = [score_hist[d] for d in dates_sorted]
    pt_colors = [OB["red"] if s >= 55 else OB["amber"] if s >= 10 else OB["green"] for s in scores]
    fig = go.Figure()
    fig.add_hrect(y0=55, y1=100, fillcolor=OB["red"],   opacity=0.08, line_width=0)
    fig.add_hrect(y0=30, y1=55,  fillcolor=OB["amber"], opacity=0.07, line_width=0)
    fig.add_hrect(y0=10, y1=30,  fillcolor=OB["amber"], opacity=0.04, line_width=0)
    fig.add_hrect(y0=0,  y1=10,  fillcolor=OB["green"], opacity=0.06, line_width=0)
    for y, label, col in [(55, "CRITICAL", OB["red"]), (30, "ELEVATED", OB["amber"]),
                           (10, "MODERATE", OB["amber"])]:
        fig.add_hline(y=y, line_dash="dot", line_color=col, line_width=0.7,
                      annotation_text=label, annotation_position="right",
                      annotation_font=dict(size=8, color=col))
    fig.add_trace(go.Scatter(
        x=[str(d) for d in dates_sorted], y=scores, mode="lines+markers",
        line=dict(color=OB["accent"], width=2),
        marker=dict(size=7, color=pt_colors, line=dict(width=1, color=OB["bg_panel"])),
        hovertemplate="<b>%{x}</b><br>Score: %{y}<extra></extra>",
    ))
    fig.update_layout(
        paper_bgcolor=OB["bg_panel"], plot_bgcolor=OB["bg_surface"],
        font=dict(family="Roboto Mono, monospace", color=OB["text_dim"], size=10),
        margin=dict(l=40, r=90, t=10, b=40), height=220, showlegend=False,
        yaxis=dict(range=[0, 100], showgrid=True, gridcolor=OB["border"],
                   gridwidth=0.4, zeroline=False),
        xaxis=dict(showgrid=False, zeroline=False, tickangle=-30),
    )
    st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})


def _chart_category_radar(latest_df: pd.DataFrame) -> None:
    st.markdown(
        f'<div style="font-family:Roboto Mono,monospace;font-size:8.5px;font-weight:700;'
        f'color:{OB["text_label"]};letter-spacing:.12em;margin:10px 0 4px;">'
        f'CATEGORY STRESS RADAR</div>', unsafe_allow_html=True)
    cat_scores = _compute_category_scores(latest_df)
    cats = list(cat_scores.keys())
    vals = [cat_scores[c] for c in cats]
    fig2 = go.Figure()
    fig2.add_trace(go.Scatterpolar(
        r=vals + [vals[0]], theta=cats + [cats[0]],
        fill="toself", fillcolor=_rgba(OB["red"], 0.13),
        line=dict(color=OB["accent"], width=1.5),
        hovertemplate="<b>%{theta}</b><br>Score: %{r}<extra></extra>",
    ))
    fig2.update_layout(
        paper_bgcolor=OB["bg_panel"],
        polar=dict(
            bgcolor=OB["bg_surface"],
            radialaxis=dict(visible=True, range=[0, 100], tickfont=dict(size=7),
                            gridcolor=OB["border"], linecolor=OB["border"]),
            angularaxis=dict(tickfont=dict(size=7.5), linecolor=OB["border"],
                             gridcolor=OB["border"]),
        ),
        font=dict(family="Roboto Mono, monospace", color=OB["text_label"], size=8),
        margin=dict(l=20, r=20, t=20, b=20), height=320, showlegend=False,
    )
    st.plotly_chart(fig2, use_container_width=True, config={"displayModeBar": False})


def _chart_score_attribution(latest_df: pd.DataFrame) -> None:
    st.markdown(
        f'<div style="font-family:Roboto Mono,monospace;font-size:8.5px;font-weight:700;'
        f'color:{OB["text_label"]};letter-spacing:.12em;margin:10px 0 4px;">'
        f'SCORE ATTRIBUTION BY CATEGORY</div>', unsafe_allow_html=True)
    lk = dict(zip(latest_df["Metric"], latest_df["Signal"]))
    contrib = {}
    for cat, metrics in CATEGORIES.items():
        w = CATEGORY_WEIGHTS.get(cat, 1.0)
        cnt = pts = 0
        for m in metrics:
            if m not in KNOWN_STUBS:
                cnt += 1
                pts += SIG_PTS.get(lk.get(m, "N/A"), 0)
        contrib[cat] = round((pts / max(cnt, 1)) * w / 100, 2)
    sorted_cats = sorted(contrib, key=contrib.get, reverse=True)
    bar_vals = [contrib[c] for c in sorted_cats]
    bar_colors = [OB["red"] if v >= 55 else OB["amber"] if v >= 25 else OB["green"] for v in bar_vals]
    fig3 = go.Figure(go.Bar(
        x=bar_vals, y=sorted_cats, orientation="h",
        marker_color=bar_colors,
        text=[f"{v:.2f}" for v in bar_vals], textposition="outside",
        textfont=dict(size=8, color=OB["text_dim"]),
        hovertemplate="<b>%{y}</b><br>Contribution: %{x:.2f}<extra></extra>",
    ))
    fig3.update_layout(
        paper_bgcolor=OB["bg_panel"], plot_bgcolor=OB["bg_surface"],
        font=dict(family="Roboto Mono, monospace", color=OB["text_dim"], size=8),
        margin=dict(l=10, r=50, t=10, b=10), height=320, showlegend=False,
        xaxis=dict(showgrid=True, gridcolor=OB["border"], gridwidth=0.4, zeroline=True,
                   zerolinecolor=OB["border"]),
        yaxis=dict(showgrid=False, zeroline=False, tickfont=dict(size=7.5)),
    )
    st.plotly_chart(fig3, use_container_width=True, config={"displayModeBar": False})


def _render_osint_divergence_panel(latest_df: pd.DataFrame) -> None:
    div_list, market_avg, osint_avg = _compute_osint_market_divergence(latest_df)
    divergence_score = osint_avg - market_avg
    if divergence_score >= 0.8:
        div_label, div_col = "OSINT LEADS MARKET — LEADING INDICATOR ACTIVE", OB["red"]
    elif divergence_score >= 0.4:
        div_label, div_col = "MILD DIVERGENCE — MONITOR", OB["amber"]
    elif divergence_score <= -0.8:
        div_label, div_col = "MARKET LEADS OSINT — POSSIBLE LAG", OB["amber"]
    else:
        div_label, div_col = "ALIGNED", OB["green"]
    st.markdown(_html(f"""
<div style="background:{OB['bg_panel']};border:1px solid {div_col}44;border-left:3px solid {div_col};
            padding:10px 14px;margin:12px 0 4px;">
  <span style="font-family:Roboto Mono,monospace;font-size:9px;font-weight:700;
               color:{OB['text']};letter-spacing:.12em;">OSINT / MARKET DIVERGENCE: </span>
  <span style="font-family:Roboto Mono,monospace;font-size:9px;font-weight:700;
               color:{div_col};">{div_label}</span>
  <span style="font-family:Roboto Mono,monospace;font-size:8px;color:{OB['text_dim']};margin-left:14px;">
    market rank avg: {market_avg:.2f} &nbsp;|&nbsp; osint rank avg: {osint_avg:.2f}</span>
</div>"""), unsafe_allow_html=True)
    if div_list:
        items_html = "".join(
            f'<span style="font-family:Roboto Mono,monospace;font-size:8px;'
            f'color:{SIG_COLOR.get(sig, OB["na"])};margin-right:16px;">◈ {m}</span>'
            for m, sig in div_list[:12]
        )
        st.markdown(_html(f'<div style="padding:5px 0 2px;">{items_html}</div>'), unsafe_allow_html=True)
    else:
        st.markdown(
            f'<div style="font-family:Roboto Mono,monospace;font-size:8.5px;'
            f'color:{OB["text_dim"]};padding:5px 0 2px;">NO SIGNIFICANT OSINT/MARKET DIVERGENCE DETECTED</div>',
            unsafe_allow_html=True)


def _chart_signal_distribution(all_df: pd.DataFrame) -> None:
    st.markdown(
        f'<div style="font-family:Roboto Mono,monospace;font-size:8.5px;font-weight:700;'
        f'color:{OB["text_label"]};letter-spacing:.12em;margin-bottom:4px;">'
        f'SIGNAL DISTRIBUTION OVER TIME</div>', unsafe_allow_html=True)
    if all_df.empty:
        st.markdown(
            f'<div style="color:{OB["text_dim"]};font-size:11px;font-family:Roboto Mono,monospace;'
            f'padding:12px;">NO HISTORY DATA YET</div>', unsafe_allow_html=True)
        return
    dist = all_df.groupby(["Date", "Signal"]).size().reset_index(name="Count")
    dates_u = sorted(dist["Date"].unique())
    def _sig_counts(sig):
        row = dist[dist["Signal"] == sig].set_index("Date")["Count"]
        return [int(row.get(d, 0)) for d in dates_u]
    fig_d = go.Figure()
    for sig, col in [("GREEN", OB["green"]), ("AMBER", OB["amber"]), ("RED", OB["red"])]:
        fig_d.add_trace(go.Bar(
            x=[str(d) for d in dates_u], y=_sig_counts(sig),
            name=sig, marker_color=col,
            hovertemplate=f"<b>%{{x}}</b><br>{sig}: %{{y}}<extra></extra>",
        ))
    fig_d.update_layout(
        barmode="stack",
        paper_bgcolor=OB["bg_panel"], plot_bgcolor=OB["bg_surface"],
        font=dict(family="Roboto Mono, monospace", color=OB["text_dim"], size=9),
        margin=dict(l=30, r=10, t=10, b=40), height=240,
        legend=dict(orientation="h", x=0, y=1.08, font=dict(size=8, color=OB["text_label"])),
        xaxis=dict(showgrid=False, zeroline=False, tickangle=-30),
        yaxis=dict(showgrid=True, gridcolor=OB["border"], gridwidth=0.4, zeroline=False),
    )
    st.plotly_chart(fig_d, use_container_width=True, config={"displayModeBar": False})


def _render_category_trend_table(all_df: pd.DataFrame, latest_df: pd.DataFrame) -> None:
    st.markdown(
        f'<div style="font-family:Roboto Mono,monospace;font-size:8.5px;font-weight:700;'
        f'color:{OB["text_label"]};letter-spacing:.12em;margin-bottom:4px;">'
        f'CATEGORY TREND (vs PRIOR SCAN)</div>', unsafe_allow_html=True)
    dates_all = sorted(all_df["Date"].unique())
    cat_scores_now = _compute_category_scores(latest_df)
    cat_scores_prior = _compute_category_scores(all_df[all_df["Date"] == dates_all[-2]]) if len(dates_all) >= 2 else {}
    rows_delta = ""
    for cat in CATEGORIES:
        now_s   = cat_scores_now.get(cat, 0)
        prior_s = cat_scores_prior.get(cat, 0)
        delta_v = now_s - prior_s
        if delta_v > 5:
            delta_str = f'<span style="color:{OB["red"]};">+{delta_v}</span>'
        elif delta_v < -5:
            delta_str = f'<span style="color:{OB["green"]};">{delta_v}</span>'
        else:
            delta_str = f'<span style="color:{OB["text_dim"]};">{delta_v:+d}</span>'
        bar_c = OB["red"] if now_s >= 55 else OB["amber"] if now_s >= 25 else OB["green"]
        bar_w = max(now_s, 2)
        rows_delta += (
            f'<tr>'
            f'<td style="font-family:Roboto Mono,monospace;font-size:8px;color:{OB["text_label"]};'
            f'padding:3px 6px;white-space:nowrap;">{cat}</td>'
            f'<td style="padding:3px 6px;min-width:80px;">'
            f'<div style="background:{bar_c}33;border-radius:1px;height:6px;'
            f'width:{bar_w}%;max-width:100%;"></div></td>'
            f'<td style="font-family:Roboto Mono,monospace;font-size:8px;color:{bar_c};'
            f'padding:3px 6px;text-align:right;">{now_s}</td>'
            f'<td style="font-family:Roboto Mono,monospace;font-size:8px;'
            f'padding:3px 6px;text-align:right;">{delta_str}</td>'
            f'</tr>'
        )
    th_s = (f'style="font-family:Roboto Mono,monospace;font-size:7.5px;color:{OB["text_dim"]};'
            f'letter-spacing:.14em;padding:3px 6px;background:{OB["bg_surface"]};'
            f'border-bottom:1px solid {OB["border"]};text-align:left;"')
    st.markdown(_html(f"""
<div style="background:{OB['bg_panel']};border:1px solid {OB['border']};
            overflow:auto;max-height:240px;">
  <table style="width:100%;border-collapse:collapse;">
    <thead><tr>
      <th {th_s}>CATEGORY</th><th {th_s}></th>
      <th {th_s} style="text-align:right;">SCORE</th>
      <th {th_s} style="text-align:right;">Δ</th>
    </tr></thead>
    <tbody>{rows_delta}</tbody>
  </table>
</div>"""), unsafe_allow_html=True)


def _render_streak_leaderboard(streaks: dict, latest_df: pd.DataFrame) -> None:
    st.markdown(
        f'<div style="font-family:Roboto Mono,monospace;font-size:8.5px;font-weight:700;'
        f'color:{OB["text_label"]};letter-spacing:.12em;margin:14px 0 4px;">'
        f'LONGEST RUNNING ALERTS</div>', unsafe_allow_html=True)
    top_streaks = sorted(
        [(m, n) for m, n in streaks.items() if n >= 2],
        key=lambda x: x[1], reverse=True,
    )[:12]
    if top_streaks:
        lk = dict(zip(latest_df["Metric"], latest_df["Signal"]))
        pills = "".join(
            f'<span style="font-family:Roboto Mono,monospace;font-size:8px;'
            f'color:{SIG_COLOR.get(lk.get(m,"N/A"), OB["na"])};'
            f'border:1px solid {SIG_COLOR.get(lk.get(m,"N/A"), OB["na"])}55;'
            f'padding:3px 8px;margin:3px 4px 3px 0;display:inline-block;">'
            f'{m} <span style="opacity:0.65;">×{n}d</span></span>'
            for m, n in top_streaks
        )
        st.markdown(_html(f'<div style="padding:4px 0 8px;">{pills}</div>'), unsafe_allow_html=True)
    else:
        st.markdown(
            f'<div style="font-family:Roboto Mono,monospace;font-size:8.5px;'
            f'color:{OB["text_dim"]};padding:4px 0 8px;">NO PERSISTENT ALERTS — ALL SIGNALS GREEN OR SINGLE-SCAN</div>',
            unsafe_allow_html=True)


# ── Analytics panel ───────────────────────────────────────────────────────────
def render_analytics(all_df, latest_df) -> None:
    st.markdown(section_label("COMPOSITE ANALYTICS"), unsafe_allow_html=True)
    streaks = _compute_streaks(all_df)

    _chart_score_history(all_df)

    col1, col2 = st.columns(2)
    with col1:
        _chart_category_radar(latest_df)
    with col2:
        _chart_score_attribution(latest_df)

    _render_osint_divergence_panel(latest_df)

    st.markdown("<div style='margin-top:14px;'></div>", unsafe_allow_html=True)
    col_a, col_b = st.columns(2)
    with col_a:
        _chart_signal_distribution(all_df)
    with col_b:
        _render_category_trend_table(all_df, latest_df)

    _render_streak_leaderboard(streaks, latest_df)


# ── Movers panel ─────────────────────────────────────────────────────────────
def render_movers(deltas: dict, latest_df) -> None:
    """Compact panel showing top deteriorating/improving metrics since last scan."""
    if not deltas:
        return
    lk = dict(zip(latest_df["Metric"], latest_df["Signal"]))
    det_lk = dict(zip(latest_df["Metric"], latest_df["Details"]))
    deteriorating = [m for m, d in deltas.items() if d == "↑" and lk.get(m) in ("RED", "AMBER")]
    improving     = [m for m, d in deltas.items() if d == "↓"]
    if not deteriorating and not improving:
        return

    def _pill(m, sig):
        c = SIG_COLOR.get(sig, OB["na"])
        short = (m[:28] + "…") if len(m) > 28 else m
        det = str(det_lk.get(m, ""))[:55]
        return (
            f'<div style="font-family:Roboto Mono,monospace;font-size:8px;'
            f'border-left:2px solid {c};padding:3px 8px;margin-bottom:4px;'
            f'background:{c}0d;" title="{det}">'
            f'<span style="color:{c};font-weight:700;">{short}</span>'
            f'<span style="color:{OB["text_dim"]};font-size:7.5px;margin-left:6px;">{det}</span>'
            f'</div>'
        )

    col1, col2 = st.columns(2)
    with col1:
        if deteriorating:
            st.markdown(
                f'<div style="font-family:Roboto Mono,monospace;font-size:8px;font-weight:700;'
                f'color:{OB["red"]};letter-spacing:.14em;margin:8px 0 4px;">'
                f'↑ DETERIORATING SINCE LAST SCAN ({len(deteriorating)})</div>',
                unsafe_allow_html=True)
            html = "".join(_pill(m, lk.get(m, "N/A")) for m in deteriorating[:6])
            st.markdown(_html(html), unsafe_allow_html=True)
    with col2:
        if improving:
            st.markdown(
                f'<div style="font-family:Roboto Mono,monospace;font-size:8px;font-weight:700;'
                f'color:{OB["green"]};letter-spacing:.14em;margin:8px 0 4px;">'
                f'↓ IMPROVING SINCE LAST SCAN ({len(improving)})</div>',
                unsafe_allow_html=True)
            html = "".join(_pill(m, lk.get(m, "N/A")) for m in improving[:6])
            st.markdown(_html(html), unsafe_allow_html=True)


# ── Pattern detection (pure — no Streamlit calls) ────────────────────────────
def _detect_patterns(
    lookup: dict[str, str],
    red_metrics: list[str],
    amber_metrics: list[str],
) -> list[tuple[str, str, str]]:
    """Return list of (name, color, description) pattern tuples from the current signal state."""
    patterns: list[tuple[str, str, str]] = []

    # Carry unwind / carry stress
    usdjpy_sig        = get_signal("USD/JPY (carry proxy)", lookup)
    sofr_effr_sig     = get_signal("SOFR – EFFR spread", lookup)
    fed_bs_sig        = get_signal("Fed balance sheet WoW delta", lookup)
    liquidity_stress  = sofr_effr_sig in ("RED", "AMBER") or fed_bs_sig in ("RED", "AMBER")
    vix_c_red         = get_signal("VIX curve (M1 vs M2)", lookup) == "RED"
    curve_red         = get_signal("2s10s yield curve", lookup) == "RED"
    move_red_c        = get_signal("MOVE (Treasury volatility)", lookup) == "RED"
    carry_conds       = sum([vix_c_red, curve_red, move_red_c, liquidity_stress])
    jpy_amb           = any("JPY" in m or "JGB" in m for m in amber_metrics)
    if usdjpy_sig == "RED" and carry_conds >= 2:
        patterns.append(("CARRY UNWIND", OB["red"],
            "Active JPY carry unwind — USD/JPY below critical support (<140). "
            "Multi-factor confirmation: 2+ of {VIX RED, 2s10s RED, MOVE RED, liquidity stress}. "
            "Watch Nikkei for forced liquidation cascade. Cross-asset correlation risk elevated — "
            "EM equities and credit reprice sharply when JPY carry reverses."))
    elif jpy_amb:
        patterns.append(("CARRY STRESS", OB["amber"],
            "JGB / JPY stress accumulating. BOJ policy normalisation creating structural "
            "headwind for the global carry trade. Monitor USD/JPY 140 as tripwire."))

    # Breadth deterioration
    if any("breadth" in m.lower() for m in red_metrics):
        patterns.append(("BREADTH DETERIORATION", OB["red"],
            "Market leadership narrowing — equal-weight underperforming cap-weight. "
            "Historically precedes index-level corrections of 5–15% within 6 weeks. "
            "Watch ARKK/QQQ divergence as risk appetite proxy."))

    # Credit stress cluster
    credit_stress = sum(1 for m in red_metrics + amber_metrics
                        if any(x in m for x in ["OAS", "spread", "credit"]))
    if credit_stress >= 3:
        patterns.append(("CREDIT STRESS CLUSTER", OB["red"],
            f"{credit_stress} credit metrics in alert. HY/IG spread widening signals "
            "deteriorating issuer quality and/or risk-off positioning. "
            "Fallen-angel cliff (BBB OAS) warrants close monitoring."))
    elif credit_stress >= 1:
        patterns.append(("CREDIT CAUTION", OB["amber"],
            "Select credit spreads elevated. Not systemic yet, but widen further and "
            "funding markets will reprice. Watch CP-TBill spread for bank funding stress."))

    # Funding / reserve scarcity
    funding_stress = any(get_signal(m, lookup) in ("RED", "AMBER")
                         for m in CATEGORIES["FUNDING PLUMBING"])
    reserves_sig = get_signal("Bank reserves (WRESBAL)", lookup)
    if reserves_sig == "RED":
        patterns.append(("RESERVE SCARCITY", OB["red"],
            "Bank reserves below post-BTFP scarcity threshold (<$3.0T). "
            "Overnight funding markets vulnerable to rate spikes. SRF activation possible."))
    elif funding_stress:
        patterns.append(("FUNDING PRESSURE", OB["amber"],
            "Funding plumbing showing early-stage stress. SOFR-EFFR or RRP anomalies "
            "suggest balance-sheet constraints. Watch for repo rate spikes intraday."))

    # Vol / tail hedging
    if any(m in red_metrics for m in ["SPX skew slope", "VVIX (vol-of-VIX)", "SKEW (tail risk)"]):
        patterns.append(("VOL HEDGING DEMAND", OB["red"],
            "Tail hedging demand elevated — skew / VVIX at stress levels. "
            "Suggests institutional positioning for a large down-move. "
            "Options dealers may be short gamma; gaps and intraday moves will be amplified."))

    # BDI + withholding tax confluence
    bdi_sig = get_signal("Baltic Dry Index (BDI)", lookup)
    tax_sig = get_signal("Withheld tax receipts WoW%", lookup)
    if bdi_sig == "RED" and tax_sig in ("RED", "AMBER"):
        patterns.append(("GLOBAL DEMAND CONTRACTION", OB["red"],
            "Baltic Dry collapse + withholding tax weakness = simultaneous goods demand "
            "and employment income contraction. Historically precedes GDP recession "
            "confirmation by 1-2 quarters."))

    # Google Trends retail stress
    if get_signal("Google Trends stress signal", lookup) in ("RED", "AMBER"):
        patterns.append(("RETAIL STRESS SEARCH SPIKE", OB["amber"],
            "Google search interest for financial stress terms elevated vs 52-week baseline. "
            "SVB 2023: 'bank run' spiked 4 days before collapse. Monitor for institution-specific "
            "search clustering."))

    # BTC funding + VVIX leverage unwind
    if (get_signal("BTC perp funding rate", lookup) in ("RED", "AMBER") and
            get_signal("VVIX (vol-of-VIX)", lookup) in ("RED", "AMBER")):
        patterns.append(("LEVERAGE UNWIND SIGNAL", OB["amber"],
            "BTC perp funding anomaly + elevated VVIX = crowded leverage unwinding across "
            "risk assets simultaneously. Crypto perp funding historically leads equity vol "
            "spikes by 12-48 hours."))

    # EDGAR going concern + HY OAS
    if (get_signal("SEC going concern filings (30d)", lookup) in ("RED", "AMBER") and
            get_signal("HY OAS", lookup) in ("RED", "AMBER")):
        patterns.append(("CREDIT DETERIORATION BROADENING", OB["red"],
            "Going concern filings clustering simultaneously with HY spread widening = "
            "credit stress moving from market pricing into actual corporate distress. "
            "Fallen-angel and default cycle risk elevated."))

    # Withholding tax employment lead
    if tax_sig == "RED":
        patterns.append(("EMPLOYMENT INCOME CONTRACTION", OB["red"],
            "Withheld income/employment taxes running materially below prior period. "
            "This data leads official BLS payrolls by 2-3 weeks — potential negative "
            "payrolls surprise. Fed forward guidance may need repricing."))

    return patterns


# ── Analysis (SITREP) ─────────────────────────────────────────────────────────
def render_analysis(latest_df, counts, deltas: dict | None = None, weighted_score=None) -> None:
    deltas = deltas or {}
    lookup  = dict(zip(latest_df["Metric"], latest_df["Signal"]))
    details = dict(zip(latest_df["Metric"], latest_df["Details"]))

    red_metrics   = [m for m, s in lookup.items() if s == "RED"]
    amber_metrics = [m for m, s in lookup.items() if s == "AMBER"]

    cat_worst = {cat: worst([get_signal(m, lookup) for m in metrics])
                 for cat, metrics in CATEGORIES.items()}

    red_cats   = [c for c, s in cat_worst.items() if s == "RED"]
    amber_cats = [c for c, s in cat_worst.items() if s == "AMBER"]
    green_cats = [c for c, s in cat_worst.items() if s == "GREEN"]

    red_n   = counts.get("RED",   0)
    amber_n = counts.get("AMBER", 0)
    total   = red_n + amber_n + counts.get("GREEN", 0)
    score   = weighted_score if weighted_score is not None else int((red_n * 100 + amber_n * 45) / max(total, 1))

    threat_lvl, threat_col = next(
        (lbl, OB[col]) for thr, lbl, col in SCORE_THRESHOLDS if score >= thr
    )

    patterns = _detect_patterns(lookup, red_metrics, amber_metrics)
    composites = _score_joint_conditions(lookup)

    # ── Render ────────────────────────────────────────────────────────────────
    st.markdown(section_label("SITREP — SITUATION REPORT"), unsafe_allow_html=True)

    # Threat level banner
    cors       = corners(threat_col)
    _cal_html  = _outcome_calibration_html(score)
    st.markdown(_html(f"""
<div style="position:relative;background:{OB['bg_panel']};border:1px solid {threat_col}50;
            border-left:4px solid {threat_col};padding:12px 20px;margin-bottom:12px;">
  {cors}
  <div style="font-family:Roboto Mono,monospace;font-size:8px;color:{OB['text_dim']};
              letter-spacing:.2em;margin-bottom:6px;">COMPOSITE THREAT LEVEL</div>
  <div style="font-family:Roboto Mono,monospace;font-size:22px;font-weight:700;
              color:{threat_col};letter-spacing:.08em;text-shadow:0 0 14px {threat_col}60;">
    {dot(("RED" if score>=55 else "AMBER" if score>=10 else "GREEN"), 14)}&nbsp;&nbsp;{threat_lvl}
  </div>
  <div style="font-family:Roboto Mono,monospace;font-size:9px;color:{OB['text_dim']};margin-top:6px;">
    STRESS INDEX {score}/100 &nbsp;|&nbsp; {red_n} CRITICAL &nbsp;|&nbsp; {amber_n} CAUTION &nbsp;|&nbsp; {len(red_cats)} SECTORS IN ALERT
  </div>
  {_cal_html}
</div>"""), unsafe_allow_html=True)

    # Composite joint-condition signals
    if composites:
        st.markdown(section_label("COMPOSITE SIGNALS"), unsafe_allow_html=True)
        for cs in composites:
            cs_col = OB["red"] if cs.level == "RED" else OB["amber"]
            cs_bg  = OB["red_bg"] if cs.level == "RED" else OB["amber_bg"]
            cs_cors = corners(cs_col)
            # Extract pattern name (everything before the first colon)
            _parts = cs.detail.split(":", 1)
            _cs_name  = _parts[0].strip()
            _cs_body  = _parts[1].strip() if len(_parts) > 1 else cs.detail
            st.markdown(_html(f"""
<div style="position:relative;background:{cs_bg};border:1px solid {cs_col}40;
            border-left:3px solid {cs_col};padding:9px 14px;margin-bottom:7px;">
  {cs_cors}
  <div style="font-family:Roboto Mono,monospace;font-size:9px;font-weight:700;
              color:{cs_col};letter-spacing:.15em;margin-bottom:4px;">
    {dot(cs.level, 8)}&nbsp;&nbsp;{_cs_name}
  </div>
  <div style="font-family:Roboto Mono,monospace;font-size:10.5px;color:{OB['text_label']};
              line-height:1.5;">{_cs_body}</div>
</div>"""), unsafe_allow_html=True)

    # Pattern alerts
    if patterns:
        st.markdown(section_label("IDENTIFIED PATTERNS"), unsafe_allow_html=True)
        for pname, pcol, pdesc in patterns:
            pcors = corners(pcol)
            st.markdown(_html(f"""
<div style="position:relative;background:{OB['bg_panel']};border:1px solid {pcol}40;
            border-left:3px solid {pcol};padding:10px 14px;margin-bottom:8px;">
  {pcors}
  <div style="font-family:Roboto Mono,monospace;font-size:9.5px;font-weight:700;
              color:{pcol};letter-spacing:.12em;margin-bottom:5px;">▶ {pname}</div>
  <div style="font-family:Roboto Mono,monospace;font-size:10.5px;color:{OB['text_label']};
              line-height:1.55;">{pdesc}</div>
</div>"""), unsafe_allow_html=True)

    # Sector threat matrix
    st.markdown(section_label("SECTOR THREAT MATRIX"), unsafe_allow_html=True)
    rows_html = ""
    for cat, sig in sorted(cat_worst.items(), key=lambda x: -SIG_RANK.get(x[1], 0)):
        c   = SIG_COLOR.get(sig, OB["na"])
        bg  = f"{SIG_BG.get(sig, OB['na_bg'])}44"
        mets = CATEGORIES[cat]
        red_c   = sum(1 for m in mets if get_signal(m, lookup) == "RED")
        amb_c   = sum(1 for m in mets if get_signal(m, lookup) == "AMBER")
        sub_str = ""
        if red_c:  sub_str += f'<span style="color:{OB["red"]};">{red_c}R</span> '
        if amb_c:  sub_str += f'<span style="color:{OB["amber"]};">{amb_c}A</span>'
        rows_html += (
            f'<tr style="background:{bg};border-bottom:1px solid {OB["border"]}22;">'
            f'<td style="padding:5px 12px;font-family:Roboto Mono,monospace;font-size:10px;'
            f'color:{OB["text"]};letter-spacing:.08em;white-space:nowrap;">{cat}</td>'
            f'<td style="padding:5px 8px;">{dot(sig,9)}</td>'
            f'<td style="padding:5px 8px;">{badge(sig, small=False)}</td>'
            f'<td style="padding:5px 12px;font-family:Roboto Mono,monospace;font-size:10px;'
            f'color:{OB["text_dim"]};">{sub_str if sub_str else "—"}</td>'
            f'</tr>'
        )
    th = (f'style="padding:5px 12px;font-family:Roboto Mono,monospace;font-size:8px;'
          f'color:{OB["text_dim"]};letter-spacing:.16em;background:{OB["bg_surface"]};'
          f'border-bottom:1px solid {OB["border"]};text-align:left;"')
    st.markdown(_html(f"""
<div style="background:{OB['bg_panel']};border:1px solid {OB['border']};overflow:auto;">
  <table style="width:100%;border-collapse:collapse;">
    <thead><tr>
      <th {th}>SECTOR</th><th {th}></th><th {th}>SIGNAL</th><th {th}>ALERTS</th>
    </tr></thead>
    <tbody>{rows_html}</tbody>
  </table>
</div>"""), unsafe_allow_html=True)

    # Critical alerts
    if red_metrics:
        st.markdown(section_label(f"CRITICAL ALERTS — {len(red_metrics)} ACTIVE"), unsafe_allow_html=True)
        for m in red_metrics:
            det  = details.get(m, "")
            rc   = corners(OB["red"])
            dtag = ""
            if deltas.get(m) == "↑":
                dtag = (f'<span style="font-family:Roboto Mono,monospace;font-size:8px;'
                        f'font-weight:700;color:{OB["amber"]};letter-spacing:.1em;'
                        f'margin-left:8px;border:1px solid {OB["amber"]}60;'
                        f'padding:1px 5px;">⚠ DETERIORATING</span>')
            st.markdown(_html(f"""
<div style="position:relative;background:{OB['red_bg']};border:1px solid {OB['red']}40;
            border-left:3px solid {OB['red']};padding:8px 14px;margin-bottom:6px;">
  {rc}
  <div style="display:flex;align-items:center;gap:6px;">
    <span style="font-family:Roboto Mono,monospace;font-size:10px;font-weight:700;
                 color:{OB['red']};letter-spacing:.1em;">{m}</span>{dtag}
  </div>
  <div style="font-family:Roboto Mono,monospace;font-size:10.5px;color:{OB['text_label']};
              margin-top:3px;">{det}</div>
</div>"""), unsafe_allow_html=True)

    # Caution flags
    if amber_metrics:
        st.markdown(section_label(f"CAUTION FLAGS — {len(amber_metrics)} ACTIVE"), unsafe_allow_html=True)
        for m in amber_metrics:
            det = details.get(m, "")
            ac = corners(OB["amber"])
            st.markdown(_html(f"""
<div style="position:relative;background:{OB['amber_bg']};border:1px solid {OB['amber']}35;
            border-left:3px solid {OB['amber']};padding:7px 14px;margin-bottom:5px;">
  {ac}
  <div style="font-family:Roboto Mono,monospace;font-size:10px;font-weight:700;
              color:{OB['amber']};letter-spacing:.1em;">{m}</div>
  <div style="font-family:Roboto Mono,monospace;font-size:10px;color:{OB['text_label']};
              margin-top:3px;">{det}</div>
</div>"""), unsafe_allow_html=True)

    # ── Confidence rating ─────────────────────────────────────────────────────
    conf_level, conf_col, conf_notes = _compute_sitrep_confidence()
    st.markdown(section_label("SITREP CONFIDENCE"), unsafe_allow_html=True)
    conf_desc = {"HIGH": "All primary sources reporting. Signal fidelity: high.",
                 "MEDIUM": "Some sources degraded. Cross-check key signals manually.",
                 "LOW": "Multiple collection failures. Signals may be stale or missing."}
    _amber = OB["amber"]
    _notes_html = "".join(
        f'<div style="font-family:Roboto Mono,monospace;font-size:9px;color:{_amber};margin-top:3px;">⚠ {n}</div>'
        for n in conf_notes
    )
    st.markdown(_html(f"""
<div style="background:{OB['bg_panel']};border:1px solid {conf_col}50;
            border-left:4px solid {conf_col};padding:10px 16px;margin-bottom:8px;">
  <span style="font-family:Roboto Mono,monospace;font-size:13px;font-weight:700;
               color:{conf_col};letter-spacing:.1em;">{conf_level}</span>
  <span style="font-family:Roboto Mono,monospace;font-size:10px;color:{OB['text_dim']};
               margin-left:12px;">{conf_desc.get(conf_level,'')}</span>
  {_notes_html}
</div>"""), unsafe_allow_html=True)

    # ── SITREP text export ────────────────────────────────────────────────────
    st.markdown(section_label("EXPORT SITREP"), unsafe_allow_html=True)
    today_str = str(date.today())
    active_patterns_txt = "\n".join(
        f"  [{label}] {desc[:120]}" for label, _, desc in patterns
    ) if patterns else "  None detected."
    composites_txt = "\n".join(
        f"  [{cs.level}] {cs.detail[:120]}" for cs in composites
    ) if composites else "  None active."
    red_txt   = "\n".join(f"  RED   {m}: {details.get(m,'')[:80]}" for m in red_metrics)   or "  None"
    amber_txt = "\n".join(f"  AMBER {m}: {details.get(m,'')[:80]}" for m in amber_metrics) or "  None"
    cat_summary = "\n".join(
        f"  {cat:<26} {cat_worst.get(cat,'N/A')}"
        for cat in CATEGORIES
    )
    sitrep_text = f"""MARKETWATCHER SITREP — {today_str}
{'='*60}
THREAT LEVEL : {threat_lvl}
STRESS SCORE : {score}/100
RED SIGNALS  : {red_n}
AMBER SIGNALS: {amber_n}

COMPOSITE SIGNALS:
{composites_txt}

ACTIVE PATTERNS:
{active_patterns_txt}

CATEGORY STATUS:
{cat_summary}

CRITICAL ALERTS:
{red_txt}

CAUTION FLAGS:
{amber_txt}

CONFIDENCE: {conf_level}
{'='*60}
Generated by MarketWatcher | {today_str}
"""
    st.text_area("Copy SITREP text below:", value=sitrep_text, height=260, key="sitrep_export")


def _load_outcome_history() -> "pd.DataFrame":
    """Return tagged signal_outcomes rows for calibration display."""
    try:
        if not os.path.exists(_DB_PATH):
            return pd.DataFrame()
        con = sqlite3.connect(_DB_PATH)
        df = pd.read_sql_query(
            "SELECT run_date, composite_score, n_red, n_amber, spy_5d_return "
            "FROM signal_outcomes WHERE outcome_tagged=1 ORDER BY run_date",
            con,
        )
        con.close()
        return df
    except Exception:
        return pd.DataFrame()


def _outcome_calibration_html(score: int) -> str:
    """Return an HTML fragment with historical SPY-5d stats for the current score tier."""
    def _tier(s: int) -> str:
        if s >= 55: return "CRITICAL"
        if s >= 30: return "ELEVATED"
        if s >= 10: return "MODERATE"
        return "NOMINAL"

    df = _load_outcome_history()
    if df.empty or "spy_5d_return" not in df.columns:
        return ""

    df["tier"] = df["composite_score"].apply(_tier)
    cur_tier   = _tier(score)
    tier_df    = df[df["tier"] == cur_tier].dropna(subset=["spy_5d_return"])
    n = len(tier_df)
    if n < 3:
        return ""

    avg_ret  = tier_df["spy_5d_return"].mean()
    neg_pct  = int((tier_df["spy_5d_return"] < 0).mean() * 100)
    ret_col  = OB["red"] if avg_ret < -1 else OB["amber"] if avg_ret < 0 else OB["green"]
    return (
        f'<div style="font-family:Roboto Mono,monospace;font-size:8px;color:{OB["text_dim"]};'
        f'margin-top:7px;padding-top:6px;border-top:1px solid {OB["border"]}40;">'
        f'HISTORICAL PRECEDENT &mdash; {cur_tier} tier &nbsp;(n={n}):&nbsp;'
        f'avg SPY 5d <span style="color:{ret_col};font-weight:700;">{avg_ret:+.1f}%</span>'
        f'&nbsp;|&nbsp;{neg_pct}% negative</div>'
    )


def _compute_sitrep_confidence() -> tuple[str, str, list[str]]:
    """Return (level, color, notes) based on source_reliability uptime in DB."""
    notes: list[str] = []
    try:
        if not os.path.exists(_DB_PATH):
            return "MEDIUM", OB["amber"], ["Database not found — uptime unknown"]
        con = sqlite3.connect(_DB_PATH)
        rows = con.execute(
            "SELECT source, fetch_ok, fetch_fail FROM source_reliability"
        ).fetchall()
        err_24h = con.execute(
            "SELECT COUNT(DISTINCT source) FROM fetch_errors "
            "WHERE created_at >= datetime('now','-1 day')"
        ).fetchone()[0]
        con.close()
        if not rows:
            return "MEDIUM", OB["amber"], ["No source reliability data yet"]
        low_uptime = []
        for r in rows:
            total = (r[1] or 0) + (r[2] or 0)
            if total > 0 and (r[1] or 0) / total < 0.70:
                low_uptime.append(r[0])
        if err_24h > 3:
            notes.append(f"{err_24h} sources unreachable in last 24h — see Collection Health tab")
        if low_uptime:
            sample = ", ".join(low_uptime[:3])
            notes.append(f"Sources below 70% uptime: {sample}{'…' if len(low_uptime) > 3 else ''}")
        if err_24h > 3 or len(low_uptime) > 3:
            return "LOW", OB["red"], notes
        if notes:
            return "MEDIUM", OB["amber"], notes
        return "HIGH", OB["green"], []
    except Exception as e:
        return "MEDIUM", OB["amber"], [f"Confidence check failed: {e}"]


# ── SEC financial data helpers ────────────────────────────────────────────────
def _load_sec_financials(ticker: str = "GME", limit: int = 16):
    """Return (filings list, financials map) from sec_filings + sec_financials tables."""
    db_path = _DB_PATH
    if not os.path.exists(db_path):
        return [], {}
    try:
        con = sqlite3.connect(db_path)
        con.row_factory = sqlite3.Row
        filings = con.execute("""
            SELECT filing_id, form_type, period_of_report, filed_date, fiscal_period, fiscal_year
            FROM sec_filings WHERE ticker=?
            ORDER BY period_of_report DESC LIMIT ?
        """, (ticker, limit)).fetchall()
        if not filings:
            con.close()
            return [], {}
        ids = [f["filing_id"] for f in filings]
        ph  = ",".join("?" * len(ids))
        fins = con.execute(
            f"SELECT filing_id, concept, value_raw, unit FROM sec_financials WHERE filing_id IN ({ph})",
            ids,
        ).fetchall()
        con.close()
        fin_map = {}
        for row in fins:
            fin_map.setdefault(row["filing_id"], {})[row["concept"]] = (
                row["value_raw"], row["unit"]
            )
        return list(filings), fin_map
    except Exception:
        return [], {}


def _sec_fmt(val, unit="USD") -> str:
    if val is None:
        return "—"
    if unit in ("USD", "USD/shares"):
        if abs(val) >= 1e9:
            return f"${val/1e9:.2f}B"
        if abs(val) >= 1e6:
            return f"${val/1e6:.0f}M"
        return f"${val:.0f}"
    if unit and "share" in unit.lower():
        return f"{val/1e6:.1f}M"
    return f"{val:.4g}"


def render_gme_financials() -> None:
    """Render scraped GME financial summary table."""
    filings, fin_map = _load_sec_financials("GME", limit=16)
    if not filings:
        st.markdown(
            _html(f'<div style="font-family:Roboto Mono,monospace;font-size:9px;'
                  f'color:{OB["text_dim"]};padding:10px 0;">'
                  f'No scraped financials found — run <code>py sec_scraper.py</code> first.</div>'),
            unsafe_allow_html=True,
        )
        return

    st.markdown(section_label("GME — SCRAPED FINANCIALS (10-K / 10-Q)"), unsafe_allow_html=True)

    # ── Build table rows ──────────────────────────────────────────────────────
    def gv(fid, concept):
        e = fin_map.get(fid, {}).get(concept)
        return (e[0], e[1]) if e else (None, "USD")

    header_cells = ["PERIOD", "FORM", "FP", "REVENUE", "GROSS %",
                    "NET INC", "OP CF", "CASH", "BTC(FV)", "BTC UNITS", "SHARES", "EPS"]
    col_w = ["90px", "46px", "28px", "80px", "56px",
             "80px", "80px", "80px", "80px", "78px", "74px", "48px"]

    def th(txt, w):
        return (f'<th style="font-family:Roboto Mono,monospace;font-size:8px;font-weight:700;'
                f'color:{OB["text_dim"]};letter-spacing:.16em;text-align:right;'
                f'padding:4px 6px;border-bottom:1px solid {OB["border"]};white-space:nowrap;'
                f'width:{w};">{txt}</th>')

    def td(txt, color=None, bold=False):
        c = color or OB["text"]
        fw = "700" if bold else "400"
        return (f'<td style="font-family:Roboto Mono,monospace;font-size:9px;font-weight:{fw};'
                f'color:{c};text-align:right;padding:4px 6px;'
                f'border-bottom:1px solid {OB["border"]}11;white-space:nowrap;">{txt}</td>')

    def td_left(txt, color=None):
        c = color or OB["text_dim"]
        return (f'<td style="font-family:Roboto Mono,monospace;font-size:9px;'
                f'color:{c};padding:4px 6px;border-bottom:1px solid {OB["border"]}11;'
                f'white-space:nowrap;">{txt}</td>')

    rows_html = ""
    for f in filings:
        fid      = f["filing_id"]
        form     = f["form_type"]
        period   = f["period_of_report"]
        fp       = f["fiscal_period"] or "?"
        is_annual = (form == "10-K")
        row_bg   = f'background:{OB["bg_surface"]}40;' if is_annual else ""

        rev_v,  rev_u  = gv(fid, "revenue")
        gp_v,   gp_u   = gv(fid, "gross_profit")
        ni_v,   ni_u   = gv(fid, "net_income")
        ocf_v,  ocf_u  = gv(fid, "op_cashflow")
        cash_v, cash_u = gv(fid, "cash")
        btcfv_v,btcfv_u = gv(fid, "btc_fair_value")
        btcn_v, btcn_u = gv(fid, "btc_units")
        sh_v,   sh_u   = gv(fid, "shares_outstanding")
        eps_v,  eps_u  = gv(fid, "eps_basic")

        # Gross margin %
        gm_str = "—"
        if rev_v and gp_v and rev_v != 0:
            gm_str = f"{gp_v/rev_v*100:.1f}%"

        # Color net income / op cashflow
        ni_c   = OB["green"] if (ni_v or 0) > 0 else (OB["red"] if (ni_v or 0) < 0 else OB["text"])
        ocf_c  = OB["green"] if (ocf_v or 0) > 0 else (OB["red"] if (ocf_v or 0) < 0 else OB["text"])
        fp_c   = OB["amber"] if is_annual else OB["text_dim"]

        # BTC units — show as integer if available (no fractional BTC at corp scale)
        btc_n_str = f"{int(btcn_v):,}" if btcn_v and btcn_v > 1 else "—"
        btcfv_str = _sec_fmt(btcfv_v, btcfv_u) if (btcfv_v and btcfv_v > 1e5) else "—"

        eps_str = f"{eps_v:.2f}" if eps_v is not None else "—"
        eps_c   = OB["green"] if (eps_v or 0) > 0 else (OB["red"] if (eps_v or 0) < 0 else OB["text"])

        rows_html += (
            f'<tr style="{row_bg}">'
            + td_left(period, OB["text"])
            + td_left(form,   OB["amber"] if is_annual else OB["text_dim"])
            + td_left(fp,     fp_c)
            + td(_sec_fmt(rev_v, rev_u))
            + td(gm_str)
            + td(_sec_fmt(ni_v, ni_u),   ni_c,  bold=is_annual)
            + td(_sec_fmt(ocf_v, ocf_u), ocf_c)
            + td(_sec_fmt(cash_v, cash_u))
            + td(btcfv_str, OB["phosphor"] if btcfv_v and btcfv_v > 1e5 else OB["text_dim"])
            + td(btc_n_str, OB["phosphor"] if btcn_v and btcn_v > 1 else OB["text_dim"])
            + td(_sec_fmt(sh_v, sh_u or "shares"))
            + td(eps_str, eps_c)
            + "</tr>"
        )

    header_html = "".join(th(h, w) for h, w in zip(header_cells, col_w))

    st.markdown(_html(f"""
<div style="overflow-x:auto;margin-bottom:14px;">
<table style="border-collapse:collapse;width:100%;background:{OB['bg_panel']};
              border:1px solid {OB['border']};">
  <thead><tr style="background:{OB['bg_surface']};">{header_html}</tr></thead>
  <tbody>{rows_html}</tbody>
</table>
</div>"""), unsafe_allow_html=True)

    # ── BTC treasury callout ───────────────────────────────────────────────────
    btc_row = next((f for f in filings if fin_map.get(f["filing_id"], {}).get("btc_units")), None)
    if btc_row:
        fid = btc_row["filing_id"]
        btcn_v = fin_map[fid].get("btc_units", (None,))[0]
        btcfv_v = fin_map[fid].get("btc_fair_value", (None,))[0]
        cash_v  = fin_map[fid].get("cash", (None,))[0]
        if btcn_v and btcn_v > 1:
            btc_pct = f"{btcfv_v/cash_v*100:.1f}% of cash" if (btcfv_v and cash_v) else ""
            st.markdown(_html(f"""
<div style="background:{OB['bg_panel']};border:1px solid {OB['border']};
            border-left:3px solid {OB['phosphor']};padding:8px 14px;margin-bottom:10px;">
  <span style="font-family:Roboto Mono,monospace;font-size:9px;font-weight:700;
               color:{OB['phosphor']};letter-spacing:.14em;">BTC TREASURY</span>
  <span style="font-family:Roboto Mono,monospace;font-size:9px;color:{OB['text']};
               margin-left:12px;">{int(btcn_v):,} BTC
    &nbsp;|&nbsp; FV {_sec_fmt(btcfv_v)}
    &nbsp;|&nbsp; as of {btc_row['period_of_report']}
    {("&nbsp;|&nbsp; " + btc_pct) if btc_pct else ""}
  </span>
</div>"""), unsafe_allow_html=True)


# ── Main-page GME position panel ─────────────────────────────────────────────
def render_gme_panel() -> None:
    """
    Compact TARGET POSITION panel for the main dashboard page.
    Shows latest annual headline stats + trailing 7-period mini table.
    Silently returns if no scraped data exists yet.
    """
    filings, fin_map = _load_sec_financials("GME", limit=8)
    if not filings:
        return

    def gv(fid, concept):
        e = fin_map.get(fid, {}).get(concept)
        return (e[0], e[1]) if e else (None, "USD")

    # ── Latest annual for the headline ────────────────────────────────────────
    annual = next((f for f in filings if f["form_type"] == "10-K"), None)
    if annual is None:
        return
    afid = annual["filing_id"]

    rev_v,  rev_u  = gv(afid, "revenue")
    ni_v,   ni_u   = gv(afid, "net_income")
    cash_v, cash_u = gv(afid, "cash")
    sh_v,   sh_u   = gv(afid, "shares_outstanding")
    eps_v,  _      = gv(afid, "eps_basic")

    # BTC from most recent filing that has it
    btc_filing = next(
        (f for f in filings
         if fin_map.get(f["filing_id"], {}).get("btc_units", (None,))[0] not in (None, 1.0)),
        None,
    )
    btc_n   = fin_map[btc_filing["filing_id"]].get("btc_units",  (None,))[0] if btc_filing else None
    btc_fv  = fin_map[btc_filing["filing_id"]].get("btc_fair_value", (None,))[0] if btc_filing else None
    btc_per = f"{btc_filing['period_of_report']}" if btc_filing else ""

    ni_c   = OB["green"] if (ni_v or 0) > 0 else OB["red"]
    eps_c  = OB["green"] if (eps_v or 0) > 0 else OB["red"]
    eps_s  = f"{eps_v:+.2f}" if eps_v is not None else "—"

    # ── Headline stat pills ───────────────────────────────────────────────────
    def stat_pill(label, val, color=None):
        c = color or OB["text"]
        return (
            f'<div style="display:inline-flex;flex-direction:column;align-items:center;'
            f'padding:6px 14px;border:1px solid {OB["border"]};background:{OB["bg_surface"]};'
            f'margin-right:6px;margin-bottom:4px;">'
            f'<span style="font-family:Roboto Mono,monospace;font-size:18px;font-weight:700;'
            f'color:{c};line-height:1.1;text-shadow:0 0 10px {c}50;">{val}</span>'
            f'<span style="font-family:Roboto Mono,monospace;font-size:7.5px;'
            f'color:{OB["text_dim"]};letter-spacing:.16em;margin-top:3px;">{label}</span>'
            f'</div>'
        )

    btc_pill = ""
    if btc_n and btc_n > 1:
        btc_val_str = _sec_fmt(btc_fv) if btc_fv and btc_fv > 1e5 else f"{int(btc_n):,} BTC"
        btc_pill = stat_pill("BTC TREASURY", btc_val_str, OB["phosphor"])

    pills_html = (
        stat_pill(f"REVENUE ({annual['fiscal_period']})", _sec_fmt(rev_v, rev_u))
        + stat_pill("NET INCOME", _sec_fmt(ni_v, ni_u), ni_c)
        + stat_pill("CASH", _sec_fmt(cash_v, cash_u))
        + btc_pill
        + stat_pill("SHARES OUT", _sec_fmt(sh_v, sh_u or "shares"))
        + stat_pill("EPS (BASIC)", eps_s, eps_c)
    )

    # ── Mini trailing table ───────────────────────────────────────────────────
    cols = ["PERIOD", "FORM", "REVENUE", "NET INC", "OP CF", "CASH", "BTC", "EPS"]

    def mth(txt):
        return (f'<th style="font-family:Roboto Mono,monospace;font-size:7.5px;font-weight:700;'
                f'color:{OB["text_dim"]};letter-spacing:.14em;text-align:right;'
                f'padding:3px 8px;border-bottom:1px solid {OB["border"]};">{txt}</th>')

    def mtd(txt, c=None, bold=False):
        fw = "700" if bold else "400"
        col = c or OB["text"]
        return (f'<td style="font-family:Roboto Mono,monospace;font-size:8.5px;font-weight:{fw};'
                f'color:{col};text-align:right;padding:3px 8px;'
                f'border-bottom:1px solid {OB["border"]}11;white-space:nowrap;">{txt}</td>')

    def mtd_l(txt, c=None):
        return (f'<td style="font-family:Roboto Mono,monospace;font-size:8.5px;'
                f'color:{c or OB["text_dim"]};padding:3px 8px;'
                f'border-bottom:1px solid {OB["border"]}11;white-space:nowrap;">{txt}</td>')

    rows_html = ""
    for f in filings:
        fid  = f["filing_id"]
        form = f["form_type"]
        is_a = (form == "10-K")
        bg   = f'background:{OB["bg_surface"]}55;' if is_a else ""

        rev_v2, rev_u2  = gv(fid, "revenue")
        ni_v2,  ni_u2   = gv(fid, "net_income")
        ocf_v2, ocf_u2  = gv(fid, "op_cashflow")
        csh_v2, csh_u2  = gv(fid, "cash")
        btcf_v, btcf_u  = gv(fid, "btc_fair_value")
        btcn_v2,_       = gv(fid, "btc_units")
        eps_v2, _       = gv(fid, "eps_basic")

        ni2_c  = OB["green"] if (ni_v2 or 0) > 0 else (OB["red"] if (ni_v2 or 0) < 0 else OB["text"])
        ocf2_c = OB["green"] if (ocf_v2 or 0) > 0 else (OB["red"] if (ocf_v2 or 0) < 0 else OB["text"])
        eps2_c = OB["green"] if (eps_v2 or 0) > 0 else (OB["red"] if (eps_v2 or 0) < 0 else OB["text"])
        eps2_s = f"{eps_v2:+.2f}" if eps_v2 is not None else "—"

        btc_s  = _sec_fmt(btcf_v) if (btcf_v and btcf_v > 1e5) else \
                 (f"{int(btcn_v2):,} BTC" if (btcn_v2 and btcn_v2 > 1) else "—")
        btc_c  = OB["phosphor"] if (btcn_v2 and btcn_v2 > 1) else OB["text_dim"]

        rows_html += (
            f'<tr style="{bg}">'
            + mtd_l(f["period_of_report"], OB["text"])
            + mtd_l(form, OB["amber"] if is_a else OB["text_dim"])
            + mtd(_sec_fmt(rev_v2, rev_u2))
            + mtd(_sec_fmt(ni_v2, ni_u2),   ni2_c,  bold=is_a)
            + mtd(_sec_fmt(ocf_v2, ocf_u2), ocf2_c)
            + mtd(_sec_fmt(csh_v2, csh_u2))
            + mtd(btc_s, btc_c)
            + mtd(eps2_s, eps2_c)
            + "</tr>"
        )

    header_html = "".join(mth(c) for c in cols)

    cors_gme = corners(OB["accent"])
    st.markdown(_html(f"""
<div style="position:relative;background:{OB['bg_panel']};border:1px solid {OB['border']};
            border-left:3px solid {OB['accent']};padding:12px 18px 10px;margin:12px 0;">
  {cors_gme}
  <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">
    <div>
      <div style="font-family:Roboto Mono,monospace;font-size:8px;color:{OB['text_dim']};
                  letter-spacing:.22em;margin-bottom:3px;">TARGET POSITION</div>
      <div style="font-family:Roboto Mono,monospace;font-size:13px;font-weight:700;
                  color:{OB['accent_hi']};letter-spacing:.06em;">GME &mdash; GameStop Corp.
        <span style="font-size:8px;color:{OB['text_dim']};font-weight:400;
                     margin-left:10px;letter-spacing:.1em;">
          LATEST ANNUAL: {annual['period_of_report']}
          &nbsp;|&nbsp; SCRAPED FROM EDGAR XBRL
        </span>
      </div>
    </div>
    <div style="font-family:Roboto Mono,monospace;font-size:8px;color:{OB['text_dim']};
                letter-spacing:.1em;text-align:right;">
      {len(filings)} FILINGS IN DB
    </div>
  </div>
  <div style="display:flex;flex-wrap:wrap;margin-bottom:12px;">{pills_html}</div>
  <div style="overflow-x:auto;">
    <table style="border-collapse:collapse;width:100%;background:{OB['bg_panel']};">
      <thead><tr style="background:{OB['bg_surface']};">{header_html}</tr></thead>
      <tbody>{rows_html}</tbody>
    </table>
  </div>
</div>"""), unsafe_allow_html=True)


# ── SEC Filings registry ──────────────────────────────────────────────────────
def render_sec_filings() -> None:
    render_gme_financials()
    st.markdown(section_label("SEC EDGAR — ENTITY FILING REGISTRY"), unsafe_allow_html=True)
    st.markdown(_html(f"""
<div style="font-family:Roboto Mono,monospace;font-size:9px;color:{OB['text_dim']};
            letter-spacing:.1em;margin-bottom:14px;">
  EDGAR DATABASE ACCESS &nbsp;|&nbsp; REAL-TIME FILING MONITOR &nbsp;|&nbsp;
  LINKS OPEN SEC.GOV DIRECTLY
</div>"""), unsafe_allow_html=True)

    for ent in SEC_ENTITIES:
        cc = OB["accent"]
        cors_e = corners(cc)
        links_html = ""
        for label, url in ent["links"]:
            links_html += (
                f'<a href="{url}" target="_blank" style="'
                f'display:inline-block;margin-right:8px;margin-bottom:4px;'
                f'background:{OB["bg_surface"]};color:{OB["accent_hi"]};'
                f'border:1px solid {OB["border_hi"]};'
                f'padding:3px 10px;font-family:Roboto Mono,monospace;font-size:9.5px;'
                f'font-weight:700;letter-spacing:.08em;text-decoration:none;'
                f'transition:all .15s;"'
                f'onmouseover="this.style.background=\'{OB["border"]}\';this.style.borderColor=\'{OB["accent"]}\';"'
                f'onmouseout="this.style.background=\'{OB["bg_surface"]}\';this.style.borderColor=\'{OB["border_hi"]}\';"> '
                f'↗ {label}</a>'
            )
        st.markdown(_html(f"""
<div style="position:relative;background:{OB['bg_panel']};border:1px solid {OB['border']};
            border-left:3px solid {OB['accent']};padding:12px 16px;margin-bottom:10px;">
  {cors_e}
  <div style="display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:8px;">
    <div>
      <div style="font-family:Roboto Mono,monospace;font-size:8px;color:{OB['text_dim']};
                  letter-spacing:.18em;margin-bottom:3px;">{ent['callsign']}</div>
      <div style="font-family:Roboto Mono,monospace;font-size:14px;font-weight:700;
                  color:{OB['text']};letter-spacing:.04em;">{ent['name']}</div>
      <div style="font-family:Roboto Mono,monospace;font-size:9px;color:{OB['amber']};
                  letter-spacing:.1em;margin-top:2px;">{ent['role']}</div>
    </div>
    <div style="font-family:Roboto Mono,monospace;font-size:18px;font-weight:700;
                color:{OB['text_dim']};letter-spacing:.04em;">{ent['ticker']}</div>
  </div>
  <div style="font-family:Roboto Mono,monospace;font-size:9.5px;color:{OB['text_dim']};
              margin-bottom:10px;line-height:1.5;">{ent['note']}</div>
  <div>{links_html}</div>
</div>"""), unsafe_allow_html=True)

    # EDGAR live full-text search
    st.markdown(section_label("EDGAR FULL-TEXT SEARCH"), unsafe_allow_html=True)
    col_q, col_btn = st.columns([5, 1])
    with col_q:
        query = st.text_input(
            "EDGAR SEARCH", placeholder="e.g. 'going concern' or company name",
            label_visibility="collapsed", key="edgar_query",
        )
    with col_btn:
        search_clicked = st.button("↗ EDGAR", key="edgar_search_btn")
    if search_clicked and query.strip():
        safe_q = query.strip().replace(" ", "+")
        edgar_url = f"https://efts.sec.gov/LATEST/search-index?q=%22{safe_q}%22"
        st.markdown(
            f'<a href="{edgar_url}" target="_blank" style="font-family:Roboto Mono,monospace;'
            f'font-size:10px;color:{OB["phosphor"]};">↗ Open EDGAR: {query.strip()}</a>',
            unsafe_allow_html=True,
        )
    # Quick-launch stress term buttons
    stress_terms = [
        ("going concern", "going+concern"),
        ("covenant breach", "covenant+breach"),
        ("liquidity risk", "liquidity+risk"),
        ("bank run", "bank+run"),
        ("margin call", "margin+call"),
        ("short squeeze", "short+squeeze"),
    ]
    quick_links_html = "".join(
        f'<a href="https://efts.sec.gov/LATEST/search-index?q=%22{q}%22" target="_blank" '
        f'style="background:{OB["bg_surface"]};color:{OB["amber"]};border:1px solid {OB["border_hi"]};'
        f'padding:3px 10px;font-family:Roboto Mono,monospace;font-size:9.5px;font-weight:700;'
        f'letter-spacing:.06em;text-decoration:none;white-space:nowrap;">↗ {label}</a>'
        for label, q in stress_terms
    )
    st.markdown(_html(f"""
<div style="background:{OB['bg_panel']};border:1px solid {OB['border']};padding:10px 16px;margin-top:4px;">
  <div style="font-family:Roboto Mono,monospace;font-size:9px;color:{OB['text_dim']};
              letter-spacing:.12em;margin-bottom:8px;">STRESS TERM QUICK LAUNCH</div>
  <div style="display:flex;flex-wrap:wrap;gap:6px;">{quick_links_html}</div>
</div>"""), unsafe_allow_html=True)

    # Known entity quick-links
    st.markdown(_html(f"""
<div style="background:{OB['bg_panel']};border:1px solid {OB['border']};padding:10px 16px;margin-top:4px;">
  <div style="font-family:Roboto Mono,monospace;font-size:9px;color:{OB['text_dim']};
              letter-spacing:.12em;margin-bottom:8px;">ENTITY QUICK LINKS — EFTS.SEC.GOV</div>
  <div style="display:flex;flex-wrap:wrap;gap:6px;">
    {"".join(
        f'<a href="https://efts.sec.gov/LATEST/search-index?q=%22{q}%22" target="_blank" '
        f'style="background:{OB["bg_surface"]};color:{OB["phosphor"]};border:1px solid {OB["border_hi"]};'
        f'padding:3px 10px;font-family:Roboto Mono,monospace;font-size:9.5px;font-weight:700;'
        f'letter-spacing:.06em;text-decoration:none;">↗ {label}</a>'
        for label, q in [
            ("GameStop", "GameStop"),
            ("Ryan Cohen", "Ryan+Cohen"),
            ("Keith Gill", "Keith+Gill"),
            ("Scion/Burry", "Scion+Asset+Management"),
            ("Icahn", "Icahn"),
            ("Citadel", "Citadel+Advisors"),
            ("Pershing Sq.", "Pershing+Square"),
            ("Berkshire", "Berkshire+Hathaway"),
        ]
    )}
  </div>
</div>"""), unsafe_allow_html=True)


# ── Full table ────────────────────────────────────────────────────────────────
def render_table(latest_df) -> None:
    date_str = str(latest_df["Date"].iloc[0]) if not latest_df.empty else "—"
    st.markdown(section_label(f"ALL METRICS — {date_str}"), unsafe_allow_html=True)
    sorted_df = latest_df.sort_values("Signal", key=lambda x: x.map(lambda s: -SIG_RANK.get(s, 0)))
    rows = ""
    for _, row in sorted_df.iterrows():
        sig = row["Signal"]
        bgc = f"{SIG_BG.get(sig, OB['na_bg'])}55"
        rows += (
            f'<tr style="background:{bgc};border-bottom:1px solid {OB["border"]}22;">'
            f'<td style="padding:5px 10px;font-family:Roboto Mono,monospace;font-size:10px;'
            f'color:{OB["text"]};white-space:nowrap;">{row["Metric"]}</td>'
            f'<td style="padding:5px 8px;text-align:center;">{badge(sig, small=False)}</td>'
            f'<td style="padding:5px 10px;font-family:Roboto Mono,monospace;font-size:10px;'
            f'color:{OB["text_label"]};max-width:520px;overflow:hidden;white-space:nowrap;'
            f'text-overflow:ellipsis;" title="{row["Details"]}">{row["Details"]}</td>'
            f'</tr>'
        )
    th = (f'style="padding:5px 10px;font-family:Roboto Mono,monospace;font-size:8px;'
          f'color:{OB["text_dim"]};letter-spacing:.16em;text-align:left;'
          f'background:{OB["bg_surface"]};border-bottom:1px solid {OB["border"]};"')
    st.markdown(_html(f"""
<div style="background:{OB['bg_panel']};border:1px solid {OB['border']};
            overflow:auto;max-height:460px;">
  <table style="width:100%;border-collapse:collapse;">
    <thead><tr>
      <th {th}>METRIC</th><th {th} style="text-align:center;">SIG</th><th {th}>DETAILS</th>
    </tr></thead>
    <tbody>{rows}</tbody>
  </table>
</div>"""), unsafe_allow_html=True)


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
                    h = _yf.Ticker("GME").history(start="2024-01-01", auto_adjust=False)
                    h["ret"] = h["Close"].pct_change() * 100
                    for d in rc_dates:
                        match = h[h.index.date == d]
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
            delta = effr.diff().dropna()
            big_cuts = delta[delta <= -0.40]
            triggered = len(big_cuts) > 0
            evidence  = (f"EFFR dropped ≥40bps on: {', '.join(str(d.date()) for d in big_cuts.index[:3])}"
                         if triggered else "No EFFR emergency cut detected since 2024")
            _set("fed_emergency_cut", triggered, evidence, "FRED EFFR")
        except Exception as e:
            _set("fed_emergency_cut", False, f"FRED error: {e}", "FRED EFFR")

    def _chk_short_squeeze():
        try:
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


# ── Gameshire War Room ────────────────────────────────────────────────────────
@st.cache_data(ttl=1800, show_spinner=False)
def _cached_run_warroom():
    if not _GWR_AVAILABLE:
        return None
    return _gwr.run_warroom()


@st.cache_data(ttl=300, show_spinner=False)   # re-check every 5 min
def _cached_dfv_alert():
    if not _GWR_AVAILABLE:
        return []
    return _gwr.get_dfv_new_posts(hours=48)


def render_dfv_alert() -> None:
    """
    Show a persistent top-of-page alert banner when @TheRoaringKitty has
    posted within the last 48 hours. Also fires a st.toast on each page load.
    """
    posts = _cached_dfv_alert()
    if not posts:
        return

    n      = len(posts)
    latest = posts[0]
    text   = latest["text"][:160] + ("…" if len(latest["text"]) > 160 else "")
    vader  = latest.get("vader")
    sentiment = (
        f'<span style="color:{OB["green"]};">BULLISH {vader:+.2f}</span>'   if vader is not None and vader >  0.2 else
        f'<span style="color:{OB["red"]};">BEARISH {vader:+.2f}</span>'    if vader is not None and vader < -0.2 else
        f'<span style="color:{OB["text_dim"]};">NEUTRAL</span>'
    )

    st.markdown(_html(f"""
<div class="dfv-alert">
  <div style="display:flex;align-items:center;gap:12px;margin-bottom:6px;">
    <span style="font-size:18px;">🎮</span>
    <span style="font-size:13px;font-weight:700;color:#c084fc;letter-spacing:.15em;">
      ROARINGKITTY ALERT
    </span>
    <span style="font-size:10px;color:{OB['text_dim']};letter-spacing:.1em;">
      {n} POST{'S' if n > 1 else ''} IN LAST 48H
    </span>
    <span style="font-size:10px;letter-spacing:.08em;">{sentiment}</span>
  </div>
  <div style="font-size:11px;color:{OB['text']};letter-spacing:.04em;
              border-left:3px solid #9333ea;padding-left:10px;
              white-space:pre-wrap;word-break:break-word;">
    {text if text.strip() else '[media / image post — no text]'}
  </div>
  <div style="font-size:9px;color:{OB['text_dim']};margin-top:6px;letter-spacing:.08em;">
    POSTED: {latest['posted_at']}
  </div>
</div>"""), unsafe_allow_html=True)

    # Toast fires once per page load — grabs attention immediately
    st.toast(
        f"🎮 RoaringKitty posted {n}x in 48h — check War Room",
        icon="🚨",
    )


def _wr_signal_row(metric: str, sig) -> str:
    """Render one signal row in the war room panels."""
    lvl    = getattr(sig, "level",  "N/A")
    detail = getattr(sig, "detail", "")
    col    = SIG_COLOR.get(lvl, OB["na"])
    bg     = SIG_BG.get(lvl,   OB["na_bg"])
    badge  = (f'<span style="background:{bg};color:{col};'
              f'font-size:9px;padding:1px 5px;border-radius:2px;'
              f'letter-spacing:.1em;font-weight:700;">{lvl}</span>')
    return (
        f'<div style="display:flex;align-items:baseline;gap:8px;'
        f'padding:3px 0;border-bottom:1px solid {OB["border"]};">'
        f'  <span style="font-size:10px;color:{OB["text_label"]};'
        f'  min-width:200px;letter-spacing:.05em;">{metric}</span>'
        f'  {badge}'
        f'  <span style="font-size:10px;color:{OB["text_dim"]};'
        f'  letter-spacing:.04em;">{detail}</span>'
        f'</div>'
    )


def _wr_category_panel(title: str, score: int, signals: dict) -> None:
    """Render one War Room category: score bar + signal rows."""
    score_color = OB["green"] if score < 25 else (OB["amber"] if score < 50 else OB["red"])
    st.markdown(_html(f"""
<div style="background:{OB['bg_panel']};border:1px solid {OB['border']};
            border-radius:4px;padding:12px 16px;margin-bottom:10px;">
  <div style="display:flex;justify-content:space-between;align-items:center;
              margin-bottom:8px;">
    <span style="font-family:Roboto Mono,monospace;font-size:11px;font-weight:700;
                 color:{OB['accent_hi']};letter-spacing:.15em;">{title}</span>
    <span style="font-family:Roboto Mono,monospace;font-size:18px;font-weight:700;
                 color:{score_color};">{score}<span style="font-size:10px;
                 color:{OB['text_dim']};">/100</span></span>
  </div>
  <div style="background:{OB['border']};border-radius:2px;height:4px;
              margin-bottom:10px;">
    <div style="background:{score_color};width:{score}%;height:4px;
                border-radius:2px;"></div>
  </div>
  {''.join(_wr_signal_row(m, s) for m, s in signals.items())}
</div>"""), unsafe_allow_html=True)


def _render_bingo_subtab() -> None:
    st.info("Bingo card data unavailable — War Room fetch failed or module missing.")


def render_gameshire_warroom() -> None:
    """
    Full Gameshire / GME War Room tab with 8 sub-tabs:
    M&A · Plumbing · Options · Technical · Social · Macro · Perfect Storm · Bingo
    """
    st.markdown(_html(f"""
<div style="font-family:Roboto Mono,monospace;color:{OB['accent_hi']};
            font-size:20px;font-weight:700;letter-spacing:3px;
            padding-bottom:8px;">
  GAMESHIRE WAR ROOM
</div>
<div style="font-family:Roboto Mono,monospace;color:{OB['text_dim']};
            font-size:9px;letter-spacing:.15em;margin-bottom:12px;">
  GAMESTOP THESIS MONITORING — MULTI-SIGNAL COMPOSITE ENGINE
</div>"""), unsafe_allow_html=True)

    if not _GWR_AVAILABLE:
        if not _GME_WARROOM_ENABLED:
            st.info("Gameshire War Room is disabled. Set `ENABLE_GME_WARROOM=1` in `.env` to enable.")
        else:
            st.warning("gme_warroom module not available — check import error above.")
        _render_bingo_subtab()
        return

    col_refresh, col_spacer = st.columns([1, 8])
    with col_refresh:
        if st.button("↺ Refresh", key="wr_refresh", help="Clear cache and re-fetch all War Room data"):
            _cached_run_warroom.clear()
            st.rerun()

    with st.spinner("Fetching War Room data…"):
        wr = _cached_run_warroom()

    if wr is None:
        st.error("War Room data fetch failed.")
        _render_bingo_subtab()
        return

    storm = wr["storm"]
    as_of = wr.get("as_of", "")

    # Perfect Storm banner at top
    s_color = storm["color"]
    s_idx   = storm["index"]
    s_zone  = storm["zone"]
    st.markdown(_html(f"""
<div style="background:{OB['bg_panel']};border:2px solid {s_color};
            border-radius:6px;padding:14px 20px;margin-bottom:14px;
            display:flex;align-items:center;gap:24px;">
  <div>
    <div style="font-family:Roboto Mono,monospace;font-size:9px;
                color:{OB['text_dim']};letter-spacing:.15em;margin-bottom:2px;">
      PERFECT STORM INDEX
    </div>
    <div style="font-family:Roboto Mono,monospace;font-size:42px;
                font-weight:700;color:{s_color};line-height:1;">{s_idx}</div>
    <div style="font-family:Roboto Mono,monospace;font-size:13px;
                font-weight:700;color:{s_color};letter-spacing:.2em;">{s_zone}</div>
  </div>
  <div style="flex:1;">
    {''.join(
        f'<div style="display:flex;align-items:center;gap:8px;margin-bottom:4px;">'
        f'  <span style="font-family:Roboto Mono,monospace;font-size:9px;'
        f'  color:{OB["text_dim"]};width:130px;letter-spacing:.08em;">{k}</span>'
        f'  <div style="flex:1;background:{OB["border"]};height:6px;border-radius:2px;">'
        f'    <div style="background:{OB["amber"] if v >= 25 else OB["green"]};'
        f'    width:{v}%;height:6px;border-radius:2px;"></div></div>'
        f'  <span style="font-family:Roboto Mono,monospace;font-size:9px;'
        f'  color:{OB["text_label"]};width:30px;">{v}</span>'
        f'</div>'
        for k, v in storm["component_scores"].items()
    )}
  </div>
  <div style="font-family:Roboto Mono,monospace;font-size:9px;
              color:{OB['text_dim']};letter-spacing:.08em;align-self:flex-end;">
    AS OF {as_of}
  </div>
</div>"""), unsafe_allow_html=True)

    # Sub-tabs
    wt1, wt2, wt3, wt4, wt5, wt6, wt7 = st.tabs([
        "  M&A / NAV  ",
        "  PLUMBING  ",
        "  OPTIONS  ",
        "  TECHNICAL  ",
        "  SOCIAL  ",
        "  MACRO  ",
        "  BINGO  ",
    ])

    with wt1:
        _wr_category_panel("M&A / NAV TRACKER",
                           wr["ma"]["score"], wr["ma"]["signals"])
        st.markdown(_html(f"""
<div style="font-family:Roboto Mono,monospace;font-size:9px;color:{OB['text_dim']};
            letter-spacing:.08em;margin-top:6px;">
  SC 13D = activist accumulation signal. NAV = (cash + BTC treasury) / shares.
  eBay cross-filing watch — potential M&amp;A proxy.
</div>"""), unsafe_allow_html=True)

    with wt2:
        _wr_category_panel("MARKET PLUMBING",
                           wr["plumbing"]["score"], wr["plumbing"]["signals"])
        ftd_hist = wr["plumbing"].get("ftd_hist")
        if ftd_hist is not None and not ftd_hist.empty and "quantity" in ftd_hist.columns:
            st.markdown(section_label("GME FTD 90-DAY HISTORY"), unsafe_allow_html=True)
            fig = go.Figure(go.Bar(
                x=ftd_hist["settle_date"],
                y=ftd_hist["quantity"],
                marker_color=OB["accent"],
                name="FTD qty",
            ))
            fig.update_layout(
                height=160, margin=dict(l=0, r=0, t=0, b=0),
                paper_bgcolor=OB["bg_panel"], plot_bgcolor=OB["bg_panel"],
                font=dict(family="Roboto Mono", size=9, color=OB["text_dim"]),
                xaxis=dict(gridcolor=OB["border"], showgrid=False),
                yaxis=dict(gridcolor=OB["border"]),
            )
            st.plotly_chart(fig, use_container_width=True)

    with wt3:
        _wr_category_panel("OPTIONS PRESSURE",
                           wr["options"]["score"], wr["options"]["signals"])
        chains = wr["options"].get("chains", [])
        spot   = wr["options"].get("spot")
        if chains and spot:
            exp_str, _, calls, puts = chains[0]
            st.markdown(section_label(f"OPTIONS OI — NEAREST EXPIRY ({exp_str})"),
                        unsafe_allow_html=True)
            call_oi = calls[["strike", "openInterest"]].copy().rename(
                columns={"openInterest": "Call OI"})
            put_oi  = puts[["strike",  "openInterest"]].copy().rename(
                columns={"openInterest": "Put OI"})
            merged  = call_oi.merge(put_oi, on="strike", how="outer").fillna(0)
            merged  = merged[(merged["strike"] > spot * 0.7) &
                             (merged["strike"] < spot * 1.5)]
            if not merged.empty:
                fig = go.Figure()
                fig.add_trace(go.Bar(x=merged["strike"], y=merged["Call OI"],
                                     name="Calls", marker_color=OB["green"]))
                fig.add_trace(go.Bar(x=merged["strike"], y=-merged["Put OI"],
                                     name="Puts",  marker_color=OB["red"]))
                fig.add_vline(x=spot, line_dash="dot",
                              line_color=OB["accent_hi"], line_width=1)
                fig.update_layout(
                    height=200, barmode="overlay",
                    margin=dict(l=0, r=0, t=0, b=0),
                    paper_bgcolor=OB["bg_panel"], plot_bgcolor=OB["bg_panel"],
                    font=dict(family="Roboto Mono", size=9, color=OB["text_dim"]),
                    legend=dict(bgcolor="rgba(0,0,0,0)", font=dict(size=9)),
                    xaxis=dict(gridcolor=OB["border"]),
                    yaxis=dict(gridcolor=OB["border"]),
                )
                st.plotly_chart(fig, use_container_width=True)

    with wt4:
        _wr_category_panel("TECHNICAL STRUCTURE",
                           wr["technical"]["score"], wr["technical"]["signals"])
        df_tech = wr["technical"].get("df")
        if df_tech is not None and not df_tech.empty:
            st.markdown(section_label("GME PRICE — 6 MONTHS"), unsafe_allow_html=True)
            close = df_tech["Close"].astype(float)
            ma20  = close.rolling(20).mean()
            ma50  = close.rolling(50).mean()
            fig   = go.Figure()
            fig.add_trace(go.Scatter(x=df_tech.index, y=close,
                                     name="Price", line=dict(color=OB["text"], width=1.5)))
            fig.add_trace(go.Scatter(x=df_tech.index, y=ma20,
                                     name="20MA",  line=dict(color=OB["amber"],  width=1, dash="dot")))
            fig.add_trace(go.Scatter(x=df_tech.index, y=ma50,
                                     name="50MA",  line=dict(color=OB["accent"], width=1, dash="dot")))
            fig.update_layout(
                height=200, margin=dict(l=0, r=0, t=0, b=0),
                paper_bgcolor=OB["bg_panel"], plot_bgcolor=OB["bg_panel"],
                font=dict(family="Roboto Mono", size=9, color=OB["text_dim"]),
                legend=dict(bgcolor="rgba(0,0,0,0)", font=dict(size=9)),
                xaxis=dict(gridcolor=OB["border"], showgrid=False),
                yaxis=dict(gridcolor=OB["border"]),
            )
            st.plotly_chart(fig, use_container_width=True)

    with wt5:
        _wr_category_panel("SOCIAL SENTIMENT",
                           wr["social"]["score"], wr["social"]["signals"])
        hist = _gwr.db_load_history("social", "Superstonk subscribers", days=30)
        if not hist.empty and "value_num" in hist.columns:
            st.markdown(section_label("SUPERSTONK SUBSCRIBERS — 30D"), unsafe_allow_html=True)
            fig = go.Figure(go.Scatter(
                x=hist["snap_date"], y=hist["value_num"],
                fill="tozeroy", line=dict(color=OB["accent"], width=1.5),
            ))
            fig.update_layout(
                height=120, margin=dict(l=0, r=0, t=0, b=0),
                paper_bgcolor=OB["bg_panel"], plot_bgcolor=OB["bg_panel"],
                font=dict(family="Roboto Mono", size=9, color=OB["text_dim"]),
                xaxis=dict(gridcolor=OB["border"], showgrid=False),
                yaxis=dict(gridcolor=OB["border"]),
            )
            st.plotly_chart(fig, use_container_width=True)

    with wt6:
        _wr_category_panel("MACRO OVERLAY",
                           wr["macro"]["score"], wr["macro"]["signals"])
        st.markdown(_html(f"""
<div style="font-family:Roboto Mono,monospace;font-size:9px;color:{OB['text_dim']};
            letter-spacing:.08em;margin-top:6px;">
  Macro signals sourced from observations table (market_dashboard.py run).
  Run the data fetcher to refresh: <code>python market_dashboard.py</code>
</div>"""), unsafe_allow_html=True)

    with wt7:
        render_gameshire_bingo()


# ── Gameshire Bingo (standalone function — also called from warroom sub-tab) ─
_BINGO_CAT_COLOR = {
    "capital":        OB["accent"],
    "catalyst":       OB["green"],
    "macro":          OB["amber"],
    "meme":           "#c084fc",
    "transformation": "#f97316",
}
_BINGO_CAT_LABEL = {
    "capital":        "CAPITAL",
    "catalyst":       "CATALYST",
    "macro":          "MACRO",
    "meme":           "MEME",
    "transformation": "TRANSFORM",
}


def _bingo_render_catalyst_feed(
    triggered_squares: list,
    auto: dict,
    triggers_hist: dict,
) -> None:
    n_auto   = sum(1 for sq in triggered_squares if auto.get(sq[0], {}).get("triggered"))
    n_manual = len(triggered_squares) - n_auto
    if triggered_squares:
        st.markdown(
            f'<div style="font-family:Roboto Mono,monospace;color:{OB["accent"]};'
            f'font-size:11px;letter-spacing:2px;margin-bottom:8px;">'
            f'CATALYST TRACKER — {len(triggered_squares)} EVENT(S) CONFIRMED'
            f'<span style="color:{OB["text_dim"]};font-size:9px;margin-left:12px;">'
            f'{n_auto} auto-detected · {n_manual} manual</span></div>',
            unsafe_allow_html=True,
        )
        for sq_id, label, cat, note, auto_trackable in triggered_squares:
            is_auto    = auto.get(sq_id, {}).get("triggered", False)
            evidence   = auto[sq_id]["evidence"] if is_auto else "Manually confirmed"
            src        = auto[sq_id]["source"]   if is_auto else "manual"
            first_seen = triggers_hist.get(sq_id, {}).get("first_seen", "—")
            cat_color  = _BINGO_CAT_COLOR.get(cat, OB["text"])
            if is_auto:
                badge_html = (
                    f'<span style="background:{OB["green"]}22;color:{OB["green"]};'
                    f'border:1px solid {OB["green"]}55;font-size:8px;padding:1px 5px;'
                    f'border-radius:2px;letter-spacing:1px;margin-left:6px;">AUTO</span>'
                )
            else:
                badge_html = (
                    f'<span style="background:{OB["amber"]}22;color:{OB["amber"]};'
                    f'border:1px solid {OB["amber"]}55;font-size:8px;padding:1px 5px;'
                    f'border-radius:2px;letter-spacing:1px;margin-left:6px;">MANUAL</span>'
                )
            label_flat = label.replace("\n", " ")
            st.markdown(f"""
<div style="background:{OB['bg_surface']};border-left:3px solid {cat_color};
            padding:8px 12px;margin-bottom:6px;font-family:'Roboto Mono',monospace;
            border-radius:0 4px 4px 0;">
  <div style="display:flex;align-items:center;gap:4px;flex-wrap:wrap;">
    <span style="color:{OB['green']};font-weight:700;">✓</span>
    <span style="color:{OB['text']};font-size:11px;font-weight:600;">{label_flat}</span>
    {badge_html}
    <span style="color:{OB['text_dim']};font-size:9px;margin-left:auto;">first seen: {first_seen}</span>
  </div>
  <div style="color:{OB['text_dim']};font-size:10px;margin-top:4px;">{evidence}</div>
  <div style="color:{OB['text_dim']}88;font-size:9px;margin-top:2px;">src: {src}</div>
</div>""", unsafe_allow_html=True)
    else:
        st.markdown(f"""
<div style="background:{OB['bg_surface']};border:1px solid {OB['border']};
            padding:16px;font-family:'Roboto Mono',monospace;color:{OB['text_dim']};
            font-size:11px;text-align:center;margin-bottom:16px;">
  NO CATALYSTS CONFIRMED YET — AUTO-CHECKS RAN. WAITING FOR FIRST TRIGGER.
</div>""", unsafe_allow_html=True)


def _bingo_render_grid(
    auto: dict,
    checked: set,
    triggers_hist: dict,
    today_str: str,
) -> None:
    legend_html = (
        f'<div style="display:flex;gap:12px;flex-wrap:wrap;margin-bottom:14px;'
        f'font-family:Roboto Mono,monospace;font-size:10px;align-items:center;">'
    )
    for cat, color in _BINGO_CAT_COLOR.items():
        legend_html += (
            f'<span style="color:{color};border:1px solid {color};padding:2px 8px;'
            f'border-radius:3px;opacity:0.85;">{_BINGO_CAT_LABEL[cat]}</span>'
        )
    legend_html += (
        f'<span style="color:{OB["green"]};border:1px solid {OB["green"]}55;'
        f'padding:2px 8px;border-radius:3px;font-size:9px;">AUTO ✓</span>'
        f'<span style="color:{OB["amber"]};border:1px solid {OB["amber"]}55;'
        f'padding:2px 8px;border-radius:3px;font-size:9px;">MANUAL ✓</span>'
        f'</div>'
    )
    st.markdown(legend_html, unsafe_allow_html=True)

    for row_idx, row in enumerate(BINGO_GRID):
        cols = st.columns(5, gap="small")
        for col_idx, (sq_id, label, cat, note, auto_trackable) in enumerate(row):
            is_auto_triggered = auto.get(sq_id, {}).get("triggered", False)
            is_free           = sq_id == "FREE"
            is_manual_checked = sq_id in checked and not is_auto_triggered and not is_free
            cat_color         = _BINGO_CAT_COLOR.get(cat, OB["text"])

            if is_free:
                bg           = "rgba(192,132,252,0.15)"
                border       = "#c084fc"
                text_c       = "#c084fc"
                status_badge = f'<span style="font-size:8px;color:#c084fc;">✓ FREE</span>'
            elif is_auto_triggered:
                bg           = "rgba(0,201,125,0.12)"
                border       = OB["green"]
                text_c       = OB["green"]
                status_badge = (
                    f'<span style="background:{OB["green"]}22;color:{OB["green"]};'
                    f'border:1px solid {OB["green"]}55;font-size:8px;padding:1px 4px;'
                    f'border-radius:2px;">AUTO ✓</span>'
                )
            elif is_manual_checked:
                bg           = f"{OB['amber']}18"
                border       = OB["amber"]
                text_c       = OB["amber"]
                status_badge = (
                    f'<span style="background:{OB["amber"]}22;color:{OB["amber"]};'
                    f'border:1px solid {OB["amber"]}55;font-size:8px;padding:1px 4px;'
                    f'border-radius:2px;">MANUAL ✓</span>'
                )
            else:
                bg           = OB["bg_surface"]
                border       = OB["border"]
                text_c       = OB["text"]
                status_badge = ""

            with cols[col_idx]:
                label_html = label.replace("\n", "<br>")
                st.markdown(f"""
<div style="background:{bg};border:1px solid {border};border-radius:5px;
            padding:10px 8px 8px;min-height:90px;font-family:'Roboto Mono',monospace;">
  <div style="display:flex;justify-content:space-between;align-items:flex-start;
              margin-bottom:4px;">
    <div style="color:{cat_color};font-size:8px;letter-spacing:1px;opacity:0.8;">
      {_BINGO_CAT_LABEL.get(cat, '')}
    </div>
    <div>{status_badge}</div>
  </div>
  <div style="color:{text_c};font-size:10px;line-height:1.4;font-weight:600;">
    {label_html}
  </div>
</div>""", unsafe_allow_html=True)

                if is_free:
                    st.caption("auto-confirmed")
                elif not auto_trackable:
                    is_checked_now = sq_id in checked
                    btn_label = "✓ MARKED" if is_checked_now else "MARK"
                    btn_key   = f"bingo_{sq_id}_{row_idx}_{col_idx}"
                    if st.button(btn_label, key=btn_key, use_container_width=True):
                        if is_checked_now:
                            checked.discard(sq_id)
                        else:
                            checked.add(sq_id)
                            if sq_id not in triggers_hist:
                                triggers_hist[sq_id] = {
                                    "first_seen": today_str,
                                    "evidence":   "Manually confirmed",
                                    "source":     "manual",
                                }
                                _save_bingo_triggers(triggers_hist)
                        st.session_state["bingo_checked"] = checked
                        st.rerun()
                elif is_auto_triggered:
                    ev = auto[sq_id]["evidence"]
                    st.caption((ev[:58] + "…") if len(ev) > 58 else ev)
                else:
                    st.caption("auto: pending")


def _bingo_render_score_bar(checked: set) -> None:
    total_squares = 24
    n_checked = len(checked) - (1 if "FREE" in checked else 0)
    pct       = int(n_checked / total_squares * 100)
    bar_color = OB["green"] if pct >= 50 else OB["amber"] if pct >= 25 else OB["text_dim"]
    st.markdown(f"""
<div style="margin-top:20px;font-family:'Roboto Mono',monospace;">
  <div style="color:{OB['text_dim']};font-size:10px;letter-spacing:2px;margin-bottom:6px;">
    THESIS CONFIRMATION: {n_checked}/{total_squares} events ({pct}%)
    {'  ★ GAMESHIRE CONFIRMED ★' if pct >= 50 else '  — THESIS IN PROGRESS' if pct >= 25 else '  — WAITING FOR CATALYST'}
  </div>
  <div style="background:{OB['border']};border-radius:2px;height:6px;width:100%;">
    <div style="background:{bar_color};height:6px;width:{pct}%;border-radius:2px;
                transition:width 0.3s;"></div>
  </div>
  <div style="color:{OB['text_dim']};font-size:9px;margin-top:6px;">
    last auto-check: {datetime.today().strftime('%Y-%m-%d %H:%M')}
    · cache TTL 1h · manual marks persist across sessions
  </div>
</div>""", unsafe_allow_html=True)


def render_gameshire_bingo() -> None:
    """Gameshire Hathaway bingo board with auto-check catalyst tracker."""
    with st.spinner("Running auto-checks…"):
        auto = _run_bingo_auto_checks()

    triggers_hist = _load_bingo_triggers()
    today_str = datetime.today().strftime("%Y-%m-%d")
    hist_changed = False
    for sq_id, res in auto.items():
        if res["triggered"] and sq_id not in triggers_hist:
            triggers_hist[sq_id] = {
                "first_seen": today_str,
                "evidence":   res["evidence"],
                "source":     res["source"],
            }
            hist_changed = True
    if hist_changed:
        _save_bingo_triggers(triggers_hist)

    if "bingo_checked" not in st.session_state:
        st.session_state["bingo_checked"] = {"FREE"}
    checked: set = st.session_state["bingo_checked"]
    for sq_id, res in auto.items():
        if res["triggered"]:
            checked.add(sq_id)
    checked.add("FREE")
    st.session_state["bingo_checked"] = checked

    ids = [[sq[0] for sq in row] for row in BINGO_GRID]
    all_lines = (
        [ids[r] for r in range(5)] +
        [[ids[r][c] for r in range(5)] for c in range(5)] +
        [[ids[i][i] for i in range(5)]] +
        [[ids[i][4-i] for i in range(5)]]
    )
    bingo_lines = [ln for ln in all_lines if all(s in checked for s in ln)]
    bingo_count = len(bingo_lines)

    bingo_flash = (
        f'<div style="font-family:Roboto Mono,monospace;color:#c084fc;font-size:18px;'
        f'font-weight:700;margin-top:10px;letter-spacing:4px;">'
        f'🎯 B I N G O  ×{bingo_count}  —  THESIS CONFIRMED</div>'
    ) if bingo_count > 0 else ""

    st.markdown(f"""
<div style="background:{OB['bg_panel']};border:1px solid {OB['border_hi']};
            border-radius:6px;padding:20px 24px 12px;margin-bottom:16px;">
  <div style="font-family:'Roboto Mono',monospace;color:{OB['accent_hi']};
              font-size:22px;font-weight:700;letter-spacing:3px;">
    GAMESHIRE HATHAWAY BINGO
  </div>
  <div style="font-family:'Roboto Mono',monospace;color:{OB['text_dim']};
              font-size:11px;margin-top:4px;letter-spacing:1px;">
    RC TRANSFORMATION THESIS TRACKER  —  AUTO-CHECKS EVERY HOUR  —  MANUAL FLAGS FOR UNVERIFIABLE EVENTS
  </div>
  {bingo_flash}
</div>""", unsafe_allow_html=True)

    triggered_squares = [
        sq for row in BINGO_GRID for sq in row
        if sq[0] in checked and sq[0] != "FREE"
    ]
    _bingo_render_catalyst_feed(triggered_squares, auto, triggers_hist)
    _bingo_render_grid(auto, checked, triggers_hist, today_str)
    _bingo_render_score_bar(checked)


def _has_table(con: sqlite3.Connection, name: str) -> bool:
    row = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


def _osint_render_trends_section(cfg: dict, gt: dict) -> None:
    st.markdown(section_label("GOOGLE TRENDS — KEYWORD MONITOR"), unsafe_allow_html=True)
    col_en, col_ttl = st.columns([1, 1])
    with col_en:
        gt_enabled = st.toggle("Enable Google Trends", value=bool(gt.get("enabled", True)),
                               key="gt_master_toggle")
    with col_ttl:
        cache_h = st.number_input("Cache TTL (hours)", min_value=1, max_value=48,
                                  value=int(gt.get("cache_hours", 4)), step=1,
                                  key="gt_cache_ttl")

    st.markdown(_html(f"""
<div style="font-family:Roboto Mono,monospace;font-size:9px;color:{OB['text_dim']};
            letter-spacing:.12em;margin-bottom:6px;">
  TRACKED TERMS &nbsp;—&nbsp; z ≥ red_z = RED, z ≥ amber_z = AMBER
</div>"""), unsafe_allow_html=True)

    terms = gt.get("terms", [])
    delete_idx = None
    for i, t in enumerate(terms):
        c1, c2, c3, c4, c5 = st.columns([3, 1.1, 1.1, 0.7, 0.5])
        with c1:
            new_term = st.text_input("Term", value=t["term"], key=f"gt_term_{i}",
                                     label_visibility="collapsed")
        with c2:
            new_rz = st.number_input("RED z", value=float(t.get("red_z", 2.0)),
                                     min_value=0.5, max_value=5.0, step=0.1, format="%.1f",
                                     key=f"gt_rz_{i}", label_visibility="collapsed")
        with c3:
            new_az = st.number_input("AMBER z", value=float(t.get("amber_z", 1.5)),
                                     min_value=0.5, max_value=5.0, step=0.1, format="%.1f",
                                     key=f"gt_az_{i}", label_visibility="collapsed")
        with c4:
            new_en = st.toggle("ON", value=bool(t.get("enabled", True)), key=f"gt_en_{i}")
        with c5:
            if st.button("✕", key=f"gt_del_{i}", help="Remove this term"):
                delete_idx = i
        terms[i] = {"term": new_term, "red_z": new_rz, "amber_z": new_az, "enabled": new_en}

    if delete_idx is not None:
        terms.pop(delete_idx)
        gt["enabled"]        = gt_enabled
        gt["cache_hours"]    = cache_h
        gt["terms"]          = terms
        cfg["google_trends"] = gt
        _save_osint_cfg(cfg)
        st.rerun()

    st.markdown(_html(f'<div style="margin-top:6px;margin-bottom:2px;font-family:Roboto Mono,'
                      f'monospace;font-size:8px;color:{OB["text_dim"]};letter-spacing:.14em;">'
                      f'ADD TERM</div>'), unsafe_allow_html=True)
    na1, na2, na3, na4 = st.columns([3, 1.1, 1.1, 1.2])
    with na1:
        new_t = st.text_input("New term", placeholder="e.g. bank holiday", key="gt_new_term",
                              label_visibility="collapsed")
    with na2:
        new_t_rz = st.number_input("RED z", value=2.0, min_value=0.5, max_value=5.0,
                                   step=0.1, format="%.1f", key="gt_new_rz",
                                   label_visibility="collapsed")
    with na3:
        new_t_az = st.number_input("AMBER z", value=1.5, min_value=0.5, max_value=5.0,
                                   step=0.1, format="%.1f", key="gt_new_az",
                                   label_visibility="collapsed")
    with na4:
        if st.button("+ ADD TERM", key="gt_add_btn"):
            if new_t.strip():
                terms.append({"term": new_t.strip(), "red_z": new_t_rz,
                               "amber_z": new_t_az, "enabled": True})
                gt["enabled"]        = gt_enabled
                gt["cache_hours"]    = cache_h
                gt["terms"]          = terms
                cfg["google_trends"] = gt
                _save_osint_cfg(cfg)
                st.rerun()

    gt["enabled"]     = gt_enabled
    gt["cache_hours"] = cache_h
    gt["terms"]       = terms
    st.markdown(f'<div style="height:6px;"></div>', unsafe_allow_html=True)


def _osint_render_sources_section(src: dict) -> None:
    st.markdown(section_label("OSINT DATA SOURCES"), unsafe_allow_html=True)
    hdr_style = (f'style="font-family:Roboto Mono,monospace;font-size:8px;'
                 f'color:{OB["text_dim"]};letter-spacing:.14em;"')
    st.markdown(_html(f"""
<div style="display:grid;grid-template-columns:2fr 1fr 3fr;
            gap:0 8px;padding:4px 8px;background:{OB['bg_surface']};
            border:1px solid {OB['border']};margin-bottom:4px;">
  <span {hdr_style}>SOURCE</span>
  <span {hdr_style}>ENABLED</span>
  <span {hdr_style}>API KEY / NOTE</span>
</div>"""), unsafe_allow_html=True)

    for sid, sdata in src.items():
        lbl = sdata.get("label", sid)
        sc1, sc2, sc3 = st.columns([2, 1, 3])
        with sc1:
            st.markdown(
                f'<div style="font-family:Roboto Mono,monospace;font-size:10px;'
                f'color:{OB["text"]};padding-top:6px;">{lbl}</div>',
                unsafe_allow_html=True,
            )
        with sc2:
            src[sid]["enabled"] = st.toggle(
                "enabled", value=bool(sdata.get("enabled", True)),
                key=f"src_en_{sid}", label_visibility="collapsed",
            )
        with sc3:
            if sid == "cushing_eia":
                src[sid]["api_key"] = st.text_input(
                    "EIA API key", value=sdata.get("api_key", ""),
                    placeholder="free at eia.gov/opendata/register.php",
                    type="password", key=f"src_key_{sid}",
                    label_visibility="collapsed",
                )
            else:
                note = ("Free — stooq/Yahoo proxy" if sid == "bdry_bdi"
                        else "Free — Binance fapi" if sid == "btc_funding"
                        else "Free — EDGAR EFTS" if sid == "edgar_gc"
                        else "Free — FRED/Zillow" if sid == "zillow"
                        else "Free — Treasury DTS" if sid == "withholding"
                        else "API deprecated (returns N/A)" if sid == "cfpb"
                        else "Free")
                st.markdown(
                    f'<div style="font-family:Roboto Mono,monospace;font-size:9px;'
                    f'color:{OB["text_dim"]};padding-top:8px;">{note}</div>',
                    unsafe_allow_html=True,
                )
    st.markdown(f'<div style="height:10px;"></div>', unsafe_allow_html=True)


def _osint_render_collection_health() -> None:
    st.markdown(section_label("COLLECTION HEALTH — SOURCE RELIABILITY"), unsafe_allow_html=True)
    try:
        if not os.path.exists(_DB_PATH):
            st.info("No database found — run market_dashboard.py first to populate collection health.")
            return
        con_h = sqlite3.connect(_DB_PATH)
        con_h.row_factory = sqlite3.Row
        rel_rows = con_h.execute(
            "SELECT source, fetch_ok, fetch_fail, last_ok_at, last_fail_at "
            "FROM source_reliability ORDER BY fetch_fail DESC, source ASC LIMIT 60"
        ).fetchall()
        err_rows = con_h.execute(
            "SELECT source, error_msg, created_at FROM fetch_errors "
            "ORDER BY created_at DESC LIMIT 20"
        ).fetchall()
        nitter_rows = (con_h.execute(
            "SELECT instance, fail_count, last_ok_at FROM nitter_health ORDER BY fail_count ASC"
        ).fetchall() if _has_table(con_h, "nitter_health") else [])
        con_h.close()

        if rel_rows:
            rel_data = []
            for r in rel_rows:
                total  = (r["fetch_ok"] or 0) + (r["fetch_fail"] or 0)
                uptime = f"{100*(r['fetch_ok'] or 0)/total:.0f}%" if total > 0 else "—"
                last_ok = r["last_ok_at"][:16] if r["last_ok_at"] else "never"
                rel_data.append({"Source": r["source"], "OK": r["fetch_ok"] or 0,
                                  "FAIL": r["fetch_fail"] or 0, "Uptime": uptime, "Last OK": last_ok})
            st.dataframe(pd.DataFrame(rel_data), use_container_width=True, height=280)

        if nitter_rows:
            st.markdown(
                f'<div style="font-family:Roboto Mono,monospace;font-size:9px;'
                f'color:{OB["text_dim"]};letter-spacing:.12em;margin:8px 0 4px;">NITTER INSTANCE HEALTH</div>',
                unsafe_allow_html=True,
            )
            for nr in nitter_rows:
                fc    = nr["fail_count"] or 0
                color = OB["red"] if fc > 5 else OB["amber"] if fc > 2 else OB["green"]
                st.markdown(
                    f'<div style="font-family:Roboto Mono,monospace;font-size:9px;'
                    f'color:{color};padding:2px 0;">'
                    f'{nr["instance"]} &nbsp;— fails: {fc} &nbsp;| last ok: {nr["last_ok_at"] or "never"}</div>',
                    unsafe_allow_html=True,
                )

        if err_rows:
            st.markdown(
                f'<div style="font-family:Roboto Mono,monospace;font-size:9px;'
                f'color:{OB["text_dim"]};letter-spacing:.12em;margin:8px 0 4px;">RECENT ERRORS (LAST 20)</div>',
                unsafe_allow_html=True,
            )
            for er in err_rows:
                ts = (er["created_at"] or "")[:16]
                st.markdown(
                    f'<div style="font-family:Roboto Mono,monospace;font-size:8.5px;'
                    f'color:{OB["red"]};padding:1px 0;white-space:nowrap;overflow:hidden;'
                    f'text-overflow:ellipsis;">[{ts}] {er["source"]}: {er["error_msg"]}</div>',
                    unsafe_allow_html=True,
                )
    except Exception as _ce:
        st.warning(f"Collection health unavailable: {_ce}")


def render_osint_config() -> None:
    cfg = _load_osint_cfg()
    gt  = cfg.setdefault("google_trends", json.loads(json.dumps(_OSINT_CFG_DEFAULT["google_trends"])))
    src = cfg.setdefault("sources", json.loads(json.dumps(_OSINT_CFG_DEFAULT["sources"])))

    _osint_render_trends_section(cfg, gt)
    _osint_render_sources_section(src)

    cfg["google_trends"] = gt
    cfg["sources"]       = src

    st.markdown(section_label("ACTIONS"), unsafe_allow_html=True)
    act1, act2, act3 = st.columns([1, 1, 2])
    with act1:
        if st.button("💾  SAVE CONFIG", key="osint_save_btn", use_container_width=True):
            if _save_osint_cfg(cfg):
                st.success("Config saved to osint_config.json")
            else:
                st.error("Failed to write osint_config.json")
    with act2:
        if st.button("🗑  CLEAR GT CACHE", key="gt_clear_btn", use_container_width=True):
            try:
                if os.path.exists(_GT_CACHE_PATH):
                    os.remove(_GT_CACHE_PATH)
                st.success("Google Trends cache cleared")
            except Exception as e:
                st.error(f"Failed: {e}")
    with act3:
        st.markdown(
            f'<div style="font-family:Roboto Mono,monospace;font-size:9px;'
            f'color:{OB["text_dim"]};padding-top:8px;">'
            f'Config saved to <code>osint_config.json</code> — read by both the scanner '
            f'and dashboard on next run.</div>',
            unsafe_allow_html=True,
        )

    _osint_render_collection_health()

    eia_key = src.get("cushing_eia", {}).get("api_key", "").strip()
    if eia_key:
        st.markdown(_html(f"""
<div style="background:{OB['bg_panel']};border:1px solid {OB['border']};
            border-left:3px solid {OB['amber']};padding:10px 14px;margin-top:8px;">
  <div style="font-family:Roboto Mono,monospace;font-size:9px;color:{OB['amber']};
              letter-spacing:.12em;margin-bottom:4px;">EIA KEY SAVED IN JSON ONLY</div>
  <div style="font-family:Roboto Mono,monospace;font-size:9px;color:{OB['text_dim']};
              line-height:1.5;">
    The EIA key is stored in <code>osint_config.json</code>. The scanner also reads
    <code>EIA_API_KEY</code> from the .env file — set it there for full persistence
    across config resets.
  </div>
</div>"""), unsafe_allow_html=True)


# ── Consolidated hub renderers ────────────────────────────────────────────────
def _render_analytics_hub(all_df, latest_df) -> None:
    _sv_err = f'<div style="font-family:Roboto Mono,monospace;font-size:11px;color:{OB["text_dim"]};padding:24px;">signal_views module not available</div>'

    tabs = st.tabs([
        "OVERVIEW", "SCORE WATERFALL", "STRESS EPISODES",
        "SIGNAL HISTORY", "TIME SERIES", "CO-OCCURRENCE",
        "LEAD / LAG", "MACRO CALENDAR", "SIGNAL TAPE",
        "ALERT LOG", "METRIC DRILL-DOWN",
    ])
    with tabs[0]:
        render_analytics(all_df, latest_df)
    with tabs[1]:
        _sv.render_score_waterfall(latest_df, CATEGORIES, CATEGORY_WEIGHTS, KNOWN_STUBS) if _SV_AVAILABLE else st.markdown(_html(_sv_err), unsafe_allow_html=True)
    with tabs[2]:
        _sv.render_stress_episodes(all_df, CATEGORIES, CATEGORY_WEIGHTS, KNOWN_STUBS) if _SV_AVAILABLE else st.markdown(_html(_sv_err), unsafe_allow_html=True)
    with tabs[3]:
        render_signal_history(all_df)
    with tabs[4]:
        render_timeseries(all_df)
    with tabs[5]:
        _sv.render_cooccurrence(all_df, CATEGORIES) if _SV_AVAILABLE else st.markdown(_html(_sv_err), unsafe_allow_html=True)
    with tabs[6]:
        _sv.render_lead_lag(all_df, CATEGORIES) if _SV_AVAILABLE else st.markdown(_html(_sv_err), unsafe_allow_html=True)
    with tabs[7]:
        _sv.render_macro_calendar(all_df, CATEGORIES, CATEGORY_WEIGHTS, KNOWN_STUBS) if _SV_AVAILABLE else st.markdown(_html(_sv_err), unsafe_allow_html=True)
    with tabs[8]:
        _sv.render_signal_tape(all_df, CATEGORIES) if _SV_AVAILABLE else st.markdown(_html(_sv_err), unsafe_allow_html=True)
    with tabs[9]:
        _sv.render_alert_log(all_df, CATEGORIES) if _SV_AVAILABLE else st.markdown(_html(_sv_err), unsafe_allow_html=True)
    with tabs[10]:
        _sv.render_metric_drilldown(all_df) if _SV_AVAILABLE else st.markdown(_html(_sv_err), unsafe_allow_html=True)


def _render_intel_hub() -> None:
    tabs = st.tabs(["SEC FILINGS", "TWEET × PRICE"])
    with tabs[0]:
        render_sec_filings()
    with tabs[1]:
        _sv.render_tweet_price() if _SV_AVAILABLE else st.info("signal_views not available")


def _render_system_hub(latest_df) -> None:
    tabs = st.tabs(["DATA HEALTH", "OSINT CONFIG", "FULL TABLE"])
    with tabs[0]:
        _sv.render_data_health() if _SV_AVAILABLE else st.info("signal_views not available")
    with tabs[1]:
        render_osint_config()
    with tabs[2]:
        render_table(latest_df)


# ── Dashboard tab (default overview) ─────────────────────────────────────────
def _render_dashboard_tab(latest_df, deltas, streaks) -> None:
    """Renders the full signal grid, GME panel, and movers — DASHBOARD tab only."""
    render_category_grid(latest_df, deltas, streaks)
    render_gme_panel()
    render_movers(deltas, latest_df)
    st.markdown(_hrule(), unsafe_allow_html=True)


# ── Main ──────────────────────────────────────────────────────────────────────
def main() -> None:
    inject_css()
    render_boot_sequence()   # no-op after first open of the day

    all_df, frames = load_data()

    if all_df.empty:
        db_exists = os.path.exists(_DB_PATH)
        bg  = OB.get("bg_panel", "#0d1117")
        brd = OB.get("border",   "#1e2d3d")
        grn = OB.get("green",    "#00c97d")
        amb = OB.get("amber",    "#ffb800")
        txt = OB.get("text_dim", "#5a7a9a")
        st.markdown(_html(f"""
<div style="font-family:'Roboto Mono',monospace;background:{bg};border:1px solid {brd};
            border-radius:8px;padding:32px 36px;max-width:680px;margin:48px auto;">
  <div style="font-size:11px;color:{amb};letter-spacing:.2em;margin-bottom:8px;">
    {"FIRST RUN — NO DATABASE FOUND" if not db_exists else "NO SCAN DATA — DATABASE EMPTY"}</div>
  <div style="font-size:20px;font-weight:700;color:#e0e8f0;margin-bottom:24px;">
    MarketWatcher needs a data scan to start.</div>
  <div style="color:{txt};font-size:12px;line-height:1.9;">
    <div style="color:{grn};margin-bottom:4px;">Step 1 — Configure your API keys</div>
    Copy <code style="color:{amb};">.env.example</code> to <code style="color:{amb};">.env</code>
    and add at minimum <code style="color:{amb};">FRED_API_KEY</code>
    and <code style="color:{amb};">APP_USER_AGENT</code>.<br><br>
    <div style="color:{grn};margin-bottom:4px;">Step 2 — Run the data scanner</div>
    Open a terminal in the project root and run:<br>
    <code style="color:#c0d8f0;background:#0a1520;padding:4px 8px;border-radius:4px;
                 display:inline-block;margin:4px 0;">python market_dashboard.py</code><br><br>
    <div style="color:{grn};margin-bottom:4px;">Step 3 — Reload this dashboard</div>
    Press <kbd style="color:{amb};">F5</kbd> or click the reload button above.
    The dashboard will populate automatically once the scan completes.<br><br>
    <div style="color:{txt};font-size:10px;">
      Tip: schedule nightly scans via Task Scheduler (Windows) or cron (Linux/WSL)
      to keep signals fresh.</div>
  </div>
</div>"""), unsafe_allow_html=True)
        return

    latest_date = max(frames.keys())
    latest_df   = frames[latest_date].copy()
    counts      = latest_df["Signal"].value_counts().to_dict()

    red_n, amber_n = counts.get("RED", 0), counts.get("AMBER", 0)
    if red_n >= 3:                    composite = "RED"
    elif red_n >= 1 or amber_n >= 5: composite = "AMBER"
    else:                             composite = "GREEN"

    deltas  = get_signal_deltas(frames)
    lookup  = dict(zip(latest_df["Metric"], latest_df["Signal"]))
    w_score = compute_weighted_score(latest_df, lookup)
    streaks = _compute_streaks(all_df)

    # Sidebar nav — sets active section, renders threat panel
    active = _render_sidebar(composite, w_score, counts, latest_date)

    # ── Persistent header (all tabs) ──────────────────────────────────────────
    render_topbar(latest_date)
    render_ticker(latest_df)
    render_header(latest_date, counts, composite, w_score)
    render_dfv_alert()
    systemic_alert = _check_systemic_convergence(lookup)
    if systemic_alert:
        _render_systemic_alert(systemic_alert)
    render_refresh_bar(latest_date)
    st.markdown(_hrule(), unsafe_allow_html=True)

    # ── Tab-dispatched content ─────────────────────────────────────────────────
    _NAV_DISPATCH = {
        "DASHBOARD":          lambda: _render_dashboard_tab(latest_df, deltas, streaks),
        "SITREP / ANALYSIS":  lambda: render_analysis(latest_df, counts, deltas, w_score),
        "ANALYTICS":          lambda: _render_analytics_hub(all_df, latest_df),
        "INTEL":              lambda: _render_intel_hub(),
        "SYSTEM":             lambda: _render_system_hub(latest_df),
        "GAMESHIRE WAR ROOM": lambda: render_gameshire_warroom(),
    }
    try:
        _NAV_DISPATCH.get(active or "DASHBOARD", lambda: None)()
    except Exception as _tab_exc:
        import traceback as _tb
        bg = OB.get("bg_panel", "#0d1117")
        rd = OB.get("red", "#ff3520")
        st.markdown(
            f'<div style="background:{bg};border:1px solid {rd};border-radius:6px;'
            f'padding:18px;font-family:monospace;">'
            f'<span style="color:{rd};font-weight:700;">TAB ERROR — {active}</span><br>'
            f'<span style="color:#ccc;font-size:12px;">{_tab_exc}</span></div>',
            unsafe_allow_html=True,
        )
        with st.expander("Traceback"):
            st.code(_tb.format_exc(), language="python")


if __name__ == "__main__":
    main()
