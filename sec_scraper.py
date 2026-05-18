#!/usr/bin/env python3
"""
sec_scraper.py — SEC EDGAR financial scraper for MarketWatcher
Fetches 10-K / 10-Q filings and XBRL financial data, stores in marketwatcher.db.

Usage:
    py sec_scraper.py               # scrape + print summary
    py sec_scraper.py --summary     # print summary only (no scrape)
    py sec_scraper.py --ticker GME  # future: specify ticker (GME default)
"""

import os
import sys
import sqlite3
import datetime as dt
import time
import json
import re
import argparse
from pathlib import Path
from typing import Optional, Dict, List, Tuple, Any

try:
    import requests
except ImportError:
    sys.exit("requests not installed — run: pip install requests")

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).parent / ".env")
except ImportError:
    pass

# ─── Config ──────────────────────────────────────────────────────────────────
DB_PATH     = Path(__file__).parent / "marketwatcher.db"
EDGAR_API   = "https://data.sec.gov"
USER_AGENT  = os.getenv("APP_USER_AGENT", "MarketWatcher/1.0 research@example.com")   # SEC requires real contact
REQUEST_DELAY = 0.5          # seconds between API calls (SEC allows ≤10/sec)
MAX_FILINGS   = 20           # most recent N 10-K + 10-Q combined

# Company registry — extensible for future tickers
COMPANIES = {
    "GME": {
        "cik":    "0001326380",
        "name":   "GameStop Corp.",
        "forms":  ("10-K", "10-Q"),
    },
    "HBI": {
        "cik":    "0001359841",
        "name":   "Hanesbrands Inc.",
        "forms":  ("10-K", "10-Q"),
    },
}

# ─── XBRL concepts to extract ─────────────────────────────────────────────────
# Format: {our_label: [xbrl_concept, fallback_concept, ...]} — first match wins
CONCEPTS: Dict[str, List[str]] = {
    # Income statement
    "revenue":          ["Revenues",
                         "RevenueFromContractWithCustomerExcludingAssessedTax",
                         "SalesRevenueNet"],
    "cogs":             ["CostOfRevenue", "CostOfGoodsSold",
                         "CostOfGoodsAndServicesSold"],
    "gross_profit":     ["GrossProfit"],
    "sga_expense":      ["SellingGeneralAndAdministrativeExpense"],
    "operating_income": ["OperatingIncomeLoss"],
    "net_income":       ["NetIncomeLoss"],
    "eps_basic":        ["EarningsPerShareBasic"],
    "eps_diluted":      ["EarningsPerShareDiluted"],
    # Cash flow
    "op_cashflow":      ["NetCashProvidedByUsedInOperatingActivities"],
    "capex":            ["PaymentsToAcquirePropertyPlantAndEquipment"],
    # Balance sheet
    "cash":             ["CashAndCashEquivalentsAtCarryingValue",
                         "CashCashEquivalentsAndShortTermInvestments"],
    "short_investments":["ShortTermInvestments", "MarketableSecurities",
                         "AvailableForSaleSecurities"],
    "inventory":        ["InventoryNet"],
    "total_assets":     ["Assets"],
    "total_liabilities":["Liabilities"],
    "long_term_debt":   ["LongTermDebt", "LongTermDebtNoncurrent"],
    "stockholders_eq":  ["StockholdersEquity",
                         "StockholdersEquityAttributableToParent"],
    "shares_outstanding":["CommonStockSharesOutstanding"],
    # Crypto / BTC (ASU 2023-08 standard XBRL tags adopted by GME in FY2025)
    "btc_fair_value":   ["CryptoAssetFairValue"],
    "btc_cost_basis":   ["CryptoAssetCost"],
    "btc_units":        ["CryptoAssetNumberOfUnits"],
    "btc_acquired":     ["PaymentForAcquisitionCryptoAsset", "CryptoAssetAddition"],
    "btc_unrealized_gl":["CryptoAssetUnrealizedGainLossNonoperating",
                         "CryptoAssetUnrealizedGainNonoperating"],
}

