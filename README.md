# MarketWatcher

**MarketWatcher** is an OSINT-grade market stress monitoring dashboard for retail investors and independent macro analysts. It aggregates ~115 metrics across 13 categories — spanning repo plumbing, credit spreads, yield curve dynamics, volatility surfaces, carry trades, institutional positioning, and alternative data signals — into a single RED / AMBER / GREEN stress score updated on demand.

The goal: give a solo analyst the same signal surface a macro hedge fund's morning risk report covers, using only free or low-cost public data sources.

---

## What it does

| Layer | Tool | Purpose |
|---|---|---|
| Data collection | `market_dashboard.py` | CLI orchestrator — fetches all sources, scores, writes to SQLite |
| Live dashboard | `dashboard_app.py` | Streamlit UI — factor-weighted composite score, category grids, SITREP narrative |
| Historical analysis | `tools/historical_backfill.py` | Bulk-loads FRED/CFTC history into the DB |
| Signal validation | `tools/backtest.py` | Backtests stress signals against forward SPY returns |
| Database | `db.py` | SQLite schema, helpers, signal validator |
| Scoring engine | `scorers.py` | 93 pure scoring functions (no I/O) |
| Data fetchers | `fetchers.py` | 100+ HTTP/API fetchers with fallback chains |
| Threshold config | `thresholds.yaml` | YAML-driven signal thresholds — single source of truth |

---

## Architecture

```
market_dashboard.py (orchestrator)
    ├── fetchers.py      — all get_*() HTTP fetchers + impure scorers
    ├── scorers.py       — all pure score_*() functions
    ├── db.py            — SQLite I/O, Signal dataclass, helpers
    └── config.py        — threshold loader (thresholds.yaml → _t() fallback)

dashboard_app.py (Streamlit UI)
    └── reads SQLite DB directly — no dependency on market_dashboard at runtime

tools/
    ├── backtest.py           — signal predictive power analysis
    └── historical_backfill.py — bulk FRED/CFTC history loader
```

Each run writes:
- `marketwatcher.db` — SQLite with runs, metrics, observations, fetch errors
- `data/YYYYMMDD_market_snapshot.csv` — flat CSV snapshot
- `reports/YYYYMMDD_market_report.md` — human-readable Markdown report
- `logs/YYYYMMDD_run.json` — structured JSON run log
- `.last_run.json` — heartbeat file for uptime monitoring

---

## Signal system

Every metric produces one of four signal levels:

| Signal | Meaning |
|---|---|
| **RED** | Stress threshold breached — requires attention |
| **AMBER** | Elevated — watch for deterioration |
| **GREEN** | Normal range |
| **N/A** | Data unavailable (API error, missing key, stale) |

The **composite stress score** is factor-weighted across categories. Categories closer to systemic risk (funding plumbing, credit spreads, volatility) carry higher weights than sentiment or alternative data signals.

**Category weights:**

| Category | Weight |
|---|---|
| FUNDING PLUMBING | 3.0 |
| CREDIT / SPREADS | 3.0 |
| VOLATILITY / TAIL | 3.5 |
| RATES / YIELD CURVE | 2.0 |
| JPY / CARRY | 1.5 |
| MACRO INDICES | 1.5 |
| COMMODITIES | 1.5 |
| INSIDER / FLOW | 1.5 |
| CFTC COT | 1.0 |
| TSY INTERNALS | 1.0 |
| FED / LIQUIDITY | 1.0 |
| EQUITY BREADTH | 1.0 |
| ADVANCED | 1.0 |
| OSINT / ALT DATA | 0.3 |

---

## Metrics by category

### FUNDING PLUMBING
Repo market health and Federal Reserve liquidity plumbing.

| Metric | Source | Unit |
|---|---|---|
| RRP total & counterparties | FRED | USD |
| SOFR – EFFR spread | FRED | bps |
| SOFR daily volume | NY Fed | B USD |
| SOFR–BGCR spread | NY Fed | bps |
| BGCR–TGCR spread | NY Fed | bps |
| Standing Repo Facility usage | NY Fed | USD |
| OBFR–EFFR spread | FRED | bps |
| TGA balance | FRED | USD |
| Bank reserves (WRESBAL) | FRED | USD |

