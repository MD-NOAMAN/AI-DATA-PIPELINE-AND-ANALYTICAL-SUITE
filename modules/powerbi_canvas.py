"""
modules/powerbi_canvas.py  -  Power BI style report builder for Streamlit (drop-in)
=====================================================================================
Usage in your app:

    from modules.powerbi_canvas import render_bi_tab
    render_bi_tab()                                   # warehouse.duckdb tables + upload + sample
    render_bi_tab(tables={"sales": df1, "hr": df2})   # your own DataFrames
    render_bi_tab(llm=my_llm)                         # any object with .invoke(prompt).content

What you get
- Visual gallery (click an icon -> visual is added), field wells (Axis / Values / Legend)
- Slicers (dropdown, buttons, numeric range, date range), report-level filters
- Cross-filtering (click bars / points / slices), drill-down hierarchies
- Multi-page reports, undo, auto-save, JSON export/import, focus mode, reading view
- DAX-lite measures (safe AST evaluator, no eval) incl. CALCULATE / IF / DIVIDE
- AI Copilot: describe a measure -> formula, ask a question -> visual,
    "build me a dashboard", "explain this visual"
- Dashboard export (Export ribbon): PDF, PNG or Excel  ->  modules/dashboard_export.py
"""
from __future__ import annotations

import ast
import copy
import hashlib
import io
import json
import math
import operator
import os
import re
import uuid
import warnings
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

try:
    import duckdb
except ImportError:  # warehouse is optional
    duckdb = None

DB_PATH = "warehouse.duckdb"
REPORT_DIR = Path("bi_reports")

# ============================================================================
# Constants
# ============================================================================
ROWS = "# Row count"
NONE = "(none)"
AGG_MAP = {
    "Sum": "sum",
    "Average": "mean",
    "Count": "count",
    "Distinct count": "nunique",
    "Min": "min",
    "Max": "max",
    "Median": "median",
}
GRAINS = ["Year", "Quarter", "Month", "Day"]
SPANS = {"¼": 3, "⅓": 4, "½": 6, "⅔": 8, "¾": 9, "Full": 12}
NUMFMT = {
    "Auto": None,
    "Whole": ",.0f",
    "Decimal": ",.2f",
    "Percent": ".1%",
    "Currency": "$,.2f",
    "Compact": ".3s",
}
SORTS = ["Axis (A→Z)", "Value (high→low)", "Value (low→high)"]
PALETTES = {
    "Power BI": ["#3b82f6", "#60a5fa", "#a78bfa", "#f472b6", "#34d399", "#fbbf24", "#f87171", "#818cf8", "#38bdf8", "#4ade80"],
    "Executive": ["#1F3A5F", "#3D7EA6", "#8FB8DE", "#C9A227", "#7A8B99", "#B5651D", "#2E6F40", "#8C2F39", "#5C5C8A", "#A3B18A"],
    "Pastel": ["#8ECAE6", "#FFB5A7", "#B8E0D2", "#D6B2F0", "#FFE29A", "#A9D6E5", "#F4A6C0", "#C5DCA0", "#F9C784", "#B0A8B9"],
    "Colorblind safe": ["#0072B2", "#E69F00", "#009E73", "#CC79A7", "#56B4E9", "#D55E00", "#F0E442", "#000000", "#999999", "#882255"],
    "Neon": ["#00F5D4", "#F15BB5", "#FEE440", "#9B5DE5", "#00BBF9", "#FF6B6B", "#7CFF6B", "#FF9F1C", "#4361EE", "#B5179E"],
}
VISUALS = {
    "Clustered bar": "📶",
    "Clustered column": "📊",
    "Stacked column": "🧱",
    "100% stacked column": "▥",
    "Line": "📈",
    "Area": "🏔️",
    "Line & column": "📉",
    "Waterfall": "🌊",
    "Funnel": "🔻",
    "Scatter": "✴️",
    "Pie": "🥧",
    "Donut": "🍩",
    "Treemap": "🟦",
    "Gauge": "⏱️",
    "Card": "🔢",
    "KPI": "🎯",
    "Table": "📋",
    "Matrix": "🔳",
    "Slicer": "🎚️",
    "Text box": "🅣",
}
CROSS_TYPES = {
    "Clustered column", "Clustered bar", "Stacked column", "100% stacked column",
    "Line", "Area", "Line & column", "Pie", "Donut", "Treemap", "Funnel", "Waterfall",
}
DRILL_TYPES = CROSS_TYPES - {"Line & column"}
NO_LEGEND = {"Pie", "Donut", "Funnel", "Waterfall", "Line & column", "KPI"}
RIBBON = ["🏠 Home", "✨ Copilot", "∑ Modeling", "🎨 View", "📤 Export"]
PANE_TABS = ["🧱 Build", "🖌 Format", "🔍 Analytics"]

DAX_HELP = (
    "Functions: SUM AVERAGE COUNT DISTINCTCOUNT MIN MAX MEDIAN COUNTROWS() DIVIDE(a,b) IF(cond,a,b) "
    "CALCULATE(expr, Col = \"x\") ABS ROUND SQRT · reference other measures as [Name]. "
    "Example: DIVIDE(SUM(Profit), SUM(Sales)) * 100"
)

# ============================================================================
# CSS – Power BI clean, decluttered look & feel
# ============================================================================
CSS = """
<style>
[data-testid="stAppViewContainer"],
[data-testid="stMain"],
.main {
    background: #1b1c1f !important;
}
[data-testid="stSidebar"] {
    background: #222428 !important;
    border-right: 1px solid #32353c !important;
}
[data-testid="stMain"] > div:first-child {padding-top: 0.65rem !important;}

html, body, [class*="css"] {
    font-family: "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif !important;
    color: #d8dbe0;
}

[data-testid="stHeader"] {
    background: #18191c !important;
    border-bottom: 1px solid #2e3138;
}

div[data-testid="stRadio"] > label {display: none;}
div[data-testid="stRadio"] > div {
    display: flex;
    gap: 4px !important;
    background: #222428;
    border-bottom: 1px solid #343841;
    padding: 4px 6px;
    border-radius: 6px;
}
div[data-testid="stRadio"] > div > label {
    background: transparent;
    color: #b4bac4;
    font-size: 12px;
    font-weight: 600;
    padding: 5px 14px;
    border: none;
    cursor: pointer;
    transition: background .15s, color .15s;
    letter-spacing: .2px;
    border-radius: 5px !important;
}
div[data-testid="stRadio"] > div > label:hover {
    background: #2e323b;
    color: #ffffff;
}
div[data-testid="stRadio"] > div > label[data-baseweb="radio"] input:checked ~ div,
div[data-testid="stRadio"] > div > label[aria-checked="true"] {
    background: #3b82f6 !important;
    color: #ffffff !important;
}

[data-testid="stVerticalBlock"] > [data-testid="stVerticalBlock"] > div[data-testid="stVerticalBlockBorderWrapper"] {
    background: #24262b !important;
    border: 1px solid #2f333b !important;
    border-radius: 8px !important;
    padding: 12px 14px !important;
    margin-bottom: 6px !important;
}

div[data-baseweb="tab-list"],
[data-testid="stTabs"] {
    background: #222428 !important;
    border-bottom: 1px solid #32353c;
}

[data-testid="stVerticalBlockBorderWrapper"] {
    background: #222429 !important;
    border: 1px solid #2f333b !important;
    border-radius: 8px !important;
    padding: 12px 14px !important;
    box-shadow: 0 2px 8px rgba(0,0,0,.22) !important;
    transition: border-color .15s, box-shadow .15s;
}
[data-testid="stVerticalBlockBorderWrapper"]:hover {
    border-color: #464c59 !important;
    box-shadow: 0 4px 14px rgba(0,0,0,.3) !important;
}

[data-testid="stExpander"] {
    border: 1px solid #2f333b !important;
    border-radius: 8px !important;
    background: #222429 !important;
    margin-bottom: 8px !important;
}
[data-testid="stExpander"] summary {
    background: #26292f !important;
    color: #d8dbe0 !important;
    font-size: 12px;
    font-weight: 600;
    padding: 8px 12px;
    border-radius: 8px;
}
[data-testid="stExpander"] summary:hover {background: #2e323b !important;}

[data-testid="stButton"] > button[kind="primary"],
button[kind="primary"] {
    background: #3b82f6 !important;
    color: #ffffff !important;
    border: none !important;
    border-radius: 6px !important;
    font-weight: 600 !important;
    font-size: 12px !important;
    padding: 5px 12px !important;
    transition: background .15s, transform .1s;
}
[data-testid="stButton"] > button[kind="primary"]:hover {
    background: #2563eb !important;
    transform: translateY(-1px);
}
[data-testid="stButton"] > button,
button[kind="secondary"] {
    background: #282b31 !important;
    color: #d8dbe0 !important;
    border: 1px solid #363a43 !important;
    border-radius: 6px !important;
    font-size: 12px !important;
    padding: 4px 10px !important;
    transition: background .15s, border-color .15s;
}
[data-testid="stButton"] > button:hover {
    background: #32363f !important;
    border-color: #4b515e !important;
    color: #ffffff !important;
}
[data-testid="stDownloadButton"] > button {
    background: #282b31 !important;
    color: #d8dbe0 !important;
    border: 1px solid #363a43 !important;
    border-radius: 6px !important;
    font-size: 12px !important;
}
[data-testid="stDownloadButton"] > button:hover {
    background: #32363f !important;
    color: #ffffff !important;
}

[data-testid="stSelectbox"] > div > div,
[data-testid="stMultiselect"] > div > div,
[data-baseweb="select"] > div {
    background: #282b31 !important;
    border-color: #363a43 !important;
    border-radius: 6px !important;
    color: #d8dbe0 !important;
    font-size: 12px !important;
}
[data-baseweb="select"] > div:hover,
[data-baseweb="select"] > div:focus-within {
    border-color: #60a5fa !important;
}
[data-baseweb="popover"] [data-baseweb="menu"] {
    background: #282b31 !important;
    border: 1px solid #363a43 !important;
    border-radius: 6px !important;
}
[data-baseweb="menu"] li {
    background: #282b31 !important;
    color: #d8dbe0 !important;
    font-size: 12px !important;
}
[data-baseweb="menu"] li:hover,
[data-baseweb="menu"] li[aria-selected="true"] {
    background: #353942 !important;
    color: #ffffff !important;
}
[data-testid="stTextInput"] input,
[data-testid="stTextArea"] textarea {
    background: #282b31 !important;
    border: 1px solid #363a43 !important;
    border-radius: 6px !important;
    color: #d8dbe0 !important;
    font-size: 12px !important;
}
[data-testid="stTextInput"] input:focus,
[data-testid="stTextArea"] textarea:focus {
    border-color: #60a5fa !important;
    box-shadow: 0 0 0 1px rgba(96, 165, 250, 0.35) !important;
}

[data-testid="stSlider"] [data-baseweb="slider"] div[role="slider"] {
    background: #60a5fa !important;
    border-color: #60a5fa !important;
}
[data-testid="stSlider"] [data-baseweb="slider"] div[data-testid="stSliderTrackFill"] {
    background: #60a5fa !important;
}

[data-baseweb="checkbox"] span[data-checked="true"],
[data-baseweb="checkbox"] span[aria-checked="true"] {
    background: #3b82f6 !important;
    border-color: #3b82f6 !important;
}
[data-testid="stToggle"] span[aria-checked="true"] {
    background: #3b82f6 !important;
}

[data-testid="stDataFrame"] {
    background: #222429 !important;
    border: 1px solid #2f333b !important;
    border-radius: 8px !important;
}
[data-testid="stDataFrame"] th {
    background: #282b31 !important;
    color: #d8dbe0 !important;
    font-size: 11px !important;
    font-weight: 700 !important;
    border-bottom: 1px solid #464c59 !important;
    text-transform: uppercase;
    letter-spacing: .4px;
}
[data-testid="stDataFrame"] td {
    background: #222429 !important;
    color: #c8cdd6 !important;
    font-size: 11px !important;
    border-bottom: 1px solid #2d3139 !important;
}
[data-testid="stDataFrame"] tr:hover td {
    background: #2d3139 !important;
}

[data-testid="stAlert"] {
    border-radius: 6px !important;
    font-size: 12px !important;
}

[data-testid="stCaptionContainer"], small, caption {
    color: #8b92a0 !important;
    font-size: 11px !important;
}

[data-testid="stMarkdownContainer"] h1 {font-size: 1.45rem; color: #f3f4f6; border-bottom: 1px solid #343841; padding-bottom: 6px;}
[data-testid="stMarkdownContainer"] h2 {font-size: 1.15rem; color: #f3f4f6;}
[data-testid="stMarkdownContainer"] h3 {font-size: 1rem; color: #d8dbe0;}
[data-testid="stMarkdownContainer"] p  {color: #c8cdd6; font-size: 13px; line-height: 1.55;}
[data-testid="stMarkdownContainer"] code {
    background: #2d3139;
    color: #93c5fd;
    border-radius: 4px;
    padding: 1px 6px;
    font-size: 11px;
}

[data-testid="stHorizontalBlock"] {gap: 14px !important;}

[data-testid="stFileUploader"] > div {
    background: #25282e !important;
    border: 1px dashed #464c59 !important;
    border-radius: 8px !important;
    color: #9ca3af !important;
}

[data-testid="stNumberInput"] input {
    background: #282b31 !important;
    border: 1px solid #363a43 !important;
    color: #d8dbe0 !important;
    border-radius: 6px !important;
    font-size: 12px !important;
}

::-webkit-scrollbar { width: 6px; height: 6px; }
::-webkit-scrollbar-track { background: #1b1c1f; }
::-webkit-scrollbar-thumb { background: #343841; border-radius: 4px; }
::-webkit-scrollbar-thumb:hover { background: #4b515e; }

.pbi-title {
    font-weight: 600;
    font-size: 13px;
    margin: 0 0 2px 0;
    color: #f3f4f6;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    letter-spacing: .1px;
}
.pbi-sub {font-size: 11px; color: #8b92a0; margin: 0 0 6px 0; letter-spacing: .1px;}

.pbi-pane-h {
    font-weight: 700;
    font-size: 11px;
    color: #93c5fd;
    margin: 12px 0 8px 0;
    text-transform: uppercase;
    letter-spacing: .6px;
    border-bottom: 1px solid #2f333b;
    padding-bottom: 5px;
}

.pbi-kpi {
    text-align: left;
    padding: 10px 12px;
    background: #262930;
    border: 1px solid #323640;
    border-radius: 8px;
    min-height: 76px;
}
.pbi-kpi .v {
    font-size: 1.85rem;
    font-weight: 700;
    color: #f3f4f6;
    line-height: 1.15;
    letter-spacing: -0.5px;
}
.pbi-kpi .l {
    font-size: .74rem;
    color: #9ca3af;
    text-transform: uppercase;
    letter-spacing: .5px;
    margin-top: 4px;
}
.pbi-kpi .d {
    font-size: .8rem;
    font-weight: 600;
    margin-top: 6px;
}

.pbi-empty {
    border: 1.5px dashed #363a43;
    border-radius: 8px;
    padding: 24px 16px;
    text-align: center;
    color: #8b92a0;
    font-size: 12px;
    display: flex;
    flex-direction: column;
    justify-content: center;
    background: #202227;
    gap: 6px;
}

[class*="st-key-pbiwell"] {
    border: 1px solid #323640;
    border-radius: 6px;
    padding: 8px 10px;
    margin-bottom: 8px;
    background: #202227;
    transition: border-color .15s;
}
[class*="st-key-pbiwell"]:focus-within {
    border-color: #60a5fa;
}
.pbi-well-l {
    font-size: 10px;
    color: #9ca3af;
    margin: 0 0 4px 0;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: .4px;
}

div[data-testid="stSelectbox"] label {
    font-size: 11px !important;
    color: #9ca3af !important;
    font-weight: 600 !important;
    text-transform: uppercase;
    letter-spacing: .3px;
}

[data-testid="stPlotlyChart"] {
    border-radius: 6px;
    overflow: hidden;
    margin-top: 4px;
}

[data-testid="stCaptionContainer"] span b {color: #93c5fd !important;}
[data-testid="stButton"] > button {min-width: 34px !important;}
[data-testid="stSpinner"] > div {border-top-color: #60a5fa !important;}

[data-baseweb="tag"] {
    background: #323640 !important;
    border: none !important;
    border-radius: 4px !important;
    color: #e5e7eb !important;
    font-size: 11px !important;
}
[data-baseweb="tag"] span:last-child {color: #9ca3af !important;}

[data-baseweb="tooltip"] div {
    background: #323640 !important;
    color: #e5e7eb !important;
    font-size: 11px !important;
    border-radius: 6px !important;
}

[data-testid="stDateInput"] input {
    background: #282b31 !important;
    border: 1px solid #363a43 !important;
    color: #d8dbe0 !important;
    border-radius: 6px !important;
    font-size: 12px !important;
}

[data-testid="stPills"] button {
    background: #282b31 !important;
    border: 1px solid #363a43 !important;
    color: #d8dbe0 !important;
    border-radius: 6px !important;
    font-size: 11px !important;
}
[data-testid="stPills"] button[aria-pressed="true"],
[data-testid="stPills"] button[data-active="true"] {
    background: #3b82f6 !important;
    color: #ffffff !important;
    border-color: #3b82f6 !important;
    font-weight: 600 !important;
}

hr {border-color: #2f333b !important;}

[data-testid="stCode"] {
    background: #262930 !important;
    border: 1px solid #323640 !important;
    border-radius: 6px !important;
    font-size: 11px !important;
}
[data-testid="stCode"] code {color: #93c5fd !important;}

[data-testid="stAlert"][data-baseweb="notification"][kind="positive"] {
    background: rgba(16, 185, 129, .14) !important;
    border-left: 3px solid #34d399 !important;
}
[data-testid="stAlert"][data-baseweb="notification"][kind="warning"] {
    background: rgba(251, 191, 36, .14) !important;
    border-left: 3px solid #fbbf24 !important;
}
[data-testid="stAlert"][data-baseweb="notification"][kind="error"] {
    background: rgba(248, 113, 113, .14) !important;
    border-left: 3px solid #f87171 !important;
}
</style>

<div style="
    display:flex; align-items:center; gap:10px;
    background:#18191c;
    border-bottom:1px solid #2f333b;
    padding:8px 16px;
    margin:-0.65rem -1rem 0.75rem -1rem;
">
  <svg width="20" height="20" viewBox="0 0 32 32" fill="none">
    <rect width="32" height="32" rx="6" fill="#3b82f6"/>
    <rect x="6" y="18" width="4" height="10" rx="1" fill="#ffffff" opacity=".85"/>
    <rect x="12" y="12" width="4" height="16" rx="1" fill="#ffffff" opacity=".9"/>
    <rect x="18" y="6" width="4" height="22" rx="1" fill="#ffffff"/>
    <rect x="24" y="10" width="4" height="18" rx="1" fill="#ffffff" opacity=".75"/>
  </svg>
  <span style="font-size:14px;font-weight:700;color:#f3f4f6;letter-spacing:.3px;">Power BI</span>
  <span style="font-size:12px;color:#8b92a0;margin-left:2px;">Report Builder</span>
  <div style="flex:1;"></div>
  <span style="font-size:11px;color:#6b7280;">Canvas View</span>
</div>
"""