# Balance sheet concepts — point-in-time (no start date in XBRL)
BALANCE_SHEET = {
    "cash", "short_investments", "inventory", "total_assets",
    "total_liabilities", "long_term_debt", "stockholders_eq",
    "shares_outstanding", "btc_fair_value", "btc_cost_basis", "btc_units",
}

# ─── HTTP session ─────────────────────────────────────────────────────────────
_session = requests.Session()
_session.headers.update({
    "User-Agent": USER_AGENT,
    "Accept-Encoding": "gzip, deflate",
})


def edgar_get(path: str, params: dict = None) -> Optional[dict]:
    time.sleep(REQUEST_DELAY)
    try:
        r = _session.get(EDGAR_API + path, params=params, timeout=25)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        print(f"  [WARN] EDGAR {path}: {e}", file=sys.stderr)
        return None


# ─── Database ────────────────────────────────────────────────────────────────
SEC_SCHEMA = """
PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS sec_filings (
    filing_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker           TEXT    NOT NULL,
    cik              TEXT    NOT NULL,
    form_type        TEXT    NOT NULL,   -- '10-K' or '10-Q'
    period_of_report DATE    NOT NULL,   -- fiscal period end date
    filed_date       DATE,
    fiscal_period    TEXT,               -- 'FY', 'Q1', 'Q2', 'Q3'
    fiscal_year      INTEGER,
    accession_no     TEXT,
    filing_url       TEXT,
    created_at       TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(ticker, form_type, period_of_report)
);

CREATE TABLE IF NOT EXISTS sec_financials (
    financial_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    filing_id        INTEGER NOT NULL REFERENCES sec_filings(filing_id),
    concept          TEXT    NOT NULL,   -- our label: 'revenue', 'cash', etc.
    value_raw        REAL,               -- as-reported value (USD, shares, BTC)
    unit             TEXT    DEFAULT 'USD',
    period_start     DATE,               -- NULL for balance-sheet items
    period_end       DATE    NOT NULL,
    created_at       TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(filing_id, concept)
);

CREATE INDEX IF NOT EXISTS idx_sec_filings_ticker_period
    ON sec_filings(ticker, form_type, period_of_report DESC);
CREATE INDEX IF NOT EXISTS idx_sec_financials_filing
    ON sec_financials(filing_id);
"""


def db_connect() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH)
    con.execute("PRAGMA foreign_keys = ON")
    con.row_factory = sqlite3.Row
    return con


def db_init_sec_tables(con: sqlite3.Connection):
    con.executescript(SEC_SCHEMA)
    con.commit()


def _parse_date(s: str) -> Optional[dt.date]:
    try:
        return dt.date.fromisoformat(s) if s else None
    except (ValueError, TypeError):
        return None


# ─── EDGAR data fetchers ──────────────────────────────────────────────────────
def fetch_filing_list(cik: str, forms: Tuple[str, ...]) -> List[Dict]:
    """Return recent filings from EDGAR submissions API, sorted date desc."""
    data = edgar_get(f"/submissions/CIK{cik}.json")
    if not data:
        return []
    recent = data.get("filings", {}).get("recent", {})
    results = []
    for form, filed, period, accn in zip(
        recent.get("form", []),
        recent.get("filingDate", []),
        recent.get("reportDate", []),
        recent.get("accessionNumber", []),
    ):
        if form in forms:
            accn_clean = accn.replace("-", "")
            cik_int    = str(int(cik))
            results.append({
                "form_type":        form,
                "filed_date":       filed,
                "period_of_report": period,
                "accession_no":     accn,
                "filing_url":       f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{accn_clean}/",
            })
    return sorted(results, key=lambda x: x["period_of_report"], reverse=True)


def fetch_company_facts(cik: str) -> Optional[Dict]:
    """Fetch full XBRL company facts (~2-5 MB JSON). Returns None on failure."""
    return edgar_get(f"/api/xbrl/companyfacts/CIK{cik}.json")


