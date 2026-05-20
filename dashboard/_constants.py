"""
dashboard/_constants.py — pure data constants for the OpenBridge dashboard.

No Streamlit, no pandas, no external imports — importable without side effects.
"""
from __future__ import annotations

# ── Color tokens (OpenBridge military-grade palette) ─────────────────────────
OB: dict[str, str] = {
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

SIG_COLOR: dict[str, str] = {"GREEN": OB["green"], "AMBER": OB["amber"], "RED": OB["red"], "N/A": OB["na"]}
SIG_BG:    dict[str, str] = {"GREEN": OB["green_bg"], "AMBER": OB["amber_bg"], "RED": OB["red_bg"], "N/A": OB["na_bg"]}
SIG_RANK:  dict[str, int] = {"RED": 3, "AMBER": 2, "GREEN": 1, "N/A": 0}
SIG_PTS:   dict[str, int] = {"RED": 100, "AMBER": 45, "GREEN": 0, "N/A": 0}

# (threshold, label, OB color key) — used by both header bar and SITREP
SCORE_THRESHOLDS: list[tuple[int, str, str]] = [
    (55, "CRITICAL", "red"),
    (30, "ELEVATED", "amber"),
    (10, "MODERATE", "amber"),
    (0,  "NOMINAL",  "green"),
]

# ── Category definitions ─────────────────────────────────────────────────────
CATEGORIES: dict[str, list[str]] = {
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
        "FINRA short ratio (S&P basket)", "Exchange microstructure",
    ],
    "MACRO INDICES": [
        "NFCI (financial conditions)",      # primary
        "STLFSI4 (financial stress)",       # secondary
        "OFR Financial Stress Index",       # secondary
        "ANFCI (adj. fin. conditions)",     # secondary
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
        "RRP weekly velocity",
        "TGA weekly velocity",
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
        "Google Trends stress signal",
        "CFPB bank complaint surge",
        "Zillow rent vs CPI shelter lead",
        "Power grid demand YoY (EIA)",
    ],
    "CONTEXT SIGNALS": [
        "Congressional trading clusters",
        "Form 4 insider clusters",
    ],
    "CURIOSITIES": [
        "KCFSI (Kansas City FSI)",
        "BTC perp funding rate",
        "TSA throughput WoW%",
        "Men's Underwear Index (HBI)",
        "Steam concurrent players",
        "Bee colony loss (USDA NASS)",
    ],
}

# ── Permanent data-gap stubs (always N/A — no free public source) ─────────────
KNOWN_STUBS: frozenset[str] = frozenset({
    "Cross-currency basis",      # requires Bloomberg/Refinitiv
    "FINRA ATS dark pool share", # requires FINRA paid feed
    "Primary dealer net UST",    # NY Fed PD stats — intermittently available
    "Exchange microstructure",   # requires Polygon/IEX/FINRA TRF — stub only
})

# ── Display-only metrics — shown on grid but excluded from composite score ─────
# These are context signals or noisy indicators; their signal level is informational
# only and should not move the aggregate stress index.
COMPOSITE_EXCLUDED: frozenset[str] = frozenset({
    "Financial news sentiment (RSS)",   # NLP quality varies; display-only
    "Withheld tax receipts WoW%",       # macro economic; not market stress
    "Congressional trading clusters",   # context signal — lagged, display-only
    "Form 4 insider clusters",          # context signal — lagged, display-only
    # CURIOSITIES — informational only; excluded from stress composite
    "KCFSI (Kansas City FSI)",
    "BTC perp funding rate",
    "TSA throughput WoW%",
    "Men's Underwear Index (HBI)",
    "Steam concurrent players",
    "Bee colony loss (USDA NASS)",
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
    "CURIOSITIES":         0.0,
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

# ── SEC filing registry — data lives in data/sec_entities.json ───────────────
# app.py loads this lazily via st.cache_data; this stub keeps imports working.
SEC_ENTITIES: list[dict] = []