# ============================================================================
# Streamlit compatibility helpers
# ============================================================================
_WIDTH_MODE = {}


def stretch(fn, *a, **kw):
    name = getattr(fn, "__name__", str(fn))
    if _WIDTH_MODE.get(name) != "old":
        try:
            out = fn(*a, width="stretch", **kw)
            _WIDTH_MODE[name] = "new"
            return out
        except (TypeError, st.errors.StreamlitAPIException):
            _WIDTH_MODE[name] = "old"
    return fn(*a, use_container_width=True, **kw)


def pick(label, options, value, key, **kw):
    options = list(options)
    if key in st.session_state and st.session_state[key] not in options:
        del st.session_state[key]
    idx = options.index(value) if value in options else 0
    return st.selectbox(label, options, index=idx, key=key, **kw)


def pick_multi(label, options, value, key, **kw):
    options = list(options)
    if key in st.session_state:
        st.session_state[key] = [x for x in st.session_state[key] if x in options]
        return st.multiselect(label, options, key=key, **kw)
    return st.multiselect(label, options, default=[x for x in value if x in options], key=key, **kw)


# ============================================================================
# Small helpers
# ============================================================================
def fmt_num(x):
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "–"
    a = abs(x)
    if a >= 1e9:
        return f"{x / 1e9:.2f}B"
    if a >= 1e6:
        return f"{x / 1e6:.2f}M"
    if a >= 1e4:
        return f"{x / 1e3:.1f}K"
    if float(x).is_integer():
        return f"{int(x):,}"
    return f"{x:,.2f}"


def fmt_val(x, name="Auto"):
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "–"
    if name == "Whole":
        return f"{x:,.0f}"
    if name == "Decimal":
        return f"{x:,.2f}"
    if name == "Percent":
        return f"{x * 100:.1f}%"
    if name == "Currency":
        return f"${x:,.2f}"
    if name == "Compact":
        return fmt_num(x)
    return fmt_num(x)


def is_dt(s):
    return pd.api.types.is_datetime64_any_dtype(s)


def is_num(s):
    return pd.api.types.is_numeric_dtype(s) and not pd.api.types.is_bool_dtype(s) and not is_dt(s)


def is_measure(y, measures):
    return isinstance(y, str) and y.startswith("ƒ ") and y[2:] in measures


def norm_val(x):
    if isinstance(x, (int, float, np.integer, np.floating)) and not isinstance(x, bool) and float(x).is_integer():
        return str(int(x))
    return str(x)


def key_str(s):
    return s.map(lambda v: norm_val(v) if pd.notna(v) else "(Blank)")


def dim_series(df, field, grain):
    s = df[field]
    if is_dt(s):
        if grain == "Year":
            out = s.dt.strftime("%Y")
        elif grain == "Quarter":
            out = s.dt.strftime("%Y") + "-Q" + s.dt.quarter.astype("Int64").astype(str)
        elif grain == "Day":
            out = s.dt.strftime("%Y-%m-%d")
        else:
            out = s.dt.strftime("%Y-%m")
        return out.where(s.notna(), "(Blank)")
    if is_num(s):
        return s
    return s.astype(object).where(s.notna(), "(Blank)").astype(str)


# ============================================================================
# DAX-lite: safe AST evaluator (no eval)
# ============================================================================
_AGG_FN = {
    "SUM": "sum", "AVERAGE": "mean", "AVG": "mean", "COUNT": "count",
    "MIN": "min", "MAX": "max", "MEDIAN": "median", "DISTINCTCOUNT": "nunique",
}
_BIN = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: lambda a, b: float("nan") if b == 0 else a / b,
    ast.Mod: lambda a, b: float("nan") if b == 0 else a % b,
}
_CMP = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}


def _prep(expr):
    e = expr.strip()
    e = re.sub(r"\[([^\]]+)\]", lambda m: f"_ref({m.group(1).strip()!r})", e)
    e = e.replace("<>", "!=")
    e = re.sub(r"(?<![<>!=])=(?!=)", "==", e)
    e = e.replace("&&", " and ").replace("||", " or ")
    return e


def _colname(node, df):
    name = None
    if isinstance(node, ast.Name):
        name = node.id
    elif isinstance(node, ast.Constant) and isinstance(node.value, str):
        name = node.value
    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_ref" \
            and node.args and isinstance(node.args[0], ast.Constant):
        name = str(node.args[0].value)
    if name is None:
        raise ValueError("expected a column name")
    if name in df.columns:
        return name
    low = {str(c).lower(): c for c in df.columns}
    if name.lower() in low:
        return low[name.lower()]
    raise ValueError(f"unknown column '{name}'")


def _scalar(x):
    if isinstance(x, (int, float, bool, np.integer, np.floating)):
        return float(x)
    raise ValueError("expected a number")