### VOLATILITY / TAIL
Options market stress and tail-risk pricing.

| Metric | Source | Unit |
|---|---|---|
| VIX curve (M1 vs M2) | Yahoo Finance | index |
| VVIX (vol-of-VIX) | Yahoo Finance | index |
| SKEW (tail risk) | Yahoo Finance | index |
| MOVE (Treasury volatility) | FRED | index |
| VIX front-end (VIX9D/VIX1D) | Yahoo Finance | index |
| MOVE/VIX ratio | computed | ratio |
| Vol risk premium (VIX/RV) | Yahoo Finance | ratio |
| SPX skew slope | Yahoo Finance | vol pts |
| SPY put/call ratio | Yahoo Finance | ratio |
| CNN Fear & Greed | CNN | 0–100 |

### RATES / YIELD CURVE
Yield curve shape, real rates, and policy expectations.

| Metric | Source | Unit |
|---|---|---|
| 2s10s yield curve | FRED | bps |
| 3m10y yield curve | FRED | bps |
| 10Y TIPS real yield | FRED | % |
| 10Y breakeven inflation | FRED | % |
| 30Y Mortgage–10Y spread | FRED | bps |
| TLT & UST10y intraday | Yahoo Finance | mixed |
| SOFR policy slope | FRED | bps |
| CME FedWatch implied cuts | CME | bps |
| FRA-OIS proxy (SOFR90-EFFR) | FRED | bps |
| Cuts priced in (3M) | FRED | # cuts |

### CREDIT / SPREADS
Corporate and sovereign credit stress.

| Metric | Source | Unit |
|---|---|---|
| HY OAS | FRED | % |
| IG OAS (BAMLC0A0CM) | FRED | % |
| Baa–10Y spread (credit risk) | FRED | bps |
| CP–T-bill spread (TED proxy) | FRED | bps |
| BBB OAS (fallen-angel cliff) | FRED | % |
| CCC/BB OAS ratio | FRED | ratio |
| C&I loan tightening | FRED | %net |
| Euro HY OAS | FRED | % |
| FDIC bank failures (90d) | FDIC | count |
| Bank stress proxy (XLF IV/RV) | Yahoo + FRED | ratio/% |

### JPY / CARRY
Yen carry trade dynamics and global carry unwind risk.

| Metric | Source | Unit |
|---|---|---|
| USD/JPY (carry proxy) | Yahoo Finance | %/day |
| Japan 10Y (JGB10) | FRED | % |
| US10Y–JP10Y spread | FRED | bps |
| Nikkei 225 (carry proxy) | Yahoo Finance | % change |
| EUR/JPY (broad yen signal) | Yahoo Finance | % change |
| USD index (DTWEXBGS) | FRED | index |
| JGB 10Y velocity (MoM bps) | FRED | bps/mo |

### MACRO INDICES
Composite financial conditions indices.

| Metric | Source | Unit |
|---|---|---|
| NFCI (financial conditions) | FRED | index |
| STLFSI4 (financial stress) | FRED | index |
| OFR Financial Stress Index | FRED / OFR | index |
| ANFCI (adj. fin. conditions) | FRED | index |
| KCFSI (Kansas City FSI) | FRED | index |
| TSA throughput WoW% | TSA | % |
| Earnings revision breadth | Yahoo Finance | fraction |

### FED / LIQUIDITY
Federal Reserve balance sheet velocity.

| Metric | Source | Unit |
|---|---|---|
| Fed balance sheet WoW delta | FRED | USD |
| RRP weekly velocity | FRED | USD |
| TGA weekly velocity | FRED | USD |
| TGA balance (daily) | Treasury / fiscaldata | USD |
| Fed securities lending | NY Fed | USD |

### TSY INTERNALS
Treasury market microstructure and demand health.

| Metric | Source | Unit |
|---|---|---|
| Auction health: 2Y | Treasury | ratio/% |
| Auction health: 10Y | Treasury | ratio/% |
| Auction health: 30Y | Treasury | ratio/% |
| Auction tail (2Y/10Y/30Y) | Treasury | bps |
| UST repo fails | NY Fed | USD |

