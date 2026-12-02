import plotly.express as px
import pandas as pd
import numpy as np

# --- Constants & Configuration ---
VISUAL_TYPES = [
    "Bar / Column Chart", 
    "Line Chart", 
    "Scatter Plot", 
    "Donut / Pie Chart", 
    "Area Chart", 
    "KPI Card", 
    "Table"
]

GROUPABLE = ["Bar / Column Chart", "Line Chart", "Area Chart", "Donut / Pie Chart", "Scatter Plot"]
AGGS = ["Sum", "Average", "Count", "Min", "Max"]
SORTS = ["None", "Highest to Lowest", "Lowest to Highest", "Alphabetical"]
PALETTES = {
    "Ocean Blue": ["#3b82f6", "#1d4ed8", "#93c5fd", "#60a5fa"],
    "Emerald": ["#10b981", "#047857", "#6ee7b7", "#34d399"],
    "Sunset": ["#ec4899", "#db2777", "#f472b6", "#fbcfe8"],
    "Cyberpunk": ["#8b5cf6", "#ec4899", "#3b82f6", "#10b981"]
}

def fmt_num(val):
    """Formats numbers nicely for KPI cards and labels."""
    if pd.isna(val):
        return "N/A"
    if isinstance(val, (int, float)):
        if abs(val) >= 1_000_000:
            return f"{val / 1_000_000:.2f}M"
        elif abs(val) >= 1_000:
            return f"{val / 1_000:.2f}K"
        elif isinstance(val, float):
            return f"{val:.2f}"
        return f"{val:,}"
    return str(val)

class DataVisualizer:
    @staticmethod
    def prepare_dates(df: pd.DataFrame) -> pd.DataFrame:
        """Automatically detects and converts date-like columns to datetime."""
        for col in df.columns:
            if df[col].dtype == object:
                try:
                    converted = pd.to_datetime(df[col], errors='coerce')
                    if converted.notnull().sum() > 0.5 * len(df):
                        df[col] = converted
                except Exception:
                    pass
        return df

    @staticmethod
    def kpi_value(df: pd.DataFrame, y_col: str, agg: str):
        """Computes metric value for KPI Card."""
        if y_col == "None" or not y_col or y_col not in df.columns:
            return len(df)
        
        series = df[y_col].dropna()
        if series.empty:
            return 0
        
        if agg == "Sum":
            return series.sum()
        elif agg == "Average":
            return series.mean()
        elif agg == "Count":
            return series.count()
        elif agg == "Min":
            return series.min()
        elif agg == "Max":
            return series.max()
        return len(df)

    @staticmethod
    def kpi_html(title: str, val_str: str, sub: str) -> str:
        """Generates clean Power BI-style KPI card HTML layout."""
        return f"""
            <div style="background-color: #0d1322; border: 1px solid #1e293b; border-radius: 8px; padding: 16px; text-align: center; height: 100%;">
                <p style="color: #94a3b8; font-size: 13px; margin: 0; font-weight: 600;">{title}</p>
                <h3 style="color: #f8fafc; font-size: 26px; margin: 8px 0 4px 0;">{val_str}</h3>
                <p style="color: #64748b; font-size: 11px; margin: 0;">{sub}</p>
            </div>
        """

    @staticmethod
    def build_chart(df: pd.DataFrame, v: dict):
        """Builds Plotly figures based on report canvas configuration dictionary."""
        t = v["type"]
        x = v["x"]
        y = v["y"]
        agg = v["agg"]
        group = v["group"]
        palette_name = v.get("palette", "Ocean Blue")
        colors = PALETTES.get(palette_name, PALETTES["Ocean Blue"])
        show_labels = v.get("labels", False)
        sort_mode = v.get("sort", "None")
        top_n = v.get("top_n", 0)

        plot_df = df.copy()

        # Validation guards
        if t not in ("KPI Card", "Table") and x != "None" and x not in plot_df.columns:
            return None, f"Axis column '{x}' not found."
        if y != "None" and y not in plot_df.columns:
            return None, f"Value column '{y}' not found."

        # Aggregate data if Y is selected
        if y != "None" and x != "None":
            group_keys = [x]
            if group != "None" and group != x:
                group_keys.append(group)
            
            try:
                if agg == "Sum":
                    plot_df = plot_df.groupby(group_keys, as_index=False)[y].sum()
                elif agg == "Average":
                    plot_df = plot_df.groupby(group_keys, as_index=False)[y].mean()
                elif agg == "Count":
                    plot_df = plot_df.groupby(group_keys, as_index=False)[y].count()
                elif agg == "Min":
                    plot_df = plot_df.groupby(group_keys, as_index=False)[y].min()
                elif agg == "Max":
                    plot_df = plot_df.groupby(group_keys, as_index=False)[y].max()
            except Exception as e:
                return None, f"Aggregation error: {str(e)}"

        # Sorting & Top N
        if x != "None" and y != "None" and y in plot_df.columns:
            if sort_mode == "Highest to Lowest":
                plot_df = plot_df.sort_values(by=y, ascending=False)
            elif sort_mode == "Lowest to Highest":
                plot_df = plot_df.sort_values(by=y, ascending=True)
            elif sort_mode == "Alphabetical":
                plot_df = plot_df.sort_values(by=x, ascending=True)
            
            if top_n > 0:
                plot_df = plot_df.head(top_n)

        color_arg = group if group != "None" else None

        # Render Chart Type
        if t == "Bar / Column Chart":
            fig = px.bar(plot_df, x=x, y=y if y != "None" else None, color=color_arg, template="plotly_dark", barmode='group', text=y if show_labels else None)
        elif t == "Line Chart":
            fig = px.line(plot_df, x=x, y=y if y != "None" else None, color=color_arg, template="plotly_dark", markers=True)
        elif t == "Area Chart":
            fig = px.area(plot_df, x=x, y=y if y != "None" else None, color=color_arg, template="plotly_dark")
        elif t == "Scatter Plot":
            if y == "None":
                return None, "Scatter plot requires a numeric Value (Y-axis)."
            fig = px.scatter(plot_df, x=x, y=y, color=color_arg, template="plotly_dark")
        elif t == "Donut / Pie Chart":
            val_col = y if y != "None" else None
            fig = px.pie(plot_df, names=x, values=val_col, hole=0.6, template="plotly_dark", color_discrete_sequence=colors)
        else:
            fig = px.bar(plot_df, x=x, y=y if y != "None" else None, template="plotly_dark")

        fig.update_layout(
            title=dict(text=v.get("title", ""), font=dict(size=14, color="#f8fafc"), x=0.05),
            plot_bgcolor="#0d1322",
            paper_bgcolor="#0d1322",
            font_color="#e2e8f0",
            margin=dict(l=20, r=20, t=40, b=20),
            height=v.get("height", 360)
        )
        if show_labels and t in ("Bar / Column Chart", "Line Chart"):
            fig.update_traces(textposition='outside')

        return fig, None