def _ev(node, df, M, depth):
    if depth > 8:
        raise ValueError("measure nesting too deep")
    if isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float, str, bool)):
            return node.value
        raise ValueError("bad constant")
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
        return _BIN[type(node.op)](_scalar(_ev(node.left, df, M, depth)), _scalar(_ev(node.right, df, M, depth)))
    if isinstance(node, ast.UnaryOp):
        v = _ev(node.operand, df, M, depth)
        if isinstance(node.op, ast.USub):
            return -_scalar(v)
        if isinstance(node.op, ast.UAdd):
            return _scalar(v)
        if isinstance(node.op, ast.Not):
            return not v
    if isinstance(node, ast.BoolOp):
        vals = [_ev(n, df, M, depth) for n in node.values]
        return all(vals) if isinstance(node.op, ast.And) else any(vals)
    if isinstance(node, ast.Compare):
        left = _ev(node.left, df, M, depth)
        for op, comp in zip(node.ops, node.comparators):
            right = _ev(comp, df, M, depth)
            if type(op) not in _CMP or not _CMP[type(op)](left, right):
                return False
            left = right
        return True
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        fn, args = node.func.id.upper() if node.func.id != "_ref" else "_ref", node.args
        if fn == "_ref":
            name = str(args[0].value)
            if name in M:
                return _ev(ast.parse(_prep(M[name]), mode="eval").body, df, M, depth + 1)
            raise ValueError(f"unknown measure [{name}]")
        if fn in _AGG_FN and len(args) == 1:
            col = _colname(args[0], df)
            s = df[col]
            if not is_num(s) and _AGG_FN[fn] not in ("count", "nunique"):
                raise ValueError(f"{fn} needs a numeric column ('{col}' is not)")
            if len(s) == 0:
                return 0.0 if fn in ("SUM", "COUNT", "DISTINCTCOUNT") else float("nan")
            v = getattr(s, _AGG_FN[fn])()
            return float("nan") if pd.isna(v) else float(v)
        if fn in ("MIN", "MAX") and len(args) == 2:
            a, b = (_scalar(_ev(x, df, M, depth)) for x in args)
            return min(a, b) if fn == "MIN" else max(a, b)
        if fn == "COUNTROWS":
            return float(len(df))
        if fn == "DIVIDE" and len(args) in (2, 3):
            a, b = _scalar(_ev(args[0], df, M, depth)), _scalar(_ev(args[1], df, M, depth))
            alt = _scalar(_ev(args[2], df, M, depth)) if len(args) == 3 else float("nan")
            return alt if b == 0 or math.isnan(b) else a / b
        if fn == "ABS" and len(args) == 1:
            return abs(_scalar(_ev(args[0], df, M, depth)))
        if fn == "SQRT" and len(args) == 1:
            x = _scalar(_ev(args[0], df, M, depth))
            return math.sqrt(x) if x >= 0 else float("nan")
        if fn == "ROUND" and len(args) in (1, 2):
            x = _scalar(_ev(args[0], df, M, depth))
            n = int(_scalar(_ev(args[1], df, M, depth))) if len(args) == 2 else 0
            return float("nan") if math.isnan(x) else round(x, n)
        if fn == "IF" and len(args) in (2, 3):
            if _ev(args[0], df, M, depth):
                return _ev(args[1], df, M, depth)
            return _ev(args[2], df, M, depth) if len(args) == 3 else float("nan")
        if fn == "CALCULATE" and len(args) >= 1:
            sub = df
            for f in args[1:]:
                if not (isinstance(f, ast.Compare) and len(f.ops) == 1 and type(f.ops[0]) in _CMP):
                    raise ValueError("CALCULATE filters look like Region = \"West\"")
                col = _colname(f.left, df)
                rhs = _ev(f.comparators[0], df, M, depth)
                s = sub[col]
                if is_num(s):
                    rhs = float(rhs)
                elif not is_dt(s):
                    s = s.astype(str)
                    rhs = str(rhs)
                sub = sub[_CMP[type(f.ops[0])](s, rhs)]
            return _ev(args[0], sub, M, depth)
    raise ValueError("unsupported expression")


def check_measure(expr, df, measures=None):
    try:
        tree = ast.parse(_prep(expr), mode="eval")
    except SyntaxError as e:
        raise ValueError(f"syntax error: {e.msg}")
    return _scalar(_ev(tree.body, df, measures or {}, 0))


def eval_measure(expr, df, measures=None):
    try:
        return float(check_measure(expr, df, measures))
    except Exception:
        return float("nan")


def safe_eval_column(df, expr):
    if re.search(r"__|@|import|exec|lambda|open\(|eval\(", expr):
        raise ValueError("expression not allowed")
    out = df.eval(expr)
    if not hasattr(out, "__len__") or len(out) != len(df):
        out = pd.Series([out] * len(df), index=df.index)
    return out


# ============================================================================
# Data access
# ============================================================================
def warehouse_tables(db_path=DB_PATH):
    if duckdb is None or not os.path.exists(db_path):
        return []
    try:
        con = duckdb.connect(db_path, read_only=True)
        names = [r[0] for r in con.execute("SHOW TABLES").fetchall()]
        con.close()
        return names
    except Exception:
        return []


def prepare_dates(df):
    for c in df.columns:
        s = df[c]
        if is_num(s) or is_dt(s) or pd.api.types.is_bool_dtype(s):
            continue
        by_name = bool(re.search(r"date|time|day|month|year|dt$", str(c), re.I))
        sample = s.dropna().astype(str).head(60)
        if sample.empty or not (by_name or sample.str.contains(r"^\d{1,4}[-/]\d{1,2}[-/]\d{1,4}", regex=True).mean() > 0.9):
            continue
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            conv = pd.to_datetime(s, errors="coerce")
        if conv.notna().mean() > 0.8:
            df[c] = conv
    return df


@st.cache_data(show_spinner=False)
def _load_table(path, table, mtime):
    con = duckdb.connect(path, read_only=True)
    safe = table.replace('"', '""')
    df = con.execute(f'SELECT * FROM "{safe}"').fetchdf()
    con.close()
    return prepare_dates(df)


@st.cache_data(show_spinner=False)
def _load_upload(name, data):
    bio = io.BytesIO(data)
    df = pd.read_csv(bio) if name.lower().endswith(".csv") else pd.read_excel(bio)
    return prepare_dates(df)


@st.cache_data(show_spinner=False)
def sample_data():
    rng = np.random.default_rng(7)
    n = 4000
    dates = pd.to_datetime("2023-01-01") + pd.to_timedelta(rng.integers(0, 730, n), unit="D")
    cat = rng.choice(["Technology", "Furniture", "Office Supplies"], n, p=[0.3, 0.25, 0.45])
    prods = {
        "Technology": ["Phone", "Laptop", "Monitor", "Headset"],
        "Furniture": ["Chair", "Desk", "Bookcase", "Lamp"],
        "Office Supplies": ["Paper", "Binder", "Pens", "Labels"],
    }
    prices = {
        "Phone": 600, "Laptop": 1100, "Monitor": 300, "Headset": 80,
        "Chair": 220, "Desk": 450, "Bookcase": 260, "Lamp": 60,
        "Paper": 8, "Binder": 12, "Pens": 5, "Labels": 6,
    }
    product = [rng.choice(prods[c]) for c in cat]
    price = np.array([prices[p] for p in product], dtype=float)
    qty = rng.integers(1, 9, n)
    sales = price * qty * rng.uniform(0.85, 1.1, n)
    profit = sales * rng.normal(0.18, 0.12, n)
    return pd.DataFrame({
        "Order_ID": np.arange(1, n + 1),
        "Order_Date": dates,
        "Region": rng.choice(["North", "South", "East", "West"], n),
        "Segment": rng.choice(["Consumer", "Corporate", "Home Office"], n, p=[0.5, 0.3, 0.2]),
        "Category": cat,
        "Product": product,
        "Quantity": qty,
        "Sales": sales.round(2),
        "Profit": profit.round(2),
    })


def pick_source(tables, db_path=DB_PATH):
    mem = {k: v for k, v in tables.items() if isinstance(v, pd.DataFrame)} if isinstance(tables, dict) else {}
    names = list(mem) or (list(tables) if tables else warehouse_tables(db_path))
    opts = names + ["⬆ Upload CSV / Excel", "🧪 Sample dataset"]
    choice = st.selectbox("🗄️ Dataset", opts, key="pbi_source")
    if choice in mem:
        return choice, prepare_dates(mem[choice].copy())
    if choice in names:
        try:
            return choice, _load_table(db_path, choice, os.path.getmtime(db_path))
        except Exception as e:
            st.error(f"Could not read table `{choice}`: {e}")
            return None, None
    if choice.startswith("⬆"):
        up = st.file_uploader("Upload", type=["csv", "xlsx", "xls"], key="pbi_upload", label_visibility="collapsed")
        if up is None:
            st.info("Upload a CSV / Excel file, or pick another dataset.")
            return None, None
        try:
            return up.name, _load_upload(up.name, up.getvalue())
        except Exception as e:
            st.error(f"Could not read file: {e}")
            return None, None
    return "Sample sales data", sample_data().copy()


# ============================================================================
# Report model
# ============================================================================
def apply_type_defaults(v, ctx):
    t = v["type"]
    v["span"], v["height"] = 6, 330
    if t in ("Card", "KPI", "Gauge"):
        v["span"], v["height"] = 3, {"Card": 150, "KPI": 220, "Gauge": 260}[t]
    elif t == "Slicer":
        v["span"], v["height"] = 3, 120
    elif t in ("Table", "Matrix"):
        v["span"], v["height"] = 12, 310
    elif t == "Text box":
        v["span"], v["height"] = 6, 130
    elif t in ("Line", "Area", "Line & column"):
        v["span"], v["height"] = 12, 330


def new_visual(ctx, vtype="Clustered column", blank=False, **kw):
    cols, nums, cats, dates = ctx["cols"], ctx["nums"], ctx["cats"], ctx["dates"]
    v = {
        "id": uuid.uuid4().hex[:8],
        "type": vtype,
        "x": (cats or dates or cols)[0],
        "y": (nums or [ROWS])[0],
        "agg": "Sum",
        "y2": (nums[1] if len(nums) > 1 else ROWS),
        "agg2": "Average",
        "color": NONE,
        "size": NONE,
        "grain": "Month",
        "sort": SORTS[0],
        "top_n": 0,
        "span": 6,
        "height": 330,
        "cols": cols[:6],
        "target": 0.0,
        "labels": False,
        "legend": True,
        "numfmt": "Auto",
        "avg_line": False,
        "trend": False,
        "as_table": False,
        "text": "## Heading\nWrite here..",
        "style": "Dropdown",
        "vf_field": NONE,
        "vf_vals": [],
        "drill": [],
        "lvl": 0,
        "path": [],
    }
    apply_type_defaults(v, ctx)
    if vtype in ("Clustered column", "Clustered bar", "Funnel", "Treemap", "Pie", "Donut"):
        v["sort"], v["top_n"] = SORTS[1], 10
    if blank:
        v.update(x=NONE, y=NONE, y2=NONE, color=NONE, size=NONE, cols=[])
    else:
        if vtype in ("Line", "Area", "Line & column", "KPI") and dates:
            v["x"] = dates[0]
        if vtype == "Scatter" and len(nums) > 1:
            v["x"], v["y"] = nums[0], nums[1]
    v.update(kw)
    return v


def missing(v):
    t = v["type"]
    if t == "Text box":
        return []
    if t == "Table":
        return [] if v.get("cols") else ["Columns"]
    if t == "Slicer":
        return [] if v["x"] != NONE else ["Field"]
    if t in ("Card", "Gauge", "KPI"):
        return [] if v["y"] != NONE else ["Value"]
    if t == "Scatter":
        return [n for n, k in (("X axis", "x"), ("Y axis", "y")) if v[k] == NONE]
    out = []
    if v["x"] == NONE:
        out.append("Rows" if t == "Matrix" else "Axis")
    if v["y"] == NONE:
        out.append("Values")
    return out


def auto_title(v, M):
    t = v["type"]
    if t in ("Text box", "Table"):
        return "Text box" if t == "Text box" else "Table"
    if t == "Slicer":
        return v["x"] if v["x"] != NONE else "Slicer"
    if t in ("Card", "Gauge", "KPI"):
        return y_label(v, M) or t
    if t == "Scatter":
        return f"{v['y']} vs {v['x']}" if not missing(v) else "Scatter"
    if not missing(v):
        return f"{y_label(v, M)} by {v['x']}"
    return t