### CFTC COT
Large-speculator positioning with directional stress logic.

| Metric | Signal logic |
|---|---|
| COT: 10Y Treasury spec net | Extreme SHORT = RED (bond vigilante/duration dump) |
| COT: JPY spec net | Extreme SHORT = RED (carry crowded → unwind risk) |
| COT: S&P 500 spec net | Extreme LONG = RED (leveraged longs crowded) |
| COT: Gold spec net | Extreme either direction = AMBER/RED |
| COT: EUR spec net | Extreme either direction = AMBER/RED |

Source: CFTC Commitments of Traders (Socrata API). Full 156-week history via paginated fetch.

### EQUITY BREADTH

| Metric | Source | Unit |
|---|---|---|
| Equity breadth (RSP/SPY & IWM/SPY) | Yahoo Finance | ratio |
| SPY put/call ratio | Yahoo Finance | ratio |

### COMMODITIES

| Metric | Source | Unit |
|---|---|---|
| Gold vs real yields | Yahoo Finance + FRED | USD/% |
| WTI crude 5d move | Yahoo Finance | % |
| Copper/Gold ratio | Yahoo Finance | ratio |
| EM FX stress (TRY/BRL) | Yahoo Finance | % change |

### ADVANCED

| Metric | Source | Unit |
|---|---|---|
| EMB–LQD 1M return spread | Yahoo Finance | % |
| CIP deviation (USD/JPY) | Yahoo Finance + FRED | bps |
| Initial jobless claims | FRED | persons |
| FOMC tone (hawk/dove NLP) | Fed / VADER | score |
| Power grid demand YoY (EIA) | EIA | % YoY |
| Crypto Fear & Greed | alt.me | 0–100 |
| DeFiLlama TVL WoW% | DeFiLlama | % |
| BTC mempool fee rate | mempool.space | sat/vB |

### OSINT / ALT DATA
Non-traditional signals and leading indicators.

| Metric | Source | Unit |
|---|---|---|
| Financial news sentiment (RSS) | RSS feeds / NLP | compound |
| EDGAR going-concern entity surge | SEC EDGAR | entities |
| SEC going concern filings (30d) | SEC EDGAR | count |
| Baltic Dry Index (BDI) | FRED | index |
| Cushing crude inventory | EIA API | million bbls |
| Withheld tax receipts WoW% | Treasury DTS | % |
| Google Trends stress signal | Google Trends | z-score |
| CFPB bank complaint surge | CFPB API | WoW% |
| BTC perp funding rate | Binance | bps ann. |
| Zillow rent vs CPI shelter lead | Zillow / FRED | YoY % |
| FINRA short ratio (S&P basket) | FINRA | % |
| Reddit fin sentiment (WSB/Stonk) | Reddit API | VADER |
| AIS vessel traffic (Malacca/LA) | AISstream | vessels/30s |
| Real-time CPI basket | BLS + EIA | % YoY |
| Men's Underwear Index (HBI) | EDGAR / DB | % YoY |
| Steam concurrent players | Steam API | M players |
| Bee colony loss (USDA NASS) | USDA NASS | colonies |
| Wiki stress article views WoW% | Wikimedia API | % |
| Wiki GME views WoW% | Wikimedia API | % |
| GME FTD daily | SEC | shares |

### INSIDER / FLOW

| Metric | Source | Unit |
|---|---|---|
| Congressional trading clusters | Quiverquant | count |
| Form 4 insider clusters | SEC EDGAR | count |
| RC/DFV/Burry tweet watch | Nitter / RSS | posts/24h |
| StockTwits GME bullish% | StockTwits | % |
| GitHub GME commits (30d) | GitHub API | count |

---

## Data sources

