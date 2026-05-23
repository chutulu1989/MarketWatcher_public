"""
fetchers/_rates.py — financial data fetchers: FRED, NY Fed, Yahoo/stooq,
COT, commodities, withholding tax, CME FedWatch, CIP proxy.
Also includes get_cuts_priced_in and get_bank_stress_proxy (FRED-dependent).
"""
from __future__ import annotations
import math, re, time, datetime as dt
from io import StringIO
from pathlib import Path
from typing import Optional, Dict, Any, Tuple, List

import pandas as pd
import yfinance as yf
import nasdaqdatalink as ndl
import requests

from db import (
    Signal, max_level, extract_first_number, bps, fmt_usd,
    last_value, last_two_values, recent_days, _safe_float, _z_score,
    _log_fetch_error, _log_fetch_ok,
)
from ._config import (
    _session, fred, _stale_metrics, QUANDL_API_KEY, EIA_API_KEY,
    NYF_BASE, FISCAL_DATA_BASE, CFTC_BASE, HTTP_TIMEOUT,
    ROOT, DATA_DIR, _today, _next_ua, _next_identified_ua,
    _nyf_json, _last_bdays, load_osint_config,
)

# ---------- Data Fetchers ----------

def get_fred_value(series_id: str, lookback_days: int = 400) -> float | None:
    if not fred:
        return None
    try:
        s = fred.get_series(series_id, observation_start=recent_days(lookback_days))
        val = last_value(s)
        if val is not None:
            _log_fetch_ok(f"FRED:{series_id}")
        return val
    except Exception as exc:
        _log_fetch_error(f"FRED:{series_id}", exc)
        return None

def get_move_index() -> float | None:
    """ICE BofA MOVE Index via Yahoo Finance ^MOVE.
    FRED does not carry this series — go straight to Yahoo to avoid a logged error
    on every run. Skips data older than 4 calendar days."""
    try:
        h = yf.Ticker("^MOVE").history(period="5d")["Close"].dropna()
        if h.empty:
            return None
        last_date = h.index[-1].date()
        if (_today() - last_date).days > 4:
            return None
        return float(h.iloc[-1])
    except Exception as exc:
        _log_fetch_error("Yahoo:^MOVE", exc)
        return None

def get_nfci() -> float | None:
    return get_fred_value("NFCI")

def get_stlfsi() -> float | None:
    return get_fred_value("STLFSI4")

def get_baa10y_spread() -> float | None:
    val = get_fred_value("BAA10Y")
    return None if val is None else val * 100   # % -> bps

def get_usd_index() -> float | None:
    return get_fred_value("DTWEXBGS")

def _rrp_ops_by_date() -> list:
    """ON RRP ops grouped by date from NY Fed lastTwoWeeks endpoint.
    Returns list of {date, total (raw USD), counterparties} sorted ascending."""
    j = _nyf_json("/api/rp/reverserepo/all/results/lastTwoWeeks.json", {})
    if not j:
        return []
    ops = (j.get("repo") or {}).get("operations") or []
    if not isinstance(ops, list) or not ops:
        return []
    by_date: dict = {}
    for op in ops:
        if op.get("operationType") != "Reverse Repo":
            continue
        date = op.get("operationDate", "")
        if not date:
            continue
        amt = op.get("totalAmtAccepted")
        if amt is None:
            continue
        try:
            raw = float(amt)
        except Exception:
            continue
        if date not in by_date:
            by_date[date] = {"date": date, "total": 0.0, "counterparties": 0}
        by_date[date]["total"] += raw
        cpty = op.get("acceptedCpty")
        if cpty is not None:
            try:
                by_date[date]["counterparties"] = max(by_date[date]["counterparties"], int(cpty))
            except Exception:
                pass
    return sorted(by_date.values(), key=lambda x: x["date"])


def get_rrp_total_and_counterparties() -> Dict[str, Any]:
    """ON RRP total accepted (USD) and counterparty count.
    Primary: NY Fed lastTwoWeeks (same-day). FRED fallback: RRPONTSYD."""
    out: Dict[str, Any] = {
        "rrp_total": None, "rrp_counterparties": None,
        "rrp_1d_delta": None, "rrp_wow_pct": None,
    }
    ops = _rrp_ops_by_date()
    if ops:
        latest = ops[-1]
        out["rrp_total"] = latest["total"]
        if latest["counterparties"]:
            out["rrp_counterparties"] = latest["counterparties"]
        if len(ops) >= 2:
            out["rrp_1d_delta"] = latest["total"] - ops[-2]["total"]
        if len(ops) >= 6:
            wow_ref = ops[-6]["total"]
            if wow_ref:
                out["rrp_wow_pct"] = (latest["total"] / wow_ref - 1.0) * 100.0
        _log_fetch_ok("NYFed:RRP")
        return out
    # FRED fallback
    _stale_metrics.add("RRP total & counterparties")
    if not fred:
        return out
    try:
        rrp = fred.get_series("RRPONTSYD", observation_start=recent_days(14))
        val_billions = last_value(rrp)
        out["rrp_total"] = None if val_billions is None else val_billions * 1e9
        _log_fetch_ok("FRED:RRPONTSYD")
    except Exception as exc:
        _log_fetch_error("FRED:RRPONTSYD", exc)
    for candidate in ["RRPONTSYCN", "RRPONTSYDCOUNT", "RRPONTSYCT", "RRPONTSYCP"]:
        if out["rrp_counterparties"] is None:
            try:
                c = fred.get_series(candidate, observation_start=recent_days(14))
                out["rrp_counterparties"] = last_value(c)
            except Exception:
                pass
    if out["rrp_counterparties"] is None:
        _log_fetch_error("FRED:RRP_counterparties",
                         Exception("No counterparty count series available on FRED"))
    return out

def get_sofr_effr_spread_bps() -> Optional[float]:
    if not fred:
        return None
    try:
        sofr = fred.get_series("SOFR", observation_start=recent_days(45))
        effr = fred.get_series("EFFR", observation_start=recent_days(45))
        df   = pd.concat([sofr.rename("SOFR"), effr.rename("EFFR")], axis=1).dropna()
        if df.empty:
            return None
        return float((df["SOFR"].iloc[-1] - df["EFFR"].iloc[-1]) * 100.0)
    except Exception as exc:
        _log_fetch_error("FRED:SOFR-EFFR", exc)
        return None

