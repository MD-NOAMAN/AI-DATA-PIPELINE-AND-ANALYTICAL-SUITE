"""AI SQL Copilot tab UI."""
import re
import pandas as pd
import plotly.express as px
import streamlit as st

from modules.agent import get_agent
from modules.audit import load_audit_log, summarize_audit
from modules.database import DatabaseManager
from modules.exporter import generate_pdf_bytes

MAX_STORED_ROWS = 1000
PALETTE = ["#60a5fa", "#a78bfa", "#f472b6", "#34d399", "#fbbf24"]
TIME_LIKE = re.compile(r"^(year|month|day|week|quarter|hour)$", re.I)


def auto_chart(df: pd.DataFrame):
    """Pick a sensible Plotly chart from the result's shape, or None when a table is better."""
    if df is None or df.empty or not (2 <= len(df) <= 500):
        return None
    work = df.copy()
    for c in work.columns:
        if work[c].dtype == object and re.search(r"date|month|year|day|week|time|period", str(c), re.I):
            parsed = pd.to_datetime(work[c], errors="coerce")
            if parsed.notna().mean() > 0.8:
                work[c] = parsed

    is_num = lambda c: pd.api.types.is_numeric_dtype(work[c]) and not pd.api.types.is_bool_dtype(work[c])  # noqa: E731
    num = [c for c in work.columns if is_num(c)]
    dt = [c for c in work.columns if pd.api.types.is_datetime64_any_dtype(work[c])]
    cat = [c for c in work.columns if c not in num and c not in dt]
    time_num = [c for c in num if TIME_LIKE.match(str(c))]

    fig = None
    x_time = dt[0] if dt else (time_num[0] if time_num and len(num) > 1 else None)
    if x_time is not None:
        ys = [c for c in num if c != x_time][:3]
        if ys:
            fig = px.line(work.sort_values(x_time), x=x_time, y=ys, markers=True)
    elif cat and num and work[cat[0]].nunique() <= 30:
        ys = num[:3]
        fig = px.bar(work, x=cat[0], y=ys, barmode="group", text_auto=".3s")
    elif len(num) >= 2 and not cat and len(work) >= 8:
        fig = px.scatter(work, x=num[0], y=num[1])

    if fig is None:
        return None
    fig.update_layout(
        template="plotly_dark",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        colorway=PALETTE,
        height=360,
        margin=dict(l=10, r=10, t=20, b=10),
        legend_title_text="",
    )
    return fig


def fmt(v) -> str:
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, int) or (isinstance(v, float) and v.is_integer()):
        return f"{int(v):,}"
    if isinstance(v, float):
        return f"{v:,.2f}"
    return str(v)


def _queue_prompt(q: str):
    st.session_state["pending_prompt"] = q


def _queue_sql(idx: int):
    st.session_state["pending_sql"] = st.session_state.get(f"sql_edit_{idx}")


def _history_for_agent(messages: list) -> list:
    pairs, last_q = [], None
    for m in messages:
        if m["role"] == "user":
            last_q = m["content"]
        elif m.get("sql") and not m.get("error") and last_q:
            pairs.append({"question": last_q, "sql": m["sql"]})
    return pairs


def _to_message(res) -> dict:
    return {
        "role": "assistant",
        "content": res.error if res.error else res.summary,
        "error": res.error,
        "sql": res.sql,
        "df": None if res.df is None else res.df.head(MAX_STORED_ROWS),
        "followups": res.followups,
        "meta": {
            "rows": res.row_count,
            "latency_s": res.latency_s,
            "attempts": res.attempts,
            "model": res.model,
            "truncated": res.truncated,
        },
    }


def _render_assistant(msg: dict, idx: int):
    if msg.get("error"):
        st.error(msg["error"])
    elif msg.get("content"):
        st.markdown(msg["content"])

    df = msg.get("df")
    if df is not None:
        if df.shape[0] == 1 and df.shape[1] <= 4:
            cols = st.columns(df.shape[1])
            for col, name in zip(cols, df.columns):
                col.metric(str(name).replace("_", " ").title(), fmt(df.iloc[0][name]))
        else:
            fig = auto_chart(df)
            height = min(380, 40 + 35 * len(df))
            if fig is not None:
                t_table, t_chart = st.tabs(["📋 Table", "📊 Chart"])
                with t_table:
                    st.dataframe(df, use_container_width=True, height=height)
                with t_chart:
                    st.plotly_chart(fig, use_container_width=True, key=f"chart_{idx}")
            else:
                st.dataframe(df, use_container_width=True, height=height)

    meta = msg.get("meta") or {}
    if meta and msg.get("sql"):
        bits = [
            f"⏱ {meta.get('latency_s', 0)}s",
            f"📄 {meta.get('rows', 0):,} rows",
            f"🔁 attempt {meta.get('attempts', 1)}",
            f"🤖 {meta.get('model', '')}",
        ]
        st.caption(" · ".join(bits))
        if meta.get("truncated"):
            st.warning("Result capped at 5,000 rows. Add filters or aggregation for the full picture.")

    if msg.get("sql"):
        with st.expander("🛠️ SQL review, edit & re-run", expanded=False):
            st.text_area("SQL", value=msg["sql"], key=f"sql_edit_{idx}", height=150, label_visibility="collapsed")
            c1, c2 = st.columns([1, 1])
            c1.button("▶️ Run edited SQL", key=f"sql_run_{idx}", on_click=_queue_sql, args=(idx,))
            if df is not None:
                c2.download_button(
                    "⬇️ Download CSV",
                    df.to_csv(index=False).encode("utf-8"),
                    file_name=f"result_{idx}.csv",
                    mime="text/csv",
                    key=f"dl_{idx}",
                )


