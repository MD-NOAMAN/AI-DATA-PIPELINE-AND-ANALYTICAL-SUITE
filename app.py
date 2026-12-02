import os
import re
import streamlit as st
import pandas as pd
import duckdb
from dotenv import load_dotenv
from modules.ingester import DataIngester
from modules.cleaner import AICleaner
from modules.database import DatabaseManager
from modules.agent import AIAgent
from modules.visualizer import DataVisualizer
from modules.powerbi_canvas import render_bi_tab

# ============================================================================
# BRANDING
# ============================================================================
APP_TITLE = "AI Data Pipeline & Analytics Suite"
APP_SUBTITLE = "Ingest, clean, query and visualise your data in an enterprise workspace."

# ============================================================================
# AVAILABLE AI MODELS
# ============================================================================
AVAILABLE_MODELS = {
    
    "GPT-OSS 20B (Fast & Balanced)": "openai/gpt-oss-20b",
    "GPT-OSS 120B (Deep Reasoning)": "openai/gpt-oss-120b",
    "Qwen 3.8 27B (Analytics)": "qwen/qwen3.8-27b",
    "MiniMax M2.7": "minimaxai/minimax-m2.7",
}

WAREHOUSE_DB_PATH = "warehouse.duckdb"

# ============================================================================
# LOAD ENVIRONMENT VARIABLES
# ============================================================================
load_dotenv()
groq_api_key = os.getenv("GROQ_API_KEY")

# ============================================================================
# PAGE CONFIGURATION
# ============================================================================
st.set_page_config(
    page_title=APP_TITLE,
    page_icon="⚡",
    layout="wide",
)