def get_srf_usage_total() -> Optional[float]:
    """Standing Repo Facility usage (total accepted, USD) for the latest op day.
    Primary: documented /api/rp/repo endpoint (Full Allotment = SRF)."""
    j = _nyf_json("/api/rp/repo/all/results/latest.json", {})
    if j:
        ops = (j.get("repo") or {}).get("operations") or []
        if isinstance(ops, list) and ops:
            total = 0.0
            found = False
            for op in ops:
                amt = op.get("totalAmtAccepted")
                if amt is not None:
                    try:
                        total += float(amt)
                        found = True
                    except Exception:
                        pass
            if found:
                return total
    # Legacy guessed paths as fallback
    start, end = _last_bdays(14)
    candidates = [
        ("/api/repo/srf/results/search.json",   {"startDate": start, "endDate": end}),
        ("/api/repo/srf/search.json",            {"startDate": start, "endDate": end}),
        ("/api/repo/operations/search.json",     {"startDate": start, "endDate": end, "opType": "SRF"}),
    ]
    for path, params in candidates:
        j = _nyf_json(path, params)
        if not j:
            continue
        ops = (j.get("srf") or j.get("operations") or j.get("results") or [])
        if not isinstance(ops, list) or not ops:
            continue
        try:
            valid_ops = [x for x in ops if x.get("operationDate") or x.get("tradeDate")]
            if not valid_ops:
                continue
            last = max(valid_ops, key=lambda x: x.get("operationDate") or x.get("tradeDate") or "")
            for fld in ("totalAmtAccepted", "totalAccepted", "total_accepted", "accepted",
                        "totalAmtSubmitted"):
                raw = last.get(fld)
                if raw is not None:
                    v = float(raw)
                    return v * 1e6 if v < 1e6 else v
        except Exception:
            continue
    return None

def get_vix_futures_m1_m2() -> Dict[str, Optional[float]]:
    """Prefer Nasdaq Data Link continuous futures (CBOE VX1/VX2).
    Falls back to spot VIX vs VIX3M if no key is configured."""
    out: Dict[str, Any] = {"m1": None, "m2": None, "fallback": False}
    if QUANDL_API_KEY:
        try:
            v1 = ndl.get("CHRIS/CBOE_VX1", rows=1)
            v2 = ndl.get("CHRIS/CBOE_VX2", rows=1)
            out["m1"] = float(pd.DataFrame(v1)["Settle"].iloc[-1])
            out["m2"] = float(pd.DataFrame(v2)["Settle"].iloc[-1])
            return out
        except Exception as exc:
            _log_fetch_error("NDL:CHRIS/CBOE_VX1-VX2", exc)
    try:
        vix   = yf.Ticker("^VIX").history(period="5d")["Close"].dropna()
        vix3m = yf.Ticker("^VIX3M").history(period="5d")["Close"].dropna()
        if not vix.empty and not vix3m.empty:
            out["m1"]       = float(vix.iloc[-1])
            out["m2"]       = float(vix3m.iloc[-1])
            out["fallback"] = True
            _stale_metrics.add("VIX curve (M1 vs M2)")
    except Exception as exc:
        _log_fetch_error("Yahoo:^VIX/^VIX3M", exc)
    return out

def _nyf_sec_lending_ops(days_back: int) -> list:
    """Fetch SOMA securities lending ops. Primary: documented lastTwoWeeks endpoint."""
    j = _nyf_json("/api/seclending/all/results/summary/lastTwoWeeks.json", {})
    if j:
        ops = (j.get("seclending") or {}).get("operations") or []
        if isinstance(ops, list) and ops:
            lending = [o for o in ops if o.get("operationType") == "Securities Lending"]
            if lending:
                return lending
    # Legacy guessed paths as fallback
    start, end = _last_bdays(days_back)
    candidates = [
        ("/api/soma/securitieslending/results/search.json",    {"startDate": start, "endDate": end}),
        ("/api/omo/securitieslending/search.json",             {"startDate": start, "endDate": end}),
        ("/api/omo/securitieslending/operations/search.json",  {"startDate": start, "endDate": end}),
        ("/api/soma/securitieslending/operations/search.json", {"startDate": start, "endDate": end}),
    ]
    for path, params in candidates:
        j = _nyf_json(path, params)
        if not j:
            continue
        ops = j.get("securitiesLending") or j.get("operations") or j.get("results") or []
        if isinstance(ops, list) and ops:
            return ops
    return []


def _nyf_sec_lending_val(op: dict) -> Optional[float]:
    for fld in ("totalParAmtAccepted", "totalAmtAccepted", "totalAccepted",
                "total_accepted", "accepted", "amount"):
        raw = op.get(fld)
        if raw is not None:
            try:
                v = float(raw)
                return v * 1e6 if v < 1e6 else v
            except Exception:
                pass
    return None


def get_fed_securities_lending() -> Optional[float]:
    """SOMA Securities Lending accepted (USD) for the latest session."""
    ops = _nyf_sec_lending_ops(30)
    if not ops:
        return None
    try:
        valid_ops = [x for x in ops if x.get("operationDate") or x.get("tradeDate")]
        if not valid_ops:
            return None
        last = max(valid_ops, key=lambda x: x.get("operationDate") or x.get("tradeDate") or "")
        return _nyf_sec_lending_val(last)
    except Exception:
        return None


def get_fed_securities_lending_ma30() -> Optional[float]:
    """30-day simple average of SOMA Sec Lending accepted (USD)."""
    ops  = _nyf_sec_lending_ops(45)
    vals = [v for o in ops for v in [_nyf_sec_lending_val(o)] if v is not None]
    if not vals:
        return None
    return sum(vals[-30:]) / min(30, len(vals))


def get_primary_dealer_net_ust() -> Optional[float]:
    """NY Fed primary dealer net UST position (millions). Negative = net short duration."""
    start, end = _last_bdays(14)
    candidates = [
        ("/api/pd/get/all/dealer_positions.json", {"startDate": start, "endDate": end}),
        ("/api/pd/list/dealer_positions.json",    {"startDate": start, "endDate": end}),
    ]
    for path, params in candidates:
        j = _nyf_json(path, params)
        if not j:
            continue
        rows = j.get("pd") or j.get("dealerPositions") or j.get("results") or []
        if not isinstance(rows, list) or not rows:
            continue
        try:
            valid_rows = [x for x in rows if x.get("asOfDate") or x.get("date")]
            if not valid_rows:
                continue
            last = max(valid_rows, key=lambda x: x.get("asOfDate") or x.get("date") or "")
            for fld in ("netUSTreasuries", "netUST", "net_ust", "netPosition"):
                raw = last.get(fld)
                if raw is not None:
                    return float(raw)
        except Exception:
            continue
    return None

def _nyf_rate_rec(rate_type: str, secured: bool = True) -> Optional[Dict]:
    """Fetch latest NY Fed reference rate record. Returns raw dict or None."""
    seg = "secured" if secured else "unsecured"
    j = _nyf_json(f"/api/rates/{seg}/{rate_type}/last/1.json", {})
    if not j:
        return None
    rows = j.get("refRates", [])
    return rows[0] if rows else None


def get_sofr_volume_b() -> Optional[float]:
    """SOFR daily notional volume in billions (repo market depth indicator)."""
    rec = _nyf_rate_rec("sofr", secured=True)
    if rec is None:
        return None
    v = rec.get("volumeInBillions")
    return float(v) if v is not None else None