def _chips(questions: list, prefix: str, title: str):
    if not questions:
        return
    st.caption(title)
    cols = st.columns(len(questions))
    for i, (col, q) in enumerate(zip(cols, questions)):
        col.button(q, key=f"{prefix}_{i}", on_click=_queue_prompt, args=(q,), use_container_width=True)


def render_copilot_tab(tables: list, model_id: str):
    st.subheader("Ask Questions in Plain English")
    if not tables:
        st.warning("⚠️ Please load, clean, and save a dataset in the Data Preparation tab first.")
        return

    st.session_state.setdefault("messages", [])
    messages = st.session_state.messages
    db = DatabaseManager()
    agent = get_agent(model_id)

    keep = [t for t in st.session_state.get("copilot_scope", tables) if t in tables]
    st.session_state["copilot_scope"] = keep or tables

    c_scope, c_clear = st.columns([4, 1])
    with c_scope:
        scope = st.multiselect("🎯 Tables in scope", tables, key="copilot_scope") or tables
    with c_clear:
        st.write("")
        if st.button("🗑️ Clear chat", key="clear_chat_btn", use_container_width=True):
            st.session_state.messages = []
            st.session_state.pop("pdf_bytes", None)
            st.rerun()

    with st.expander("📚 Data dictionary & business definitions", expanded=False):
        st.caption("Column profile the Copilot sees. Add business definitions so answers match how *your* company measures things.")
        for t in scope:
            p = db.get_table_profile(t)
            st.markdown(f"**`{t}`** — {p['rows']:,} rows · {len(p['columns'])} columns")
            st.dataframe(db.profile_frame(t), use_container_width=True, hide_index=True)
        st.text_area(
            "Business definitions (semantic layer)",
            key="copilot_biz_ctx",
            height=100,
            placeholder="Revenue = SUM(quantity * unit_price)\nActive customer = ordered in the last 90 days\nFiscal year starts in April",
        )

    for i, m in enumerate(messages):
        with st.chat_message(m["role"]):
            if m["role"] == "assistant":
                _render_assistant(m, i)
            else:
                st.markdown(m["content"])

    live, chips_slot = st.container(), st.container()
    typed = st.chat_input("Ask a question about your data...", key="copilot_continuous_chat_input")
    prompt = typed or st.session_state.pop("pending_prompt", None)
    edited_sql = st.session_state.pop("pending_sql", None)

    if prompt or edited_sql:
        user_text = prompt or "✏️ Re-run my edited SQL"
        with live:
            with st.chat_message("user"):
                st.markdown(user_text)
            with st.chat_message("assistant"):
                status = st.status("Analysing...", expanded=True)
                if edited_sql:
                    res = agent.run_sql(edited_sql, on_step=status.write)
                else:
                    res = agent.ask(
                        prompt,
                        tables=scope,
                        history=_history_for_agent(messages),
                        business_context=st.session_state.get("copilot_biz_ctx", ""),
                        on_step=status.write,
                    )
                status.update(
                    label="Done" if res.ok else "Could not complete",
                    state="complete" if res.ok else "error",
                    expanded=False,
                )
        messages += [{"role": "user", "content": user_text}, _to_message(res)]
        st.session_state.pop("pdf_bytes", None)
        st.rerun()

    with chips_slot:
        if not messages:
            key = f"starters::{model_id}::{'|'.join(scope)}"
            if key not in st.session_state:
                with st.spinner("Preparing suggested questions..."):
                    st.session_state[key] = agent.suggest_questions(scope)
            _chips(st.session_state[key], "starter", "💡 Try asking")
        elif messages[-1]["role"] == "assistant":
            _chips(messages[-1].get("followups", []), "fu", "↪️ Suggested follow-ups")

    if messages:
        with st.expander("📄 Export executive report", expanded=False):
            inc = st.checkbox("Include SQL appendix (for auditors)", value=False, key="pdf_include_sql")
            if st.button("Build PDF report", key="build_pdf_btn"):
                try:
                    st.session_state["pdf_bytes"] = generate_pdf_bytes(messages, include_sql=inc)
                except Exception as exc:
                    st.error(f"PDF Export Error: {exc}")
            if st.session_state.get("pdf_bytes"):
                st.download_button(
                    "⬇️ Download PDF",
                    st.session_state["pdf_bytes"],
                    file_name="Analytics_Report.pdf",
                    mime="application/pdf",
                    key="download_pdf_copilot_file",
                )

    audit = load_audit_log()
    stats = summarize_audit(audit)
    if stats:
        with st.expander("📈 Copilot performance & audit trail", expanded=False):
            k = st.columns(4)
            k[0].metric("Queries", f"{stats['total']:,}")
            k[1].metric("Success rate", f"{stats['success_rate']:.0f}%")
            k[2].metric("First-try accuracy", f"{stats['first_try_rate']:.0f}%")
            k[3].metric("p95 latency", f"{stats['p95_latency']:.1f}s")
            cols = [c for c in ["ts", "question", "model", "ok", "attempts", "latency_s", "rows"] if c in audit]
            st.dataframe(audit[cols].tail(15).iloc[::-1], use_container_width=True, hide_index=True)