# ============================================================================
# UI STYLING
# ============================================================================
st.markdown(
    """
<style>
@import url('https://fonts.googleapis.com/css?family=Inter:wght@400;500;600;700;800&display=swap');
.stApp {
    background:
        radial-gradient(1200px 500px at 85% -10%, rgba(59,130,246,0.14), transparent 60%),
        radial-gradient(900px 400px at -5% 0%, rgba(167,139,250,0.10), transparent 55%),
        #090d16;
    font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
    color: #e2e8f0;
}
.block-container { padding-top: 2rem; max-width: 1280px; }
header [data-testid="stHeader"] { background: transparent; }
div[data-testid="stSidebar"] {
    background-color: #0d1322;
    border-right: 1px solid #1e293b;
}
h1 {
    font-weight: 800 !important;
    letter-spacing: -0.5px;
    background: linear-gradient(90deg, #60a5fa 0%, #a78bfa 50%, #f472b6 100%);
    -webkit-background-clip: text;
    -webkit-text-fill-color: transparent;
}
h2, h3 {
    color: #f8fafc !important;
    font-weight: 600 !important;
}
.hero {
    position: relative;
    overflow: hidden;
    background: linear-gradient(135deg, #0f1a33 0%, #101a2e 45%, #170f2e 100%);
    border: 1px solid #1e293b;
    border-radius: 18px;
    padding: 34px 38px 30px 38px;
    margin-bottom: 24px;
    box-shadow: 0 20px 50px rgba(0,0,0,0.35);
}
.hero::after {
    content: "";
    position: absolute;
    right: -80px;
    top: -80px;
    width: 320px;
    height: 320px;
    border-radius: 50%;
    background: radial-gradient(circle, rgba(96,165,250,0.28), transparent 65%);
}
.hero-badge {
    display: inline-block;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 1.4px;
    text-transform: uppercase;
    color: #93c5fd;
    background: rgba(59,130,246,0.12);
    border: 1px solid rgba(59,130,246,0.35);
    padding: 4px 12px;
    border-radius: 999px;
    margin-bottom: 14px;
}
.hero h1 { font-size: 2.4rem; margin: 0 0 6px 0; padding: 0; line-height: 1.1; }
.hero p.sub { color: #94a3b8; font-size: 1.05rem; margin: 0 0 18px 0; max-width: 720px; }
.hero .chips span {
    display: inline-block;
    margin: 0 8px 6px 0;
    font-size: 12.5px;
    font-weight: 600;
    color: #cbd5e1;
    background: rgba(148,163,184,0.08);
    border: 1px solid #263349;
    padding: 5px 12px;
    border-radius: 8px;
}
.mgrid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin: 6px 0 16px 0; }
.mcard {
    background: #0d1322;
    border: 1px solid #1e293b;
    border-radius: 12px;
    padding: 14px 16px;
}
.mcard .l { font-size: 11px; letter-spacing: 1px; text-transform: uppercase; color: #64748b; font-weight: 600; }
.mcard .v { font-size: 1.7rem; font-weight: 700; color: #f1f5f9; margin-top: 2px; }
.fgrid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 14px; margin-top: 18px; }
.fcard {
    background: linear-gradient(180deg, #0d1322 0%, #0b1020 100%);
    border: 1px solid #1e293b;
    border-radius: 14px;
    padding: 20px 20px 16px 20px;
}
.fcard .ic { font-size: 24px; margin-bottom: 8px; }
.fcard .ft { font-weight: 700; color: #f1f5f9; font-size: 15px; margin-bottom: 4px; }
.fcard .fd { color: #94a3b8; font-size: 13px; line-height: 1.5; }
.stTabs [data-baseweb="tab-list"] {
    gap: 8px;
    background-color: #0d1322;
    padding: 6px;
    border-radius: 12px;
    border: 1px solid #1e293b;
}
.stTabs [data-baseweb="tab"] {
    border-radius: 8px;
    padding: 10px 24px;
    background-color: transparent;
    color: #94a3b8;
    font-weight: 600;
    border: none;
    transition: all 0.2s ease;
}
.stTabs [data-baseweb="tab"]:hover {
    color: #f1f5f9;
    background-color: #1e293b;
}
.stTabs [aria-selected="true"] {
    background: linear-gradient(135deg, #3b82f6 0%, #2563eb 100%) !important;
    color: #ffffff !important;
    box-shadow: 0 4px 12px rgba(37, 99, 235, 0.3);
}
div[data-testid="stDataFrame"] {
    border: 1px solid #1e293b;
    border-radius: 10px;
    overflow: hidden;
    background-color: #0d1322;
}
div[data-testid="stFileUploader"] {
    background-color: #0d1322;
    border: 2px dashed #334155;
    border-radius: 12px;
    padding: 24px;
}
div[data-testid="stVerticalBlockBorderWrapper"] {
    border-color: #1e293b !important;
    border-radius: 12px !important;
    background-color: rgba(13,19,34,0.6);
}
.stButton button {
    background: linear-gradient(135deg, #3b82f6 0%, #2563eb 100%);
    color: white;
    font-weight: 600;
    border-radius: 8px;
    border: none;
    padding: 0.5rem 1rem;
    box-shadow: 0 4px 12px rgba(37, 99, 235, 0.2);
}
.stButton button:hover {
    background: linear-gradient(135deg, #2563eb 0%, #1d4ed8 100%);
}
.app-footer { text-align: center; color: #475569; font-size: 12px; margin-top: 30px; }

/* AI SQL Copilot - compact Streamlit UI */
div[data-testid="stForm"] {
    border: none;
    padding: 0 !important;
    background: transparent;
}

div[data-testid="stForm"] [data-testid="stHorizontalBlock"] {
    align-items: center;
    gap: 0.5rem;
}

div[data-testid="stTextInput"] input {
    min-height: 46px;
    border-radius: 10px;
}

div[data-testid="stFormSubmitButton"] button {
    min-height: 46px;
    border-radius: 10px;
    font-weight: 600;
    padding: 0.5rem 1.3rem;
}

/* Reduce unnecessary vertical spacing in the Copilot tab */
.stTabs [data-baseweb="tab-panel"] {
    padding-top: 0.8rem;
}
</style>
""",
    unsafe_allow_html=True,
)


def _safe_ident(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]", "_", str(name).strip())
    if not cleaned:
        raise ValueError("Invalid table name.")
    if cleaned[0].isdigit():
        cleaned = f"t_{cleaned}"
    return cleaned


def _get_warehouse_tables(db_mgr) -> list[str]:
    if hasattr(db_mgr, "get_tables"):
        try:
            res = db_mgr.get_tables()
            if res:
                return list(res)
        except Exception:
            pass
    db_path = getattr(db_mgr, "db_path", WAREHOUSE_DB_PATH)
    if not os.path.exists(db_path):
        return []
    try:
        con = duckdb.connect(db_path, read_only=True)
        rows = con.execute("SHOW TABLES").fetchall()
        con.close()
        return [r[0] for r in rows]
    except Exception:
        return []


