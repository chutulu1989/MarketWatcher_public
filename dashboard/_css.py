"""Global CSS injection — all dashboard styling in one place."""
from __future__ import annotations
import streamlit as st
from dashboard._constants import OB


def inject_css() -> None:
    st.markdown(f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Roboto+Mono:wght@300;400;500;700&family=Share+Tech+Mono&display=swap');

@keyframes blink {{
  0%,100% {{ opacity:1; box-shadow:0 0 8px var(--sc,#ff3520); }}
  50%      {{ opacity:.5; box-shadow:0 0 20px var(--sc,#ff3520); }}
}}
@keyframes scan {{
  0%   {{ transform:translateY(-100%); }}
  100% {{ transform:translateY(100vh); }}
}}
/* Scanline overlay */
.stApp::before {{
  content:'';
  position:fixed;
  inset:0;
  background:repeating-linear-gradient(
    0deg,
    transparent,
    transparent 3px,
    rgba(0,0,0,0.07) 3px,
    rgba(0,0,0,0.07) 4px
  );
  pointer-events:none;
  z-index:9999;
}}

html, body, .stApp {{ background:{OB['bg_app']} !important; }}

.main .block-container,
[data-testid="stMainBlockContainer"] {{
  background:{OB['bg_app']} !important;
  color:{OB['text']} !important;
  font-family:'Roboto Mono',monospace;
  max-width:100% !important;
  padding:0 1.6rem 2rem !important;
}}

#MainMenu, footer, header, .stDeployButton,
[data-testid="stToolbar"],
[data-testid="stDecoration"] {{ display:none !important; }}

/* Inputs */
.stSelectbox > div > div,
.stMultiSelect > div > div {{
  background:{OB['bg_panel']} !important;
  border:1px solid {OB['border']} !important;
  color:{OB['text']} !important;
  font-family:'Roboto Mono',monospace !important;
  font-size:12px !important;
  border-radius:0 !important;
}}

/* Buttons */
.stButton > button {{
  background:{OB['bg_surface']} !important;
  border:1px solid {OB['border_hi']} !important;
  color:{OB['accent_hi']} !important;
  font-family:'Roboto Mono',monospace !important;
  font-size:11px !important;
  font-weight:700 !important;
  letter-spacing:.12em !important;
  border-radius:0 !important;
  padding:6px 18px !important;
  text-transform:uppercase !important;
  transition:all .15s !important;
}}
.stButton > button:hover {{
  background:{OB['border']} !important;
  border-color:{OB['accent']} !important;
  color:#fff !important;
  box-shadow:0 0 12px {OB['accent']}60 !important;
}}

/* Tabs */
.stTabs [data-baseweb="tab-list"] {{
  background:{OB['bg_panel']};
  border-bottom:1px solid {OB['border']};
  gap:0;
}}
.stTabs [data-baseweb="tab"] {{
  background:transparent;
  color:{OB['text_dim']};
  font-family:'Roboto Mono',monospace;
  font-size:10px;
  font-weight:700;
  letter-spacing:.14em;
  border-right:1px solid {OB['border']};
  border-radius:0;
  padding:8px 20px;
}}
.stTabs [aria-selected="true"] {{
  background:{OB['bg_surface']} !important;
  color:{OB['accent_hi']} !important;
  border-bottom:2px solid {OB['accent']} !important;
}}

/* Spinner */
.stSpinner > div {{ border-top-color:{OB['accent']} !important; }}

/* Scrollbar */
::-webkit-scrollbar       {{ width:4px; height:4px; }}
::-webkit-scrollbar-track {{ background:{OB['bg_app']}; }}
::-webkit-scrollbar-thumb {{ background:{OB['border_hi']}; }}
::-webkit-scrollbar-thumb:hover {{ background:{OB['accent']}; }}

/* Success / error messages */
.stSuccess, .stError {{ font-family:'Roboto Mono',monospace !important; border-radius:0 !important; }}

/* Sidebar */
[data-testid="stSidebar"] {{
  background:{OB['bg_panel']} !important;
  border-right:1px solid {OB['border']} !important;
}}
[data-testid="stSidebar"] > div:first-child {{
  padding-top:0 !important;
}}

/* Sidebar collapse button inside sidebar — hide it so the panel can't be lost */
[data-testid="stSidebarCollapseButton"] {{ display:none !important; }}

/* Force sidebar visible even if session state has it collapsed */
[data-testid="stSidebar"][aria-expanded="false"] {{
  transform:translateX(0) !important;
  min-width:244px !important;
  visibility:visible !important;
}}
[data-testid="stSidebar"] .stRadio > div {{
  gap:0;
}}
[data-testid="stSidebar"] .stRadio label {{
  font-family:'Roboto Mono',monospace !important;
  font-size:10.5px !important;
  font-weight:700 !important;
  letter-spacing:.12em !important;
  color:{OB['text_dim']} !important;
  padding:8px 6px 8px 0 !important;
  border-bottom:1px solid {OB['border']} !important;
  cursor:pointer;
  transition:color .12s;
}}
[data-testid="stSidebar"] .stRadio label:hover {{
  color:{OB['accent_hi']} !important;
}}
[data-testid="stSidebar"] .stRadio [aria-checked="true"] + label,
[data-testid="stSidebar"] .stRadio input:checked ~ label {{
  color:{OB['phosphor']} !important;
}}

/* Alert ticker */
@keyframes mw_scroll {{
  0%   {{ transform: translateX(0); }}
  100% {{ transform: translateX(-50%); }}
}}
.mw-ticker-wrap {{
  overflow: hidden;
  background: {OB['bg_panel']};
  border-bottom: 1px solid {OB['border']};
  padding: 5px 0;
  margin: 0 -1.6rem 0 -1.6rem;
}}
.mw-ticker-inner {{
  display: inline-flex;
  animation: mw_scroll 80s linear infinite;
  font-family: 'Roboto Mono', monospace;
  font-size: 10px;
  letter-spacing: .06em;
}}

/* DFV / RoaringKitty alert */
@keyframes dfv-pulse {{
  0%   {{ border-color: #9333ea; box-shadow: 0 0 0px #9333ea44; }}
  50%  {{ border-color: #c084fc; box-shadow: 0 0 14px #9333ea88; }}
  100% {{ border-color: #9333ea; box-shadow: 0 0 0px #9333ea44; }}
}}
.dfv-alert {{
  animation: dfv-pulse 2s ease-in-out infinite;
  background: #0d0818;
  border: 2px solid #9333ea;
  border-radius: 6px;
  padding: 12px 18px;
  margin-bottom: 12px;
  font-family: 'Roboto Mono', monospace;
}}
</style>""", unsafe_allow_html=True)