def get_sofr_bgcr_tgcr() -> Dict[str, Optional[float]]:
    """Fetch SOFR, BGCR, TGCR rates + volumes in one logical call."""
    out: Dict[str, Optional[float]] = {
        "sofr": None, "bgcr": None, "tgcr": None,
        "bgcr_vol": None, "tgcr_vol": None,
    }
    for key, rtype, secured in [
        ("sofr", "sofr", True), ("bgcr", "bgcr", True), ("tgcr", "tgcr", True),
    ]:
        rec = _nyf_rate_rec(rtype, secured=secured)
        if rec:
            out[key] = rec.get("percentRate")
            if key in ("bgcr", "tgcr"):
                out[f"{key}_vol"] = rec.get("volumeInBillions")
    return out


def get_ust_repo_fails() -> Optional[float]:
    """NY Fed daily UST fails-to-deliver/receive (USD). 3-path fallback chain."""
    start, end = _last_bdays(5)
    params = {"startDate": start, "endDate": end, "format": "json"}
    paths = [
        "/api/fails/results/search.json",
        "/api/fails/search.json",
        "/api/marketshare/results/fails/search.json",
    ]
    for path in paths:
        j = _nyf_json(path, params)
        if not j:
            continue
        rows = j.get("fails") or j.get("results") or j.get("data") or []
        if not isinstance(rows, list) or not rows:
            continue
        try:
            valid_rows = [x for x in rows
                         if x.get("effectiveDate") or x.get("tradeDate") or x.get("date")]
            if not valid_rows:
                continue
            last = max(valid_rows,
                       key=lambda x: x.get("effectiveDate") or x.get("tradeDate") or x.get("date") or "")
            for fld in ("fails", "totalFails", "failsAmount", "amount", "value"):
                raw = last.get(fld)
                if raw is not None:
                    return float(raw)
        except Exception:
            continue
    return None


def get_hy_oas() -> Optional[float]:
    if not fred:
        return None
    try:
        hy = fred.get_series("BAMLH0A0HYM2", observation_start=recent_days(60))
        return last_value(hy)
    except Exception as exc:
        _log_fetch_error("FRED:BAMLH0A0HYM2", exc)
        return None

def get_intraday_moves_tlt_tnx() -> Dict[str, Optional[float]]:
    out: Dict[str, Optional[float]] = {"tlt_pct": None, "tnx_bps": None}
    try:
        h_tlt = yf.Ticker("TLT").history(period="2d", interval="1d")
        if not h_tlt.empty:
            row = h_tlt.iloc[-1]
            out["tlt_pct"] = float((row["Close"] / row["Open"] - 1.0) * 100.0)
    except Exception as exc:
        _log_fetch_error("Yahoo:TLT", exc)
    try:
        h_tnx = yf.Ticker("^TNX").history(period="2d", interval="1d")
        if not h_tnx.empty and h_tnx.shape[0] >= 2:
            prev  = h_tnx["Close"].iloc[-2]
            last  = h_tnx["Close"].iloc[-1]
            out["tnx_bps"] = bps((float(last - prev) / 10.0) / 100.0)
        elif not h_tnx.empty:
            row = h_tnx.iloc[-1]
            out["tnx_bps"] = bps((float(row["Close"] - row["Open"]) / 10.0) / 100.0)
    except Exception as exc:
        _log_fetch_error("Yahoo:^TNX", exc)
    return out

def get_microstructure_flags() -> Dict[str, Any]:
    """Stub hooks for exchange microstructure -- wire Polygon/IEX/FINRA TRF here."""
    return {
        "odd_closes":        None,
        "dark_pool_premium": None,
        "notes":             "Connect Polygon/IEX/Quiver/FINRA TRF here.",
    }

def _fetch_stooq_jgb10y(days_back: int = 60) -> Optional[pd.Series]:
    """Fetch JGB 10Y yield (daily) from stooq.com. Ticker '10jpyb.b'."""
    try:
        d1 = (_today() - dt.timedelta(days=days_back)).strftime("%Y%m%d")
        d2 = _today().strftime("%Y%m%d")
        url = f"https://stooq.com/q/d/l/?s=10jpyb.b&d1={d1}&d2={d2}&i=d"
        resp = _session.get(url, timeout=HTTP_TIMEOUT)
        if not resp.ok:
            return None
        text = resp.text.strip()
        if not text or "Brak danych" in text or text.startswith("<"):
            return None
        df = pd.read_csv(StringIO(text))
        col_map = {c.lower(): c for c in df.columns}
        date_col  = col_map.get("date")
        close_col = col_map.get("close")
        if date_col is None or close_col is None:
            return None
        df[date_col] = pd.to_datetime(df[date_col], errors="coerce")
        df = df.dropna(subset=[date_col, close_col]).sort_values(date_col)
        if df.empty:
            return None
        return df.set_index(date_col)[close_col]
    except Exception as exc:
        _log_fetch_error("stooq:10jpyb.b", exc)
        return None


def get_jp10y() -> float | None:
    """Japan 10Y government bond yield (daily).
    Primary: stooq.com. Fallback: FRED IRLTLT01JPM156N (monthly)."""
    s = _fetch_stooq_jgb10y(days_back=10)
    if s is not None and not s.empty:
        last_date = s.index[-1].date()
        if (_today() - last_date).days <= 5:
            return float(s.iloc[-1])
    return get_fred_value("IRLTLT01JPM156N")

def get_usdjpy() -> float | None:
    try:
        h = yf.Ticker("JPY=X").history(period="7d")["Close"].dropna()
        return float(h.iloc[-1]) if not h.empty else None
    except Exception as exc:
        _log_fetch_error("Yahoo:JPY=X", exc)
        return None

def get_usdjpy_daily_pct() -> float | None:
    try:
        h = yf.Ticker("JPY=X").history(period="10d")["Close"].dropna()
        if len(h) < 2:
            return None
        return float((h.iloc[-1] / h.iloc[-2] - 1.0) * 100.0)
    except Exception as exc:
        _log_fetch_error("Yahoo:JPY=X(pct)", exc)
        return None

def get_us10y_jp10y_spread_bps() -> float | None:
    us10y = get_fred_value("DGS10")
    jp10y = get_jp10y()
    if us10y is None or jp10y is None:
        return None
    return float((us10y - jp10y) * 100.0)

def get_tga_balance() -> float | None:
    """Treasury General Account balance (WTREGEN), millions -> dollars."""
    val = get_fred_value("WTREGEN", lookback_days=30)
    return None if val is None else val * 1e6

def get_bank_reserves() -> float | None:
    """Reserve balances with Federal Reserve Banks (WRESBAL), millions -> dollars."""
    val = get_fred_value("WRESBAL", lookback_days=30)
    return None if val is None else val * 1e6

