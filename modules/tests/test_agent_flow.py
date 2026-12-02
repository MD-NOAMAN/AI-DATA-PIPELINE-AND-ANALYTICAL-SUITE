"""End-to-end test of the Copilot pipeline with a scripted fake LLM (no network)."""
import pandas as pd
import pytest
from modules.database import DatabaseManager


class FakeLLM:
    def __init__(self, replies):
        self.replies, self.calls = list(replies), []

    def invoke(self, messages):
        self.calls.append(messages)
        r = self.replies.pop(0)
        return type("R", (), {"content": r})()


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GROQ_API_KEY", "x")
    db = DatabaseManager("warehouse.duckdb")
    df = pd.DataFrame({
        "region": ["North", "South", "North", "East"] * 5,
        "revenue": [100.0, 250.5, 80.0, 40.0] * 5,
        "order_date": pd.date_range("2024-01-01", periods=20, freq="W"),
    })
    db.save_dataframe(df, "Sales Data!")
    return db


def make_agent(replies):
    from modules.agent import AIAgent
    a = AIAgent(api_key="x", model_name="llama-3.1-8b-instant")
    a.llm = FakeLLM(replies)
    return a


def test_sanitised_table_name(env):
    assert env.get_tables() == ["sales_data"]


def test_self_correction_then_grounded_summary(env):
    agent = make_agent([
        "<think>hmm</think>```sql\nSELECT regoin, SUM(revenue) FROM sales_data GROUP BY ALL\n```",
        "```sql\nSELECT region, SUM(revenue) AS total_revenue FROM sales_data GROUP BY ALL ORDER BY 2 DESC\n```",
        "South leads with 1,252.5 in revenue.\nFOLLOWUPS:\n- Which month had the highest revenue?\n- How does North compare?\n- What is the average order value?",
    ])
    res = agent.ask("revenue by region", tables=["sales_data"])
    assert res.ok and res.attempts == 2
    assert list(res.df.columns) == ["region", "total_revenue"]
    assert res.df.iloc[0]["region"] == "South"
    assert len(res.followups) == 3 and "LIMIT 5000" in res.sql
    assert "failed" in agent.llm.calls[1][-1][1].lower()


def test_destructive_sql_is_blocked_and_reported(env):
    agent = make_agent(["```sql\nDROP TABLE sales_data\n```"] * 3)
    res = agent.ask("delete everything", tables=["sales_data"])
    assert not res.ok and "sales_data" in env.get_tables()


def test_unanswerable(env):
    agent = make_agent(["UNANSWERABLE: there is no profit column"])
    res = agent.ask("what is the profit margin?", tables=["sales_data"])
    assert res.ok and res.df is None and "profit" in res.summary


def test_history_reaches_prompt_and_legacy_contract(env):
    agent = make_agent(["```sql\nSELECT COUNT(*) AS n FROM sales_data\n```", "There are 20 rows.\nFOLLOWUPS:\n- a long question one?"])
    out, err = agent.run_query("how many rows", "All Tables")
    assert err is None and "Generated SQL" in out

    agent = make_agent(["```sql\nSELECT 1 AS x\n```", "One."])
    agent.ask("same but 2024", history=[{"question": "how many rows", "sql": "SELECT COUNT(*) FROM sales_data"}])
    assert "how many rows" in agent.llm.calls[0][1][1]


def test_profile_and_context(env):
    ctx = env.build_llm_context(["sales_data"])
    assert "'North'" in ctx and "20 rows" in ctx


def test_audit_log_written(env):
    agent = make_agent(["```sql\nSELECT 1 AS x\n```", "One."])
    agent.ask("one")
    from modules.audit import load_audit_log, summarize_audit
    assert summarize_audit(load_audit_log())["total"] == 1


def test_pdf_builds_for_new_and_legacy_messages(env):
    from modules.exporter import generate_pdf_bytes
    msgs = [
        {"role": "user", "content": "A & B < C?"},
        {
            "role": "assistant",
            "content": "Revenue **grew** & shrank <5%",
            "sql": "SELECT 1",
            "df": pd.DataFrame({"a": [1.5, 2]}),
            "meta": {"rows": 2, "latency_s": 1.2},
        },
        {"role": "user", "content": "legacy"},
        {"role": "assistant", "content": "**Generated SQL:**\n```sql\nSELECT 2\n```\n\n**Result Summary:**\nok"},
    ]
    assert generate_pdf_bytes(msgs, include_sql=True)[:4] == b"%PDF"
    assert generate_pdf_bytes([])[:4] == b"%PDF"