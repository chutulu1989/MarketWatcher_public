# MarketWatcher

**MarketWatcher** is an OSINT-grade market stress monitoring dashboard for retail investors and independent macro analysts. It aggregates ~90 live metrics across 15 categories — spanning repo plumbing, credit spreads, yield curve dynamics, volatility surfaces, carry trades, institutional positioning, and alternative data signals — into a single RED / AMBER / GREEN stress score updated on demand.

The goal: give a solo analyst the same signal surface a macro hedge fund's morning risk report covers, using only free or low-cost public data sources.

---

## What it does

| Layer | Tool | Purpose |
|---|---|---|
| Data collection | `market_dashboard.py` | CLI orchestrator — parallel-fetches all sources, scores, writes to SQLite |
| Live dashboard | `dashboard/app.py` | Streamlit UI — hub-based navigation, factor-weighted composite score, SITREP narrative, NYSE market clock |
| Analytics views | `dashboard/signal_views.py` | 10 analytics/viz tabs (signal tape, waterfall, lead-lag, data health, etc.) |
| Alerts | `alerts.py` | Post-scan SMTP email + Windows desktop toast when RED count ≥ threshold |
| Anomaly detection | `tools/anomaly.py` | Rolling z-score anomaly detector + optional NetworkX co-movement graph |
| Historical analysis | `tools/historical_backfill.py` | Bulk-loads FRED/CFTC history into the DB |
| Signal validation | `tools/backtest.py` | Backtests stress signals against forward SPY returns |
| Database | `db.py` | SQLite schema, helpers, signal validator, integrity check |
| Scoring engine | `scorers.py` | 93+ pure scoring functions (no I/O) |
| Data fetchers | `fetchers/` | HTTP/API fetchers with fallback chains, split by domain |
| Threshold config | `thresholds.yaml` | YAML-driven signal thresholds — single source of truth |

---

## Architecture

```
market_dashboard.py (orchestrator)
    ├── _parallel_fetch()    — all 89 get_*() calls run concurrently (ThreadPoolExecutor)
    ├── fetchers/            — domain-split HTTP/API fetchers with fallback chains
    │   ├── __init__.py      — re-exports all get_*() functions
    │   ├── _rates.py        — FRED, Yahoo Finance, NY Fed, CME, Treasury
    │   ├── _edgar.py        — SEC EDGAR (going concern, Form 4, FTD)
    │   ├── _osint.py        — Google Trends, RSS/NLP, alt-data sources
    │   └── _config.py       — OSINT config loader/saver
    ├── scorers.py           — all pure score_*() functions, no I/O
    ├── db.py                — SQLite I/O, MetricValue dataclass, helpers
    └── thresholds.yaml      — threshold definitions with calibration rationale

dashboard/                   (Streamlit UI — reads SQLite DB; no dep on market_dashboard)
    ├── app.py               — thin entry point: page config + imports + sidebar + main()
    ├── _constants.py        — OB palette, SIG_* maps, CATEGORIES, weights, staleness
    ├── _html.py             — HTML/CSS utility helpers (_html, badge, dot, corners, etc.)
    ├── _compute.py          — pure data transforms (score history, streaks, divergence)
    ├── _css.py              — inject_css() — all global Streamlit styling
    ├── _boot.py             — render_boot_sequence(), pytest integration
    ├── _clock.py            — NYSE market clock, holiday calendar, quad-witch detection
    ├── _data.py             — load_data() + _load_sec_entities() with @st.cache_data
    ├── _overview.py         — category grid, topbar, header, systemic alerts
    ├── _analytics.py        — charts, signal history, movers, pattern detection
    ├── _sitrep.py           — SITREP narrative, confidence, calibration panel
    ├── _gme_panels.py       — SEC filings viewer, full metrics table
    ├── _osint_view.py       — OSINT config panel (Google Trends terms, source toggles)
    └── signal_views.py      — 10 analytics/viz tabs (waterfall, co-occurrence, etc.)

tools/
    ├── anomaly.py           — z-score anomaly detector + co-movement graph
    ├── backtest.py          — signal predictive power analysis
    ├── historical_backfill.py — bulk FRED/CFTC history loader
    ├── diagnose_scraper.py  — scraper health diagnostics
    └── flow_to_fetcher.py   — mitmproxy capture → fetcher scaffolding
```