def get_obfr_effr_spread_bps() -> float | None:
    """OBFR minus EFFR in bps."""
    obfr = get_fred_value("OBFR")
    effr = get_fred_value("EFFR")
    if obfr is None or effr is None:
        return None
    return float((obfr - effr) * 100.0)

def get_ig_oas() -> float | None:
    """ICE BofA US Corporate (IG) OAS (BAMLC0A0CM), percent."""
    return get_fred_value("BAMLC0A0CM")

def get_cp_ted_spread_bps() -> float | None:
    """3M AA financial CP rate minus 3M T-bill (modern TED proxy), bps."""
    cp    = get_fred_value("DCPF3M")
    tbill = get_fred_value("DTB3")
    if cp is None or tbill is None:
        return None
    return float((cp - tbill) * 100.0)

def get_2s10s_bps() -> float | None:
    """10Y minus 2Y Treasury spread (T10Y2Y), bps. Negative = inverted."""
    val = get_fred_value("T10Y2Y")
    return None if val is None else float(val * 100.0)

def get_3m10y_bps() -> float | None:
    """10Y minus 3M Treasury spread (T10Y3M), bps."""
    val = get_fred_value("T10Y3M")
    return None if val is None else float(val * 100.0)

def get_10y_real_yield() -> float | None:
    """10Y TIPS real yield (DFII10), percent."""
    return get_fred_value("DFII10")

def get_10y_breakeven() -> float | None:
    """10Y breakeven inflation rate (T10YIE), percent."""
    return get_fred_value("T10YIE")

def get_mortgage_10y_spread_bps() -> float | None:
    """30Y mortgage rate minus 10Y Treasury, bps."""
    mort  = get_fred_value("MORTGAGE30US", lookback_days=30)
    ust10 = get_fred_value("DGS10")
    if mort is None or ust10 is None:
        return None
    return float((mort - ust10) * 100.0)

def get_vvix() -> float | None:
    """CBOE VVIX -- volatility of VIX."""
    try:
        h = yf.Ticker("^VVIX").history(period="5d")["Close"].dropna()
        return float(h.iloc[-1]) if not h.empty else None
    except Exception as exc:
        _log_fetch_error("Yahoo:^VVIX", exc)
        return None

def get_skew() -> float | None:
    """CBOE SKEW -- cost of OTM puts vs calls."""
    try:
        h = yf.Ticker("^SKEW").history(period="5d")["Close"].dropna()
        return float(h.iloc[-1]) if not h.empty else None
    except Exception as exc:
        _log_fetch_error("Yahoo:^SKEW", exc)
        return None

def get_vix_front_end() -> Dict[str, Optional[float]]:
    """VIX spot, VIX9D, and VIX1D from Yahoo Finance."""
    out: Dict[str, Optional[float]] = {"vix_spot": None, "vix9d": None, "vix1d": None}
    for key, ticker in [("vix_spot", "^VIX"), ("vix9d", "^VIX9D"), ("vix1d", "^VIX1D")]:
        try:
            h = yf.Ticker(ticker).history(period="5d")["Close"].dropna()
            if not h.empty:
                out[key] = float(h.iloc[-1])
        except Exception as exc:
            _log_fetch_error(f"Yahoo:{ticker}", exc)
    return out

def get_gold() -> Dict[str, Optional[float]]:
    """Gold continuous contract (GC=F) price and daily % change."""
    out: Dict[str, Optional[float]] = {"price": None, "pct_chg": None}
    try:
        h = yf.Ticker("GC=F").history(period="10d")["Close"].dropna()
        if not h.empty:
            out["price"] = float(h.iloc[-1])
        if len(h) >= 2:
            out["pct_chg"] = float((h.iloc[-1] / h.iloc[-2] - 1.0) * 100.0)
    except Exception as exc:
        _log_fetch_error("Yahoo:GC=F", exc)
    return out

def get_em_fx_daily_pct() -> Dict[str, Optional[float]]:
    """USD/TRY and USD/BRL daily % change. EM weakness = global dollar shortage signal."""
    out: Dict[str, Optional[float]] = {"usdtry": None, "usdbrl": None}
    for key, ticker in [("usdtry", "USDTRY=X"), ("usdbrl", "USDBRL=X")]:
        try:
            h = yf.Ticker(ticker).history(period="10d")["Close"].dropna()
            if len(h) >= 2:
                out[key] = float((h.iloc[-1] / h.iloc[-2] - 1.0) * 100.0)
        except Exception as exc:
            _log_fetch_error(f"Yahoo:{ticker}", exc)
    return out

def get_fed_bs_wow_delta() -> Optional[float]:
    """WoW change in Fed total assets (WALCL, millions USD). Negative = QT/drain."""
    if not fred:
        return None
    try:
        s = fred.get_series("WALCL", observation_start=recent_days(30)).dropna()
        if len(s) < 2:
            return None
        return (float(s.iloc[-1]) - float(s.iloc[-2])) * 1e6
    except Exception as exc:
        _log_fetch_error("FRED:WALCL", exc)
        return None

def get_rrp_wow_delta() -> Optional[float]:
    """WoW change in ON RRP (USD, ~5 business days). Primary: NY Fed. FRED fallback."""
    ops = _rrp_ops_by_date()
    if len(ops) >= 6:
        return ops[-1]["total"] - ops[-6]["total"]
    if ops and len(ops) >= 2:
        return ops[-1]["total"] - ops[0]["total"]
    # FRED fallback (weekly cadence, ~1 day lag)
    _stale_metrics.add("RRP weekly velocity")
    if not fred:
        return None
    try:
        s = fred.get_series("RRPONTSYD", observation_start=recent_days(20)).dropna()
        if len(s) < 2:
            return None
        return (float(s.iloc[-1]) - float(s.iloc[-2])) * 1e9
    except Exception as exc:
        _log_fetch_error("FRED:RRPONTSYD(wow)", exc)
        return None

def get_tga_wow_delta() -> Optional[float]:
    """WoW change in TGA (WTREGEN, millions USD). Large rise = reserve drain building."""
    if not fred:
        return None
    try:
        s = fred.get_series("WTREGEN", observation_start=recent_days(30)).dropna()
        if len(s) < 2:
            return None
        return (float(s.iloc[-1]) - float(s.iloc[-2])) * 1e6
    except Exception as exc:
        _log_fetch_error("FRED:WTREGEN(wow)", exc)
        return None

def get_sofr90_effr_spread_bps() -> Optional[float]:
    """90-day SOFR compounded avg minus EFFR (bps). Proxy for FRA-OIS bank funding stress."""
    sofr90 = get_fred_value("SOFR90DAYAVG")
    effr   = get_fred_value("EFFR")
    if sofr90 is None or effr is None:
        return None
    return float((sofr90 - effr) * 100.0)