# ─── XBRL extraction ─────────────────────────────────────────────────────────
def extract_fact(
    facts:      Dict,
    concepts:   List[str],
    period_end: dt.date,
    form_type:  str,
    quarterly:  bool,
) -> Tuple[Optional[float], Optional[dt.date], str, Optional[str], Optional[int]]:
    """
    Find the best-matching XBRL value for a given period end + form type.

    For income-statement / cash-flow items (have start + end dates):
      - annual:    target period ≈ 365 days (tolerance ±60d)
      - quarterly: target period ≈ 90 days  (tolerance ±30d)
    For balance-sheet items (no start date): accept any entry that matches.

    Returns (value, period_start, unit, fiscal_period, fiscal_year).
    """
    us_gaap = facts.get("facts", {}).get("us-gaap", {})
    target_days = 90 if quarterly else 365
    tolerance   = 30 if quarterly else 60

    for concept in concepts:
        for unit_type, entries in us_gaap.get(concept, {}).get("units", {}).items():
            candidates = []
            for e in entries:
                if e.get("form") != form_type:
                    continue
                end_d = _parse_date(e.get("end"))
                if end_d != period_end:
                    continue
                start_d = _parse_date(e.get("start"))
                if start_d is not None:
                    period_len = (end_d - start_d).days
                    if abs(period_len - target_days) > tolerance:
                        continue    # skip wrong period length (e.g. YTD for quarterly)
                candidates.append((
                    e.get("val"),
                    start_d,
                    unit_type,
                    e.get("fp"),
                    e.get("fy"),
                ))
            if candidates:
                # Prefer entry closest to target period length; break ties by abs(val)
                def sort_key(c):
                    start = c[1]
                    if start is None:
                        return (0, 0)
                    dist = abs((period_end - start).days - target_days)
                    return (dist, -(abs(c[0]) if c[0] is not None else 0))
                best = min(candidates, key=sort_key)
                return best  # (value, start_d, unit_type, fp, fy)

    return None, None, "USD", None, None


def get_fp_fy(facts: Dict, accession_no: str) -> Tuple[Optional[str], Optional[int]]:
    """Look up fiscal_period and fiscal_year from any XBRL entry with this accession."""
    accn_clean = accession_no.replace("-", "")
    us_gaap = facts.get("facts", {}).get("us-gaap", {})
    for concept_data in us_gaap.values():
        for entries in concept_data.get("units", {}).values():
            for e in entries:
                if e.get("accn", "").replace("-", "") == accn_clean:
                    return e.get("fp"), e.get("fy")
    return None, None


# ─── DB write helpers ─────────────────────────────────────────────────────────
def upsert_filing(con, ticker, cik, f, fp, fy) -> int:
    con.execute("""
        INSERT INTO sec_filings
            (ticker, cik, form_type, period_of_report,
             filed_date, fiscal_period, fiscal_year, accession_no, filing_url)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(ticker, form_type, period_of_report) DO UPDATE SET
            filed_date    = excluded.filed_date,
            fiscal_period = excluded.fiscal_period,
            fiscal_year   = excluded.fiscal_year,
            accession_no  = excluded.accession_no,
            filing_url    = excluded.filing_url
    """, (ticker, cik, f["form_type"], f["period_of_report"],
          f["filed_date"], fp, fy, f["accession_no"], f["filing_url"]))
    row = con.execute(
        "SELECT filing_id FROM sec_filings WHERE ticker=? AND form_type=? AND period_of_report=?",
        (ticker, f["form_type"], f["period_of_report"]),
    ).fetchone()
    return row["filing_id"]


def upsert_financial(con, filing_id, concept, value, unit, start_d, end_d):
    con.execute("""
        INSERT INTO sec_financials
            (filing_id, concept, value_raw, unit, period_start, period_end)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(filing_id, concept) DO UPDATE SET
            value_raw    = excluded.value_raw,
            unit         = excluded.unit,
            period_start = excluded.period_start,
            period_end   = excluded.period_end
    """, (filing_id, concept, value, unit,
          start_d.isoformat() if start_d else None,
          end_d.isoformat()))