def _delete_warehouse_table(db_mgr, table_name: str) -> None:
    safe_name = _safe_ident(table_name)
    if hasattr(db_mgr, "delete_table"):
        db_mgr.delete_table(safe_name)
        return
    if hasattr(db_mgr, "drop_table"):
        db_mgr.drop_table(safe_name)
        return
    db_path = getattr(db_mgr, "db_path", WAREHOUSE_DB_PATH)
    con = duckdb.connect(db_path)
    con.execute(f'DROP TABLE IF EXISTS "{safe_name}"')
    con.close()


# ============================================================================
# UI HELPERS
# ============================================================================
def render_hero():
    st.markdown(
        f'<div class="hero">'
        f'<span class="hero-badge">Enterprise Analytics Workspace</span>'
        f'<h1>{APP_TITLE}</h1>'
        f'<p class="sub">{APP_SUBTITLE}</p>'
        f'<div class="chips"><span>CSV &amp; API ingestion</span><span>Data quality review</span>'
        f'<span>Configurable cleaning</span><span>DuckDB warehouse</span>'
        f'<span>Plain-English SQL</span><span>Power BI Studio</span></div></div>',
        unsafe_allow_html=True,
    )


def metric_cards(items):
    html = '<div class="mgrid">'
    for label, value in items:
        html += f'<div class="mcard"><div class="l">{label}</div><div class="v">{value}</div></div>'
    html += "</div>"
    st.markdown(html, unsafe_allow_html=True)


def landing_cards():
    st.markdown(
        '<div class="fgrid">'
        '<div class="fcard"><div class="ic">📥</div><div class="ft">Bring your data</div>'
        '<div class="fd">Upload a CSV or point to public REST API. Every record is ready to explore instantly.</div></div>'
        '<div class="fcard"><div class="ic">🧹</div><div class="ft">Clean with control</div>'
        '<div class="fd">Remove duplicates, handle missing values, and execute automated quality reviews before saving.</div></div>'
        '<div class="fcard"><div class="ic">📊</div><div class="ft">Explore &amp; report</div>'
        '<div class="fd">Ask natural language questions via AI SQL copilot and build reports with the Power BI studio.</div></div>'
        '</div>',
        unsafe_allow_html=True,
    )


# ============================================================================
# HEADER
# ============================================================================
render_hero()

# ============================================================================
# CHECK API KEY
# ============================================================================
if not groq_api_key:
    st.error("GROQ_API_KEY not found in your environment variables or .env file! Please check your configuration.")
    st.stop()

db_mgr = DatabaseManager()

# ============================================================================
# SIDEBAR CONFIGURATION
# ============================================================================
with st.sidebar:
    st.markdown("### Analytics Suite")
    st.caption("System status")
    st.success("Warehouse: Active")
    st.markdown("---")
    st.markdown("### AI Model Selection")
    selected_model_label = st.selectbox(
        "Choose AI Model",
        options=list(AVAILABLE_MODELS.keys()),
        index=0,
        key="sidebar_ai_model_selector",
        help="Select which AI model powers Data Cleaning, AI SQL Copilot, and Power BI Studio.",
    )
    selected_model_id = AVAILABLE_MODELS[selected_model_label]
    st.session_state["selected_model"] = selected_model_id
    st.success(f"Active: `{selected_model_id}`")
    st.markdown("---")
    st.markdown("### Warehouse Tables")
    tables = _get_warehouse_tables(db_mgr)
    if tables:
        for t in tables:
            st.write(f"- `{t}`")
        table_to_delete = st.selectbox(
            "Select table to delete",
            options=tables,
            key="warehouse_delete_table_select",
        )
        confirm_delete = st.checkbox(
            "Confirm table deletion",
            value=False,
            key="warehouse_confirm_delete_checkbox",
        )
        if st.button(
            "Delete Selected Table",
            key="warehouse_delete_table_btn",
            disabled=not confirm_delete,
        ):
            try:
                _delete_warehouse_table(db_mgr, table_to_delete)
                st.session_state["warehouse_confirm_delete_checkbox"] = False
                st.success(f"Deleted table `{table_to_delete}`.")
                st.rerun()
            except Exception as e:
                st.error(f"Could not delete table: {e}")
    else:
        st.info("No tables in the warehouse yet.")