def get_equity_breadth() -> Dict[str, Optional[float]]:
    """Breadth via RSP/SPY (equal- vs cap-weight) and IWM/SPY (small/large cap)."""
    out: Dict[str, Optional[float]] = {
        "rsp_spy_ratio": None,
        "rsp_spy_1m_pct": None,
        "iwm_spy_1m_pct": None,
    }

    def _hist(ticker: str) -> Optional[pd.Series]:
        try:
            h = yf.Ticker(ticker).history(period="30d")["Close"].dropna()
            return h if not h.empty else None
        except Exception as exc:
            _log_fetch_error(f"Yahoo:{ticker}(breadth)", exc)
            return None

    spy = _hist("SPY")
    if spy is None or len(spy) < 2:
        return out
    for key_ratio, key_pct, ticker in [
        ("rsp_spy_ratio", "rsp_spy_1m_pct", "RSP"),
        (None,            "iwm_spy_1m_pct", "IWM"),
    ]:
        h = _hist(ticker)
        if h is None or len(h) < 2:
            continue
        r_now  = float(h.iloc[-1]) / float(spy.iloc[-1])
        r_prev = float(h.iloc[0])  / float(spy.iloc[0])
        if key_ratio:
            out[key_ratio] = r_now
        out[key_pct] = (r_now / r_prev - 1.0) * 100.0
    return out

def get_spy_pcr() -> Optional[float]:
    """SPY front-month put/call volume ratio from yfinance options chain."""
    try:
        spy   = yf.Ticker("SPY")
        dates = spy.options
        if not dates:
            return None
        chain = spy.option_chain(dates[0])
        put_v  = chain.puts["volume"].dropna().sum()
        call_v = chain.calls["volume"].dropna().sum()
        return float(put_v / call_v) if call_v > 0 else None
    except Exception as exc:
        _log_fetch_error("Yahoo:SPY_PCR", exc)
        return None

def get_jgb_10y_mom_bps() -> Optional[float]:
    """JGB 10Y 30-day change in bps. Primary: stooq. Fallback: FRED monthly."""
    s = _fetch_stooq_jgb10y(days_back=40)
    if s is not None and len(s) >= 2:
        return (float(s.iloc[-1]) - float(s.iloc[0])) * 100.0
    if not fred:
        return None
    try:
        fs = fred.get_series("IRLTLT01JPM156N", observation_start=recent_days(90)).dropna()
        if len(fs) >= 2:
            _stale_metrics.add("JGB 10Y velocity (MoM bps)")
            return (float(fs.iloc[-1]) - float(fs.iloc[-2])) * 100.0
    except Exception as exc:
        _log_fetch_error("FRED:IRLTLT01JPM156N(jgb_mom)", exc)
    return None

def get_nikkei_daily_pct() -> Optional[float]:
    """Nikkei 225 daily % change. Falls when yen surges -- carry unwind confirmation."""
    try:
        h = yf.Ticker("^N225").history(period="10d")["Close"].dropna()
        if len(h) >= 2:
            return float((h.iloc[-1] / h.iloc[-2] - 1.0) * 100.0)
    except Exception as exc:
        _log_fetch_error("Yahoo:^N225", exc)
    return None

def get_eurjpy_daily_pct() -> Optional[float]:
    """EUR/JPY daily % change. Yen strengthening vs EUR as well as USD = systemic carry unwind."""
    try:
        h = yf.Ticker("EURJPY=X").history(period="10d")["Close"].dropna()
        if len(h) >= 2:
            return float((h.iloc[-1] / h.iloc[-2] - 1.0) * 100.0)
    except Exception as exc:
        _log_fetch_error("Yahoo:EURJPY=X", exc)
    return None

def get_tga_daily() -> Optional[float]:
    try:
        r = _session.get(
            f"{FISCAL_DATA_BASE}/accounting/dts/dts_table_1/",
            params={
                "filter": "account_type:eq:Treasury General Account,is_parent_account:eq:true",
                "fields": "record_date,close_today_bal",
                "sort": "-record_date",
                "page[size]": "5",
            },
            timeout=HTTP_TIMEOUT,
        )
        if r.status_code != 200:
            return None
        data = r.json().get("data", [])
        if not data:
            return None
        raw = data[0].get("close_today_bal")
        return float(raw) * 1e6 if raw is not None else None
    except Exception as exc:
        _log_fetch_error("FiscalData:TGA_daily", exc)
        return None


def get_sofr_policy_slope_bps() -> Optional[float]:
    """SOFR 180-day avg minus EFFR in bps. Negative = rate cuts priced into the curve."""
    sofr180 = get_fred_value("SOFR180DAYAVG", lookback_days=10)
    effr    = get_fred_value("EFFR", lookback_days=10)
    if sofr180 is None or effr is None:
        return None
    return (sofr180 - effr) * 100.0


def get_cme_fedwatch_net_cuts() -> Optional[float]:
    """CME FedWatch probability-weighted net rate change (bps) across next 3 FOMC meetings."""
    try:
        r = _session.get(
            "https://www.cmegroup.com/CmeWS/mvc/MeetingProbs/GetLatestProbs.json",
            params={"tc": "ZQ"},
            headers={"Referer": "https://www.cmegroup.com/"},
            timeout=HTTP_TIMEOUT,
        )
        if r.status_code != 200:
            return None
        meetings = r.json().get("meetingProbs", r.json().get("probabilities", []))
        if not meetings:
            return None
        total = 0.0
        counted = 0
        for mtg in meetings[:3]:
            probs = mtg.get("probs") or mtg.get("probabilities") or {}
            if isinstance(probs, list):
                probs = {p.get("label", p.get("change", "0")): p.get("probability", p.get("prob", 0)) for p in probs}
            for delta_str, prob_val in probs.items():
                try:
                    total += float(str(delta_str).replace("+", "")) * float(prob_val) / 100.0
                    counted += 1
                except Exception:
                    continue
        return total if counted > 0 else None
    except Exception as exc:
        _log_fetch_error("CMEGroup:FedWatch", exc)
        return None


_COT_CONTRACTS = {
    "10Y_Treas": "10-YEAR U.S. TREASURY",
    "JPY":       "JAPANESE YEN",
    "SP500":     "E-MINI S&P 500",
    "Gold":      "GOLD",
    "EUR":       "EURO FX",
}

_COT_KW_PAT = re.compile(r"[^A-Za-z0-9 \-]")