### Dashboard navigation

The sidebar dispatches to six hub sections:

| Hub | Sub-tabs | Description |
|---|---|---|
| **DASHBOARD** | — | Live category grid — signal badges, deltas, staleness labels; sector movers |
| **SITREP / ANALYSIS** | — | Narrative stress report with condition-triggered paragraphs, confidence meter, calibration panel |
| **ANALYTICS** | OVERVIEW · SCORE WATERFALL · STRESS EPISODES · SIGNAL HISTORY · TIME SERIES · CO-OCCURRENCE · LEAD/LAG · MACRO CALENDAR · SIGNAL TAPE · ALERT LOG · METRIC DRILL-DOWN | Full suite of interactive charts and regime analysis |
| **INTEL** | SEC FILINGS | EDGAR SEC filings viewer |
| **SYSTEM** | DATA HEALTH · OSINT CONFIG · FULL TABLE | Fetch error log, API key status, OSINT source toggles, raw sortable metrics table |

The sidebar includes a live **NYSE market clock** (ET time, OPEN / PRE-MKT / AFTER-HRS / CLOSED status with countdown) plus alerts for NYSE holidays, quad-witching Fridays, and monthly OPEX days.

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
| CFTC COT | 1.0 |
| TSY INTERNALS | 1.0 |
| FED / LIQUIDITY | 1.0 |
| EQUITY BREADTH | 1.0 |
| ADVANCED | 1.0 |
| OSINT / ALT DATA | 0.3 |
| CONTEXT SIGNALS | 0.0 *(display-only)* |
| CURIOSITIES | 0.0 *(display-only)* |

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
| FRA-OIS proxy (SOFR90-EFFR) | FRED | bps |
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
| Rate expectations (SOFR/FedWatch) | FRED + CME | bps |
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
| Bank stress proxy (XLF IV/RV) | Yahoo Finance + FRED | ratio |

### JPY / CARRY
Yen carry trade dynamics and global carry unwind risk.

| Metric | Source | Unit |
|---|---|---|
| USD/JPY (carry proxy) | Yahoo Finance | %/day |
| Japan 10Y (JGB10) | FRED | % |
| US10Y–JP10Y spread | FRED | bps |
| JGB 10Y velocity (MoM bps) | FRED | bps/mo |
| Nikkei 225 (carry proxy) | Yahoo Finance | % change |
| EUR/JPY (broad yen signal) | Yahoo Finance | % change |
| USD index (DTWEXBGS) | FRED | index |
| Cross-currency basis | *DATA GAP* | bps |

### MACRO INDICES
Composite financial conditions indices.

| Metric | Source | Unit |
|---|---|---|
| NFCI (financial conditions) | FRED | index |
| STLFSI4 (financial stress) | FRED | index |
| OFR Financial Stress Index | OFR | index |
| ANFCI (adj. fin. conditions) | FRED | index |
| Earnings revision breadth | Yahoo Finance | fraction |

### FED / LIQUIDITY
Federal Reserve balance sheet velocity.

| Metric | Source | Unit |
|---|---|---|
| Fed balance sheet WoW delta | FRED | USD |
| RRP weekly velocity | FRED | USD |
| TGA weekly velocity | FRED | USD |
| TGA balance (daily) | fiscaldata.treasury.gov | USD |
| Fed securities lending | NY Fed | USD |

### TSY INTERNALS
Treasury market microstructure and demand health.

| Metric | Source | Unit |
|---|---|---|
| Auction health: 2Y | Treasury | BTC / indirect% |
| Auction health: 10Y | Treasury | BTC / indirect% |
| Auction health: 30Y | Treasury | BTC / indirect% |
| Auction tail (2Y/10Y/30Y) | Treasury | bps |
| UST repo fails | NY Fed | USD/day |
| Primary dealer net UST | *DATA GAP* | USD |
| FINRA ATS dark pool share | *DATA GAP* | % volume |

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
| FINRA short ratio (S&P basket) | FINRA | % |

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

