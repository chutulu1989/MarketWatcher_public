PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS runs (
  run_id      INTEGER PRIMARY KEY AUTOINCREMENT,
  run_date    DATE NOT NULL UNIQUE,
  created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS metrics (
  metric_id   INTEGER PRIMARY KEY AUTOINCREMENT,
  name        TEXT NOT NULL UNIQUE,
  unit        TEXT,
  description TEXT
);

CREATE TABLE IF NOT EXISTS observations (
  run_id      INTEGER NOT NULL,
  metric_id   INTEGER NOT NULL,
  signal      TEXT CHECK(signal IN ('GREEN','AMBER','RED','N/A')) NOT NULL,
  value_num   REAL,             -- numeric value (e.g., 3.0 bps, 2.95 %)
  value_text  TEXT,             -- raw/alt value when non-numeric
  details     TEXT,             -- your “Details” string
  source      TEXT,             -- 'FRED','Quandl','Yahoo','NYFed','Manual'
  is_stale    INTEGER DEFAULT 0,
  created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (run_id, metric_id),
  FOREIGN KEY (run_id)  REFERENCES runs(run_id),
  FOREIGN KEY (metric_id) REFERENCES metrics(metric_id)
);

CREATE INDEX IF NOT EXISTS idx_obs_metric_date ON observations(metric_id, run_id);