def _fetch_cot_series(keyword: str, weeks: int = 156) -> List[float]:
    """Net non-commercial (speculative) position history for a contract keyword."""
    safe_kw = _COT_KW_PAT.sub("", keyword)[:64]
    since   = (_today() - dt.timedelta(weeks=weeks)).isoformat()
    nets    = []
    offset  = 0
    page    = 500
    try:
        while True:
            r = _session.get(
                f"{CFTC_BASE}/6dca-aqww.json",
                params={
                    "$where":  f"report_date_as_yyyy_mm_dd > '{since}' AND upper(market_and_exchange_names) like upper('%{safe_kw}%')",
                    "$order":  "report_date_as_yyyy_mm_dd ASC",
                    "$limit":  str(page),
                    "$offset": str(offset),
                },
                timeout=HTTP_TIMEOUT,
            )
            if r.status_code != 200:
                break
            batch = r.json()
            if not batch:
                break
            for row in batch:
                try:
                    lng = float(row.get("noncomm_positions_long_all") or 0)
                    sht = float(row.get("noncomm_positions_short_all") or 0)
                    nets.append(lng - sht)
                except Exception:
                    continue
            if len(batch) < page:
                break
            offset += page
        return nets
    except Exception as exc:
        _log_fetch_error(f"CFTC:COT:{keyword}", exc)
        return []


def get_cot_positioning() -> Dict[str, Dict[str, Optional[float]]]:
    out: Dict[str, Dict[str, Optional[float]]] = {}
    for key, kw in _COT_CONTRACTS.items():
        history = _fetch_cot_series(kw)
        if len(history) < 4:
            out[key] = {"net": None, "zscore": None}
        else:
            current = history[-1]
            out[key] = {"net": current, "zscore": _z_score(current, history[:-1])}
    return out


def get_treasury_auction_health() -> Dict[str, Dict[str, Optional[float]]]:
    """Latest auction BTC and indirect-bidder % for 2Y, 10Y, 30Y."""
    result: Dict[str, Dict[str, Optional[float]]] = {}
    for tenor, term in [("2Y", "2-Year"), ("10Y", "10-Year"), ("30Y", "30-Year")]:
        result[tenor] = {"btc": None, "indirect_pct": None, "date": None}
        for endpoint in [
            f"{FISCAL_DATA_BASE}/accounting/od/auction_data/",
            f"{FISCAL_DATA_BASE}/accounting/od/securities_auctions/",
        ]:
            try:
                r = _session.get(
                    endpoint,
                    params={
                        "filter": f"security_term:eq:{term}",
                        "sort": "-auction_date",
                        "page[size]": "1",
                    },
                    timeout=HTTP_TIMEOUT,
                )
                if r.status_code != 200:
                    continue
                data = r.json().get("data", [])
                if not data:
                    continue
                row = data[0]
                result[tenor]["date"] = row.get("auction_date") or row.get("issue_date")
                for f in ("bid_to_cover_ratio", "bid_to_cover", "bidToCover"):
                    if row.get(f) is not None:
                        result[tenor]["btc"] = _safe_float(row[f])
                        break
                for f in ("indirect_bid_pct_accepted", "indirect_accepted_pct",
                          "indirect_bid_pct", "indirectBidPct"):
                    if row.get(f) is not None:
                        result[tenor]["indirect_pct"] = _safe_float(row[f])
                        break
                break
            except Exception as exc:
                _log_fetch_error(f"FiscalData:auction/{tenor}", exc)
                continue
    return result


def get_credit_cliff_metrics() -> Dict[str, Optional[float]]:
    """BBB, B, CCC OAS and C&I loan tightening standards from FRED."""
    series = {
        "bbb_oas":  "BAMLC0A4CBBB",
        "b_oas":    "BAMLH0A2HYB",
        "ccc_oas":  "BAMLH0A3HYC",
        "bb_oas":   "BAMLH0A1HYBB",
        "ci_tight": "DRTSCILM",
        "cc_tight": "DRTSCLCC",
    }
    return {k: get_fred_value(v, lookback_days=90) for k, v in series.items()}


def get_ofr_fsi() -> Optional[float]:
    """OFR Financial Stress Index. FRED series discontinued ~2024; fetch from OFR CSV."""
    try:
        resp = _session.get(
            "https://www.financialresearch.gov/financial-stress-index/data/fsi-data-download.csv",
            timeout=HTTP_TIMEOUT,
        )
        if not resp.ok:
            return None
        df = pd.read_csv(StringIO(resp.text))
        col_map = {c.strip().lower(): c for c in df.columns}
        date_col = col_map.get("date")
        fsi_col  = next((col_map[k] for k in col_map if "fsi" in k or "stress" in k), None)
        if date_col is None or fsi_col is None:
            return None
        df[date_col] = pd.to_datetime(df[date_col], errors="coerce")
        df = df.dropna(subset=[date_col, fsi_col]).sort_values(date_col)
        if df.empty:
            return None
        val = float(df[fsi_col].iloc[-1])
        _log_fetch_ok("OFR:FSI")
        return val
    except Exception as exc:
        _log_fetch_error("OFR:FSI", exc)
        return None

def get_anfci() -> Optional[float]:
    return get_fred_value("ANFCI", lookback_days=30)

def get_kcfsi() -> Optional[float]:
    return get_fred_value("KCFSI", lookback_days=30)


def get_initial_claims() -> Dict[str, Optional[float]]:
    return {
        "icsa":   get_fred_value("ICSA",   lookback_days=14),
        "ccsa":   get_fred_value("CCSA",   lookback_days=21),
        "ic4wma": get_fred_value("IC4WSA", lookback_days=14),
    }


def get_vol_risk_premium() -> Optional[float]:
    """VIX / 21-day realized vol of SPY. >2 = expensive protection; <1 = cheap."""
    try:
        h = yf.Ticker("SPY").history(period="30d")["Close"].dropna()
        if len(h) < 10:
            return None
        rets = h.pct_change().dropna()
        realized = float(rets.std() * math.sqrt(252) * 100)
        vix_h = yf.Ticker("^VIX").history(period="5d")["Close"].dropna()
        if vix_h.empty or realized == 0:
            return None
        return float(vix_h.iloc[-1]) / realized
    except Exception as exc:
        _log_fetch_error("Yahoo:VRP(SPY/VIX)", exc)
        return None


def get_skew_slope() -> Optional[float]:
    """SPX implied vol skew: IV of ~95% strike put minus ATM IV."""
    try:
        spx   = yf.Ticker("^SPX")
        dates = spx.options
        if not dates:
            return None
        chain = spx.option_chain(dates[0])
        puts  = chain.puts[["strike", "impliedVolatility"]].dropna()
        spot_h = yf.Ticker("^SPX").history(period="2d")["Close"].dropna()
        if spot_h.empty or puts.empty:
            return None
        spot  = float(spot_h.iloc[-1])
        atm   = puts.iloc[(puts["strike"] - spot).abs().argsort()[:1]]["impliedVolatility"].values[0]
        otm95 = puts.iloc[(puts["strike"] - spot * 0.95).abs().argsort()[:1]]["impliedVolatility"].values[0]
        return float((otm95 - atm) * 100)
    except Exception as exc:
        _log_fetch_error("Yahoo:SPX_skew_slope", exc)
        return None