# ─── Main scrape function ─────────────────────────────────────────────────────
def scrape(ticker: str = "GME", verbose: bool = True) -> int:
    """
    Scrape SEC 10-K / 10-Q filings for *ticker* and store in marketwatcher.db.
    Returns number of filings successfully stored.
    """
    cfg = COMPANIES.get(ticker.upper())
    if not cfg:
        print(f"Unknown ticker '{ticker}'. Available: {list(COMPANIES)}", file=sys.stderr)
        return 0

    cik   = cfg["cik"]
    name  = cfg["name"]
    forms = cfg["forms"]

    def log(msg=""):
        if verbose:
            print(msg)

    log(f"\n{'═'*62}")
    log(f"  SEC SCRAPER  //  {ticker} — {name}")
    log(f"{'═'*62}")

    con = db_connect()
    db_init_sec_tables(con)

    # ── 1. Filing list ─────────────────────────────────────────────────────────
    log(f"\n[1/3]  Fetching filing list …")
    filings = fetch_filing_list(cik, forms)[:MAX_FILINGS]
    if not filings:
        log("  ERROR: no filings found")
        con.close()
        return 0
    n_annual = sum(1 for f in filings if f["form_type"] == "10-K")
    n_qtr    = sum(1 for f in filings if f["form_type"] == "10-Q")
    log(f"         {len(filings)} filings  ({n_annual} × 10-K,  {n_qtr} × 10-Q)")

    # ── 2. XBRL company facts ─────────────────────────────────────────────────
    log(f"\n[2/3]  Fetching XBRL company facts (one large request) …")
    facts = fetch_company_facts(cik)
    if not facts:
        log("  ERROR: XBRL fetch failed — aborting")
        con.close()
        return 0
    n_concepts = len(facts.get("facts", {}).get("us-gaap", {}))
    log(f"         {n_concepts} us-gaap concepts available")

    # ── 3. Process filings ────────────────────────────────────────────────────
    log(f"\n[3/3]  Extracting financials …")
    log(f"         {'FORM':<6} {'PERIOD':<12} {'FILED':<12} {'METRICS'}")
    log(f"         {'─'*52}")

    saved = 0
    for f in filings:
        form     = f["form_type"]
        period_s = f["period_of_report"]
        period_d = _parse_date(period_s)
        if period_d is None:
            continue

        quarterly = (form == "10-Q")
        fp, fy    = get_fp_fy(facts, f["accession_no"])

        try:
            with con:
                filing_id    = upsert_filing(con, ticker, cik, f, fp, fy)
                metrics_ok   = 0

                for label, concept_list in CONCEPTS.items():
                    is_bs = label in BALANCE_SHEET
                    val, start_d, unit, _, _ = extract_fact(
                        facts, concept_list, period_d, form,
                        quarterly=(quarterly and not is_bs),
                    )
                    if val is not None:
                        upsert_financial(con, filing_id, label, val, unit, start_d, period_d)
                        metrics_ok += 1

                fp_str = fp if fp else "?"
                log(f"         {form:<6} {period_s:<12} {f['filed_date']:<12} "
                    f"{metrics_ok}/{len(CONCEPTS)} metrics  [{fp_str}]")
                saved += 1

        except Exception as e:
            print(f"  [ERROR] {form} {period_s}: {e}", file=sys.stderr)
            continue

    con.close()
    log(f"\n  ✓ Saved {saved}/{len(filings)} filings  →  {DB_PATH.name}")
    return saved


# ─── Summary display ──────────────────────────────────────────────────────────
def _fmt_m(val: Optional[float], unit: str = "USD") -> str:
    """Format a raw value as millions or units string."""
    if val is None:
        return "—"
    if unit in ("USD", "USD/shares"):
        if abs(val) >= 1e9:
            return f"${val/1e9:.2f}B"
        return f"${val/1e6:.0f}M"
    if unit in ("shares",):
        return f"{val/1e6:.1f}M sh"
    if unit in ("pure", "BTC", ""):
        if abs(val) >= 1e3:
            return f"{val:,.0f}"
        return f"{val:.4f}"
    return f"{val:.2f}"