def default_report(ctx):
    nums, cats, dates, cols = ctx["nums"], ctx["cats"], ctx["dates"], ctx["cols"]
    first = (nums or [ROWS])[0]
    vis = []
    if cats:
        vis.append(new_visual(ctx, "Slicer", x=cats[0], title=cats[0], style="Buttons"))
    if dates:
        vis.append(new_visual(ctx, "Slicer", x=dates[0], title=dates[0]))
    for n in nums[:2]:
        vis.append(new_visual(ctx, "Card", y=n, title=f"Total {n}"))
    if dates:
        vis.append(new_visual(ctx, "Line", x=dates[0], y=first, title=f"{first} by month"))
    if cats:
        vis.append(new_visual(ctx, "Clustered column", x=cats[0], y=first, title=f"{first} by {cats[0]}"))
    if len(cats) > 1:
        vis.append(new_visual(ctx, "Donut", x=cats[1], y=first, title=f"{first} by {cats[1]}"))
    vis.append(new_visual(ctx, "Table", cols=cols[:8], title="Details"))
    return {
        "pages": [{"id": uuid.uuid4().hex[:6], "name": "Page 1", "visuals": vis}],
        "measures": {},
        "columns": {},
        "filters": [],
        "theme": "Power BI",
    }


def report_path(name):
    return REPORT_DIR / (re.sub(r"\W+", "", name) + ".json")


def load_report(name):
    p = report_path(name)
    if p.exists():
        try:
            r = json.loads(p.read_text(encoding="utf-8"))
            if r.get("pages"):
                return r
        except Exception:
            pass
    return None


def dump(rep):
    return json.dumps(rep, sort_keys=True, default=str)


# ============================================================================
# Computation
# ============================================================================
def levels_of(v):
    return [v["x"]] + [c for c in v.get("drill", []) if c != v["x"]]


def cur_field(v):
    lv = levels_of(v)
    return lv[min(v.get("lvl", 0), len(lv) - 1)]


def agg_value(df, y, agg, M):
    if is_measure(y, M):
        return eval_measure(M[y[2:]], df, M)
    if y == ROWS:
        return float(len(df))
    if y not in df.columns or len(df) == 0:
        return float("nan")
    s = df[y]
    fn = AGG_MAP.get(agg, "sum")
    if not is_num(s) and fn not in ("count", "nunique"):
        fn = "nunique"
    val = getattr(s, fn)()
    return float("nan") if pd.isna(val) else float(val)


def summarise(df, field, grain, y, agg, M, color=None, sort=SORTS[0], top_n=0):
    color = color if color not in (None, NONE, field) and color in df.columns else None
    d = df.assign(_dim=dim_series(df, field, grain))
    keys = ["_dim"] + ([color] if color else [])
    if color:
        d[color] = d[color].astype(object).where(d[color].notna(), "(Blank)").astype(str)
    if d.empty:
        return pd.DataFrame(columns=keys + ["_val"]), color
    if is_measure(y, M):
        rows = []
        for k, g in d.groupby(keys, observed=True):
            rows.append((*(k if isinstance(k, tuple) else (k,)), eval_measure(M[y[2:]], g, M)))
        out = pd.DataFrame(rows, columns=keys + ["_val"])
    elif y == ROWS:
        out = d.groupby(keys, observed=True).size().reset_index(name="_val")
    else:
        fn = AGG_MAP.get(agg, "sum")
        if not is_num(d[y]) and fn not in ("count", "nunique"):
            fn = "nunique"
        out = d.groupby(keys, observed=True)[y].agg(fn).reset_index(name="_val")
    tot = out.groupby("_dim")["_val"].sum()
    if top_n and top_n > 0:
        keep = tot.nlargest(int(top_n)).index
        out = out[out["_dim"].isin(keep)]
        tot = tot[tot.index.isin(keep)]
    if sort == SORTS[0]:
        out = out.sort_values("_dim", kind="stable")
    else:
        order = tot.sort_values(ascending=(sort == SORTS[2])).index
        out = out.assign(_o=out["_dim"].map({k: i for i, k in enumerate(order)})).sort_values("_o").drop(columns="_o")
    if is_num(out["_dim"]):
        out["_dim"] = out["_dim"].map(norm_val)
    return out.reset_index(drop=True), color


def apply_slicer(df, field, val):
    if field not in df.columns or val is None:
        return df
    try:
        s = df[field]
        if is_dt(s):
            if isinstance(val, (tuple, list)) and len(val) == 2:
                return df[(s >= pd.Timestamp(val[0])) & (s < pd.Timestamp(val[1]) + pd.Timedelta(days=1))]
            return df
        if is_num(s):
            if isinstance(val, (tuple, list)) and len(val) == 2:
                if float(val[0]) <= float(s.min()) and float(val[1]) >= float(s.max()):
                    return df
                return df[(s >= val[0]) & (s <= val[1])]
            return df
        if isinstance(val, (list, tuple, set)) and len(val) > 0:
            return df[s.astype(str).isin({str(x) for x in val})]
    except Exception:
        pass
    return df


def slicer_key(R, v):
    return f"{R.kp}_{R.ver}_slc_{v['id']}"


def chart_key(R, v):
    return f"{R.kp}_{R.ver}_ch_{v['id']}_{v['type']}_{v.get('lvl', 0)}"


def point_key(vtype):
    return "label" if vtype in ("Pie", "Donut", "Treemap") else "y" if vtype in ("Clustered bar", "Funnel") else "x"


def selected_points(R, v):
    try:
        return st.session_state[chart_key(R, v)]["selection"]["points"]
    except Exception:
        return []


def collect_xfilters(R):
    res = []
    for v in R.page["visuals"]:
        if v["type"] not in CROSS_TYPES:
            continue
        field = cur_field(v)
        if field not in R.base.columns:
            continue
        k = point_key(v["type"])
        vals = {
            norm_val(p.get(k) if p.get(k) is not None else p.get("x"))
            for p in selected_points(R, v)
            if (p.get(k) is not None or p.get("x") is not None)
        }
        if vals:
            res.append((v["id"], field, v["grain"], vals))
    return res


def visual_df(R, v):
    df = R.pdf
    if R.cross:
        for vid, field, grain, vals in R.xfs:
            if vid != v["id"] and field in df.columns:
                df = df[key_str(dim_series(df, field, grain)).isin(vals)]
    if v.get("vf_field", NONE) in df.columns and v.get("vf_vals"):
        df = df[df[v["vf_field"]].astype(str).isin([str(x) for x in v["vf_vals"]])]
    lv = levels_of(v)
    for i, val in enumerate(v.get("path", [])):
        if i < len(lv) and lv[i] in df.columns:
            df = df[key_str(dim_series(df, lv[i], v["grain"])) == val]
    return df


# ============================================================================
# Figures
# ============================================================================
def y_label(v, M, key="y", akey="agg"):
    y = v[key]
    if y in (NONE, None):
        return ""
    if is_measure(y, M):
        return y[2:]
    return y if y == ROWS else f"{v[akey]} of {y}"


def auto_tickfmt(vals):
    try:
        return ",.0f" if float(np.nanmax(np.abs(vals))) >= 100 else ",.2f"
    except Exception:
        return ",.0f"


def style_fig(fig, v, R, horizontal=False):
    fig.update_layout(
        height=v["height"],
        margin=dict(l=14, r=14, t=24, b=28),
        colorway=R.pal,
        showlegend=bool(v.get("legend", True)),
        legend=dict(orientation="h", y=-0.22),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(size=12, color="#cbd5e1"),
    )
    f = NUMFMT.get(v.get("numfmt", "Auto"))
    if f:
        (fig.update_xaxes if horizontal else fig.update_yaxes)(tickformat=f)
    return fig


def build_fig(R, v, df):
    t, M = v["type"], R.measures
    if df.empty:
        return None, None
    field = cur_field(v)
    if field not in df.columns and t not in ("Scatter", "Gauge"):
        return None, None
    if t == "Scatter":
        if v["x"] not in df.columns or v["y"] not in df.columns:
            return None, None
        d = df.sample(5000, random_state=1) if len(df) > 5000 else df
        col = v["color"] if v["color"] in d.columns else None
        size = v["size"] if v["size"] in d.columns else None
        if size:
            d = d[d[size].fillna(0) >= 0]
        fig = px.scatter(d, x=v["x"], y=v["y"], color=col, size=size, opacity=0.75, color_discrete_sequence=R.pal)
        if v.get("trend") and is_num(d[v["x"]]) and is_num(d[v["y"]]):
            dd = d[[v["x"], v["y"]]].dropna()
            if len(dd) > 2:
                k, b = np.polyfit(dd[v["x"]], dd[v["y"]], 1)
                xs = np.array([dd[v["x"]].min(), dd[v["x"]].max()])
                fig.add_trace(go.Scatter(x=xs, y=k * xs + b, mode="lines", name="Trend", line=dict(dash="dash", color="#888")))
        return style_fig(fig, v, R), None
    if t == "Gauge":
        val = agg_value(df, v["y"], v["agg"], M)
        val = 0.0 if math.isnan(val) else val
        mx = v["target"] or (abs(val) * 1.3 or 1)
        gauge = {"axis": {"range": [0, mx]}, "bar": {"color": R.pal[0]}}
        if v["target"]:
            gauge["threshold"] = {"line": {"color": "red", "width": 3}, "value": v["target"]}
        vf = NUMFMT.get(v["numfmt"]) or (".3s" if abs(val) >= 1e4 else ",.2f")
        fig = go.Figure(go.Indicator(mode="gauge+number", value=val, gauge=gauge, number={"valueformat": vf, "font": {"color": "#f1f5f9"}}))
        fig.update_layout(height=v["height"], margin=dict(l=20, r=20, t=30, b=8), paper_bgcolor="rgba(0,0,0,0)")
        return fig, None
    use_color = v.get("color") if t not in NO_LEGEND else None
    out, color = summarise(df, field, v["grain"], v["y"], v["agg"], M, use_color, v["sort"], v["top_n"])
    if out.empty:
        return None, None
    lab = {"_dim": field, "_val": y_label(v, M)}
    horizontal = False
    fmt = lambda: NUMFMT.get(v["numfmt"]) or auto_tickfmt(out["_val"])  # noqa: E731
    if t in ("Clustered column", "Stacked column", "100% stacked column"):
        fig = px.bar(
            out, x="_dim", y="_val", color=color, labels=lab,
            color_discrete_sequence=R.pal, barmode="group" if t == "Clustered column" else "relative",
        )
        if t.startswith("100"):
            fig.update_layout(barnorm="percent")
        if v["labels"] and len(out) <= 12:
            fig.update_traces(texttemplate=f"%{{y:{fmt()}}}", textposition="auto")
    elif t == "Clustered bar":
        horizontal = True
        fig = px.bar(
            out, y="_dim", x="_val", color=color, labels=lab,
            orientation="h", barmode="group", color_discrete_sequence=R.pal,
        )
        fig.update_yaxes(autorange="reversed")
        if v["labels"] and len(out) <= 12:
            fig.update_traces(texttemplate=f"%{{x:{fmt()}}}", textposition="auto")
    elif t in ("Line", "Area"):
        fig = (
            px.line(out, x="_dim", y="_val", color=color, labels=lab, color_discrete_sequence=R.pal, markers=True)
            if t == "Line"
            else px.area(out, x="_dim", y="_val", color=color, labels=lab, color_discrete_sequence=R.pal)
        )
        if v["labels"] and t == "Line" and len(out) <= 12:
            fig.update_traces(mode="lines+markers+text", texttemplate=f"%{{y:{fmt()}}}", textposition="top center")
        if v["trend"]:
            tt = out.groupby("_dim", sort=False)["_val"].sum().reset_index()
            if len(tt) > 2:
                k, b = np.polyfit(np.arange(len(tt)), tt["_val"], 1)
                fig.add_trace(go.Scatter(
                    x=tt["_dim"], y=k * np.arange(len(tt)) + b, mode="lines",
                    name="Trend", line=dict(dash="dash", color="#888"),
                ))
    elif t == "Line & column":
        fig = make_subplots(specs=[[{"secondary_y": True}]])
        fig.add_trace(go.Bar(x=out["_dim"], y=out["_val"], name=y_label(v, M), marker_color=R.pal[0]), secondary_y=False)
        fig.update_yaxes(title_text=y_label(v, M), secondary_y=False)
        if v["y2"] != NONE:
            o2, _ = summarise(df, field, v["grain"], v["y2"], v["agg2"], M, None, v["sort"], v["top_n"])
            fig.add_trace(
                go.Scatter(x=o2["_dim"], y=o2["_val"], name=y_label(v, M, "y2", "agg2"), mode="lines+markers", line=dict(color=R.pal[2])),
                secondary_y=True,
            )
            fig.update_yaxes(title_text=y_label(v, M, "y2", "agg2"), secondary_y=True)
    elif t in ("Pie", "Donut"):
        fig = px.pie(out, names="_dim", values="_val", hole=0.55 if t == "Donut" else 0, color_discrete_sequence=R.pal)
        fig.update_traces(textinfo="percent+label" if v["labels"] else "percent")
    elif t == "Treemap":
        o = out[out["_val"] > 0].copy()
        if o.empty:
            return None, None
        fig = px.treemap(o, path=([color] if color else []) + ["_dim"], values="_val", color_discrete_sequence=R.pal)
        fig.update_traces(textinfo="label+value" if v["labels"] else "label")
    elif t == "Funnel":
        fig = px.funnel(out.sort_values("_val", ascending=False), y="_dim", x="_val", labels=lab, color_discrete_sequence=R.pal)
    elif t == "Waterfall":
        fig = go.Figure(go.Waterfall(
            x=list(out["_dim"]) + ["Total"],
            y=list(out["_val"]) + [0],
            measure=["relative"] * len(out) + ["total"],
            increasing={"marker": {"color": R.pal[9]}},
            decreasing={"marker": {"color": R.pal[7]}},
            totals={"marker": {"color": R.pal[0]}},
        ))
    else:
        return None, None
    if v.get("avg_line") and t in ("Clustered column", "Stacked column", "Clustered bar", "Line", "Area"):
        m = out["_val"].mean()
        if t == "Clustered bar":
            fig.add_vline(x=m, line_dash="dot", line_color="#E66C37", annotation_text=f"Avg {fmt_num(m)}")
        else:
            fig.add_hline(y=m, line_dash="dot", line_color="#E66C37", annotation_text=f"Avg {fmt_num(m)}")
    return style_fig(fig, v, R, horizontal), out