### OSINT / ALT DATA
Non-traditional signals and leading indicators.

| Metric | Source | Unit |
|---|---|---|
| Financial news sentiment (RSS) | FT / WSJ / CNBC / RSS + NLP | compound |
| SEC going concern filings (30d) | SEC EDGAR | count |
| EDGAR going-concern entity surge | SEC EDGAR | entities |
| Baltic Dry Index (BDI) | FRED | index |
| Cushing crude inventory | EIA API | million bbls |
| Withheld tax receipts WoW% | Treasury DTS | % |
| Google Trends stress signal | Google Trends | z-score |
| CFPB bank complaint surge | CFPB API | WoW% |
| Zillow rent vs CPI shelter lead | Zillow / FRED | YoY % |
| Power grid demand YoY (EIA) | EIA | % YoY |

### CONTEXT SIGNALS
Display-only — lagged institutional signals; excluded from composite score.

| Metric | Source | Unit |
|---|---|---|
| Congressional trading clusters | Capitol Trades | count |
| Form 4 insider clusters | SEC EDGAR | count |

### CURIOSITIES
Display-only — unconventional leading indicators; excluded from composite score.

| Metric | Source |
|---|---|
| KCFSI (Kansas City FSI) | FRED |
| BTC perp funding rate | Binance |
| TSA throughput WoW% | TSA |
| Men's Underwear Index (HBI) | Yahoo Finance |

---

## Data sources

| Source | What it provides | Cost |
|---|---|---|
| **FRED** (St. Louis Fed) | ~40 macro/financial series (MOVE, OAS, yield curve, NFCI, reserves, etc.) | Free, API key required |
| **NY Fed** | RRP, SRF, SOFR/BGCR/TGCR, UST repo fails, securities lending | Free, no key |
| **Yahoo Finance** | VIX, SKEW, VVIX, equity prices, FX, ETF ratios | Free, no key |
| **CFTC** (Socrata) | COT large-speculator positioning (5 contracts, 156 weeks) | Free, no key |
| **Treasury / fiscaldata** | TGA daily balance, auction results, DTS withholding | Free, no key |
| **SEC EDGAR** | Going concern filings, auditor surge, Form 4 insider clusters | Free, no key |
| **CFPB** | Consumer bank complaint counts | Free, no key |
| **Binance** | BTC perpetual funding rate | Free, no key |
| **Google Trends** | Search interest for stress terms (bank run, margin call, etc.) | Free, no key |
| **Zillow** | Zillow Observed Rent Index (ZORI) | Free, no key |
| **FINRA** | Short volume ratio (S&P basket) | Free, scraper |
| **CME FedWatch** | Implied rate cuts (3M horizon) | Free, scraper |
| **TSA** | Checkpoint throughput | Free, no key |
| **FDIC** | Bank failure list | Free, no key |
| **EIA** | Cushing inventory, power grid demand | Free, API key required |
| **OFR** | Financial Stress Index | Free, no key |
| **RSS / NLP** | Financial news sentiment (FT, WSJ, CNBC, MarketWatch) — credibility-weighted | Free, no key |

**No Bloomberg, Refinitiv, or paid data terminal required.**

---

## Setup

### Requirements

- Python 3.11+
- Runtime: `pip install -r requirements.txt`
- Dev/test: `pip install -r requirements-dev.txt`

### API keys (.env)

```bash
cp .env.example .env
# Edit .env with your keys
```

Required:
- `FRED_API_KEY` — unlocks ~40 FRED series (free at fred.stlouisfed.org)
- `APP_USER_AGENT` — required by SEC EDGAR; use your real email (e.g. `MarketWatcher/1.0 you@example.com`)

Optional (enhance coverage): `EIA_API_KEY`, `QUANDL_API_KEY`, `BLS_API_KEY`. See `.env.example` for the full list with registration links.

### Running a scan

```bash
# Single scan — fetches all sources concurrently and writes to DB
py market_dashboard.py

# Run the Streamlit dashboard (reads from DB)
streamlit run dashboard/app.py
# or on Windows:
run_dashboard.bat
```