def print_summary(ticker: str = "GME"):
    """Print a formatted financial table from the scraped DB data."""
    con = db_connect()

    filings = con.execute("""
        SELECT filing_id, form_type, period_of_report, filed_date, fiscal_period, fiscal_year
        FROM sec_filings
        WHERE ticker = ?
        ORDER BY period_of_report DESC
        LIMIT 16
    """, (ticker,)).fetchall()

    if not filings:
        print(f"  No data for {ticker} — run scraper first.")
        con.close()
        return

    # Fetch all financials in one query
    ids = [f["filing_id"] for f in filings]
    placeholders = ",".join("?" * len(ids))
    fins = con.execute(f"""
        SELECT filing_id, concept, value_raw, unit
        FROM sec_financials
        WHERE filing_id IN ({placeholders})
    """, ids).fetchall()
    con.close()

    # Build lookup: {filing_id: {concept: (value, unit)}}
    fin_map: Dict[int, Dict[str, Tuple]] = {}
    for row in fins:
        fin_map.setdefault(row["filing_id"], {})[row["concept"]] = (
            row["value_raw"], row["unit"]
        )

    def get(fid, concept):
        entry = fin_map.get(fid, {}).get(concept)
        if entry is None:
            return None, "USD"
        return entry

    # ── Print ──
    W = 105
    print(f"\n{'═'*W}")
    print(f"  {ticker} — FINANCIALS SUMMARY  (all USD figures as-reported)")
    print(f"{'─'*W}")

    hdr = (
        f"  {'PERIOD':<12} {'FORM':<5} {'FP':>3}  "
        f"{'REVENUE':>10} {'GROSS PROF':>10} {'OP INC':>9} {'NET INC':>10}  "
        f"{'CASH':>9} {'BTC (FV)':>10} {'BTC UNITS':>10}  "
        f"{'SHARES':>9} {'EPS':>6}"
    )
    print(hdr)
    print(f"{'─'*W}")

    for f in filings:
        fid  = f["filing_id"]
        fm   = fin_map.get(fid, {})
        fp   = f["fiscal_period"] or "?"
        form = f["form_type"]

        rev_v,  rev_u  = get(fid, "revenue")
        gp_v,   gp_u   = get(fid, "gross_profit")
        oi_v,   oi_u   = get(fid, "operating_income")
        ni_v,   ni_u   = get(fid, "net_income")
        cash_v, cash_u = get(fid, "cash")
        btc_fv, btc_u  = get(fid, "btc_fair_value")
        btc_n,  btc_nu = get(fid, "btc_units")
        sh_v,   sh_u   = get(fid, "shares_outstanding")
        eps_v,  eps_u  = get(fid, "eps_basic")

        eps_str = f"{eps_v:.2f}" if eps_v is not None else "—"

        print(
            f"  {f['period_of_report']:<12} {form:<5} {fp:>3}  "
            f"{_fmt_m(rev_v, rev_u):>10} {_fmt_m(gp_v, gp_u):>10} "
            f"{_fmt_m(oi_v, oi_u):>9} {_fmt_m(ni_v, ni_u):>10}  "
            f"{_fmt_m(cash_v, cash_u):>9} {_fmt_m(btc_fv, btc_u):>10} "
            f"{_fmt_m(btc_n, btc_nu or 'pure'):>10}  "
            f"{_fmt_m(sh_v, sh_u or 'shares'):>9} {eps_str:>6}"
        )

    print(f"{'═'*W}\n")


# ─── Entry point ─────────────────────────────────────────────────────────────
def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]

    parser = argparse.ArgumentParser(description="MarketWatcher SEC filing scraper")
    parser.add_argument("--summary",  action="store_true", help="Print summary only (no scrape)")
    parser.add_argument("--ticker",   default="GME",       help="Ticker to scrape (default: GME)")
    parser.add_argument("--quiet",    action="store_true", help="Suppress progress output")
    args = parser.parse_args()

    ticker = args.ticker.upper()

    if not args.summary:
        scrape(ticker=ticker, verbose=not args.quiet)

    print_summary(ticker)


if __name__ == "__main__":
    main()