_CME_MONTH_CODES = {3: "H", 6: "M", 9: "U", 12: "Z"}


def _cme_jpy_target_expiry(min_days: int = 45) -> dt.date:
    """Return the first CME JPY quarterly expiry (Mar/Jun/Sep/Dec) at least min_days
    away. Using 45 days avoids near-expiry amplification: a 25-day contract has a
    14.6x annualization factor that turns a 0.1% spread noise into ~150 bps error."""
    today = _today()
    for year_offset in range(2):
        year = today.year + year_offset
        for month in [3, 6, 9, 12]:
            d = dt.date(year, month, 1)
            first_wed = d + dt.timedelta(days=(2 - d.weekday()) % 7)
            third_wed = first_wed + dt.timedelta(days=14)
            if (third_wed - today).days > min_days:
                return third_wed
    return today + dt.timedelta(days=90)


def get_cip_proxy_bps() -> Optional[float]:
    """CIP deviation proxy using CME JPY futures. Negative = dollar scarcity.
    Uses the first quarterly contract with ≥45 days to expiry to keep the
    annualization factor ≤8x and prevent near-expiry noise amplification."""
    try:
        spot_h = yf.Ticker("JPY=X").history(period="5d", auto_adjust=False)["Close"].dropna()
        if spot_h.empty:
            return None
        usdjpy_spot = float(spot_h.iloc[-1])

        expiry = _cme_jpy_target_expiry(min_days=45)
        days_to_expiry = max((expiry - _today()).days, 1)
        mc = _CME_MONTH_CODES.get(expiry.month, "")
        yr = str(expiry.year)[2:]
        specific = f"6J{mc}{yr}.CME"

        fwd_h = pd.Series(dtype=float)
        for tkr in (specific, "6J=F"):
            try:
                h = yf.Ticker(tkr).history(period="5d", auto_adjust=False)["Close"].dropna()
                if not h.empty:
                    fwd_h = h
                    if tkr == "6J=F":
                        # Front-month fallback — recalculate days with 10-day guard
                        expiry2 = _cme_jpy_target_expiry(min_days=10)
                        days_to_expiry = max((expiry2 - _today()).days, 1)
                    break
            except Exception:
                continue

        if fwd_h.empty:
            return None
        jpy_futures = float(fwd_h.iloc[-1])
        if jpy_futures <= 0:
            return None
        usdjpy_fwd = 1.0 / jpy_futures
        annualization = 365.0 / days_to_expiry
        fwd_premium_pct = (usdjpy_fwd / usdjpy_spot - 1.0) * annualization * 100
        us3m = get_fred_value("DTB3", lookback_days=10)
        jp3m = get_fred_value("IRSTCI01JPM156N", lookback_days=60)
        if us3m is None or jp3m is None:
            return None
        ir_diff = us3m - jp3m
        return (fwd_premium_pct - ir_diff) * 100
    except Exception as exc:
        _log_fetch_error("Yahoo:CIP_proxy", exc)
        return None


def get_wti_weekly_pct() -> Optional[float]:
    """WTI crude 5-day % change. Crash >10% = demand shock signal."""
    try:
        h = yf.Ticker("CL=F").history(period="10d")["Close"].dropna()
        if len(h) < 2:
            return None
        return float((h.iloc[-1] / h.iloc[-5 if len(h) >= 5 else 0] - 1.0) * 100)
    except Exception as exc:
        _log_fetch_error("Yahoo:CL=F(WTI)", exc)
        return get_fred_value("DCOILWTICO", lookback_days=10)


def get_copper_gold_ratio() -> Optional[float]:
    """Copper/Gold ratio. Falling = growth slowdown signal."""
    try:
        cu = yf.Ticker("HG=F").history(period="5d")["Close"].dropna()
        au = yf.Ticker("GC=F").history(period="5d")["Close"].dropna()
        if cu.empty or au.empty:
            return None
        return float(cu.iloc[-1]) / (float(au.iloc[-1]) / 400.0)
    except Exception as exc:
        _log_fetch_error("Yahoo:HG=F/GC=F(ratio)", exc)
        return None


def get_copper_gold_1m_pct() -> Optional[float]:
    """Copper/Gold ratio 1-month % change. Negative = growth pessimism building."""
    try:
        cu = yf.Ticker("HG=F").history(period="35d")["Close"].dropna()
        au = yf.Ticker("GC=F").history(period="35d")["Close"].dropna()
        if len(cu) < 5 or len(au) < 5:
            return None
        ratio_now  = float(cu.iloc[-1])  / float(au.iloc[-1])
        ratio_prev = float(cu.iloc[0])   / float(au.iloc[0])
        return (ratio_now / ratio_prev - 1.0) * 100
    except Exception as exc:
        _log_fetch_error("Yahoo:HG=F/GC=F(1m_pct)", exc)
        return None


def get_euro_hy_oas() -> Optional[float]:
    """ICE BofA Euro HY OAS (BAMLHE00EHYIOAS). Rising = European credit stress."""
    return get_fred_value("BAMLHE00EHYIOAS", lookback_days=60)


def get_emb_lqd_spread() -> Optional[float]:
    """EMB minus LQD 1-month return spread (%). EM sovereign underperformance = dollar shortage."""
    try:
        emb = yf.Ticker("EMB").history(period="35d")["Close"].dropna()
        lqd = yf.Ticker("LQD").history(period="35d")["Close"].dropna()
        if len(emb) < 5 or len(lqd) < 5:
            return None
        emb_ret = (float(emb.iloc[-1]) / float(emb.iloc[0]) - 1.0) * 100
        lqd_ret = (float(lqd.iloc[-1]) / float(lqd.iloc[0]) - 1.0) * 100
        return emb_ret - lqd_ret
    except Exception as exc:
        _log_fetch_error("Yahoo:EMB/LQD_spread", exc)
        return None


# Baltic Dry Index (BDRY ETF proxy -- BDI not available free on FRED/Yahoo)
def _get_bdry_series(days: int = 45) -> Optional[pd.Series]:
    try:
        h = yf.Ticker("BDRY").history(period=f"{days}d", auto_adjust=False)["Close"].dropna()
        return h if not h.empty else None
    except Exception:
        return None


def get_bdi() -> Optional[float]:
    s = _get_bdry_series(10)
    return float(s.iloc[-1]) if s is not None and len(s) else None


def get_bdi_1m_pct() -> Optional[float]:
    s = _get_bdry_series(45)
    if s is None or len(s) < 20:
        return None
    return (float(s.iloc[-1]) / float(s.iloc[-20]) - 1.0) * 100


# Cushing crude inventory (EIA API) -- free key: eia.gov/opendata/register.php
EIA_BASE = "https://api.eia.gov/v2"


