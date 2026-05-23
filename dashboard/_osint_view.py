"""OSINT config panel: Google Trends, source toggles, collection health."""
import json
import os
import sqlite3

import pandas as pd
import streamlit as st

from dashboard._constants import OB
from dashboard._html import _html, section_label

_APP_ROOT      = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DB_PATH       = os.path.join(_APP_ROOT, "marketwatcher.db")
_GT_CACHE_PATH = os.path.join(_APP_ROOT, "data", "google_trends_cache.json")

try:
    from fetchers._config import (
        _OSINT_CONFIG_DEFAULT as _OSINT_CFG_DEFAULT,
        load_osint_config, save_osint_config,
    )
    _load_osint_cfg = load_osint_config
    _save_osint_cfg = save_osint_config
except Exception:
    _OSINT_CFG_DEFAULT: dict = {"google_trends": {"terms": []}, "sources": {}}
    def _load_osint_cfg() -> dict:  # type: ignore[misc]
        return {}
    def _save_osint_cfg(cfg) -> bool:  # type: ignore[misc]
        return False


def _has_table(con: sqlite3.Connection, name: str) -> bool:
    row = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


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