tables = _get_warehouse_tables(db_mgr)

# ============================================================================
# MAIN WORKFLOW TABS
# ============================================================================
tab1, tab2, tab3 = st.tabs(["🧹 Data Ingestion & Cleaning", "💬 AI SQL Copilot", "📊 Power BI Studio"])

with tab1:
    st.subheader("Data Preparation & Granular Cleaning")
    col1, col2 = st.columns(2)
    with col1:
        uploaded_file = st.file_uploader("Upload Raw Dataset (.csv)", type=["csv"], key="raw_csv_uploader")
    with col2:
        api_url = st.text_input("Or Enter Public REST API Endpoint URL", key="raw_api_url_input")

    df = None
    if uploaded_file:
        df, err = DataIngester.load_csv(uploaded_file)
        if err:
            st.error(err)
    elif api_url:
        df, err = DataIngester.load_api(api_url)
        if err:
            st.error(err)

    if df is None:
        landing_cards()
    else:
        try:
            dup_count = f"{int(df.duplicated().sum()):,}"
        except Exception:
            dup_count = "n/a"
        metric_cards([
            ("Records", f"{len(df):,}"),
            ("Columns", f"{df.shape[1]:,}"),
            ("Missing values", f"{int(df.isna().sum().sum()):,}"),
            ("Duplicate rows", dup_count),
        ])
        st.markdown("#### Raw Data")
        st.dataframe(df, use_container_width=True, height=420)
        st.caption(f"Showing all {len(df):,} records and {df.shape[1]} columns. Scroll inside to browse, click a header to sort.")

        st.markdown("---")
        st.subheader("Data Quality Review")
        if st.button("Run Quality Check", key="run_quality_check_btn"):
            with st.spinner(f"Reviewing dataset with `{selected_model_id}`..."):
                try:
                    cleaner = AICleaner(model_name=selected_model_id)
                    eda_report = cleaner.analyze_eda(df)
                    st.session_state.eda_report = eda_report
                except Exception as e:
                    st.error(f"Quality Check Error: {str(e)}")

        if "eda_report" in st.session_state:
            with st.container(border=True):
                st.markdown("### Data Quality Summary")
                st.markdown(st.session_state.eda_report)

        st.markdown("---")
        st.subheader("Cleaning Options")
        col_c1, col_c2 = st.columns(2)
        with col_c1:
            drop_dupes_opt = st.checkbox("Remove Duplicate Rows", value=True, key="clean_drop_dupes_checkbox")
            missing_strategy_opt = st.selectbox(
                "Missing Value Strategy",
                [
                    "None (Keep Nulls)",
                    "Drop Rows with Missing Values",
                    "Fill Numeric with Mean / Categorical with 'Unknown'",
                    "Fill Numeric with Median",
                ],
                key="clean_missing_strategy_selectbox",
            )
        with col_c2:
            custom_instructions_opt = st.text_area(
                "Additional Cleaning Rules (Optional)",
                placeholder="e.g., Normalize column names to lowercase, remove outliers where price > 10000",
                key="clean_custom_instructions_textarea",
            )

        if st.button("Apply Cleaning", key="apply_cleaning_rules_btn"):
            with st.spinner(f"Applying cleaning rules with `{selected_model_id}`..."):
                try:
                    cleaner = AICleaner(model_name=selected_model_id)
                    cleaned_df, message = cleaner.clean_data_custom(
                        df,
                        drop_dupes=drop_dupes_opt,
                        missing_strategy=missing_strategy_opt,
                        custom_instructions=custom_instructions_opt,
                    )
                    st.session_state.cleaned_df = cleaned_df
                    st.session_state.cleaning_message = message
                except Exception as e:
                    st.error(f"Cleaning Execution Error: {str(e)}")

        if "cleaned_df" in st.session_state:
            st.success(st.session_state.get("cleaning_message", "Data successfully cleaned!"))
            st.subheader("Cleaned Data Preview")
            st.dataframe(st.session_state.cleaned_df.head(5), use_container_width=True)
            st.subheader("Save to Warehouse")
            table_name = st.text_input("Table Name", value="cleaned_data_table", key="warehouse_table_name_input")
            if st.button("Save to Warehouse", key="save_to_warehouse_btn"):
                try:
                    safe_tbl = _safe_ident(table_name)
                    conn = duckdb.connect(WAREHOUSE_DB_PATH)
                    cleaned_df = st.session_state.cleaned_df
                    conn.execute(f'CREATE OR REPLACE TABLE "{safe_tbl}" AS SELECT * FROM cleaned_df')
                    conn.close()
                    st.success(f"Successfully stored table `{safe_tbl}` in `{WAREHOUSE_DB_PATH}`!")
                    st.balloons()
                    st.rerun()
                except Exception as e:
                    st.error(f"Warehouse Storage Error: {str(e)}")

