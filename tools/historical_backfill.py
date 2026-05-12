"""
tools/historical_backfill.py

Downloads 6 years of historical data for all freely-available MarketWatcher
metrics and populates the observations table with backdated run entries.

Sources covered:
  FRED         (~37 series) → ~35 metrics
  Yahoo Finance (~21 tickers) → ~15 metrics
  CFTC Socrata  (5 contracts) → 5 COT metrics
  alt.me                     → Crypto Fear & Greed
  DeFiLlama TVL              → DeFiLlama TVL WoW%

Skipped (no free historical / too complex):
  Google Trends, Congressional trading, FOMC NLP, Form 4 clusters,
  FINRA dark pool, AIS vessel, Reddit/StockTwits/CNN sentiment,
  Steam players, CME FedWatch, auction health, SRF usage,
  NY Fed reference rates (SOFR vol / BGCR / TGCR),
  SPY put/call ratio, VRP, SPX skew slope, CIP deviation,
  bank stress proxy (options), earnings revision breadth,
  withholding taxes, CFPB complaints, Wikimedia, TSA,
  EDGAR going-concern surge, BTC funding rate, Zillow.

Usage:
    python tools/historical_backfill.py
    python tools/historical_backfill.py --start 2020-01-01
    python tools/historical_backfill.py --force     # overwrite existing obs
    python tools/historical_backfill.py --dry-run   # count rows, no write
    python tools/historical_backfill.py --verbose   # show per-date detail
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path
from statistics import mean, stdev
from typing import Dict, List, Optional, Tuple

import pandas as pd
import requests
from dotenv import load_dotenv

ROOT = Path(__file__).parent.parent
load_dotenv(ROOT / ".env")
sys.path.insert(0, str(ROOT))

from db import (
    DB_PATH, Signal, db_connect, db_init,
    db_get_or_create_run, db_get_metric_id,
)
from scorers import (
    score_bank_reserves, score_tga, score_rrp, score_sofr_effr,
    score_obfr_effr, score_move, score_vix_curve, score_nfci,
    score_stlfsi, score_baa10y, score_usd_index, score_hy_oas,
    score_ig_oas, score_cp_ted, score_yield_curve, score_real_yield,
    score_breakeven, score_mortgage_spread, score_vvix, score_skew,
    score_move_vix_ratio, score_gold, score_em_fx_stress,
    score_fed_bs_delta, score_rrp_wow, score_tga_wow,
    score_sofr90_ois_proxy, score_equity_breadth, score_usdjpy,
    score_jp10y, score_us_jp_spread, score_intraday_rates_moves,
    score_jgb_velocity, score_nikkei, score_eurjpy_carry,
    score_euro_hy, score_emb_lqd, score_bdi, score_cot,
    score_ofr_fsi, score_anfci, score_kcfsi, score_initial_claims,
    score_wti, score_copper_gold, score_sofr_slope,
    score_crypto_fear_greed, score_defi_tvl,
    score_gme_ftd,
)

# ─────────────────────────── constants ────────────────────────────

DEFAULT_START = (dt.date.today() - dt.timedelta(days=365 * 6)).isoformat()
DEFAULT_END   = dt.date.today().isoformat()

FRED_API_KEY = os.getenv("FRED_API_KEY", "")

# FRED series id → (metric_name, scale_fn, unit)
# scale_fn transforms raw FRED value → the unit the scorer expects
FRED_RAW: Dict[str, str] = {
    "SOFR":            "SOFR (%)",
    "EFFR":            "EFFR (%)",
    "OBFR":            "OBFR (%)",
    "RRPONTSYD":       "RRP (B$)",
    "SOFR90DAYAVG":    "SOFR 90d avg (%)",
    "SOFR180DAYAVG":   "SOFR 180d avg (%)",
    "WTREGEN":         "TGA (M$)",
    "WRESBAL":         "Reserves (M$)",
    "WALCL":           "Fed BS (M$)",
    "MOVE":            "MOVE index",
    "NFCI":            "NFCI",
    "STLFSI4":         "STLFSI4",
    "BAA10Y":          "Baa-10Y (%)",
    "DTWEXBGS":        "USD index",
    "BAMLH0A0HYM2":    "HY OAS (%)",
    "BAMLC0A0CM":      "IG OAS (%)",
    "DCPF3M":          "CP 3M (%)",
    "DTB3":            "T-bill 3M (%)",
    "T10Y2Y":          "2s10s (%)",
    "T10Y3M":          "3m10y (%)",
    "DFII10":          "TIPS 10Y (%)",
    "T10YIE":          "Breakeven 10Y (%)",
    "MORTGAGE30US":    "Mortgage 30Y (%)",
    "DGS10":           "UST 10Y (%)",
    "IRLTLT01JPM156N": "JGB 10Y (%)",
    "BAMLC0A4CBBB":    "BBB OAS (%)",
    "BAMLH0A3HYC":     "CCC OAS (%)",
    "BAMLH0A1HYBB":    "BB OAS (%)",
    "DRTSCILM":        "C&I tightening (%net)",
    "OFRFSI":          "OFR FSI",
    "ANFCI":           "ANFCI",
    "KCFSI":           "KCFSI",
    "ICSA":            "Initial claims (persons)",
    "IC4WSA":          "Claims 4wMA (persons)",
    "DCOILWTICO":      "WTI crude ($/bbl)",
    "BAMLHE00EHYIOAS": "Euro HY OAS (%)",
    "WCRSTUS1":        "Cushing crude (Mbbl)",
}

YF_TICKERS = [
    "^VIX", "^VIX3M", "^VVIX", "^SKEW", "^MOVE",
    "TLT", "^TNX",
    "JPY=X", "EURJPY=X", "^N225",
    "GC=F", "HG=F", "CL=F",
    "SPY", "RSP", "IWM",
    "EMB", "LQD",
    "BDRY",
    "TRY=X", "BRL=X",
]

CFTC_BASE    = "https://publicreporting.cftc.gov/resource"
CFTC_DATASET = "6dca-aqww.json"

COT_CONTRACTS = {
    "10Y_Treas": "10-YEAR U.S. TREASURY",
    "JPY":       "JAPANESE YEN",
    "SP500":     "E-MINI S&P 500",
    "Gold":      "GOLD",
    "EUR":       "EURO FX",
}

COT_METRIC_MAP = {
    "10Y_Treas": "COT: 10Y Treasury spec net",
    "JPY":       "COT: JPY spec net",
    "SP500":     "COT: S&P 500 spec net",
    "Gold":      "COT: Gold spec net",
    "EUR":       "COT: EUR spec net",
}

CUSHING_CAP_MBBL = 77.0


# ─────────────────────────── FRED fetch ───────────────────────────
# Uses the FRED REST API directly — no external library required.
# Endpoint: https://api.stlouisfed.org/fred/series/observations

_FRED_BASE = "https://api.stlouisfed.org/fred/series/observations"


def _fred_get_series(series_id: str, start: str, end: str) -> pd.Series:
    """Fetch a single FRED series via REST and return a date-indexed pd.Series."""
    r = requests.get(
        _FRED_BASE,
        params={
            "series_id":          series_id,
            "observation_start":  start,
            "observation_end":    end,
            "api_key":            FRED_API_KEY,
            "file_type":          "json",
            "sort_order":         "asc",
        },
        timeout=30,
    )
    r.raise_for_status()
    obs = r.json().get("observations", [])
    data = {}
    for o in obs:
        if o.get("value", ".") != ".":
            try:
                data[pd.Timestamp(o["date"])] = float(o["value"])
            except (ValueError, KeyError):
                pass
    return pd.Series(data, dtype=float)


def fetch_fred_bulk(start: str, end: str) -> Dict[str, pd.Series]:
    """Returns {series_id: pd.Series} forward-filled to business-day index."""
    if not FRED_API_KEY:
        print("[WARN] FRED_API_KEY not set — FRED data will be skipped.", file=sys.stderr)
        return {}

    bday_idx = pd.bdate_range(start=start, end=end)
    out: Dict[str, pd.Series] = {}

    print(f"[FRED] Fetching {len(FRED_RAW)} series from {start} to {end} ...")
    for sid in FRED_RAW:
        try:
            s = _fred_get_series(sid, start, end)
            if s.empty:
                print(f"  [skip] {sid}: empty")
                continue
            s.index = pd.DatetimeIndex(s.index).normalize()
            s_bd = s.reindex(bday_idx, method="ffill")
            out[sid] = s_bd
            print(f"  [ok]   {sid}: {len(s)} obs ({s_bd.notna().sum()} bdays)")
        except Exception as exc:
            print(f"  [err]  {sid}: {exc}", file=sys.stderr)
        time.sleep(0.12)  # FRED rate limit: ~120 req/min on free key

    return out


# ─────────────────────────── Yahoo fetch ──────────────────────────

def fetch_yf_bulk(start: str, end: str) -> Dict[str, pd.Series]:
    """Returns {ticker: pd.Series of Close prices} on a business-day index."""
    try:
        import yfinance as yf
    except ImportError:
        print("[WARN] yfinance not installed. Run: pip install yfinance", file=sys.stderr)
        return {}

    bday_idx = pd.bdate_range(start=start, end=end)
    out: Dict[str, pd.Series] = {}

    print(f"[Yahoo] Fetching {len(YF_TICKERS)} tickers from {start} to {end} ...")
    for ticker in YF_TICKERS:
        try:
            h = yf.Ticker(ticker).history(start=start, end=end, auto_adjust=True)
            if h.empty:
                print(f"  [skip] {ticker}: no data")
                continue
            s = h["Close"].dropna()
            idx = pd.DatetimeIndex(s.index)
            if idx.tz is not None:
                idx = idx.tz_convert("UTC").tz_localize(None)
            s.index = idx.normalize()
            s_bd = s.reindex(bday_idx, method="ffill")
            out[ticker] = s_bd
            print(f"  [ok]   {ticker}: {len(s)} bars ({s_bd.notna().sum()} bdays)")
        except Exception as exc:
            print(f"  [err]  {ticker}: {exc}", file=sys.stderr)
        time.sleep(0.05)

    return out


# ─────────────────────────── CFTC COT fetch ───────────────────────

def fetch_cftc_historical(start: str, end: str) -> Dict[str, pd.DataFrame]:
    """Returns {cot_key: DataFrame(date, net, zscore)} with weekly data."""
    out: Dict[str, pd.DataFrame] = {}
    sess = requests.Session()
    sess.headers["User-Agent"] = "MarketWatcher-Backfill/1.0"

    for key, keyword in COT_CONTRACTS.items():
        rows = []
        offset = 0
        page = 500
        print(f"  [cot]  Fetching {key} ({keyword}) ...")
        while True:
            try:
                r = sess.get(
                    f"{CFTC_BASE}/{CFTC_DATASET}",
                    params={
                        "$where": (
                            f"report_date_as_yyyy_mm_dd >= '{start}' "
                            f"AND report_date_as_yyyy_mm_dd <= '{end}' "
                            f"AND upper(market_and_exchange_names) LIKE upper('%{keyword}%')"
                        ),
                        "$order":  "report_date_as_yyyy_mm_dd ASC",
                        "$limit":  str(page),
                        "$offset": str(offset),
                    },
                    timeout=30,
                )
                if r.status_code != 200:
                    break
                batch = r.json()
                if not batch:
                    break
                for row in batch:
                    try:
                        d   = row["report_date_as_yyyy_mm_dd"][:10]
                        lng = float(row.get("noncomm_positions_long_all") or 0)
                        sht = float(row.get("noncomm_positions_short_all") or 0)
                        rows.append((d, lng - sht))
                    except Exception:
                        continue
                offset += page
                if len(batch) < page:
                    break
                time.sleep(0.3)
            except Exception as exc:
                print(f"    [err] {key}: {exc}", file=sys.stderr)
                break

        if not rows:
            print(f"  [skip] {key}: no data")
            continue

        df = pd.DataFrame(rows, columns=["date", "net"])
        df["date"] = pd.to_datetime(df["date"])
        df = df.drop_duplicates("date").sort_values("date").reset_index(drop=True)

        # Rolling 52-week z-score (expanding until 52 weeks available)
        nets = df["net"].tolist()
        zscores = []
        window = 52
        for i, v in enumerate(nets):
            hist = nets[max(0, i - window):i]
            if len(hist) < 4:
                zscores.append(None)
            else:
                mu = mean(hist)
                sd = stdev(hist)
                zscores.append((v - mu) / sd if sd != 0 else 0.0)
        df["zscore"] = zscores
        out[key] = df
        print(f"  [ok]   {key}: {len(df)} weeks")

    return out


# ─────────────────────────── alt.me Crypto F&G ────────────────────

def fetch_altme(start: str, end: str) -> pd.Series:
    """Returns pd.Series of Crypto Fear & Greed index (0-100), date-indexed."""
    try:
        limit = (dt.date.today() - dt.date.fromisoformat(start)).days + 10
        r = requests.get(
            "https://api.alternative.me/fng/",
            params={"limit": str(min(limit, 2200)), "format": "json"},
            timeout=20,
        )
        if r.status_code != 200:
            return pd.Series(dtype=float)
        data = r.json().get("data", [])
        rows = []
        for item in data:
            try:
                ts  = int(item["timestamp"])
                val = int(item["value"])
                rows.append((pd.Timestamp(ts, unit="s").normalize(), val))
            except Exception:
                continue
        if not rows:
            return pd.Series(dtype=float)
        s = pd.Series(
            {d: v for d, v in rows},
            dtype=float,
        ).sort_index()
        s = s[s.index >= pd.Timestamp(start)]
        s = s[s.index <= pd.Timestamp(end)]
        print(f"  [ok]   alt.me Crypto F&G: {len(s)} days")
        return s
    except Exception as exc:
        print(f"  [err]  alt.me: {exc}", file=sys.stderr)
        return pd.Series(dtype=float)


# ─────────────────────────── DeFiLlama TVL ────────────────────────

def fetch_defi_llama(start: str, end: str) -> pd.Series:
    """Returns pd.Series of DeFiLlama total TVL WoW%, date-indexed."""
    try:
        r = requests.get("https://api.llama.fi/v2/historicalChainTvl", timeout=30)
        if r.status_code != 200:
            return pd.Series(dtype=float)
        data = r.json()
        rows = []
        for item in data:
            try:
                d   = pd.Timestamp(item["date"], unit="s").normalize()
                tvl = float(item["tvl"])
                rows.append((d, tvl))
            except Exception:
                continue
        if not rows:
            return pd.Series(dtype=float)
        tvl_s = pd.Series({d: v for d, v in rows}, dtype=float).sort_index()
        tvl_s = tvl_s[tvl_s.index >= pd.Timestamp(start)]
        tvl_s = tvl_s[tvl_s.index <= pd.Timestamp(end)]
        wow_pct = tvl_s.pct_change(7) * 100  # 7-day WoW%
        print(f"  [ok]   DeFiLlama TVL: {len(tvl_s)} days")
        return wow_pct.dropna()
    except Exception as exc:
        print(f"  [err]  DeFiLlama: {exc}", file=sys.stderr)
        return pd.Series(dtype=float)


# ─────────────── build derived series ────────────────────────────

def _safe(s: Optional[pd.Series], date) -> Optional[float]:
    if s is None:
        return None
    try:
        v = s.loc[date]
        return float(v) if pd.notna(v) else None
    except Exception:
        return None


def _pct_change(s: pd.Series, n: int) -> pd.Series:
    return s.pct_change(n) * 100


def _diff(s: pd.Series, n: int) -> pd.Series:
    return s.diff(n)


def build_derived(
    fred: Dict[str, pd.Series],
    yf:   Dict[str, pd.Series],
    bday_idx: pd.DatetimeIndex,
) -> Dict[str, pd.Series]:
    """Compute derived series from raw FRED + Yahoo data."""
    d: Dict[str, pd.Series] = {}
    get = fred.get
    yget = yf.get

    def _align(*sids) -> Tuple[Optional[pd.Series], ...]:
        return tuple(fred.get(s) for s in sids)

    def _yalign(*tickers) -> Tuple[Optional[pd.Series], ...]:
        return tuple(yf.get(t) for t in tickers)

    # ---- dollar-scaled absolute values ----
    if "RRPONTSYD" in fred:
        d["rrp_dollars"]     = fred["RRPONTSYD"] * 1e9
    if "WTREGEN"   in fred:
        d["tga_dollars"]     = fred["WTREGEN"]   * 1e6
        d["tga_wow"]         = _diff(fred["WTREGEN"], 1) * 1e6
    if "WRESBAL"   in fred:
        d["reserves_dollars"]= fred["WRESBAL"]   * 1e6
    if "WALCL"     in fred:
        d["walcl_wow"]       = _diff(fred["WALCL"], 1) * 1e6

    if "RRPONTSYD" in fred:
        d["rrp_wow"]         = _diff(fred["RRPONTSYD"], 1) * 1e9

    # ---- bps spread series (FRED) ----
    sofr, effr, obfr = get("SOFR"), get("EFFR"), get("OBFR")
    s90, s180        = get("SOFR90DAYAVG"), get("SOFR180DAYAVG")
    cp, tbill        = get("DCPF3M"),  get("DTB3")
    mort, dgs10      = get("MORTGAGE30US"), get("DGS10")
    jgb              = get("IRLTLT01JPM156N")
    baa              = get("BAA10Y")
    t2y10y, t3m10y   = get("T10Y2Y"), get("T10Y3M")

    if sofr is not None and effr is not None:
        d["sofr_effr_bps"] = (sofr - effr) * 100
    if obfr is not None and effr is not None:
        d["obfr_effr_bps"] = (obfr - effr) * 100
    if s90 is not None and effr is not None:
        d["sofr90_effr_bps"] = (s90 - effr) * 100
    if s180 is not None and effr is not None:
        d["sofr180_effr_bps"] = (s180 - effr) * 100
    if cp is not None and tbill is not None:
        d["cp_tbill_bps"]  = (cp - tbill) * 100
    if mort is not None and dgs10 is not None:
        d["mort_10y_bps"]  = (mort - dgs10) * 100
    if dgs10 is not None and jgb is not None:
        d["us_jp_bps"]     = (dgs10 - jgb) * 100
    if baa is not None:
        d["baa10y_bps"]    = baa * 100
    if t2y10y is not None:
        d["t2s10s_bps"]    = t2y10y * 100
    if t3m10y is not None:
        d["t3m10y_bps"]    = t3m10y * 100

    # JGB velocity (MoM bps change, ~21 trading days)
    if jgb is not None:
        d["jgb_mom_bps"]   = _diff(jgb, 21) * 100

    # CCC/BB OAS ratio
    ccc, bb = get("BAMLH0A3HYC"), get("BAMLH0A1HYBB")
    if ccc is not None and bb is not None:
        d["ccc_bb_ratio"]  = ccc / bb.replace(0, float("nan"))

    # WTI 5d % change (FRED DCOILWTICO)
    wti = get("DCOILWTICO")
    if wti is not None:
        d["wti_5d_pct"]    = _pct_change(wti, 5)

    # Cushing % capacity
    cush = get("WCRSTUS1")
    if cush is not None:
        d["cushing_mbbl"]  = cush
        d["cushing_pct_cap"] = cush / CUSHING_CAP_MBBL * 100

    # ---- Yahoo Finance derived ----
    vix = yget("^VIX"); vix3m = yget("^VIX3M")
    move_yf = yget("^MOVE")
    vvix  = yget("^VVIX"); skew = yget("^SKEW")
    tlt   = yget("TLT");   tnx  = yget("^TNX")
    jpy   = yget("JPY=X"); eurjpy = yget("EURJPY=X")
    n225  = yget("^N225")
    gc    = yget("GC=F");  hg   = yget("HG=F"); cl = yget("CL=F")
    spy   = yget("SPY");   rsp  = yget("RSP");  iwm = yget("IWM")
    emb   = yget("EMB");   lqd  = yget("LQD")
    bdry  = yget("BDRY")
    trycx = yget("TRY=X"); brlx = yget("BRL=X")

    # MOVE: prefer FRED, fallback Yahoo
    if "MOVE" in fred:
        d["move"] = fred["MOVE"]
    elif move_yf is not None:
        d["move"] = move_yf

    # VIX curve (VIX spot as M1, VIX3M as M2)
    if vix is not None:
        d["vix_spot"] = vix
    if vix3m is not None:
        d["vix3m"]    = vix3m

    if vvix is not None: d["vvix"]     = vvix
    if skew is not None: d["skew"]     = skew

    # TLT 1d % change
    if tlt is not None:
        d["tlt_1d_pct"] = _pct_change(tlt, 1)
    # TNX 1d bps change
    if tnx is not None:
        d["tnx_1d_bps"] = _diff(tnx, 1) * 100

    # USD/JPY
    if jpy is not None:
        d["usdjpy_spot"]  = jpy
        d["usdjpy_1d_pct"] = _pct_change(jpy, 1)
    # EUR/JPY 5d % (carry proxy)
    if eurjpy is not None:
        d["eurjpy_5d_pct"] = _pct_change(eurjpy, 5)
    # Nikkei 5d %
    if n225 is not None:
        d["nikkei_5d_pct"] = _pct_change(n225, 5)

    # Gold
    if gc is not None:
        d["gold_price"]   = gc
        d["gold_5d_pct"]  = _pct_change(gc, 5)
    # Copper/Gold
    if hg is not None and gc is not None:
        cg = hg / gc.replace(0, float("nan"))
        d["cu_au_ratio"]   = cg
        d["cu_au_1m_pct"]  = _pct_change(cg, 21)
    # WTI (Yahoo CL=F backup)
    if cl is not None and "wti_5d_pct" not in d:
        d["wti_5d_pct"] = _pct_change(cl, 5)

    # Equity breadth
    if rsp is not None and spy is not None:
        rsp_spy = rsp / spy
        d["rsp_spy_ratio"]  = rsp_spy
        d["rsp_spy_1m_pct"] = _pct_change(rsp_spy, 21)
    if iwm is not None and spy is not None:
        d["iwm_spy_1m_pct"] = _pct_change(iwm / spy, 21)

    # MOVE/VIX ratio
    move_s = d.get("move")
    if move_s is not None and vix is not None:
        d["move_vix_ratio"] = move_s / vix.replace(0, float("nan"))

    # EMB–LQD 1M return spread
    if emb is not None and lqd is not None:
        d["emb_lqd_spread"] = (
            _pct_change(emb, 21) - _pct_change(lqd, 21)
        )

    # BDI proxy (BDRY)
    if bdry is not None:
        d["bdry_price"]  = bdry
        d["bdry_1m_pct"] = _pct_change(bdry, 21)

    # EM FX daily %
    if trycx is not None:
        d["usdtry_1d_pct"] = _pct_change(trycx, 1)
    if brlx is not None:
        d["usdbrl_1d_pct"] = _pct_change(brlx, 1)

    return d


# ─────────────── signal computation per date ─────────────────────

def compute_signals(
    date: pd.Timestamp,
    fred: Dict[str, pd.Series],
    der:  Dict[str, pd.Series],
    cot_dfs: Dict[str, pd.DataFrame],
    altme: pd.Series,
    defi: pd.Series,
) -> List[Tuple[str, str, float | None, str, str]]:
    """Returns list of (metric_name, signal, value_num, details, source)."""

    g = lambda key: _safe(der.get(key), date)
    f = lambda sid:  _safe(fred.get(sid), date)

    results: List[Tuple[str, str, float | None, str, str]] = []

    def add(name, sig: Signal, val: float | None, source: str):
        results.append((name, sig.level, val, sig.detail, source))

    # ── Bank reserves ──────────────────────────────────────────
    v = g("reserves_dollars")
    if v is not None:
        add("Bank reserves (WRESBAL)", score_bank_reserves(v), v, "FRED:WRESBAL")

    # ── TGA balance ────────────────────────────────────────────
    v = g("tga_dollars")
    if v is not None:
        add("TGA balance", score_tga(v), v, "FRED:WTREGEN")

    # ── RRP total ──────────────────────────────────────────────
    v = g("rrp_dollars")
    if v is not None:
        add("RRP total & counterparties", score_rrp(v, None), v, "FRED:RRPONTSYD")

    # ── SOFR–EFFR spread ───────────────────────────────────────
    v = g("sofr_effr_bps")
    if v is not None:
        add("SOFR – EFFR spread", score_sofr_effr(v), v, "FRED:SOFR/EFFR")

    # ── OBFR–EFFR spread ───────────────────────────────────────
    v = g("obfr_effr_bps")
    if v is not None:
        add("OBFR–EFFR spread", score_obfr_effr(v), v, "FRED:OBFR/EFFR")

    # ── MOVE ───────────────────────────────────────────────────
    v = g("move")
    if v is not None:
        add("MOVE (Treasury volatility)", score_move(v), v, "FRED/Yahoo:MOVE")

    # ── VIX curve ──────────────────────────────────────────────
    m1 = g("vix_spot"); m2 = g("vix3m")
    if m1 is not None or m2 is not None:
        add("VIX curve (M1 vs M2)", score_vix_curve(m1, m2, fallback=True),
            m1, "Yahoo:^VIX/^VIX3M")

    # ── NFCI ───────────────────────────────────────────────────
    v = f("NFCI")
    if v is not None:
        add("NFCI (financial conditions)", score_nfci(v), v, "FRED:NFCI")

    # ── STLFSI ─────────────────────────────────────────────────
    v = f("STLFSI4")
    if v is not None:
        add("STLFSI4 (financial stress)", score_stlfsi(v), v, "FRED:STLFSI4")

    # ── Baa–10Y spread ─────────────────────────────────────────
    v = g("baa10y_bps")
    if v is not None:
        add("Baa–10Y spread (credit risk)", score_baa10y(v), v, "FRED:BAA10Y")

    # ── USD index ──────────────────────────────────────────────
    v = f("DTWEXBGS")
    if v is not None:
        add("USD index (DTWEXBGS)", score_usd_index(v), v, "FRED:DTWEXBGS")

    # ── HY OAS ─────────────────────────────────────────────────
    v = f("BAMLH0A0HYM2")
    if v is not None:
        add("HY OAS", score_hy_oas(v), v, "FRED:BAMLH0A0HYM2")

    # ── IG OAS ─────────────────────────────────────────────────
    v = f("BAMLC0A0CM")
    if v is not None:
        add("IG OAS (BAMLC0A0CM)", score_ig_oas(v), v, "FRED:BAMLC0A0CM")

    # ── CP–T-bill spread ───────────────────────────────────────
    v = g("cp_tbill_bps")
    if v is not None:
        add("CP–T-bill spread (TED proxy)", score_cp_ted(v), v, "FRED:DCPF3M/DTB3")

    # ── 2s10s yield curve ──────────────────────────────────────
    v = g("t2s10s_bps")
    if v is not None:
        add("2s10s yield curve", score_yield_curve(v, "2s10s"), v, "FRED:T10Y2Y")

    # ── 3m10y yield curve ──────────────────────────────────────
    v = g("t3m10y_bps")
    if v is not None:
        add("3m10y yield curve", score_yield_curve(v, "3m10y"), v, "FRED:T10Y3M")

    # ── 10Y TIPS real yield ────────────────────────────────────
    v = f("DFII10")
    if v is not None:
        add("10Y TIPS real yield", score_real_yield(v), v, "FRED:DFII10")

    # ── 10Y breakeven ──────────────────────────────────────────
    v = f("T10YIE")
    if v is not None:
        add("10Y breakeven inflation", score_breakeven(v), v, "FRED:T10YIE")

    # ── 30Y Mortgage–10Y spread ────────────────────────────────
    v = g("mort_10y_bps")
    if v is not None:
        add("30Y Mortgage–10Y spread", score_mortgage_spread(v), v, "FRED:MORTGAGE30US/DGS10")

    # ── VVIX ───────────────────────────────────────────────────
    v = g("vvix")
    if v is not None:
        add("VVIX (vol-of-VIX)", score_vvix(v), v, "Yahoo:^VVIX")

    # ── SKEW ───────────────────────────────────────────────────
    v = g("skew")
    if v is not None:
        add("SKEW (tail risk)", score_skew(v), v, "Yahoo:^SKEW")

    # ── MOVE/VIX ratio ─────────────────────────────────────────
    mv = g("move"); vx = g("vix_spot")
    mvr = g("move_vix_ratio")
    if mvr is not None:
        add("MOVE/VIX ratio", score_move_vix_ratio(mv, vx), mvr, "FRED+Yahoo:MOVE/VIX")

    # ── Gold ───────────────────────────────────────────────────
    gp = g("gold_price"); g5 = g("gold_5d_pct"); ry = f("DFII10")
    if gp is not None:
        add("Gold vs real yields", score_gold(gp, ry, g5), gp, "Yahoo:GC=F")

    # ── EM FX stress ───────────────────────────────────────────
    trypct = g("usdtry_1d_pct"); brlpct = g("usdbrl_1d_pct")
    if trypct is not None or brlpct is not None:
        add("EM FX stress (TRY/BRL)", score_em_fx_stress(trypct, brlpct),
            trypct, "Yahoo:TRY=X/BRL=X")

    # ── Fed BS WoW delta ───────────────────────────────────────
    v = g("walcl_wow")
    if v is not None:
        add("Fed balance sheet WoW delta", score_fed_bs_delta(v), v, "FRED:WALCL")

    # ── RRP weekly velocity ────────────────────────────────────
    v = g("rrp_wow")
    if v is not None:
        add("RRP weekly velocity", score_rrp_wow(v), v, "FRED:RRPONTSYD")

    # ── TGA weekly velocity ────────────────────────────────────
    v = g("tga_wow")
    if v is not None:
        add("TGA weekly velocity", score_tga_wow(v), v, "FRED:WTREGEN")

    # ── FRA-OIS proxy ──────────────────────────────────────────
    v = g("sofr90_effr_bps")
    if v is not None:
        add("FRA-OIS proxy (SOFR90-EFFR)", score_sofr90_ois_proxy(v), v, "FRED:SOFR90DAYAVG/EFFR")

    # ── SOFR policy slope ──────────────────────────────────────
    v = g("sofr180_effr_bps")
    if v is not None:
        add("SOFR policy slope", score_sofr_slope(v), v, "FRED:SOFR180DAYAVG/EFFR")

    # ── Japan 10Y ──────────────────────────────────────────────
    v = f("IRLTLT01JPM156N")
    if v is not None:
        add("Japan 10Y (JGB10)", score_jp10y(v), v, "FRED:IRLTLT01JPM156N")

    # ── US10Y–JP10Y spread ─────────────────────────────────────
    v = g("us_jp_bps")
    if v is not None:
        add("US10Y–JP10Y spread", score_us_jp_spread(v), v, "FRED:DGS10/IRLTLT01JPM156N")

    # ── JGB velocity ───────────────────────────────────────────
    v = g("jgb_mom_bps")
    if v is not None:
        add("JGB 10Y velocity (MoM bps)", score_jgb_velocity(v), v, "FRED:IRLTLT01JPM156N")

    # ── TLT / UST10Y intraday ──────────────────────────────────
    tp = g("tlt_1d_pct"); tb = g("tnx_1d_bps")
    if tp is not None or tb is not None:
        add("TLT & UST10y intraday", score_intraday_rates_moves(tp, tb),
            tp, "Yahoo:TLT/^TNX")

    # ── USD/JPY carry proxy ────────────────────────────────────
    spot = g("usdjpy_spot"); dp = g("usdjpy_1d_pct")
    if spot is not None:
        add("USD/JPY (carry proxy)", score_usdjpy(dp, spot), spot, "Yahoo:JPY=X")

    # ── EUR/JPY ────────────────────────────────────────────────
    v = g("eurjpy_5d_pct")
    if v is not None:
        add("EUR/JPY (broad yen signal)", score_eurjpy_carry(v), v, "Yahoo:EURJPY=X")

    # ── Nikkei 225 ─────────────────────────────────────────────
    v = g("nikkei_5d_pct")
    if v is not None:
        add("Nikkei 225 (carry proxy)", score_nikkei(v), v, "Yahoo:^N225")

    # ── Equity breadth ─────────────────────────────────────────
    rr = g("rsp_spy_ratio"); rp = g("rsp_spy_1m_pct"); ip = g("iwm_spy_1m_pct")
    if rp is not None or ip is not None:
        add("Equity breadth (RSP/SPY & IWM/SPY)",
            score_equity_breadth(rr, rp, ip), rr, "Yahoo:RSP/SPY/IWM")

    # ── OFR FSI ────────────────────────────────────────────────
    v = f("OFRFSI")
    if v is not None:
        add("OFR Financial Stress Index", score_ofr_fsi(v), v, "FRED:OFRFSI")

    # ── ANFCI ──────────────────────────────────────────────────
    v = f("ANFCI")
    if v is not None:
        add("ANFCI (adj. fin. conditions)", score_anfci(v), v, "FRED:ANFCI")

    # ── KCFSI ──────────────────────────────────────────────────
    v = f("KCFSI")
    if v is not None:
        add("KCFSI (Kansas City FSI)", score_kcfsi(v), v, "FRED:KCFSI")

    # ── Initial jobless claims ─────────────────────────────────
    icsa = f("ICSA"); ic4 = f("IC4WSA")
    if icsa is not None or ic4 is not None:
        add("Initial jobless claims",
            score_initial_claims(icsa, ic4),
            icsa, "FRED:ICSA/IC4WSA")

    # ── WTI crude 5d ───────────────────────────────────────────
    v = g("wti_5d_pct")
    if v is not None:
        add("WTI crude 5d move", score_wti(v), v, "FRED:DCOILWTICO")

    # ── Copper/Gold ratio ──────────────────────────────────────
    cr = g("cu_au_ratio"); cp1m = g("cu_au_1m_pct")
    if cr is not None:
        add("Copper/Gold ratio", score_copper_gold(cr, cp1m), cr, "Yahoo:HG=F/GC=F")

    # ── Euro HY OAS ────────────────────────────────────────────
    v = f("BAMLHE00EHYIOAS")
    if v is not None:
        add("Euro HY OAS", score_euro_hy(v), v, "FRED:BAMLHE00EHYIOAS")

    # ── EMB–LQD spread ─────────────────────────────────────────
    v = g("emb_lqd_spread")
    if v is not None:
        add("EMB–LQD 1M return spread", score_emb_lqd(v), v, "Yahoo:EMB/LQD")

    # ── Baltic Dry Index (BDRY proxy) ──────────────────────────
    bp = g("bdry_price"); b1m = g("bdry_1m_pct")
    if bp is not None:
        add("Baltic Dry Index (BDI)", score_bdi(bp, b1m), bp, "Yahoo:BDRY")

    # ── BBB OAS ────────────────────────────────────────────────
    v = f("BAMLC0A4CBBB")
    if v is not None:
        if v >= 2.5:
            sig = Signal("RED",   f"BBB OAS {v:.2f}% (fallen-angel risk)")
        elif v >= 1.8:
            sig = Signal("AMBER", f"BBB OAS {v:.2f}%")
        else:
            sig = Signal("GREEN", f"BBB OAS {v:.2f}%")
        add("BBB OAS (fallen-angel cliff)", sig, v, "FRED:BAMLC0A4CBBB")

    # ── CCC/BB ratio ───────────────────────────────────────────
    ccb = g("ccc_bb_ratio")
    if ccb is not None:
        if ccb > 5.0:
            sig = Signal("RED",   f"CCC/BB {ccb:.1f}x (cliff risk)")
        elif ccb > 3.5:
            sig = Signal("AMBER", f"CCC/BB {ccb:.1f}x")
        else:
            sig = Signal("GREEN", f"CCC/BB {ccb:.1f}x")
        add("CCC/BB OAS ratio", sig, ccb, "FRED:BAMLH0A3HYC/BAMLH0A1HYBB")

    # ── C&I loan tightening ────────────────────────────────────
    v = f("DRTSCILM")
    if v is not None:
        if v > 30:
            sig = Signal("RED",   f"C&I tightening {v:.0f}% net (credit contraction)")
        elif v > 10:
            sig = Signal("AMBER", f"C&I tightening {v:.0f}% net")
        else:
            sig = Signal("GREEN", f"C&I tightening {v:.0f}% net")
        add("C&I loan tightening", sig, v, "FRED:DRTSCILM")

    # ── Cushing crude inventory ────────────────────────────────
    mb = g("cushing_mbbl"); pct = g("cushing_pct_cap")
    if mb is not None and pct is not None:
        if pct > 85:
            sig = Signal("AMBER", f"Cushing {mb:.1f}M bbl (>85% cap — price collapse risk)")
        elif pct < 33:
            sig = Signal("RED",   f"Cushing {mb:.1f}M bbl (<33% cap — supply shock risk)")
        else:
            sig = Signal("GREEN", f"Cushing {mb:.1f}M bbl ({pct:.0f}% cap)")
        add("Cushing crude inventory", sig, mb, "FRED:WCRSTUS1")

    # ── COT metrics ────────────────────────────────────────────
    for cot_key, metric_name in COT_METRIC_MAP.items():
        df = cot_dfs.get(cot_key)
        if df is None or df.empty:
            continue
        # Find the most recent report at or before this date
        mask = df["date"] <= date
        if not mask.any():
            continue
        row = df[mask].iloc[-1]
        net    = float(row["net"])
        zscore = row["zscore"]
        zscore = float(zscore) if zscore is not None and pd.notna(zscore) else None
        add(metric_name, score_cot(cot_key, net, zscore), net, "CFTC:Socrata")

    # ── Crypto Fear & Greed ────────────────────────────────────
    try:
        fg = altme.loc[date] if date in altme.index else None
    except Exception:
        fg = None
    if fg is not None and pd.notna(fg):
        fg = float(fg)
        add("Crypto Fear & Greed", score_crypto_fear_greed(fg), fg, "alt.me")

    # ── DeFiLlama TVL WoW% ────────────────────────────────────
    try:
        dv = defi.loc[date] if date in defi.index else None
    except Exception:
        dv = None
    if dv is not None and pd.notna(dv):
        dv = float(dv)
        add("DeFiLlama TVL WoW%", score_defi_tvl(dv), dv, "DeFiLlama")

    return results


# ─────────────── GME FTD CSV loader ─────────────────────────────

def load_ftd_csv(
    csv_path: str,
    start: str,
    end: str,
    force: bool = False,
    dry_run: bool = False,
) -> int:
    """Load user-provided GME FTD CSV into the observations table.

    Expected columns: settlement, ftd, price, change, notional, t35, t, vol
    settlement: ISO date string (YYYY-MM-DD or YYYYMMDD)
    """
    import csv as _csv

    start_d = dt.date.fromisoformat(start)
    end_d   = dt.date.fromisoformat(end)

    rows_to_write: List[Tuple[dt.date, str, str, float | None, str, str]] = []

    with open(csv_path, newline="", encoding="utf-8") as fh:
        reader = _csv.DictReader(fh)
        for raw in reader:
            settle_raw = raw.get("settlement", "").strip()
            if not settle_raw:
                continue
            # Normalise YYYYMMDD → YYYY-MM-DD
            if len(settle_raw) == 8 and settle_raw.isdigit():
                settle_raw = f"{settle_raw[:4]}-{settle_raw[4:6]}-{settle_raw[6:]}"
            try:
                settle_d = dt.date.fromisoformat(settle_raw)
            except ValueError:
                continue
            if not (start_d <= settle_d <= end_d):
                continue

            try:
                ftd_shares = int(float(raw.get("ftd", 0) or 0))
            except (ValueError, TypeError):
                ftd_shares = 0
            try:
                price = float(raw.get("price", 0) or 0)
            except (ValueError, TypeError):
                price = 0.0
            try:
                notional = float(raw.get("notional", 0) or 0)
            except (ValueError, TypeError):
                notional = ftd_shares * price

            data = {
                "ftd_shares":     ftd_shares,
                "notional":       notional,
                "settlement_date": settle_d.isoformat(),
            }
            sig = score_gme_ftd(data)
            rows_to_write.append(
                (settle_d, "GME FTD daily", sig.level, float(ftd_shares), sig.detail, "SEC/CSV")
            )

    if not rows_to_write:
        print("[FTD-CSV] No rows found in date range.")
        return 0

    print(f"[FTD-CSV] {len(rows_to_write)} rows from {csv_path}")
    if dry_run:
        print(f"[FTD-CSV][dry-run] Would write {len(rows_to_write)} GME FTD observations.")
        return len(rows_to_write)

    db_init()
    con = db_connect()
    written = 0
    try:
        with con:
            for (settle_d, metric_name, signal, val_num, details, source) in rows_to_write:
                run_id    = db_get_or_create_run(con, settle_d)
                metric_id = db_get_metric_id(con, metric_name)
                sql = (
                    "INSERT OR REPLACE INTO observations "
                    "(run_id, metric_id, signal, value_num, value_text, details, source, is_stale) "
                    "VALUES (?,?,?,?,?,?,?,0)"
                ) if force else (
                    "INSERT OR IGNORE INTO observations "
                    "(run_id, metric_id, signal, value_num, value_text, details, source, is_stale) "
                    "VALUES (?,?,?,?,?,?,?,0)"
                )
                con.execute(sql, (run_id, metric_id, signal, val_num, None, details, source))
                written += 1
    finally:
        con.close()

    print(f"[FTD-CSV] Wrote {written} GME FTD observations to DB.")
    return written


# ─────────────────────────── DB write ────────────────────────────

def write_to_db(
    date_results: Dict[str, List[Tuple[str, str, float | None, str, str]]],
    force: bool = False,
    dry_run: bool = False,
) -> int:
    """Insert historical observations. Returns count of rows written."""
    if dry_run:
        total = sum(len(v) for v in date_results.values())
        print(f"[dry-run] Would write {total} observations across {len(date_results)} dates.")
        return total

    db_init()
    con = db_connect()
    written = 0

    try:
        with con:
            for date_str, rows in sorted(date_results.items()):
                d = dt.date.fromisoformat(date_str)
                run_id = db_get_or_create_run(con, d)

                for (metric_name, signal, val_num, details, source) in rows:
                    metric_id = db_get_metric_id(con, metric_name)
                    if force:
                        con.execute(
                            """INSERT OR REPLACE INTO observations
                               (run_id, metric_id, signal, value_num, value_text, details, source, is_stale)
                               VALUES (?,?,?,?,?,?,?,0)""",
                            (run_id, metric_id, signal, val_num, None, details, source),
                        )
                    else:
                        con.execute(
                            """INSERT OR IGNORE INTO observations
                               (run_id, metric_id, signal, value_num, value_text, details, source, is_stale)
                               VALUES (?,?,?,?,?,?,?,0)""",
                            (run_id, metric_id, signal, val_num, None, details, source),
                        )
                    written += 1
    finally:
        con.close()

    return written


# ─────────────────────────── main ────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="MarketWatcher historical data backfill")
    parser.add_argument("--start",    default=DEFAULT_START,
                        help=f"Start date ISO (default: {DEFAULT_START})")
    parser.add_argument("--end",      default=DEFAULT_END,
                        help=f"End date ISO (default: {DEFAULT_END})")
    parser.add_argument("--force",    action="store_true",
                        help="Overwrite existing observations (default: skip)")
    parser.add_argument("--dry-run",  action="store_true",
                        help="Count rows without writing")
    parser.add_argument("--verbose",  action="store_true",
                        help="Print per-date signal counts")
    parser.add_argument("--no-fred",  action="store_true")
    parser.add_argument("--no-yahoo", action="store_true")
    parser.add_argument("--no-cftc",  action="store_true")
    parser.add_argument("--no-altme", action="store_true")
    parser.add_argument("--no-defi",  action="store_true")
    parser.add_argument("--ftd-csv",  default=None, metavar="PATH",
                        help="Path to GME FTD CSV (settlement,ftd,price,notional,...) — loads alongside main backfill")
    args = parser.parse_args()

    start, end = args.start, args.end
    bday_idx = pd.bdate_range(start=start, end=end)

    print(f"\n[*] MarketWatcher Historical Backfill")
    print(f"[*] Range: {start} to {end}  ({len(bday_idx)} business days)")
    print(f"[*] Mode : {'DRY-RUN' if args.dry_run else 'FORCE-WRITE' if args.force else 'FILL-GAPS'}")
    print("=" * 64)

    # ── Fetch all data ─────────────────────────────────────────
    fred_data: Dict[str, pd.Series] = {}
    yf_data:   Dict[str, pd.Series] = {}
    cot_dfs:   Dict[str, pd.DataFrame] = {}
    altme_s    = pd.Series(dtype=float)
    defi_s     = pd.Series(dtype=float)

    if not args.no_fred:
        fred_data = fetch_fred_bulk(start, end)
    if not args.no_yahoo:
        yf_data = fetch_yf_bulk(start, end)
    if not args.no_cftc:
        print(f"[CFTC]  Fetching {len(COT_CONTRACTS)} contracts ...")
        cot_dfs = fetch_cftc_historical(start, end)
    if not args.no_altme:
        print("[alt.me] Fetching Crypto Fear & Greed ...")
        altme_s = fetch_altme(start, end)
    if not args.no_defi:
        print("[DeFi]  Fetching DeFiLlama TVL history ...")
        defi_s = fetch_defi_llama(start, end)

    # ── Build derived series ───────────────────────────────────
    print(f"\n[*] Computing derived series ...")
    derived = build_derived(fred_data, yf_data, bday_idx)

    # ── Compute signals per business day ───────────────────────
    print(f"[*] Computing signals for {len(bday_idx)} business days ...")
    date_results: Dict[str, List] = {}
    skipped_dates = 0

    for date in bday_idx:
        rows = compute_signals(date, fred_data, derived, cot_dfs, altme_s, defi_s)
        if not rows:
            skipped_dates += 1
            continue
        date_str = date.date().isoformat()
        date_results[date_str] = rows
        if args.verbose:
            n_red   = sum(1 for r in rows if r[1] == "RED")
            n_amber = sum(1 for r in rows if r[1] == "AMBER")
            print(f"  {date_str}: {len(rows)} metrics, {n_red} RED, {n_amber} AMBER")

    total_obs = sum(len(v) for v in date_results.values())
    print(f"[*] {len(date_results)} dates with data ({skipped_dates} empty skipped)")
    print(f"[*] {total_obs} total observations to write")

    # ── Write to DB ────────────────────────────────────────────
    print(f"\n[*] Writing to database ...")
    written = write_to_db(date_results, force=args.force, dry_run=args.dry_run)

    # ── GME FTD CSV (optional) ─────────────────────────────────
    ftd_written = 0
    if args.ftd_csv:
        print(f"\n[*] Loading GME FTD history from {args.ftd_csv} ...")
        ftd_written = load_ftd_csv(
            args.ftd_csv, start=start, end=end,
            force=args.force, dry_run=args.dry_run,
        )

    print("=" * 64)
    print(f"[+] Done. {written} observations {'would be ' if args.dry_run else ''}written.")
    if ftd_written:
        print(f"    + {ftd_written} GME FTD observations from CSV.")
    print(f"    Metrics now have up to {len(bday_idx)} days of history.")
    print(f"\n    Tip: run the dashboard to see the Analytics tab time series.")
    print(f"         python tools/scraper_health.py  to verify source health.\n")


if __name__ == "__main__":
    main()