The scan runs all fetchers in parallel via `ThreadPoolExecutor` (configurable via `FETCH_WORKERS` env var, default 20). A full scan typically completes in 20–40s depending on network latency.

The dashboard shows a guided onboarding screen if no scan data exists yet.

### Alerts

Set in `.env`:

```
ALERT_ENABLED=1
ALERT_SCORE_THRESHOLD=3       # fire when RED count >= this
ALERT_EMAIL_TO=you@example.com
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USER=sender@gmail.com
SMTP_PASS=your_app_password   # use a Gmail App Password, not your login password
```

Alerts fire automatically after each scan. Email is HTML-formatted with RED/AMBER tables. Windows desktop toasts require `pip install winotify`.

### First-time historical backfill

```bash
# Load 4+ years of FRED + CFTC history into the DB
py tools/historical_backfill.py

# Backfill a specific date range
py tools/historical_backfill.py --since 2022-01-01
```

This enables trend sparklines and the backtest harness.

---

## Anomaly detection

`tools/anomaly.py` computes a rolling z-score for each metric against its own history and surfaces the most anomalous readings:

```bash
py tools/anomaly.py                      # last 90 days, |z| > 2 threshold
py tools/anomaly.py --days 60 --z 2.5   # custom window / threshold
py tools/anomaly.py --graph              # also emit co-movement graph JSON
py tools/anomaly.py --quiet              # suppress table, write JSON only
```