with tab2:
    st.subheader("Ask Questions in Plain English")

    if "messages" not in st.session_state:
        st.session_state.messages = []

    # Table selection and chat controls
    ctrl_col1, ctrl_col2, ctrl_col3 = st.columns([2.2, 1, 1])

    with ctrl_col1:
        selected_target_table = st.selectbox(
            "Table to Query",
            ["All Tables"] + tables,
            key="copilot_table_scope_dropdown",
        )

    with ctrl_col2:
        if st.button(
            "Clear Chat",
            key="clear_chat_btn",
            use_container_width=True,
        ):
            st.session_state.messages = []
            st.rerun()

    with ctrl_col3:
        if st.session_state.messages:
            if st.button(
                "Export PDF",
                key="export_pdf_btn",
                use_container_width=True,
            ):
                try:
                    from modules.exporter import generate_pdf_report

                    pdf_path = generate_pdf_report(
                        st.session_state.messages
                    )

                    with open(pdf_path, "rb") as f:
                        st.download_button(
                            label="Download PDF",
                            data=f,
                            file_name="Analytics_Report.pdf",
                            mime="application/pdf",
                            key="download_pdf_copilot_file",
                            use_container_width=True,
                        )

                except Exception as e:
                    st.error(f"PDF Export Error: {e}")

    if not tables:
        st.info(
            "Please load, clean, and save a dataset "
            "in the Data Preparation tab first."
        )

    # Display conversation history
    for message in st.session_state.messages:

        if not message.get("content", "").strip():
            continue

        with st.chat_message(message["role"]):

            if message["role"] == "assistant":
                content = message["content"]

                sql_match = re.search(
                    r"```(?:sql)?\s*([\s\S]*?)```",
                    content,
                    re.I,
                )

                if sql_match:
                    sql_query = sql_match.group(1).strip()

                    with st.expander(
                        "View Generated SQL Query",
                        expanded=False,
                    ):
                        st.code(sql_query, language="sql")

                    cleaned_content = re.sub(
                        r"```(?:sql)?\s*[\s\S]*?```",
                        "",
                        content,
                        flags=re.I,
                    ).strip()

                    if cleaned_content:
                        st.markdown(cleaned_content)
                else:
                    st.markdown(content)

            else:
                st.markdown(message["content"])

    # Query input - directly after the latest message
    with st.form(
        "copilot_query_form",
        clear_on_submit=True,
        border=False,
    ):
        q_col, btn_col = st.columns([6, 1])

        with q_col:
            submitted_q = st.text_input(
                "Ask a question about your data",
                placeholder="Ask anything about your data...",
                label_visibility="collapsed",
                key="copilot_query_input",
            )

        with btn_col:
            submitted_btn = st.form_submit_button(
                "Enter",
                use_container_width=True,
                disabled=not tables,
            )

    # Process query
    if submitted_btn and submitted_q.strip():

        prompt = submitted_q.strip()

        st.session_state.messages.append({
            "role": "user",
            "content": prompt,
        })

        try:
            with st.spinner(
                f"Analyzing {selected_target_table} "
                f"using {selected_model_id}..."
            ):
                agent = AIAgent(model_name=selected_model_id)

                answer, err = agent.run_query(
                    prompt,
                    target_table=selected_target_table,
                )

                response = err if err else answer

                st.session_state.messages.append({
                    "role": "assistant",
                    "content": response,
                })

        except Exception as e:
            st.session_state.messages.append({
                "role": "assistant",
                "content": f"Execution Error: {e}",
            })

        st.rerun()

with tab3:
    active_llm = AIAgent(model_name=selected_model_id).llm
    render_bi_tab(db_mgr, tables, llm=active_llm)

st.markdown('<div class="app-footer">AI Data Pipeline &amp; Analytics Suite</div>', unsafe_allow_html=True)