"""Data loading — SQLite primary with CSV fallback."""
from __future__ import annotations
import glob
import json
import os
import re
import sqlite3
from datetime import datetime

import pandas as pd
import streamlit as st

_APP_ROOT          = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SEC_ENTITIES_PATH = os.path.join(_APP_ROOT, "data", "sec_entities.json")


@st.cache_data(ttl=3600)
def _load_sec_entities() -> list:
    try:
        with open(_SEC_ENTITIES_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


@st.cache_data(ttl=60)
def load_data():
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
    base  = os.path.join(_APP_ROOT, "data")
    files = sorted(glob.glob(os.path.join(base, "*_market_snapshot.csv")))
    frames: dict = {}
    for f in files:
        m = re.search(r"(\d{8})_market_snapshot", f)
        if m:
            d    = datetime.strptime(m.group(1), "%Y%m%d").date()
            df_f = pd.read_csv(f)
            df_f["Date"] = d
            frames[d] = df_f
    if not frames:
        return pd.DataFrame(), {}
    return pd.concat(frames.values(), ignore_index=True), frames