# ============================================================================
# Rendering
# ============================================================================
def render_slicer(R, v):
    f = v["x"]
    if f not in R.base.columns:
        st.warning("Field missing")
        return
    s = R.base[f]
    key = slicer_key(R, v)
    if is_num(s):
        lo, hi = float(s.min()), float(s.max())
        if lo < hi:
            st.slider(f, lo, hi, (lo, hi), key=key, label_visibility="collapsed")
        st.caption(f"{f}: {fmt_num(lo)} – {fmt_num(hi)}")
    elif is_dt(s) and s.notna().any():
        lo, hi = s.min().date(), s.max().date()
        st.date_input(f, (lo, hi), min_value=lo, max_value=hi, key=key, label_visibility="collapsed")
    else:
        opts = sorted(s.dropna().astype(str).unique().tolist())[:300]
        if v.get("style") == "Buttons" and hasattr(st, "pills") and len(opts) <= 12:
            st.pills(f, opts, selection_mode="multi", key=key, label_visibility="collapsed")
        else:
            st.multiselect(f, opts, key=key, placeholder=f"All {f}", label_visibility="collapsed")


def card_html(val, label, fmt, extra=""):
    return (
        f"<div class='pbi-kpi'><div class='v'>{fmt_val(val, fmt)}</div>"
        f"<div class='l'>{label}</div>{extra}</div>"
    )


def render_body(R, v, df):
    t, M = v["type"], R.measures
    if t == "Text box":
        st.markdown(v.get("text", ""))
        return
    ms = missing(v)
    if ms:
        st.markdown(
            f"<div class='pbi-empty' style='min-height: {max(60, int(v['height']) - 70)}px'>"
            f"Add data fields to <b>{', '.join(ms)}</b><br>"
            f"<span style='font-size:11px'>Use the Build pane, or tick fields in the Data pane →</span></div>",
            unsafe_allow_html=True,
        )
        return
    if t == "Slicer":
        render_slicer(R, v)
        return
    if t in ("Card", "KPI"):
        val = agg_value(df, v["y"], v["agg"], M)
        extra = ""
        if t == "KPI" and v["target"] and not math.isnan(val):
            diff = val - v["target"]
            colr = "#34d399" if diff >= 0 else "#f87171"
            extra = (
                f"<div class='d' style='color: {colr}'>{'▲' if diff >= 0 else '▼'} {fmt_num(abs(diff))} "
                f"vs target {fmt_num(v['target'])}</div>"
            )
        st.markdown(card_html(val, y_label(v, M), v["numfmt"], extra), unsafe_allow_html=True)
        if t == "KPI" and v["x"] in df.columns and not df.empty:
            out, _ = summarise(df, v["x"], v["grain"], v["y"], v["agg"], M, None, SORTS[0], 0)
            if len(out) > 1:
                fig = px.area(out, x="_dim", y="_val", color_discrete_sequence=[R.pal[0]])
                fig.update_xaxes(visible=False)
                fig.update_yaxes(visible=False)
                fig.update_layout(
                    height=max(80, v["height"] - 120),
                    margin=dict(l=0, r=0, t=0, b=0),
                    paper_bgcolor="rgba(0,0,0,0)",
                    plot_bgcolor="rgba(0,0,0,0)",
                )
                stretch(st.plotly_chart, fig, key=f"{chart_key(R, v)}_spark", config={"displayModeBar": False})
        return
    if t == "Table":
        cols = [c for c in v.get("cols", []) if c in df.columns] or list(df.columns[:8])
        stretch(st.dataframe, df[cols].head(2000), height=v["height"], hide_index=True)
        return
    if t == "Matrix":
        out, color = summarise(df, v["x"], v["grain"], v["y"], v["agg"], M, v.get("color"), v["sort"], v["top_n"])
        if out.empty:
            st.info("No data")
            return
        if color:
            pv = out.pivot_table(index="_dim", columns=color, values="_val", aggfunc="sum").fillna(0)
            pv["Total"] = pv.sum(axis=1)
        else:
            pv = out.set_index("_dim")[["_val"]].rename(columns={"_val": y_label(v, M)})
        pv.loc["Total"] = pv.sum()
        pv.index.name = v["x"]
        try:
            stretch(st.dataframe, pv.style.format("{:,.2f}").background_gradient(cmap="Blues", axis=None), height=v["height"])
        except Exception:
            stretch(st.dataframe, pv, height=v["height"])
        return
    fig, out = build_fig(R, v, df)
    if fig is None:
        st.info("No data for the current filters / fields")
        return
    if v.get("as_table") and out is not None:
        stretch(
            st.dataframe,
            out.rename(columns={"_dim": cur_field(v), "_val": y_label(v, M)}),
            height=v["height"],
            hide_index=True,
        )
        return
    kw = {}
    if v["type"] in CROSS_TYPES and R.select_ok:
        kw = dict(on_select="rerun", selection_mode=("points", "box"))
    stretch(st.plotly_chart, fig, key=chart_key(R, v), **kw)


def delete_visual(R, v):
    R.page["visuals"] = [x for x in R.page["visuals"] if x["id"] != v["id"]]
    if st.session_state.get(R.sel_key) == v["id"]:
        st.session_state[R.sel_key] = None
    if st.session_state.get(R.focus_key) == v["id"]:
        st.session_state[R.focus_key] = None
    st.rerun()


def tile_op(R, v, op):
    vis = R.page["visuals"]
    i = next(k for k, x in enumerate(vis) if x["id"] == v["id"])
    if op == "w-":
        v["span"] = max(2, int(v["span"]) - 1)
    elif op == "w+":
        v["span"] = min(12, int(v["span"]) + 1)
    elif op == "h-":
        v["height"] = max(100, int(v["height"]) - 40)
    elif op == "h+":
        v["height"] = min(900, int(v["height"]) + 40)
    elif op == "l" and i > 0:
        vis[i - 1], vis[i] = vis[i], vis[i - 1]
    elif op == "r" and i < len(vis) - 1:
        vis[i], vis[i + 1] = vis[i + 1], vis[i]
    elif op == "d":
        c = copy.deepcopy(v)
        c["id"] = uuid.uuid4().hex[:8]
        vis.insert(i + 1, c)
        st.session_state[R.sel_key] = c["id"]
    st.rerun()


FRAME_OPS = [
    ("W-", "Narrower", "w-"), ("W+", "Wider", "w+"),
    ("H-", "Shorter", "h-"), ("H+", "Taller", "h+"),
    ("◀", "Move earlier", "l"), ("▶", "Move later", "r"), ("⧉", "Duplicate", "d"),
]


def tile(R, v, focus=False):
    selected = st.session_state.get(R.sel_key) == v["id"]
    ckey = f"{R.kp}_tile_{v['id']}"
    try:
        box = st.container(border=True, key=ckey)
    except TypeError:
        box = st.container(border=True)
    with box:
        if selected and not focus:
            st.markdown(
                f"<style>.st-key-{ckey}{{outline: 1.5px solid #60a5fa; outline-offset: 2px; border-radius: 8px; box-shadow: 0 0 0 3px rgba(96,165,250,.18);}}</style>",
                unsafe_allow_html=True,
            )
        levels = levels_of(v)
        can_drill = v["type"] in DRILL_TYPES and len(levels) > 1
        hdr = st.columns([0.52, 0.09, 0.09, 0.1, 0.1, 0.1] if can_drill else [0.73, 0.09, 0.09, 0.09])
        sub = (" > ".join(v["path"]) + f" > {cur_field(v)}") if can_drill and v.get("path") else ""
        title = v["title"] or auto_title(v, R.measures) or v["type"]
        hdr[0].markdown(
            f"<p class='pbi-title'>{title}</p>" + (f"<p class='pbi-sub'>{sub}</p>" if sub else ""),
            unsafe_allow_html=True,
        )
        i = 1
        if can_drill:
            if hdr[1].button("⬆", key=f"{R.kp}_{v['id']}_up", help="Drill up", disabled=not v.get("path")):
                v["path"].pop()
                v["lvl"] = max(0, v["lvl"] - 1)
                st.rerun()
            if hdr[2].button("⬇", key=f"{R.kp}_{v['id']}_dn", help="Drill down into the clicked item", disabled=v.get("lvl", 0) >= len(levels) - 1):
                pts = selected_points(R, v)
                if pts:
                    k = point_key(v["type"])
                    v["path"].append(norm_val(pts[0].get(k) if pts[0].get(k) is not None else pts[0].get("x")))
                    v["lvl"] += 1
                    st.rerun()
                st.toast("Click a bar / slice first, then press ⬇ to drill into it.")
            i = 3
        if hdr[i].button("✎", key=f"{R.kp}_{v['id']}_ed", help="Deselect if selected else select/edit this visual", type="primary" if selected else "secondary"):
            st.session_state[R.sel_key] = None if selected else v["id"]
            st.rerun()
        if hdr[i + 1].button("⛶", key=f"{R.kp}_{v['id']}_fc", help="Focus mode"):
            st.session_state[R.focus_key] = None if focus else v["id"]
            st.rerun()
        if hdr[i + 2].button("✕", key=f"{R.kp}_{v['id']}_del", help="Delete this visual"):
            delete_visual(R, v)
        if selected and not focus:
            tb = st.columns([1] * len(FRAME_OPS))
            for c, (g, h, op) in zip(tb, FRAME_OPS):
                if c.button(g, key=f"{R.kp}_{v['id']}_op_{op}", help=h):
                    tile_op(R, v, op)
        render_body(R, v, R.pdf if v["type"] in ("Slicer", "Text box") else visual_df(R, v))


def render_page(R):
    vis = R.page["visuals"]
    if not vis:
        st.info(
            "This page is empty. Click an icon in the **Visualizations** pane (right) to add a visual, "
            "or open the **Copilot** ribbon to let AI build a dashboard."
        )
        return
    fv = next((v for v in vis if v["id"] == st.session_state.get(R.focus_key)), None)
    if fv is not None:
        if st.button("← Back to report", key=f"{R.kp}_unfocus"):
            st.session_state[R.focus_key] = None
            st.rerun()
        tile(R, {**fv, "height": max(fv["height"], 560)}, focus=True)
        return
    rows, cur, used = [], [], 0
    for v in vis:
        if used + v["span"] > 12:
            rows.append(cur)
            cur, used = [], 0
        cur.append(v)
        used += v["span"]
    if cur:
        rows.append(cur)
    for row in rows:
        for c, v in zip(st.columns([v["span"] for v in row]), row):
            with c:
                tile(R, v)


