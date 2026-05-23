"""GME financials, SEC filing registry, full metrics table."""
import os
import sqlite3

import pandas as pd
import streamlit as st

from dashboard._constants import OB, SIG_RANK, SIG_BG
from dashboard._html import _html, section_label, badge, corners
from dashboard._data import _load_sec_entities

_APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DB_PATH  = os.path.join(_APP_ROOT, "marketwatcher.db")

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

    for ent in _load_sec_entities():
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