def _eia_key() -> str:
    """Env var takes priority; fall back to key stored in osint_config.json."""
    if EIA_API_KEY:
        return EIA_API_KEY
    try:
        return load_osint_config().get("sources", {}).get("cushing_eia", {}).get("api_key", "")
    except Exception:
        return ""


def _get_eia_cushing_series(n: int = 5) -> List[dict]:
    if not _eia_key():
        return []
    try:
        r = _session.get(
            f"{EIA_BASE}/petroleum/stoc/wstk/data/",
            params={
                "api_key":              _eia_key(),
                "facets[duoarea][]":    "Y35NY",
                "facets[product][]":    "EPC0",
                "frequency":            "weekly",
                "data[0]":              "value",
                "sort[0][column]":      "period",
                "sort[0][direction]":   "desc",
                "length":               str(n),
            },
            timeout=HTTP_TIMEOUT,
        )
        if r.status_code != 200:
            return []
        return r.json().get("response", {}).get("data", [])
    except Exception as exc:
        _log_fetch_error("EIA:Cushing_inventory", exc)
        return []


def get_cushing_inventory_mb() -> Optional[float]:
    rows = _get_eia_cushing_series(2)
    if not rows:
        return None
    try:
        return float(rows[0]["value"]) / 1000
    except (KeyError, TypeError, ValueError):
        return None


def get_cushing_wow_delta() -> Optional[float]:
    rows = _get_eia_cushing_series(3)
    if len(rows) < 2:
        return None
    try:
        return (float(rows[0]["value"]) - float(rows[1]["value"])) / 1000
    except (KeyError, TypeError, ValueError):
        return None


def score_cushing(mb: Optional[float], wow_delta: Optional[float]) -> Signal:
    if mb is None:
        if not _eia_key():
            return Signal("N/A", "Cushing inventory: add EIA_API_KEY to .env or OSINT CONFIG tab (free: eia.gov/opendata/register.php)")
        return Signal("N/A", "Cushing inventory unavailable (EIA API error)")
    chg = f" ({wow_delta:+.1f}M bbl WoW)" if wow_delta is not None else ""
    if mb > 65:
        return Signal("AMBER", f"Cushing {mb:.1f}M bbl{chg} (>85% capacity -- price collapse risk)")
    if mb < 25:
        return Signal("RED",   f"Cushing {mb:.1f}M bbl{chg} (<33% capacity -- supply shock risk)")
    return Signal("GREEN", f"Cushing {mb:.1f}M bbl{chg}")


# DTS withholding tax receipts
def _get_dts_withholding_raw(days: int = 25) -> List[float]:
    """Fetch daily withholding tax deposits from DTS. Returns list of values (millions)."""
    since = (_today() - dt.timedelta(days=days)).isoformat()
    for table in ("dts_table_3a", "dts_table_3"):
        try:
            r = _session.get(
                f"{FISCAL_DATA_BASE}/accounting/dts/{table}/",
                params={
                    "filter": (
                        "type_transaction_desc:eq:Taxes-Employment and Individual Income Taxes,"
                        f"record_date:gte:{since}"
                    ),
                    "fields": "record_date,today_deposit",
                    "sort": "record_date",
                    "page[size]": "50",
                },
                timeout=HTTP_TIMEOUT,
            )
            if r.status_code != 200:
                continue
            data = r.json().get("data", [])
            if not data:
                r2 = _session.get(
                    f"{FISCAL_DATA_BASE}/accounting/dts/{table}/",
                    params={
                        "filter": f"record_date:gte:{since}",
                        "fields": "record_date,today_deposit,transaction_type",
                        "sort": "record_date",
                        "page[size]": "100",
                    },
                    timeout=HTTP_TIMEOUT,
                )
                if r2.status_code != 200:
                    continue
                data = [
                    row for row in r2.json().get("data", [])
                    if "employ" in str(row.get("transaction_type", "")).lower()
                    or "individual" in str(row.get("transaction_type", "")).lower()
                    or "withheld" in str(row.get("transaction_type", "")).lower()
                ]
            vals = []
            for row in data:
                raw = row.get("today_deposit")
                if raw is not None:
                    try:
                        vals.append(float(str(raw).replace(",", "")))
                    except (ValueError, TypeError):
                        pass
            if vals:
                return vals
        except Exception as exc:
            _log_fetch_error(f"FiscalData:DTS_withholding/{table}", exc)
            continue
    return []


def get_withholding_tax_wow_pct() -> Optional[float]:
    """Rolling 20-day sum of withheld tax WoW % change. Negative = employment contracting."""
    try:
        vals = _get_dts_withholding_raw(days=35)
        if len(vals) < 14:
            return None
        this_week  = sum(vals[-7:])
        prior_week = sum(vals[-14:-7])
        if prior_week == 0:
            return None
        return (this_week / prior_week - 1.0) * 100
    except Exception:
        return None


# FRED-dependent macro functions (moved here from _osint to avoid cross-submodule import)

def get_cuts_priced_in() -> Optional[float]:
    """Number of 25bp cuts priced in over 3-month horizon via SOFR90DAYAVG vs EFFR."""
    effr    = get_fred_value("EFFR",         lookback_days=5)
    sofr_3m = get_fred_value("SOFR90DAYAVG", lookback_days=5)
    if effr is None or sofr_3m is None:
        return None
    return (effr - sofr_3m) / 0.25


def get_bank_stress_proxy() -> Dict[str, Optional[float]]:
    """XLF 30d implied vol / 30d realized vol ratio, plus FRED deposit flow."""
    result: Dict[str, Optional[float]] = {"iv_rv_ratio": None, "deposit_wow_pct": None}
    try:
        xlf  = yf.Ticker("XLF")
        hist = xlf.history(period="45d", auto_adjust=True)["Close"].dropna()
        if len(hist) >= 20:
            rv_30d = hist.pct_change().dropna().tail(20).std() * (252 ** 0.5) * 100
            opts = xlf.options
            if opts:
                exp   = opts[0]
                chain = xlf.option_chain(exp)
                atm_idx = (chain.calls["strike"] - float(hist.iloc[-1])).abs().idxmin()
                iv_30d  = chain.calls.loc[atm_idx, "impliedVolatility"] * 100
                if rv_30d > 0:
                    result["iv_rv_ratio"] = iv_30d / rv_30d
    except Exception as exc:
        _log_fetch_error("Yahoo:XLF_IV_RV", exc)
    try:
        if fred:
            dep_series = fred.get_series("DPSACBW027SBOG", observation_start=recent_days(60))
            dep_cur, dep_prev = last_two_values(dep_series)
            if dep_cur is not None and dep_prev is not None and dep_prev != 0:
                result["deposit_wow_pct"] = (dep_cur / dep_prev - 1.0) * 100
    except Exception as exc:
        _log_fetch_error("FRED:DPSACBW027SBOG", exc)
    return result