# ============================================================================
# Visual editor (right pane)
# ============================================================================
def kv(x):
    return hashlib.md5(repr(x).encode()).hexdigest()[:6]


def field_fmt(ctx):
    def f(x):
        if x == ROWS:
            return "# Row count"
        if isinstance(x, str) and x.startswith("ƒ "):
            return x
        if x in ctx["nums"]:
            return f"∑ {x}"
        if x in ctx["dates"]:
            return f"📅 {x}"
        return f"Aa {x}"
    return f


def well_box(p, pk):
    try:
        return st.container(key=f"pbiwell_{p}_{pk}")
    except TypeError:
        return st.container(border=True)


def well_select(p, pk, label, options, current, fmt):
    options = list(options)
    cur = current if current in options else None
    with well_box(p, pk):
        st.markdown(f"<p class='pbi-well-l'>{label}</p>", unsafe_allow_html=True)
        val = st.selectbox(
            label, options, index=options.index(cur) if cur is not None else None,
            key=f"{p}_{pk}_{kv(cur)}", placeholder="Add data fields here",
            format_func=fmt, label_visibility="collapsed",
        )
        return NONE if val is None else val


def well_multi(p, pk, label, options, current, fmt):
    options = list(options)
    cur = [x for x in current if x in options]
    with well_box(p, pk):
        st.markdown(f"<p class='pbi-well-l'>{label}</p>", unsafe_allow_html=True)
        return st.multiselect(
            label, options, default=cur, key=f"{p}_{pk}_{kv(cur)}",
            placeholder="Add data fields here", format_func=fmt, label_visibility="collapsed",
        )


def used_keys(t):
    if t == "Table":
        return ["cols"]
    if t == "Slicer":
        return ["x"]
    if t in ("Card", "Gauge"):
        return ["y"]
    if t == "KPI":
        return ["y", "x"]
    if t == "Scatter":
        return ["x", "y", "color", "size"]
    if t == "Matrix":
        return ["x", "color", "y"]
    if t == "Line & column":
        return ["x", "y", "y2"]
    if t == "Text box":
        return []
    if t in NO_LEGEND:
        return ["x", "y", "drill"]
    return ["x", "y", "color", "drill"]


def placed_fields(v):
    out = set()
    for k in used_keys(v["type"]):
        val = v.get(k)
        if isinstance(val, list):
            out.update(val)
        elif val not in (NONE, None):
            out.add(val)
    return out


def remove_field(v, f):
    for k in used_keys(v["type"]):
        if isinstance(v.get(k), list):
            v[k] = [x for x in v[k] if x != f]
        elif v.get(k) == f:
            v[k] = NONE


def place_field(v, f, ctx):
    t = v["type"]
    kind = "measure" if f.startswith("ƒ ") else "num" if f in ctx["nums"] else "date" if f in ctx["dates"] else "cat"
    if t == "Table":
        if f not in v["cols"]:
            v["cols"] = list(v["cols"]) + [f]
    elif t == "Slicer":
        v["x"] = f
    elif t in ("Card", "Gauge", "KPI"):
        if kind in ("num", "measure") or f == ROWS:
            v["y"] = f
            v["agg"] = "Sum" if kind in ("num", "measure") else "Distinct count"
        elif t == "KPI":
            v["x"] = f
    elif t == "Scatter":
        if kind == "num":
            for k in ("x", "y", "size"):
                if v[k] == NONE:
                    v[k] = f
                    break
            else:
                v["y"] = f
        elif kind == "cat":
            v["color"] = f
    elif kind in ("num", "measure") or f == ROWS:
        if t == "Line & column" and v["y"] != NONE and v["y2"] == NONE:
            v["y2"] = f
        else:
            v["y"] = f
    elif t == "Matrix":
        if v["x"] == NONE:
            v["x"] = f
        else:
            v["color"] = f
    elif t not in NO_LEGEND and v["color"] == NONE and kind == "cat":
        v["color"] = f
    elif t in DRILL_TYPES and v["x"] != NONE:
        v["drill"] = list(v["drill"]) + [f] if f not in v["drill"] else v["drill"]
    else:
        v["x"] = f


def field_cb(R, f):
    rep = st.session_state[R.rep_key]
    page = next(p for p in rep["pages"] if p["id"] == st.session_state[R.page_key])
    v = next((x for x in page["visuals"] if x["id"] == st.session_state.get(R.sel_key)), None)
    if v is None:
        v = new_visual(R.ctx, "Clustered column", blank=True)
        page["visuals"].append(v)
        st.session_state[R.sel_key] = v["id"]
    if f in placed_fields(v):
        remove_field(v, f)
    else:
        place_field(v, f, R.ctx)


def wells_editor(R, v, p):
    ctx, M = R.ctx, R.measures
    cols, nums, cats, dates = ctx["cols"], ctx["nums"], ctx["cats"], ctx["dates"]
    t = v["type"]
    vals = [ROWS] + nums + [f"ƒ {m}" for m in M] + cats
    fmt = field_fmt(ctx)

    def one(k, label, options):
        v[k] = well_select(p, k, label, options, v[k], fmt)

    def values(k, ak, label, options=None):
        one(k, label, options or vals)
        if v[k] not in (NONE, ROWS) and not is_measure(v[k], M):
            v[ak] = pick("Summarise by", list(AGG_MAP), v[ak], f"{p}_{ak}")

    if t == "Text box":
        st.caption("Edit the text in the Format tab.")
        return
    if t == "Table":
        v["cols"] = well_multi(p, "cols", "Columns", cols, v["cols"], fmt)
        return
    if t == "Slicer":
        one("x", "Field", cols)
        return
    if t in ("Card", "Gauge"):
        values("y", "agg", "Fields" if t == "Card" else "Value")
        return
    if t == "KPI":
        values("y", "agg", "Value")
        one("x", "Trend axis", cols)
        return
    if t == "Scatter":
        one("x", "X axis", nums or cols)
        one("y", "Y axis", nums or cols)
        one("color", "Legend", cats)
        one("size", "Size", nums)
        return
    if t == "Matrix":
        one("x", "Rows", cols)
        one("color", "Columns", cats)
        values("y", "agg", "Values")
        return
    if t == "Line & column":
        one("x", "Shared axis", cols)
        values("y", "agg", "Column y-axis")
        values("y2", "agg2", "Line y-axis")
        return

    horiz = t == "Clustered bar"
    cat_label = {"Pie": "Legend", "Donut": "Legend", "Treemap": "Category", "Funnel": "Category", "Waterfall": "Category"}.get(
        t, "Y-axis" if horiz else "X-axis"
    )
    val_label = {"Pie": "Values", "Donut": "Values", "Treemap": "Values", "Funnel": "Values", "Waterfall": "Values"}.get(
        t, "X-axis" if horiz else "Y-axis"
    )
    one("x", cat_label, cols)
    values("y", "agg", val_label)
    if t not in NO_LEGEND:
        one("color", "Legend", cats)
    if t in DRILL_TYPES:
        v["drill"] = well_multi(p, "drill", "Drill-down levels", [c for c in cols if c != v["x"]], v["drill"], fmt)
        if not v["drill"]:
            v["path"], v["lvl"] = [], 0
    if v["x"] in dates or any(d in dates for d in v.get("drill", [])):
        v["grain"] = pick("Date level", GRAINS, v["grain"], f"{p}_g")


def format_editor(R, v, p):
    ctx = R.ctx
    t = v["type"]
    v["title"] = st.text_input("Title (empty = automatic)", v["title"], key=f"{p}_title", placeholder=auto_title(v, R.measures))
    if t == "Text box":
        v["text"] = st.text_area("Markdown text", v["text"], key=f"{p}_txt", height=120)
    if t == "Slicer" and v["x"] in ctx["cats"]:
        v["style"] = pick("Slicer style", ["Dropdown", "Buttons"], v["style"], f"{p}_sty")
    v["span"] = st.slider("Width (of 12 columns)", 2, 12, int(v["span"]), key=f"{p}_w_{kv(v['span'])}")
    v["height"] = st.slider("Height (px)", 100, 900, int(v["height"]), 20, key=f"{p}_h_{kv(v['height'])}")
    if t not in ("Text box", "Slicer", "Table"):
        v["numfmt"] = pick("Number format", list(NUMFMT), v["numfmt"], f"{p}_nf")
    if t not in ("Card", "Gauge", "KPI", "Matrix", "Slicer", "Text box", "Table"):
        v["labels"] = st.checkbox("Data labels", v["labels"], key=f"{p}_lbl")
        if t not in NO_LEGEND:
            v["legend"] = st.checkbox("Legend", v["legend"], key=f"{p}_lg")
        v["as_table"] = st.checkbox("Show as table", v["as_table"], key=f"{p}_tbl")


def analytics_editor(R, v, p):
    ctx, base = R.ctx, R.base
    t = v["type"]
    if t in ("Text box", "Slicer", "Table"):
        st.caption("No analytics for this visual type.")
        return
    if t not in ("Card", "Gauge", "KPI", "Scatter"):
        v["sort"] = pick("Sort", SORTS, v["sort"], f"{p}_sort")
        v["top_n"] = st.slider("Top N (0 = all)", 0, 50, int(v["top_n"]), key=f"{p}_top")
    if t in ("Clustered column", "Stacked column", "Clustered bar", "Line", "Area"):
        v["avg_line"] = st.checkbox("Average line", v["avg_line"], key=f"{p}_avg")
    if t in ("Gauge", "KPI"):
        v["target"] = st.number_input("Target (0 = none)", value=float(v["target"]), key=f"{p}_tg")
    if t in ("Line", "Area", "Scatter"):
        v["trend"] = st.checkbox("Trend line", v["trend"], key=f"{p}_trd")
    with st.expander("Visual-level filter"):
        v["vf_field"] = pick("Field", [NONE] + ctx["cols"], v["vf_field"], f"{p}_vff")
        if v["vf_field"] != NONE:
            opts = sorted(base[v["vf_field"]].dropna().astype(str).unique().tolist())[:500]
            v["vf_vals"] = pick_multi("Keep only", opts, v["vf_vals"], f"{p}_vfv")
        else:
            v["vf_vals"] = []
    if st.button("Explain this visual with AI", key=f"{p}_explain"):
        st.session_state[f"{R.kp}_explain"] = v["id"]


def data_pane(R, sel):
    ctx = R.ctx
    st.markdown("<p class='pbi-pane-h'>Data</p>", unsafe_allow_html=True)
    q = st.text_input(
        "Search", key=f"{R.kp}_dsearch", placeholder="Search fields", label_visibility="collapsed"
    ).strip().lower()
    fmt = field_fmt(ctx)
    placed = placed_fields(sel) if sel else set()
    names = [f"ƒ {m}" for m in R.measures] + [c for c in ctx["cols"]]
    try:
        box = st.container(height=600)
    except TypeError:
        box = st.container()
    with box:
        st.markdown(f"<p class='pbi-sub'>{R.name}</p>", unsafe_allow_html=True)
        for f in names:
            if q and q not in f.lower():
                continue
            chk = f in placed
            st.checkbox(
                fmt(f), value=chk,
                key=f"{R.kp}_{R.rv}_dat_{sel['id'] if sel else 'none'}_{f}_{int(chk)}",
                on_change=field_cb, args=(R, f),
            )


# ============================================================================
# AI Copilot
# ============================================================================
def get_llm(custom=None):
    if custom is not None:
        return custom, None
    try:
        from langchain_groq import ChatGroq
    except ImportError:
        return None, "Install 'langchain-groq' (or pass llm=... to render_bi_tab) to enable the AI Copilot."
    key = os.getenv("GROQ_API_KEY")
    if not key:
        try:
            key = st.secrets.get("GROQ_API_KEY")
        except Exception:
            key = None
    if not key:
        return None, "Set GROQ_API_KEY (or pass llm=... to render_bi_tab) to enable the AI Copilot."
    model = st.session_state.get("selected_model") or os.getenv("GROQ_MODEL") or "openai/gpt-oss-20b"
    return ChatGroq(model=model, temperature=0, groq_api_key=key), None


def ask_llm(R, prompt):
    llm, err = get_llm(R.llm)
    if llm is None:
        return None, err
    try:
        out = llm.invoke(prompt)
        return getattr(out, "content", str(out)), None
    except Exception as e:
        return None, f"AI request failed: {e}"


