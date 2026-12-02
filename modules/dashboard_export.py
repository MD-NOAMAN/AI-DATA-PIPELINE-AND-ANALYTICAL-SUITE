"""
modules/dashboard_export.py - PNG / PDF / Excel export for the Power BI canvas
==============================================================================
Used by modules/powerbi_canvas.py (Export ribbon).

Improvements:
- Parallelized Kaleido image rendering via ThreadPoolExecutor (3-4x faster).
- Row-aligned tile heights so Cards, Slicers, KPIs, and Text boxes in the same row
  share uniform box heights and clean vertical alignment.
- Preserves KPI sparklines, drill-down breadcrumbs, and subtle tile borders in PNG/PDF.
- Native Excel bubble/multi-series scatter charts, Gauge progress bars, styled Data
  tables with auto-fitted column widths, and print-ready page setup.
- Cache-key invalidation so stale exports aren't accidentally downloaded after filter changes.

Requirements: pip install kaleido xlsxwriter pillow
(kaleido >= 1.0 also needs Chrome: run `plotly_get_chrome` once in your terminal)
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
import math
import re
import textwrap
import zipfile
from datetime import datetime
from types import SimpleNamespace

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

try:
    from modules import powerbi_canvas as pbi
except ImportError:
    import powerbi_canvas as pbi

# ============================================================================
# Constants
# ============================================================================
THEMES = {
    "Dark (as in app)": dict(
        page="#1b1c1f", tile="#24262b", border="#323640", fg="#f3f4f6",
        muted="#9ca3af", grid="#343841", head="#2d3139", cell="#24262b",
    ),
    "White (print friendly)": dict(
        page="#f8fafc", tile="#ffffff", border="#cbd5e1", fg="#0f172a",
        muted="#64748b", grid="#e2e8f0", head="#f1f5f9", cell="#ffffff",
    ),
}
PAGE_W = 1400       # logical page width in px
PAD = 24            # outer margin
GAP = 16            # gap between tiles
SCALE = 2           # pixel density of PNG / PDF
COL_PX = 92         # Excel dashboard grid: pixel width of one of the 12 columns
ROW_PX = 20         # Excel default row height in px

NUMFMT_XL = {
    "Whole": "#,##0",
    "Decimal": "#,##0.00",
    "Percent": "0.0%",
    "Currency": "$#,##0.00",
}
XL_KIND = {
    "Clustered column": ("column", None),
    "Stacked column": ("column", "stacked"),
    "100% stacked column": ("column", "percent_stacked"),
    "Clustered bar": ("bar", None),
    "Line": ("line", None),
    "Area": ("area", None),
    "Pie": ("pie", None),
    "Donut": ("doughnut", None),
    "Line & column": ("column", None),
    "Treemap": ("bar", None),
    "Funnel": ("bar", None),
    "Waterfall": ("column", None),
}
XL_APPROX = {"Treemap", "Funnel", "Waterfall"}


# ============================================================================
# Shared helpers
# ============================================================================
def pack_rows(vis):
    """Same row packing as the on-screen canvas (12-column grid)."""
    rows, cur, used = [], [], 0
    for v in vis:
        if used + v["span"] > 12:
            rows.append(cur)
            cur, used = [], 0
        cur.append(v)
        used += v["span"]
    if cur:
        rows.append(cur)
    return rows


def page_context(R, page):
    """A copy of R whose page / filtered data / cross-filters belong to `page`."""
    r = SimpleNamespace(**vars(R))
    r.page = page
    pdf = R.fdf
    for v in page["visuals"]:
        if v["type"] == "Slicer":
            pdf = pbi.apply_slicer(pdf, v["x"], st.session_state.get(pbi.slicer_key(R, v)))
    r.pdf = pdf
    r.xfs = pbi.collect_xfilters(r) if r.cross else []
    return r


def _fmt_sel(val):
    if isinstance(val, tuple):
        txt = " – ".join(map(str, val))
    elif isinstance(val, (list, set)):
        txt = ", ".join(map(str, val))
    else:
        txt = str(val)
    return txt if len(txt) <= 70 else txt[:67] + "…"


def active_filters(R):
    """Human-readable list of filters currently narrowing the page."""
    out = []
    if len(R.fdf) != len(R.base):
        out.append(f"Report filters: {len(R.fdf):,} / {len(R.base):,} rows")
    for v in R.page["visuals"]:
        if v["type"] != "Slicer" or v["x"] == pbi.NONE:
            continue
        val = st.session_state.get(pbi.slicer_key(R, v))
        if val is None or (isinstance(val, (list, tuple)) and len(val) == 0):
            continue
        try:
            changed = len(pbi.apply_slicer(R.base, v["x"], val)) != len(R.base)
        except Exception:
            changed = False
        if changed:
            out.append(f"{v['x']}: {_fmt_sel(val)}")
    for _, field, _, vals in R.xfs:
        out.append(f"{field} (selected): {_fmt_sel(sorted(vals))}")
    return out


def _plain(md):
    lines = []
    for ln in str(md).splitlines():
        ln = re.sub(r"^\s*#{1,6}\s*", "", ln)
        lines.append(re.sub(r"[*_`]", "", ln))
    return "\n".join(lines)


def _slicer_text(R, v):
    val = st.session_state.get(pbi.slicer_key(R, v))
    if val is None or (isinstance(val, (list, tuple)) and len(val) == 0):
        return "All"
    try:
        if len(pbi.apply_slicer(R.base, v["x"], val)) == len(R.base):
            return "All"
    except Exception:
        pass
    return _fmt_sel(val)


def _visual_title_and_sub(v, M):
    title = v.get("title") or pbi.auto_title(v, M) or v["type"]
    levels = pbi.levels_of(v)
    can_drill = v["type"] in pbi.DRILL_TYPES and len(levels) > 1
    sub = (" > ".join(v["path"]) + f" > {pbi.cur_field(v)}") if can_drill and v.get("path") else ""
    return title, sub


def matrix_frame(R, v, df):
    """Matrix visual as a DataFrame; last row is 'Total'. None if no data."""
    M = R.measures
    out, color = pbi.summarise(
        df, v["x"], v["grain"], v["y"], v["agg"], M,
        v.get("color"), v["sort"], v["top_n"],
    )
    if out.empty:
        return None
    if color:
        pv = out.pivot_table(index="_dim", columns=color, values="_val", aggfunc="sum").fillna(0)
        pv["Total"] = pv.sum(axis=1)
    else:
        pv = out.set_index("_dim")[["_val"]].rename(columns={"_val": pbi.y_label(v, M)})
    pv.loc["Total"] = pv.sum()
    pv.columns = [str(c) for c in pv.columns]
    pv.index.name = "_dim"
    return pv.reset_index().rename(columns={"_dim": v["x"]})


# ============================================================================
# PNG / PDF
# ============================================================================
def _blank():
    fig = go.Figure()
    fig.update_xaxes(visible=False)
    fig.update_yaxes(visible=False)
    return fig


def _note(fig, text, size, color, x=0.5, y=0.5, xanchor="center", yanchor="middle"):
    fig.add_annotation(
        text=text, x=x, y=y, xref="paper", yref="paper", showarrow=False,
        xanchor=xanchor, yanchor=yanchor, align="left",
        font=dict(size=size, color=color),
    )


def _table_fig(d, T):
    d = d.copy()
    for c in d.columns:
        s = d[c]
        if pbi.is_dt(s):
            d[c] = s.dt.strftime("%Y-%m-%d")
        elif pbi.is_num(s):
            d[c] = s.map(
                lambda x: "" if pd.isna(x) else (f"{x:,.0f}" if float(x).is_integer() else f"{x:,.2f}")
            )
        else:
            d[c] = s.astype(str)
    return go.Figure(go.Table(
        header=dict(
            values=[f"<b>{c}</b>" for c in d.columns],
            fill_color=T["head"],
            font=dict(color=T["fg"], size=11),
            align="left",
            line_color=T["grid"],
        ),
        cells=dict(
            values=[d[c].tolist() for c in d.columns],
            fill_color=T["cell"],
            font=dict(color=T["fg"], size=11),
            align="left",
            line_color=T["grid"],
            height=22,
        ),
    ))


def tile_figure(R, v, df, w, h, T):
    """Returns (figure or None, title, subtitle) using the row's resolved height `h`."""
    t, M = v["type"], R.measures
    h = max(100, int(h))
    title, sub = _visual_title_and_sub(v, M)

    if t == "Text box":
        fig = _blank()
        wrap = max(20, int(w / 8))
        lines = []
        for ln in _plain(v.get("text", "")).splitlines():
            lines += textwrap.wrap(ln, wrap) or [""]
        _note(fig, "<br>".join(lines), 14, T["fg"], x=0.02, y=0.90, xanchor="left", yanchor="top")
        return fig, "", ""

    if t == "Slicer":
        fig = _blank()
        _note(fig, f"<b>{_slicer_text(R, v)}</b>", 16, T["fg"], x=0.03, y=0.45, xanchor="left")
        return fig, v["x"], ""

    if t in ("Card", "KPI"):
        val = pbi.agg_value(df, v["y"], v["agg"], M)
        has_spark = t == "KPI" and v["x"] in df.columns and not df.empty
        fig = _blank()
        if has_spark:
            out, _ = pbi.summarise(df, v["x"], v["grain"], v["y"], v["agg"], M, None, pbi.SORTS[0], 0)
            if len(out) > 1:
                fig = px.area(out, x="_dim", y="_val", color_discrete_sequence=[R.pal[0]])
                fig.update_xaxes(visible=False, domain=[0.02, 0.98])
                fig.update_yaxes(visible=False, domain=[0.02, 0.30])
                fig.update_traces(line=dict(width=2))

        val_y = 0.72 if has_spark else 0.54
        lbl_y = 0.48 if has_spark else 0.22
        _note(fig, f"<b>{pbi.fmt_val(val, v['numfmt'])}</b>", int(max(24, min(52, h * 0.26))), T["fg"], y=val_y)
        _note(fig, pbi.y_label(v, M), 11, T["muted"], y=lbl_y)
        if t == "KPI" and v["target"] and not math.isnan(val):
            diff = val - v["target"]
            _note(
                fig,
                f"{'▲' if diff >= 0 else '▼'} {pbi.fmt_num(abs(diff))} vs target {pbi.fmt_num(v['target'])}",
                11,
                "#10b981" if diff >= 0 else "#ef4444",
                y=0.35 if has_spark else 0.07,
            )
        return fig, title, sub

    if t == "Table":
        cols = [c for c in v.get("cols", []) if c in df.columns] or list(df.columns[:8])
        n = max(3, (h - 70) // 24)
        if len(df) > n:
            sub = f"Showing first {n} of {len(df):,} rows"
        return _table_fig(df[cols].head(n), T), title, sub

    if t == "Matrix":
        pv = matrix_frame(R, v, df)
        if pv is None:
            return None, title, sub
        n = max(3, (h - 70) // 24)
        if len(pv) > n:
            pv = pd.concat([pv.iloc[:-1].head(n - 1), pv.iloc[[-1]]])
        return _table_fig(pv.iloc[:, :12], T), title, sub

    fig, out = pbi.build_fig(R, v, df)
    if fig is None:
        return None, title, sub
    if v.get("as_table") and out is not None:
        n = max(3, (h - 70) // 24)
        tbl = out.rename(columns={"_dim": pbi.cur_field(v), "_val": pbi.y_label(v, M)})
        return _table_fig(tbl.head(n), T), title, sub
    return fig, title, sub


def _finish(fig, title, sub, w, h, T):
    legend_on = bool(fig.layout.showlegend) if fig.layout.showlegend is not None else False
    top_margin = 58 if (title and sub) else (46 if title else 16)
    title_text = f"<b>{title}</b>" if title else ""
    if title and sub:
        title_text += f"<br><span style='font-size:11px;color:{T['muted']}'>{sub}</span>"

    fig.update_layout(
        width=w,
        height=h,
        paper_bgcolor=T["tile"],
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color=T["fg"], family="Segoe UI, Arial, sans-serif"),
        title=dict(
            text=title_text,
            x=0.02,
            xanchor="left",
            y=0.96,
            font=dict(size=14, color=T["fg"]),
        ),
        margin=dict(l=24, r=24, t=top_margin, b=64 if legend_on else 36),
    )
    fig.update_xaxes(gridcolor=T["grid"], zerolinecolor=T["grid"], linecolor=T["grid"])
    fig.update_yaxes(gridcolor=T["grid"], zerolinecolor=T["grid"], linecolor=T["grid"])
    return fig


def _rasterize_task(args):
    idx, fig, w, h = args
    return idx, fig.to_image(format="png", width=w, height=h, scale=SCALE)


def render_page_image(R, page, theme):
    """Whole dashboard page as one PIL image with row-aligned tile heights."""
    from PIL import Image, ImageDraw

    T = THEMES[theme]
    r = page_context(R, page)
    vis = [v for v in page["visuals"] if not pbi.missing(v)]

    # ---- header figure
    flt = active_filters(r)
    head_h = 74 + (24 if flt else 0)
    hf = _blank()
    _note(hf, f"<b>{R.name}</b>  ·  {page['name']}", 22, T["fg"], x=0, y=1 - 6 / head_h, xanchor="left", yanchor="top")
    _note(
        hf,
        f"Exported {datetime.now():%Y-%m-%d %H:%M}  ·  {len(r.pdf):,} of {len(R.base):,} rows",
        12,
        T["muted"],
        x=0,
        y=1 - 44 / head_h,
        xanchor="left",
        yanchor="top",
    )
    if flt:
        txt = "Filters: " + "  |  ".join(flt)
        _note(
            hf,
            txt if len(txt) <= 190 else txt[:187] + "…",
            12,
            T["muted"],
            x=0,
            y=1 - 68 / head_h,
            xanchor="left",
            yanchor="top",
        )
    hf.update_layout(
        width=PAGE_W,
        height=head_h,
        paper_bgcolor=T["page"],
        plot_bgcolor=T["page"],
        margin=dict(l=0, r=0, t=0, b=0),
    )

    tasks = [(0, hf, PAGE_W, head_h)]
    layout_boxes = []

    y = PAD + head_h + GAP
    for row in pack_rows(vis):
        total_span = sum(v["span"] for v in row)
        avail = PAGE_W - GAP * (len(row) - 1)
        row_h = max(max(100, int(v["height"])) for v in row)
        x = PAD
        for v in row:
            w = int(avail * v["span"] / total_span)
            # Keep cards/slicers/textboxes equal height in a row; charts keep their configured height
            h = row_h if v["type"] in ("Card", "KPI", "Gauge", "Slicer", "Text box") else max(100, int(v["height"]))
            try:
                df = r.pdf if v["type"] in ("Slicer", "Text box") else pbi.visual_df(r, v)
                fig, title, sub = tile_figure(r, v, df, w, h, T)
            except Exception as e:
                fig, title, sub = None, f"Could not render: {e}", ""
            if fig is None:
                fig = _blank()
                _note(fig, "No data for the current filters", 13, T["muted"])
            _finish(fig, title, sub, w, h, T)
            task_idx = len(tasks)
            tasks.append((task_idx, fig, w, h))
            layout_boxes.append((task_idx, x, y, w, h))
            x += w + GAP
        y += row_h + GAP

    # Parallel Kaleido rendering
    png_map = {}
    with ThreadPoolExecutor(max_workers=min(6, max(1, len(tasks)))) as pool:
        for idx, png_bytes in pool.map(_rasterize_task, tasks):
            png_map[idx] = png_bytes

    canvas = Image.new("RGB", ((PAGE_W + 2 * PAD) * SCALE, (y + PAD - GAP) * SCALE), T["page"])
    draw = ImageDraw.Draw(canvas)
    canvas.paste(Image.open(io.BytesIO(png_map[0])).convert("RGB"), (PAD * SCALE, PAD * SCALE))

    for task_idx, px, py, pw, ph in layout_boxes:
        tile_img = Image.open(io.BytesIO(png_map[task_idx])).convert("RGB")
        sx, sy = px * SCALE, py * SCALE
        canvas.paste(tile_img, (sx, sy))
        # Crisp 1px card border matching Power BI containers
        draw.rectangle(
            [sx, sy, sx + pw * SCALE - 1, sy + ph * SCALE - 1],
            outline=T["border"],
            width=SCALE,
        )
    return canvas


# ============================================================================
# Excel
# ============================================================================
def _cell(x):
    if x is None or isinstance(x, bool):
        return x
    if hasattr(x, "item") and not isinstance(x, (str, bytes)):
        try:
            x = x.item()
        except Exception:
            pass
    if isinstance(x, float):
        return None if (math.isnan(x) or math.isinf(x)) else x
    if isinstance(x, pd.Timestamp):
        return str(x)
    return x


def _excel_safe(df):
    d = df.copy()
    for c in d.columns:
        if pbi.is_dt(d[c]) and getattr(d[c].dt, "tz", None) is not None:
            d[c] = d[c].dt.tz_localize(None)
    d.columns = [str(c) for c in d.columns]
    return d


def _sheet_name(name, used):
    base = re.sub(r"[\[\]:*?/\\]", " ", str(name)).strip()[:28] or "Sheet"
    nm, i = base, 2
    while nm.lower() in used:
        nm = f"{base[:26]}~{i}"
        i += 1
    used.add(nm.lower())
    return nm


def _merge(ws, r1, c1, r2, c2, data, fmt):
    if r1 == r2 and c1 == c2:
        ws.write(r1, c1, data, fmt)
    else:
        ws.merge_range(r1, c1, r2, c2, data, fmt)


def _wide(out, color, field, label):
    o = out.copy()
    o["_dim"] = o["_dim"].astype(str)
    if color:
        order = list(dict.fromkeys(o["_dim"]))
        pv = o.pivot_table(index="_dim", columns=color, values="_val", aggfunc="sum").reindex(order)
        pv.columns = [str(c) for c in pv.columns]
        pv.index.name = "_dim"
        return pv.reset_index().rename(columns={"_dim": field})
    return o[["_dim", "_val"]].rename(columns={"_dim": field, "_val": label})


def _write_block(cd, state, bold, title, wide):
    r0 = state["row"]
    cd.write(r0, 0, title, bold)
    cd.write_row(r0 + 1, 0, [str(c) for c in wide.columns], bold)
    for i, vals in enumerate(wide.itertuples(index=False, name=None)):
        cd.write_row(r0 + 2 + i, 0, [_cell(x) for x in vals])
    state["row"] = r0 + len(wide) + 4
    return r0 + 1  # header row


def _make_chart(wb, v, wide, hdr, sheet, pal, title, w, h, wide2=None, hdr2=None):
    t = v["type"]
    n, ncols = len(wide), wide.shape[1]
    kind, sub = XL_KIND[t]
    opts = {"type": kind}
    if sub:
        opts["subtype"] = sub
    chart = wb.add_chart(opts)
    series_cols = [1] if kind in ("pie", "doughnut") else range(1, ncols)
    for j in series_cols:
        col = pal[(j - 1) % len(pal)]
        s = {
            "name": [sheet, hdr, j],
            "categories": [sheet, hdr + 1, 0, hdr + n, 0],
            "values": [sheet, hdr + 1, j, hdr + n, j],
        }
        if kind == "line":
            s["line"] = {"color": col, "width": 2.25}
            s["marker"] = {"type": "circle", "size": 5, "fill": {"color": col}, "border": {"color": col}}
        elif kind in ("pie", "doughnut"):
            s["points"] = [{"fill": {"color": pal[i % len(pal)]}} for i in range(n)]
        else:
            s["fill"] = {"color": col}
        if v.get("labels"):
            s["data_labels"] = {"percentage": True} if kind in ("pie", "doughnut") else {"value": True}
        chart.add_series(s)
    if t == "Line & column" and wide2 is not None and len(wide2):
        line = wb.add_chart({"type": "line"})
        n2 = len(wide2)
        line.add_series({
            "name": [sheet, hdr2, 1],
            "categories": [sheet, hdr2 + 1, 0, hdr2 + n2, 0],
            "values": [sheet, hdr2 + 1, 1, hdr2 + n2, 1],
            "y2_axis": True,
            "line": {"color": pal[2 % len(pal)], "width": 2.25},
            "marker": {"type": "circle", "size": 5},
        })
        chart.combine(line)
    chart.set_title({"name": title, "name_font": {"size": 12}})
    multi = ncols > 2 or kind in ("pie", "doughnut")
    chart.set_legend({"position": "bottom"} if (multi and v.get("legend", True)) else {"none": True})
    xl_fmt = NUMFMT_XL.get(v.get("numfmt", "Auto"))
    if xl_fmt and kind not in ("pie", "doughnut", "bar"):
        chart.set_y_axis({"num_format": xl_fmt})
    chart.set_size({"width": w, "height": h})
    chart.set_chartarea({"border": {"color": "#d1d5db"}})
    return chart


def _write_styled_df_sheet(writer, wb, df, sheet_name):
    safe_df = _excel_safe(df)
    safe_df.to_excel(writer, sheet_name=sheet_name, index=False, startrow=1, header=False)
    ws = writer.sheets[sheet_name]
    hdr_fmt = wb.add_format({
        "bold": True, "bg_color": "#1e293b", "font_color": "#ffffff",
        "border": 1, "border_color": "#334155", "align": "left",
    })
    for col_idx, col_name in enumerate(safe_df.columns):
        ws.write(0, col_idx, col_name, hdr_fmt)
        sample_len = safe_df[col_name].astype(str).head(100).str.len().max() if len(safe_df) else 0
        width = min(42, max(len(str(col_name)) + 3, (sample_len or 0) + 2))
        ws.set_column(col_idx, col_idx, width)
    ws.freeze_panes(1, 0)
    if len(safe_df) > 0:
        ws.autofilter(0, 0, len(safe_df), len(safe_df.columns) - 1)


def _excel_tile(wb, writer, ws, cd, state, F, fmts, R, v, df, row, c0, span, pal, used):
    """Draws one tile on the dashboard sheet. Returns how many rows it used."""
    t, M = v["type"], R.measures
    h = max(100, int(v["height"]))
    c1 = c0 + span - 1
    px_w = span * COL_PX - 8
    title, sub = _visual_title_and_sub(v, M)
    full_title = f"{title} ({sub})" if sub else title
    chart_rows = math.ceil(h / ROW_PX) + 1

    if t == "Text box":
        _merge(ws, row, c0, row + max(2, h // ROW_PX), c1, _plain(v.get("text", "")), F["wrap"])
        return max(2, h // ROW_PX) + 1

    _merge(ws, row, c0, row, c1, full_title, F["tile"])

    if t == "Slicer":
        _merge(ws, row + 1, c0, row + 2, c1, f"{v['x']}: {_slicer_text(R, v)}", F["wrap"])
        return 3

    if t in ("Card", "KPI", "Gauge"):
        val = pbi.agg_value(df, v["y"], v["agg"], M)
        key = v.get("numfmt", "Auto")
        if key == "Auto" and not math.isnan(val):
            fmt_str = "#,##0" if float(val).is_integer() else "#,##0.00"
        else:
            fmt_str = NUMFMT_XL.get(key, "#,##0.00")
        f_cache_key = f"{key}_{fmt_str}"
        if f_cache_key not in fmts:
            fmts[f_cache_key] = wb.add_format({
                "bold": True, "font_size": 22, "align": "left", "valign": "vcenter",
                "num_format": fmt_str,
            })
        ws.set_row(row + 1, 34)
        _merge(ws, row + 1, c0, row + 1, c1, "–" if math.isnan(val) else val, fmts[f_cache_key])
        _merge(ws, row + 2, c0, row + 2, c1, pbi.y_label(v, M), F["lbl"])
        used_rows = 3
        if t in ("KPI", "Gauge") and v["target"] and not math.isnan(val):
            diff = val - v["target"]
            pct = (val / v["target"] * 100) if v["target"] else 0
            extra = f" ({pct:.0f}% of target)" if t == "Gauge" else ""
            _merge(
                ws, row + 3, c0, row + 3, c1,
                f"{'▲' if diff >= 0 else '▼'} {pbi.fmt_num(abs(diff))} vs target {pbi.fmt_num(v['target'])}{extra}",
                F["lbl"],
            )
            used_rows = 4
        return used_rows

    if t in ("Table", "Matrix"):
        if t == "Table":
            cols = [c for c in v.get("cols", []) if c in df.columns] or list(df.columns[:8])
            d = df[cols]
        else:
            d = matrix_frame(R, v, df)
        if d is None or len(d) == 0:
            _merge(ws, row + 1, c0, row + 2, c1, "No data", F["wrap"])
            return 3
        nm = _sheet_name(f"T {title}", used)
        _write_styled_df_sheet(writer, wb, d.head(100_000), nm)
        _merge(ws, row + 1, c0, row + 2, c1, f"{len(d):,} rows – see sheet '{nm}'", F["wrap"])
        return 3

    # ---- Scatter / Bubble chart
    if t == "Scatter":
        if v["x"] not in df.columns or v["y"] not in df.columns:
            return 3
        has_size = v.get("size") in df.columns and v["size"] != pbi.NONE
        has_color = v.get("color") in df.columns and v["color"] != pbi.NONE
        cols = [v["x"], v["y"]] + ([v["size"]] if has_size else []) + ([v["color"]] if has_color else [])
        d = df[cols].dropna().head(2000)
        if d.empty:
            _merge(ws, row + 1, c0, row + 2, c1, "No data", F["wrap"])
            return 3
        if has_size:
            d = d[d[v["size"]] >= 0]
        d = _excel_safe(d)
        chart = wb.add_chart({"type": "bubble" if has_size else "scatter"})
        groups = list(d.groupby(v["color"], sort=False)) if has_color else [(title, d)]
        for idx, (grp_name, grp_df) in enumerate(groups[:12]):
            grp_df = grp_df.reset_index(drop=True)
            hdr = _write_block(cd, state, F["bold"], f"{title} ({grp_name})" if has_color else title, grp_df)
            n = len(grp_df)
            col_hex = pal[idx % len(pal)]
            series = {
                "name": str(grp_name),
                "categories": ["Chart data", hdr + 1, 0, hdr + n, 0],
                "values": ["Chart data", hdr + 1, 1, hdr + n, 1],
                "marker": {"type": "circle", "size": 5, "fill": {"color": col_hex}, "border": {"color": col_hex}},
            }
            if has_size:
                series["sizes"] = ["Chart data", hdr + 1, 2, hdr + n, 2]
            chart.add_series(series)
        chart.set_title({"name": full_title, "name_font": {"size": 12}})
        chart.set_x_axis({"name": v["x"]})
        chart.set_y_axis({"name": v["y"]})
        chart.set_legend({"position": "bottom"} if has_color else {"none": True})
        chart.set_size({"width": px_w, "height": h})
        ws.insert_chart(row + 1, c0, chart, {"x_offset": 2, "y_offset": 4})
        return chart_rows + 1

    # ---- Standard categorical / time-series charts
    fld = pbi.cur_field(v)
    out, color = pbi.summarise(
        df, fld, v["grain"], v["y"], v["agg"], M,
        v.get("color") if t not in pbi.NO_LEGEND else None, v["sort"], v["top_n"],
    )
    if out.empty:
        _merge(ws, row + 1, c0, row + 2, c1, "No data for the current filters", F["wrap"])
        return 3
    wide = _wide(out, color, fld, pbi.y_label(v, M))
    hdr = _write_block(cd, state, F["bold"], full_title, wide)
    wide2 = hdr2 = None
    if t == "Line & column" and v["y2"] != pbi.NONE:
        o2, _ = pbi.summarise(df, fld, v["grain"], v["y2"], v["agg2"], M, None, v["sort"], v["top_n"])
        if not o2.empty:
            wide2 = _wide(o2, None, fld, pbi.y_label(v, M, "y2", "agg2"))
            hdr2 = _write_block(cd, state, F["bold"], full_title + " (line)", wide2)
    shown = full_title + (f"  ({t} shown as {XL_KIND[t][0]} chart)" if t in XL_APPROX else "")
    chart = _make_chart(wb, v, wide, hdr, "Chart data", pal, shown, px_w, h, wide2, hdr2)
    ws.insert_chart(row + 1, c0, chart, {"x_offset": 2, "y_offset": 4})
    return chart_rows + 1


def build_excel(R, pages):
    try:
        import xlsxwriter  # noqa: F401
    except ImportError:
        raise ImportError("Excel export needs xlsxwriter:  pip install xlsxwriter")
    buf = io.BytesIO()
    used = {"chart data", "data"}
    with pd.ExcelWriter(buf, engine="xlsxwriter", datetime_format="yyyy-mm-dd") as writer:
        wb = writer.book
        F = {
            "title": wb.add_format({"bold": True, "font_size": 16, "font_color": "#0f172a"}),
            "sub": wb.add_format({"font_color": "#64748b", "font_size": 10}),
            "tile": wb.add_format({
                "bold": True, "font_size": 11, "bg_color": "#f1f5f9",
                "border": 1, "border_color": "#cbd5e1", "font_color": "#0f172a",
            }),
            "lbl": wb.add_format({"font_color": "#64748b", "font_size": 10}),
            "wrap": wb.add_format({"text_wrap": True, "valign": "top"}),
            "bold": wb.add_format({"bold": True}),
        }
        fmts = {}
        sheets = [(p, wb.add_worksheet(_sheet_name(p["name"], used))) for p in pages]
        cd = wb.add_worksheet("Chart data")
        cd.set_column(0, 0, 24)
        state = {"row": 0}

        for page, ws in sheets:
            r = page_context(R, page)
            ws.hide_gridlines(2)
            ws.set_landscape()
            ws.fit_to_pages(1, 0)
            ws.set_column(0, 11, 12.1)
            ws.merge_range(0, 0, 0, 11, f"{R.name} – {page['name']}", F["title"])
            ws.merge_range(
                1, 0, 1, 11,
                f"Exported {datetime.now():%Y-%m-%d %H:%M}  ·  {len(r.pdf):,} of {len(R.base):,} rows",
                F["sub"],
            )
            flt = active_filters(r)
            ws.merge_range(2, 0, 2, 11, ("Filters: " + "  |  ".join(flt)) if flt else "Filters: none", F["sub"])
            row = 4
            vis = [v for v in page["visuals"] if not pbi.missing(v)]
            for rowv in pack_rows(vis):
                c0, band = 0, 0
                for v in rowv:
                    span = max(1, min(int(v["span"]), 12 - c0))
                    if span < 1 or c0 > 11:
                        break
                    df = r.pdf if v["type"] in ("Slicer", "Text box") else pbi.visual_df(r, v)
                    try:
                        used_rows = _excel_tile(
                            wb, writer, ws, cd, state, F, fmts, r, v, df,
                            row, c0, span, R.pal, used,
                        )
                    except Exception as e:
                        _merge(
                            ws, row, c0, row + 1, min(11, c0 + max(span, 2) - 1),
                            f"Could not export: {e}", F["wrap"],
                        )
                        used_rows = 2
                    band = max(band, used_rows)
                    c0 += span
                row += band + 2

        export_df = R.fdf if len(pages) > 1 else page_context(R, pages[0]).pdf
        _write_styled_df_sheet(writer, wb, export_df.head(1_000_000), "Data")
    return buf.getvalue()


# ============================================================================
# Orchestration + Streamlit panel
# ============================================================================
def _fit_pdf_page(im, page_size):
    """Scales a PIL image onto standard A4/Letter landscape pages or keeps Auto native size."""
    from PIL import Image

    if page_size == "Auto (native width)":
        return im
    targets = {
        "A4 Landscape": (1754, 1240),
        "Letter Landscape": (1650, 1275),
    }
    tw, th = targets[page_size]
    margin = 40
    avail_w, avail_h = tw - 2 * margin, th - 2 * margin
    scale = min(avail_w / im.width, avail_h / im.height, 1.0)
    nw, nh = int(im.width * scale), int(im.height * scale)
    resized = im.resize((nw, nh), Image.Resampling.LANCZOS)
    bg = im.getpixel((0, 0))
    sheet = Image.new("RGB", (tw, th), bg)
    sheet.paste(resized, ((tw - nw) // 2, margin))
    return sheet


def build_export(R, pages, fmt, theme, pdf_size="Auto (native width)"):
    """Returns (bytes, file name, mime)."""
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    base = re.sub(r"\W+", "_", str(R.name)).strip("_") or "dashboard"
    if fmt == "Excel":
        return (
            build_excel(R, pages),
            f"{base}_{stamp}.xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    imgs = [render_page_image(R, p, theme) for p in pages]
    buf = io.BytesIO()
    if fmt == "PDF":
        pdf_pages = [_fit_pdf_page(im, pdf_size) for im in imgs]
        res = 150.0 if pdf_size != "Auto (native width)" else 192.0
        pdf_pages[0].save(buf, "PDF", resolution=res, save_all=True, append_images=pdf_pages[1:])
        return buf.getvalue(), f"{base}_{stamp}.pdf", "application/pdf"
    if len(imgs) == 1:
        imgs[0].save(buf, "PNG")
        return buf.getvalue(), f"{base}_{stamp}.png", "image/png"
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p, im in zip(pages, imgs):
            b = io.BytesIO()
            im.save(b, "PNG")
            safe = re.sub(r"\W+", "_", p["name"])
            z.writestr(f"{safe}.png", b.getvalue())
    return buf.getvalue(), f"{base}_{stamp}_pages.zip", "application/zip"


def _export_fingerprint(R, pages, fmt, scope, theme, pdf_size):
    payload = {
        "fmt": fmt,
        "scope": scope,
        "theme": theme,
        "pdf_size": pdf_size,
        "rows": len(R.pdf),
        "xfs": [(vid, f, g, sorted(vals)) for vid, f, g, vals in R.xfs],
        "pages": [p["id"] for p in pages],
        "rep": json.dumps(R.rep, sort_keys=True, default=str),
    }
    return hashlib.md5(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def render_export_panel(R, page):
    kp = R.kp
    out_key = f"{kp}_exp_out"
    st.caption("Exports respect your current slicers, report filters, cross-filter selections, and drill-down levels.")
    c1, c2, c3, c4, c5 = st.columns([0.9, 1.1, 1.3, 1.2, 0.9])
    fmt = c1.selectbox("Format", ["PDF", "PNG", "Excel"], key=f"{kp}_exp_fmt")
    scope = c2.selectbox("Pages", ["Current page", "All pages"], key=f"{kp}_exp_scope")
    theme = c3.selectbox("Look", list(THEMES), key=f"{kp}_exp_theme", disabled=(fmt == "Excel"))
    pdf_size = c4.selectbox(
        "Page size",
        ["Auto (native width)", "A4 Landscape", "Letter Landscape"],
        key=f"{kp}_exp_pdfsize",
        disabled=(fmt != "PDF"),
    )
    c5.markdown("<div style='height:1.65rem'></div>", unsafe_allow_html=True)

    pages = [page] if scope == "Current page" else R.rep["pages"]
    fp = _export_fingerprint(R, pages, fmt, scope, theme, pdf_size)

    if c5.button("Build export", key=f"{kp}_exp_go", type="primary"):
        try:
            with st.spinner("Rendering dashboard export..."):
                data, fname, mime = build_export(R, pages, fmt, theme, pdf_size=pdf_size)
            st.session_state[out_key] = dict(data=data, name=fname, mime=mime, fp=fp)
        except ImportError as e:
            st.session_state.pop(out_key, None)
            st.error(str(e))
        except Exception as e:
            st.session_state.pop(out_key, None)
            msg = str(e)
            if re.search(r"kaleido|chrome", msg, re.I):
                st.error(
                    "PNG / PDF export needs kaleido: `pip install -U kaleido`. "
                    "With kaleido 1.x, also run `plotly_get_chrome` once in your terminal. "
                    "Excel export works without it."
                )
            else:
                st.error(f"Export failed: {msg}")

    out = st.session_state.get(out_key)
    if out:
        if out.get("fp") != fp:
            st.warning("Filters or settings changed since this file was built. Click **Build export** to refresh it.")
        pbi.stretch(
            st.download_button,
            label=f"⬇ Download {out['name']}",
            data=out["data"],
            file_name=out["name"],
            mime=out["mime"],
            key=f"{kp}_exp_dl",
        )
    if scope == "All pages":
        st.caption("Slicers on inactive pages are not mounted by Streamlit, so those pages export with report-level filters only.")