Output: console table of flagged metrics sorted by |z| + `reports/YYYYMMDD_anomaly.json`. With `--graph`, also computes pairwise Pearson correlations and (if `networkx` is installed) betweenness centrality to identify which metrics act as causal hubs.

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
├── market_dashboard.py      # CLI orchestrator — parallel fetch + score + DB write
├── alerts.py                # Post-scan alert dispatcher (SMTP email + Windows toast)
├── scorers.py               # Pure scoring functions, no I/O (93+ score_*() functions)
├── db.py                    # SQLite schema, MetricValue dataclass, helpers, integrity check
├── thresholds.yaml          # Signal threshold definitions with calibration rationale
├── osint_config.json        # Google Trends terms, OSINT source toggles
├── requirements.txt         # Runtime Python dependencies
├── requirements-dev.txt     # Dev/test dependencies (pytest, pytest-cov)
├── .env.example             # Template for .env — copy and fill in keys
├── pyproject.toml           # pytest + coverage config
├── run_dashboard.bat        # Windows launcher for Streamlit
│
├── fetchers/
│   ├── __init__.py          # Re-exports all get_*() functions
│   ├── _rates.py            # FRED, Yahoo Finance, NY Fed, CME, Treasury fetchers
│   ├── _edgar.py            # SEC EDGAR (going concern, Form 4)
│   ├── _osint.py            # Google Trends, RSS/NLP, alt-data fetchers
│   └── _config.py           # OSINT config loader/saver
│
├── dashboard/
│   ├── app.py               # Entry point: page config + imports + sidebar + main()
│   ├── _constants.py        # OB palette, CATEGORIES, weights, staleness config
│   ├── _html.py             # HTML helper utilities
│   ├── _compute.py          # Pure data transforms (score history, streaks, etc.)
│   ├── _css.py              # inject_css() — all global Streamlit styling
│   ├── _boot.py             # Boot sequence + pytest integration
│   ├── _clock.py            # NYSE market clock, holiday/OPEX calendar
│   ├── _data.py             # load_data() with @st.cache_data
│   ├── _overview.py         # Category grid, topbar, header, systemic alerts
│   ├── _analytics.py        # Charts, signal history, movers, pattern detection
│   ├── _sitrep.py           # SITREP narrative, confidence, calibration
│   ├── _gme_panels.py       # SEC filings viewer, full metrics table
│   ├── _osint_view.py       # OSINT config panel
│   └── signal_views.py      # 10 analytics/viz tabs (waterfall, co-occurrence, etc.)
│
├── tools/
│   ├── anomaly.py           # Rolling z-score anomaly detector + co-movement graph
│   ├── backtest.py          # Signal backtest harness
│   ├── historical_backfill.py  # Bulk historical data loader (FRED, CFTC, Yahoo)
│   ├── diagnose_scraper.py  # Scraper health diagnostics
│   └── flow_to_fetcher.py   # mitmproxy capture → fetcher scaffolding
│
├── tests/
│   ├── conftest.py          # Shared fixtures (tmp_db, network block)
│   ├── test_scorers.py      # 425+ scorer unit tests (RED/AMBER/GREEN/N/A boundaries)
│   ├── test_orchestration.py # _run() smoke tests, DB persistence, lock mechanism
│   ├── test_fetchers.py     # Fetcher unit tests (Stooq JGB, EDGAR, GT, Zillow, BLS)
│   ├── test_signal_views.py # Signal view helper tests
│   ├── test_thresholds.py   # YAML structure + config-wired scorer tests
│   ├── test_db.py           # DB helper tests
│   ├── test_helpers.py      # Utility function tests
│   └── test_backfill.py     # Historical backfill tests
│
└── data/        # Gitignored — CSV snapshots, GT/Zillow caches
└── reports/     # Gitignored — Markdown + JSON reports, anomaly/backtest outputs
└── logs/        # Gitignored — structured JSON run logs
```

---

## Testing

```bash
py -m pytest                    # run all 589 tests (~2.5s, fully offline)
py -m pytest --cov              # with coverage report
py -m pytest tests/test_scorers.py        # scorer boundaries only
py -m pytest tests/test_orchestration.py  # _run() integration smoke tests
```

The suite runs entirely offline — all network calls are blocked via a `_no_real_network` autouse fixture in `conftest.py`. All `get_*` functions are stubbed with null values. A temporary SQLite DB is used per test session — no production state is touched.

Test files:
- `test_scorers.py` — per-scorer RED/AMBER/GREEN/N/A boundary tests (425+)
- `test_orchestration.py` — `_run()` smoke tests, CSV/MD/log output, DB persistence, lock mechanism
- `test_fetchers.py` — fetcher unit tests: Stooq JGB, OFR FSI, EDGAR, Google Trends, Zillow, BLS
- `test_signal_views.py` — signal view helpers and `_SIG_*` constant tests
- `test_thresholds.py` — YAML threshold structure and config-wired scorer integration
- `test_db.py` — SQLite schema, helper functions, integrity check
- `test_helpers.py` — utility functions
- `test_backfill.py` — historical backfill loader tests

---

## Observability

Each run writes:
- **`.last_run.json`** — last completion time, metric counts by signal, duration
- **`logs/YYYYMMDD_run.json`** — full structured run log for the day

Run lock (`.run.lock`) prevents concurrent scans from corrupting the DB. A stale lock older than 1 hour is automatically cleared.

Fetch errors are logged to the `fetch_errors` table in SQLite with scrubbed exception messages (API key values are redacted before storage via `_scrub_secrets()`).

Set `DB_INTEGRITY_CHECK=1` in `.env` to run `PRAGMA integrity_check` and `PRAGMA foreign_key_check` before each scan.

---

## Limitations

- **Coincident, not leading**: the composite stress score fires when stress is already present, not before. Use it for situational awareness, not as an entry/exit signal.
- **Permanent data gaps**: Three metrics are shown as DATA-GAP stubs — `Cross-currency basis` (requires Bloomberg/Refinitiv), `FINRA ATS dark pool share` (requires FINRA paid feed), and `Primary dealer net UST` (NY Fed PD stats endpoint intermittently unavailable).
- **Rate limits**: Google Trends uses exponential backoff (30s/60s/120s) and a 12-hour cache. Some scrapers fall back gracefully when throttled.
- **NLP models**: news sentiment uses VADER by default. FinBERT (`ProsusAI/finbert`) is used when the `transformers` package is installed — significantly better for financial text.
- **RSS credibility**: news sentiment is credibility-weighted (FT/WSJ/DJ at 3×, aggregators at 0.5×) with title-level deduplication across feeds.

---

## License

Personal research tool. Not financial advice.