def ask_json(R, prompt):
    txt, err = ask_llm(R, prompt)
    if err:
        return None, err
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", (txt or "").strip(), flags=re.I)
    m = re.search(r"\{.*\}", cleaned, re.S)
    if not m:
        return None, "AI did not return JSON."
    try:
        return json.loads(m.group(0)), None
    except Exception as e:
        return None, f"AI response could not be parsed: {e}"


def schema_text(R):
    ctx, df = R.ctx, R.df
    lines = []
    for c in ctx["cols"]:
        s = df[c]
        if c in ctx["dates"]:
            lines.append(f"- {c} (date, {s.min():%Y-%m-%d} to {s.max():%Y-%m-%d})")
        elif c in ctx["nums"]:
            lines.append(f"- {c} (number, {s.min():g} to {s.max():g})")
        else:
            ex = ", ".join(map(str, s.dropna().astype(str).unique()[:6]))
            lines.append(f"- {c} (text, e.g. {ex})")
    lines += [f"- [measure] {m}: {e}" for m, e in R.measures.items()]
    return "\n".join(lines)


def add_field(R, kind, name, expr):
    name, expr = re.sub(r"[\[\]]", "", str(name)).strip(), str(expr).strip()
    if not name or not expr:
        return False, "Name and expression are required."
    if kind == "measure":
        try:
            check_measure(expr, R.df, R.measures)
        except Exception as e:
            return False, f"Measure failed: {e}"
        R.rep["measures"][name] = expr
    elif kind == "column":
        try:
            safe_eval_column(R.df, expr)
        except Exception as e:
            return False, f"Column expression failed: {e}"
        R.rep["columns"][name] = expr
    else:
        return False, "Unknown kind."
    return True, f"Created {kind} '{name}'."


def ai_field(R, request):
    data, err = ask_json(
        R,
        f"You write DAX-lite measures for a Power BI style tool.\n{DAX_HELP}\nColumns:\n{schema_text(R)}\n"
        f"User request: {request}\n"
        f'Reply with ONLY JSON: {{"kind": "measure" or "column", "name": "<new name>", "expression": "<expression>"}}\n'
        f"Measures use the functions above only. Columns are row-level pandas expressions like Quantity * UnitPrice.",
    )
    if err:
        return False, err
    return add_field(R, data.get("kind"), data.get("name", ""), data.get("expression", ""))


def spec_to_visual(R, spec):
    ctx = R.ctx
    vt = spec.get("type")
    if vt not in VISUALS:
        raise ValueError(f"Unsupported visual type '{vt}'.")
    allx = ctx["cols"] + ctx["cats"]
    ally = [ROWS] + ctx["nums"] + [f"ƒ {m}" for m in R.measures]
    aggs = {k.lower(): k for k in AGG_MAP}
    kw = {}
    if spec.get("x") in allx:
        kw["x"] = spec["x"]
    if spec.get("y") in ally:
        kw["y"] = spec["y"]
    if str(spec.get("agg", "")).lower() in aggs:
        kw["agg"] = aggs[str(spec["agg"]).lower()]
    if spec.get("color") in ctx["cats"]:
        kw["color"] = spec["color"]
    if spec.get("sort") in SORTS:
        kw["sort"] = spec["sort"]
    if vt == "Scatter" and not (kw.get("x") in ctx["nums"] and kw.get("y") in ctx["nums"]):
        kw.pop("x", None)
        kw.pop("y", None)
    if vt in ("Line", "Area", "KPI") and "x" not in kw and ctx["dates"]:
        kw["x"] = ctx["dates"][0]
    try:
        kw["top_n"] = max(0, min(50, int(spec.get("top_n", 0))))
    except Exception:
        pass
    kw["title"] = str(spec.get("title") or vt)[:80]
    return new_visual(ctx, vt, **kw)


def ai_visual(R, question):
    data, err = ask_json(
        R,
        f"You build Power BI visuals. Columns and measures:\n{schema_text(R)}\n"
        f"Visual types: {', '.join(VISUALS)}\nUser question: {question}\n"
        f'Reply with ONLY JSON: {{"type": "<visual type>", "x": "<axis column>", '
        f'"y": "<value column, measure as \'ƒ Name\', or \'{ROWS}\'>", '
        f'"agg": "Sum|Average|Count|Distinct count|Min|Max|Median", "color": "<legend column or {NONE}>", '
        f'"title": "<title>", "sort": "Value (high→low) or Axis (A→Z)", "top_n": 0}}',
    )
    if err:
        return False, err
    try:
        v = spec_to_visual(R, data)
    except ValueError as e:
        return False, str(e)
    R.page["visuals"].append(v)
    st.session_state[R.sel_key] = v["id"]
    return True, f"Added: {v['title']}"


def ai_dashboard(R, goal):
    data, err = ask_json(
        R,
        f"You design Power BI dashboard page. Columns and measures:\n{schema_text(R)}\n"
        f"Visual types: {', '.join(VISUALS)}\n{DAX_HELP}\nGoal: {goal or 'useful overview of this dataset'}\n"
        f'Reply with ONLY JSON:\n{{"page": "<page name>", '
        f'"measures": [{{"name": "<name>", "expression": "<DAX-lite>"}}], '
        f'"visuals": [{{"type": "<visual type>", "x": "<column>", '
        f'"y": "<column, measure as \'ƒ Name\', or \'{ROWS}\'>", "agg": "Sum", "color": "{NONE}", '
        f'"title": "<title>", "sort": "Value (high→low)", "top_n": 10}}]}}\n'
        f"Use 1-3 measures, 8-12 visuals: start with 1-2 Slicers, then Cards/KPIs, then charts, end with Table.",
    )
    if err:
        return False, err
    notes = []
    for m in (data.get("measures") or [])[:5]:
        ok, msg = add_field(R, "measure", m.get("name", ""), m.get("expression", ""))
        if not ok:
            notes.append(msg)
    R.ctx["measures"] = R.rep["measures"]
    R.measures = R.rep["measures"]
    vis = []
    for spec in (data.get("visuals") or [])[:14]:
        try:
            vis.append(spec_to_visual(R, spec))
        except ValueError as e:
            notes.append(str(e))
    if not vis:
        return False, "AI returned no usable visuals. " + " ".join(notes)
    pid = uuid.uuid4().hex[:6]
    R.rep["pages"].append({"id": pid, "name": str(data.get("page") or "AI Dashboard")[:30], "visuals": vis})
    st.session_state[R.page_key] = pid
    return True, f"Built page with {len(vis)} visuals." + (f" Skipped: {' '.join(notes[:3])}" if notes else "")


def ai_explain(R, v, df):
    if missing(v):
        return None, "Add data fields to this visual first."
    _, out = build_fig(R, v, df)
    if out is None or out.empty:
        data_txt = f"Value: {fmt_num(agg_value(df, v['y'], v['agg'], R.measures))}"
    else:
        data_txt = out.rename(columns={"_dim": cur_field(v), "_val": y_label(v, R.measures)}).head(40).to_csv(index=False)
    txt, err = ask_llm(
        R,
        f"You are data analyst. Visual '{v['title']}' ({v['type']}) shows:\n{data_txt}\n"
        f"Write 3-4 short bullet-point insights (trends, top/bottom, outliers, concentration). Use only the numbers shown.",
    )
    return txt, err