| Source | What it provides | Cost |
|---|---|---|
| **FRED** (St. Louis Fed) | ~40 macro/financial series (MOVE, OAS, yield curve, NFCI, reserves, etc.) | Free, API key required |
| **NY Fed** | RRP, SRF, SOFR/BGCR/TGCR, UST repo fails, securities lending | Free, no key |
| **Yahoo Finance** | VIX, SKEW, VVIX, equity prices, FX, ETF ratios | Free, no key |
| **CFTC** (Socrata) | COT large-speculator positioning (5 contracts, 156 weeks) | Free, no key |
| **Treasury / fiscaldata** | TGA daily balance, auction results, DTS withholding | Free, no key |
| **SEC EDGAR** | Going concern filings, auditor surge, Form 4 insider clusters, FTD | Free, no key |
| **CFPB** | Consumer bank complaint counts | Free, no key |
| **Binance** | BTC perpetual funding rate | Free, no key |
| **Google Trends** | Search interest for stress terms (bank run, margin call, etc.) | Free, no key |
| **Zillow** | Zillow Observed Rent Index (ZORI) | Free, no key |
| **Wikimedia** | Page view counts for stress articles | Free, no key |
| **Reddit** | WSB / Stocks sentiment via VADER | Free, no key |
| **DeFiLlama** | DeFi TVL | Free, no key |
| **mempool.space** | BTC mempool fee rate | Free, no key |
| **alt.me** | Crypto Fear & Greed index | Free, no key |
| **CNN** | Fear & Greed index | Free, scraper |
| **AISstream.io** | Real-time AIS vessel traffic | Free tier, API key required |
| **EIA** | Cushing inventory, power grid demand | Free, API key required |
| **USDA NASS** | Bee colony loss | Free, API key required |
| **TSA** | Checkpoint throughput | Free, no key |
| **FDIC** | Bank failure list | Free, no key |
| **Steam** | Concurrent player counts | Free, no key |
| **FINRA** | Short volume ratio | Free, scraper |
| **RSS / NLP** | Financial news sentiment (Reuters, FT, Bloomberg RSS) | Free, no key |
| **CME FedWatch** | Implied rate cuts (3M horizon) | Free, scraper |
| **Quiverquant** | Congressional trading activity | Free tier |

**No Bloomberg, Refinitiv, or paid data terminal required.**

---

## Setup

### Requirements

- Python 3.11+
- Dependencies: `pip install -r requirements.txt`

```
pandas  python-dotenv  fredapi  yfinance  requests  pyyaml
vaderSentiment  feedparser  pypdf  websockets  streamlit  plotly
```

### API keys (.env)

Copy `.env.example` to `.env` and fill in what you have. All keys are optional — metrics fall back to N/A when a key is missing.

```env
FRED_API_KEY=your_key_here        # Required for ~40 FRED series. Free: fred.stlouisfed.org
QUANDL_API_KEY=                   # Nasdaq Data Link (optional)
EIA_API_KEY=                      # Free: eia.gov/opendata/register.php
AIS_API_KEY=                      # Free tier: aisstream.io
NASS_API_KEY=                     # Free: quickstats.nass.usda.gov
BLS_API_KEY=                      # Free: bls.gov/developers/
IEX_TOKEN=                        # Optional exchange microstructure
POLYGON_API_KEY=                  # Optional exchange microstructure
```

The minimum viable setup is a `FRED_API_KEY`. That unlocks ~40 of the most important macro/financial metrics.

### Running a scan

```bash
# Single scan — fetches all sources and writes to DB
py market_dashboard.py

# Run the Streamlit dashboard (reads from DB)
streamlit run dashboard_app.py
# or on Windows:
run_dashboard.bat
```

### First-time historical backfill

```bash
# Load 4 years of FRED + CFTC history into the DB
py tools/historical_backfill.py

# Backfill a specific date range
py tools/historical_backfill.py --since 2022-01-01
```

This enables trend sparklines and the backtest harness.

---

## Backtest harness

`tools/backtest.py` answers: **do our stress signals have predictive value?**

For every scan date in the DB it computes:
- Composite stress score (RED-weighted across all metrics)
- Forward SPY return over N business days
- Pearson correlation between stress and returns
- Per-metric RED vs non-RED forward return differential
- Stress regime detection (consecutive days with ≥5 RED metrics)

```bash
py tools/backtest.py                      # 20-day forward window, all history
py tools/backtest.py --window 30          # 30-day forward window
py tools/backtest.py --since 2022-01-01  # since date filter
py tools/backtest.py --top-metrics 15    # show top 15 predictive metrics
```

