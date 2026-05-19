"""
dashboard/_html.py — pure HTML fragment helpers.

No Streamlit imports — all functions return plain strings safe for
st.markdown(..., unsafe_allow_html=True).
"""
from __future__ import annotations

from dashboard._constants import OB, SIG_COLOR, SIG_BG, SIG_RANK


def _html(raw: str) -> str:
    """Strip blank lines — prevents CommonMark from exiting HTML block mode."""
    return "\n".join(line for line in raw.splitlines() if line.strip())


def _rgba(hex6: str, alpha: float) -> str:
    """Convert '#rrggbb' to 'rgba(r,g,b,a)' — Plotly rejects 8-digit hex."""
    h = hex6.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"rgba({r},{g},{b},{alpha})"


def badge(level: str, small: bool = True) -> str:
    c  = SIG_COLOR.get(level, OB["na"])
    bg = SIG_BG.get(level, OB["na_bg"])
    pad = "1px 5px" if small else "3px 10px"
    fs  = "9px"    if small else "10.5px"
    return (
        f'<span style="background:{bg};color:{c};border:1px solid {c}55;'
        f'padding:{pad};font-family:Roboto Mono,monospace;font-size:{fs};'
        f'font-weight:700;letter-spacing:.1em;border-radius:0;white-space:nowrap;">'
        f'{level}</span>'
    )


def dot(level: str, px: int = 10) -> str:
    c = SIG_COLOR.get(level, OB["na"])
    anim = f"animation:blink 1.2s ease-in-out infinite;--sc:{c};" if level == "RED" else ""
    return (
        f'<span style="display:inline-block;width:{px}px;height:{px}px;'
        f'border-radius:50%;background:{c};box-shadow:0 0 7px {c}80;'
        f'{anim}vertical-align:middle;flex-shrink:0;"></span>'
    )


def corners(color: str) -> str:
    s = f"position:absolute;width:9px;height:9px;border-color:{color};"
    return (
        f'<span style="{s}top:0;left:0;border-top:2px solid;border-left:2px solid;"></span>'
        f'<span style="{s}top:0;right:0;border-top:2px solid;border-right:2px solid;"></span>'
        f'<span style="{s}bottom:0;left:0;border-bottom:2px solid;border-left:2px solid;"></span>'
        f'<span style="{s}bottom:0;right:0;border-bottom:2px solid;border-right:2px solid;"></span>'
    )


def section_label(text: str) -> str:
    return (
        f'<div style="font-family:Roboto Mono,monospace;font-size:9px;font-weight:700;'
        f'color:{OB["text_dim"]};letter-spacing:.2em;margin:16px 0 8px;'
        f'padding-bottom:4px;border-bottom:1px solid {OB["border"]};">◈ {text}</div>'
    )


def _hrule() -> str:
    return f'<hr style="border:none;border-top:1px solid {OB["border"]};margin:8px 0;">'


# ── Fuzzy metric lookup ───────────────────────────────────────────────────────
def get_signal(name: str, lookup: dict) -> str:
    if name in lookup:
        return lookup[name]
    nl = name.lower()
    for k, v in lookup.items():
        if nl[:18] in k.lower() or k.lower()[:18] in nl:
            return v
    return "N/A"


def worst(signals: list[str]) -> str:
    return max(signals, key=lambda s: SIG_RANK.get(s, 0))