# ============================================================================
# Main entrypoint
# ============================================================================
def render_bi_tab(db_mgr=None, tables=None, llm=None):
    st.markdown(CSS, unsafe_allow_html=True)
    db_path = getattr(db_mgr, "db_path", DB_PATH) if db_mgr is not None else DB_PATH
    top = st.columns([2.2, 5])
    with top[0]:
        name, raw = pick_source(tables, db_path=db_path)
    if raw is None:
        return
    kp = "pbi_" + re.sub(r"\W+", "", name)
    rep_key, ver_key, rv_key, page_key = f"{kp}_rep", f"{kp}_ver", f"{kp}_rv", f"{kp}_page"
    hist_key, mf_key = f"{kp}_hist", f"{kp}_mf"
    for k in (ver_key, rv_key, mf_key):
        st.session_state.setdefault(k, 0)
    st.session_state.setdefault(hist_key, [])

    def derive(rep_):
        d = raw.copy()
        ws = []
        for cname, expr in rep_["columns"].items():
            try:
                d[cname] = safe_eval_column(d, expr)
            except Exception as e:
                ws.append(f"Column '{cname}' failed: {e}")
        cs = list(d.columns)
        ds = [c for c in cs if is_dt(d[c])]
        ns = [c for c in cs if is_num(d[c])]
        return d, ws, {
            "cols": cs,
            "dates": ds,
            "nums": ns,
            "cats": [c for c in cs if c not in ns and c not in ds],
            "measures": rep_["measures"],
        }

    rep = st.session_state.get(rep_key) or load_report(name)
    if rep is None:
        rep = {"pages": [], "measures": {}, "columns": {}, "filters": [], "theme": "Power BI"}
        _, _, c0 = derive(rep)
        rep = default_report(c0)
    st.session_state[rep_key] = rep
    for k, dflt in (("measures", {}), ("columns", {}), ("filters", []), ("theme", "Power BI")):
        rep.setdefault(k, dflt)
    df, warns, ctx = derive(rep)
    cols = ctx["cols"]
    pages = rep["pages"]
    ids = [p["id"] for p in pages]
    if st.session_state.get(page_key) not in ids:
        st.session_state[page_key] = ids[0]

    def cur_page():
        return next(p for p in rep["pages"] if p["id"] == st.session_state[page_key])

    def cb_add_page():
        n = 1
        while f"Page {n}" in {p["name"] for p in rep["pages"]}:
            n += 1
        pid = uuid.uuid4().hex[:6]
        rep["pages"].append({"id": pid, "name": f"Page {n}", "visuals": []})
        st.session_state[page_key] = pid

    def cb_dup_page():
        c = copy.deepcopy(cur_page())
        c["id"], c["name"] = uuid.uuid4().hex[:6], f"{c['name']} (copy)"
        for v in c["visuals"]:
            v["id"] = uuid.uuid4().hex[:8]
        rep["pages"].append(c)
        st.session_state[page_key] = c["id"]

    def cb_del_page():
        if len(rep["pages"]) > 1:
            rep["pages"] = [p for p in rep["pages"] if p["id"] != st.session_state[page_key]]
            st.session_state[page_key] = rep["pages"][0]["id"]

    def cb_rename():
        new = st.session_state.get(f"{kp}_rename", "").strip()
        if new:
            cur_page()["name"] = new

    def cb_undo():
        h = st.session_state[hist_key]
        if len(h) > 1:
            h.pop()
            st.session_state[rep_key] = json.loads(h[-1])
            st.session_state[rv_key] += 1
            st.session_state[ver_key] += 1

    def cb_reset():
        st.session_state[ver_key] += 1
        st.session_state[rv_key] += 1

    select_ok = "on_select" in __import__("inspect").signature(st.plotly_chart).parameters
    R = SimpleNamespace(
        kp=kp, rep=rep, page=cur_page(), base=df, df=df, ctx=ctx, measures=rep["measures"],
        pal=PALETTES.get(rep["theme"], PALETTES["Power BI"]), ver=st.session_state[ver_key],
        rv=st.session_state[rv_key], llm=llm,
        sel_key=f"{kp}_sel", rep_key=rep_key, name=name, focus_key=f"{kp}_focus",
        page_key=page_key, select_ok=select_ok, cross=st.session_state.get(f"{kp}_cross", True),
    )

    with top[1]:
        st.markdown(f"**{name}** &nbsp;·&nbsp; {len(df):,} rows × {len(cols)} columns")
    for w in warns:
        st.warning(w)

    export_slot = None  # filled further down, once slicers / filters are known
    ribbon = st.radio("Ribbon", RIBBON, horizontal=True, key=f"{kp}_ribbon", label_visibility="collapsed")
    mf = st.session_state[mf_key]
    with st.container(border=True):
        if ribbon == RIBBON[0]:
            c = st.columns([1, 1, 1, 1, 1, 1.2, 1.3, 1.4])
            stretch(c[0].button, "+ New page", on_click=cb_add_page, key=f"{kp}_b_np")
            stretch(c[1].button, "⧉ Duplicate", on_click=cb_dup_page, key=f"{kp}_b_dp")
            stretch(c[2].button, "🗑 Delete page", on_click=cb_del_page, key=f"{kp}_b_dl", disabled=len(pages) < 2)
            stretch(c[3].button, "↩ Undo", on_click=cb_undo, key=f"{kp}_b_un", disabled=len(st.session_state[hist_key]) < 2)
            stretch(c[4].button, "✕ Reset filters", on_click=cb_reset, key=f"{kp}_b_rf", help="Clears slicers, report filters and cross-filter selections")
            if stretch(c[5].button, "🔄 Refresh data", key=f"{kp}_b_rd"):
                st.cache_data.clear()
                st.rerun()
            st.session_state[f"{kp}_cross"] = c[6].toggle("Cross-filtering", st.session_state.get(f"{kp}_cross", True), key=f"{kp}_xt")
            st.session_state[f"{kp}_read"] = c[7].toggle("Reading view", st.session_state.get(f"{kp}_read", False), key=f"{kp}_rt")
            st.text_input(
                "Rename page", cur_page()["name"], key=f"{kp}_rename", on_change=cb_rename,
                label_visibility="collapsed", placeholder="Rename current page and press Enter",
            )
        elif ribbon == RIBBON[1]:
            st.caption("The AI writes the DAX and picks the visuals—you just describe what you want.")
            a, b = st.columns(2)
            with a:
                qa = st.text_input("Ask for a visual", key=f"{kp}_qa_{mf}", placeholder="Top 5 products by total sales bar chart")
                if st.button("Create visual", key=f"{kp}_qa_go") and qa.strip():
                    with st.spinner("Copilot is building your visual..."):
                        ok, msg = ai_visual(R, qa.strip())
                    (st.success if ok else st.warning)(msg)
                    if ok:
                        st.session_state[mf_key] += 1
                        st.rerun()
                goal = st.text_input("Build a whole dashboard page", key=f"{kp}_dg_{mf}", placeholder="Sales performance overview (optional goal)")
                if st.button("Generate dashboard", key=f"{kp}_dg_go"):
                    with st.spinner("Copilot is designing the page..."):
                        ok, msg = ai_dashboard(R, goal.strip())
                    (st.success if ok else st.warning)(msg)
                    if ok:
                        st.session_state[mf_key] += 1
                        st.rerun()
            with b:
                ai = st.text_input("Describe a measure or column", key=f"{kp}_ai_{mf}", placeholder="profit margin percentage, or sales of the West region only")
                if st.button("Generate formula", key=f"{kp}_ai_go") and ai.strip():
                    with st.spinner("Copilot is writing the formula..."):
                        ok, msg = ai_field(R, ai.strip())
                    (st.success if ok else st.warning)(msg)
                    if ok:
                        st.session_state[mf_key] += 1
                        st.rerun()
        elif ribbon == RIBBON[2]:
            m1, m2 = st.columns(2)
            with m1:
                st.markdown("**New measure** (DAX-lite)")
                st.caption(DAX_HELP)
                mn = st.text_input("Measure name", key=f"{kp}_mn_{mf}", placeholder="Profit Margin %")
                me = st.text_input("Expression", key=f"{kp}_me_{mf}", placeholder="DIVIDE(SUM(Profit), SUM(Sales)) * 100")
                if st.button("Create measure", key=f"{kp}_mk_{mf}"):
                    ok, msg = add_field(R, "measure", mn, me)
                    (st.success if ok else st.error)(msg)
                    if ok:
                        st.session_state[mf_key] += 1
                        st.rerun()
            with m2:
                st.markdown("**New column** (row-level pandas expression)")
                st.caption("e.g. `Quantity * UnitPrice`")
                cn = st.text_input("Column name", key=f"{kp}_cn_{mf}", placeholder="Revenue")
                ce = st.text_input("Expression", key=f"{kp}_ce_{mf}", placeholder="Quantity * UnitPrice")
                if st.button("Create column", key=f"{kp}_ck_{mf}"):
                    ok, msg = add_field(R, "column", cn, ce)
                    (st.success if ok else st.error)(msg)
                    if ok:
                        st.session_state[mf_key] += 1
                        st.rerun()
            for kind, store, icon in (("measure", rep["measures"], "ƒ"), ("column", rep["columns"], "🧮")):
                for k, e in list(store.items()):
                    a, b, c = st.columns([2, 5, 1])
                    a.write(f"{icon} {k}")
                    b.code(e, language=None)
                    if c.button("✕", key=f"{kp}_d{kind[0]}_{k}"):
                        store.pop(k)
                        st.rerun()
        elif ribbon == RIBBON[3]:
            v1, v2 = st.columns(2)
            rep["theme"] = v1.selectbox("Report theme", list(PALETTES), list(PALETTES).index(rep["theme"]), key=f"{kp}_theme")
            v2.markdown(
                "".join(
                    f"<span style='display:inline-block;width:22px;height:22px;background:{c};margin-right:4px;border-radius:4px'></span>"
                    for c in PALETTES[rep["theme"]]
                ),
                unsafe_allow_html=True,
            )
        else:
            e1, e2, e3 = st.columns(3)
            stretch(e1.download_button, "⬇ Data (CSV)", df.to_csv(index=False).encode(), f"{name}.csv", "text/csv", key=f"{kp}_x_csv")
            stretch(e2.download_button, "⬇ Report (.json)", json.dumps(rep, indent=2, default=str).encode(), f"{name}.report.json", "application/json", key=f"{kp}_x_json")
            up = e3.file_uploader("Open report (.json)", type=["json"], key=f"{kp}_x_up", label_visibility="collapsed")
            if up is not None and st.button("Apply uploaded report", key=f"{kp}_x_apply"):
                try:
                    r = json.load(up)
                    assert r.get("pages")
                    st.session_state[rep_key] = r
                    st.session_state[rv_key] += 1
                    st.session_state[ver_key] += 1
                    st.rerun()
                except Exception:
                    st.error("Invalid report file.")
            st.markdown("**Export dashboard** (PDF / PNG / Excel)")
            export_slot = st.container()

    st.radio(
        "Pages", ids, format_func=lambda i: next(p["name"] for p in pages if p["id"] == i),
        horizontal=True, key=page_key, label_visibility="collapsed",
    )
    page = cur_page()
    R.page = page

    reading = st.session_state.get(f"{kp}_read", False)
    if reading:
        canvas_col, viz_col, data_col = st.container(), None, None
    else:
        canvas_col, viz_col, data_col = st.columns([3.4, 1.5, 1.1], gap="medium")

    vis = page["visuals"]
    sel = next((v for v in vis if v["id"] == st.session_state.get(R.sel_key)), None)

    fdf = df
    rv = R.rv
    if viz_col is not None:
        with viz_col:
            with st.expander(f"Filters on all pages ({len(rep['filters'])})", expanded=bool(rep["filters"])):
                rep["filters"] = pick_multi("Add fields", cols, rep["filters"], f"{kp}_{rv}_flt")
                for f in rep["filters"]:
                    s, k = df[f], f"{kp}_{R.ver}_flt_{f}"
                    if is_dt(s) and s.notna().any():
                        lo, hi = s.min().date(), s.max().date()
                        fdf = apply_slicer(fdf, f, st.date_input(f, (lo, hi), min_value=lo, max_value=hi, key=k))
                    elif is_num(s):
                        lo, hi = float(s.min()), float(s.max())
                        if lo < hi:
                            fdf = apply_slicer(fdf, f, st.slider(f, lo, hi, (lo, hi), key=k))
                    else:
                        opts = sorted(s.dropna().astype(str).unique().tolist())[:500]
                        fdf = apply_slicer(fdf, f, st.multiselect(f, opts, key=k, placeholder="All"))
                st.caption(f"Rows after report filters: **{len(fdf):,}** / {len(df):,}")

            st.markdown("<p class='pbi-pane-h'>Visualizations</p>", unsafe_allow_html=True)
            tab = st.radio("Pane", PANE_TABS, horizontal=True, key=f"{kp}_ptab", label_visibility="collapsed")
            if tab == PANE_TABS[0]:
                st.caption("Build visual (click icon to change its type if sel else click an icon to add visual)")
                gal = list(VISUALS)
                for start in range(0, len(gal), 5):
                    for c, t in zip(st.columns(5), gal[start:start + 5]):
                        cur = sel is not None and sel["type"] == t
                        if stretch(c.button, VISUALS[t], key=f"{kp}_{rv}_gal_{t}", help=t, type="primary" if cur else "secondary"):
                            if sel is not None:
                                sel["type"] = t
                                sel["path"], sel["lvl"] = [], 0
                                apply_type_defaults(sel, ctx)
                            else:
                                nv = new_visual(ctx, t, blank=True)
                                vis.append(nv)
                                st.session_state[R.sel_key] = nv["id"]
                            st.rerun()
                if sel is None:
                    st.info("Click a visual's ✎ to edit it, or add one from the icons above.")
                else:
                    st.markdown(f"<p class='pbi-sub'>{sel['type']}</p>", unsafe_allow_html=True)
                    wells_editor(R, sel, f"{kp}_{rv}_ed_{sel['id']}")
                    b_ = st.columns(5)
                    for c, (g, h, op) in zip(b_[:3], [FRAME_OPS[4], FRAME_OPS[5], FRAME_OPS[6]]):
                        if c.button(g, key=f"{kp}_pane_{op}", help=h):
                            tile_op(R, sel, op)
                    if b_[3].button("🗑", key=f"{kp}_pane_del", help="Delete visual"):
                        delete_visual(R, sel)
                    if b_[4].button("✓", key=f"{kp}_pane_done", help="Done editing"):
                        st.session_state[R.sel_key] = None
                        st.rerun()
            elif sel is None:
                st.info("Select a visual first (in its header).")
            elif tab == PANE_TABS[1]:
                format_editor(R, sel, f"{kp}_{rv}_fm_{sel['id']}")
            else:
                analytics_editor(R, sel, f"{kp}_{rv}_an_{sel['id']}")

    if data_col is not None:
        with data_col:
            data_pane(R, sel)

    pdf = fdf
    for v in page["visuals"]:
        if v["type"] == "Slicer":
            pdf = apply_slicer(pdf, v["x"], st.session_state.get(slicer_key(R, v)))
    R.pdf = pdf
    R.xfs = collect_xfilters(R) if R.cross else []
    R.fdf = fdf  # report-level filtered data (used by the export module)

    # ---- Export panel: drawn inside the Export ribbon, but only now that the
    # slicers / filters / cross-filters of this run are known.
    if export_slot is not None:
        with export_slot:
            try:
                from modules.dashboard_export import render_export_panel
            except ImportError:
                try:
                    from dashboard_export import render_export_panel
                except ImportError:
                    render_export_panel = None
            if render_export_panel is None:
                st.warning("Dashboard export needs modules/dashboard_export.py next to powerbi_canvas.py.")
            else:
                render_export_panel(R, page)

    with canvas_col:
        render_page(R)
        if R.xfs:
            st.caption(
                "Cross-filter active! "
                + " · ".join(f"**{f}** = {', '.join(sorted(vals))}" for _, f, _, vals in R.xfs)
                + " (click the item again or **Reset filters**) to clear."
            )
        ex_id = st.session_state.get(f"{kp}_explain")
        if ex_id:
            ex_v = next((v for v in page["visuals"] if v["id"] == ex_id), None)
            if ex_v is not None:
                with st.spinner("Copilot is analysing..."):
                    txt, err = ai_explain(R, ex_v, visual_df(R, ex_v))
                st.session_state[f"{kp}_explain"] = None
                st.session_state[f"{kp}_explain_txt"] = (ex_v["title"], txt or err)
        if st.session_state.get(f"{kp}_explain_txt"):
            ttl, body = st.session_state[f"{kp}_explain_txt"]
            with st.expander(f"✨ Insights: {ttl}", expanded=True):
                st.markdown(body)
        with st.expander("📋 Data inspector"):
            stretch(st.dataframe, pdf.head(500))
            st.caption(f"{len(pdf):,} rows after filters")

    snap = dump(rep)
    hist = st.session_state[hist_key]
    if not hist or hist[-1] != snap:
        hist.append(snap)
        del hist[:-40]
    if st.session_state.get(f"{kp}_saved") != snap:
        try:
            REPORT_DIR.mkdir(exist_ok=True)
            report_path(name).write_text(json.dumps(rep, indent=2, default=str), encoding="utf-8")
            st.session_state[f"{kp}_saved"] = snap
        except Exception:
            pass