Output: console table + `reports/YYYYMMDD_backtest.json`

**Key finding from live data:** The composite stress score is a *coincident* indicator (positive Pearson r means markets are already sold off when it fires). Individual metrics — particularly Baltic Dry Index and SKEW — show genuine negative-differential predictive value.

---

## Threshold calibration

All signal thresholds live in `thresholds.yaml`. Every entry includes the calibrated value, unit, and the rationale for where the RED/AMBER lines were drawn.

Example:

```yaml
move:
  red_above: 130
  amber_above: 110
  calibrated: "2026-05-12"
  rationale: >
    Post-QT/QE baseline 95-115. MOVE hit 120 in mild stress (SVB, Oct 2023),
    130+ in acute episodes (Mar 2020, Sep 2022). 150 threshold was 2015-vintage.
```

Scorers fall back to hardcoded defaults if the yaml is missing, so the system works out of the box. Edit `thresholds.yaml` to recalibrate without touching Python.

---

## Project structure

```
MarketWatcher/
├── market_dashboard.py      # CLI orchestrator (run this for a scan)
├── dashboard_app.py         # Streamlit UI
├── fetchers.py              # All HTTP/API data fetchers
├── scorers.py               # Pure scoring functions (no I/O)
├── db.py                    # SQLite schema, Signal dataclass, helpers
├── config.py                # Threshold loader (thresholds.yaml → _t())
├── thresholds.yaml          # Signal threshold definitions
├── osint_config.json        # Google Trends terms, OSINT source toggles
├── schema.sql               # DB schema reference
├── requirements.txt         # Python dependencies
├── pyproject.toml           # pytest + mypy config
├── run_dashboard.bat        # Windows launcher for Streamlit
│
├── tools/
│   ├── backtest.py          # Signal backtest harness
│   ├── historical_backfill.py  # Bulk historical data loader
│   ├── diagnose_scraper.py  # Scraper health diagnostics
│   ├── scraper_health.py    # Endpoint availability checker
│   └── flow_to_fetcher.py   # mitmproxy capture → fetcher scaffolding
│
├── tests/
│   ├── conftest.py          # Shared fixtures (tmp_db, network block)
│   ├── test_scorers.py      # 330+ scorer unit tests
│   ├── test_thresholds.py   # YAML structure + config-wired scorer tests
│   ├── test_db.py           # DB helper tests
│   └── test_helpers.py      # Utility function tests
│
└── data/                    # Gitignored — daily CSV snapshots
└── reports/                 # Gitignored — Markdown + JSON reports
└── logs/                    # Gitignored — structured JSON run logs
```

---

## Testing

```bash
py -m pytest            # run full suite (369 tests)
py -m pytest -m "not slow"    # skip any slow/integration tests
```

The test suite runs entirely offline — all network calls are blocked in CI via a `_no_real_network` autouse fixture. Fixtures use a temporary SQLite DB so no production state is touched.

---

## Observability

Each run writes:
- **`.last_run.json`** — last completion time, metric counts by signal, duration
- **`logs/YYYYMMDD_run.json`** — full structured run log for the day

Run lock (`.run.lock`) prevents concurrent scans from corrupting the DB. A stale lock older than 1 hour is automatically cleared.

Fetch errors are logged to the `fetch_errors` table in SQLite with scrubbed exception messages (API key values are redacted before storage).

---

## Limitations

- **Coincident, not leading**: the composite stress score fires when stress is already present, not before. Use it for situational awareness, not as an entry/exit signal.
- **Data-gap metrics**: a handful of metrics (FINRA ATS dark pool share, primary dealer net UST) have no free public source and show as DATA-GAP stubs in the dashboard.
- **Rate limits**: Google Trends, Reddit, and some scrapers are rate-limited. The system caches GT results and falls back gracefully.
- **NLP models**: FOMC tone and news sentiment use VADER by default. FinBERT (ProsusAI/finbert) is used when the `transformers` package is installed — significantly better for financial text.

---

## License

Personal research tool. Not financial advice.
