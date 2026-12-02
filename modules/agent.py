import os
import duckdb
import pandas as pd
import streamlit as st
from langchain_groq import ChatGroq


class AIAgent:
    def __init__(
        self,
        api_key: str = None,
        db_path: str = "warehouse.duckdb",
        model_name: str = None,
    ):
        if not api_key:
            api_key = os.getenv("GROQ_API_KEY")

        chosen_model = (
            model_name
            or st.session_state.get("selected_model")
            or os.getenv("GROQ_MODEL", "openai/gpt-oss-20b")
        )

        self.llm = ChatGroq(
            model=chosen_model,
            temperature=0,
            api_key=api_key,
        )
        self.db_path = db_path

    def run_query(self, user_prompt: str, target_table: str = "All Tables") -> tuple[str, str]:
        try:
            if not os.path.exists(self.db_path):
                return None, "No warehouse database found. Please ingest a dataset in Tab 1 first."

            conn = duckdb.connect(self.db_path, read_only=True)

            if target_table and target_table != "All Tables":
                schema_info = ""
                schema = conn.execute(f"DESCRIBE {target_table}").fetchall()
                schema_info += f"Table: {target_table}\nColumns:\n"
                for col in schema:
                    schema_info += f"  - {col[0]} ({col[1]})\n"
            else:
                tables = conn.execute("SHOW TABLES").fetchall()
                schema_info = "The database contains multiple tables. You can perform SQL JOINs across them if needed based on common keys.\n\n"
                for t in tables:
                    t_name = t[0]
                    schema = conn.execute(f"DESCRIBE {t_name}").fetchall()
                    schema_info += f"Table: {t_name}\nColumns:\n"
                    for col in schema:
                        schema_info += f"  - {col[0]} ({col[1]})\n"
            conn.close()

            prompt = f"""
You are an expert Text-to-SQL AI Assistant for DuckDB.
Database Schema:
{schema_info}

User Question: {user_prompt}

Write a valid DuckDB SQL query to answer the user question.
CRITICAL INSTRUCTIONS:
- If the question requires combining data across multiple tables, write an efficient SQL JOIN query.
- Return ONLY the executable SQL query inside a ```sql ... ``` code block.
- Do NOT include markdown explanations outside the code block.
"""
            response = self.llm.invoke(prompt)
            sql_text = response.content

            if "```sql" in sql_text:
                sql_text = sql_text.split("```sql")[1].split("```")[0].strip()
            elif "```" in sql_text:
                sql_text = sql_text.split("```")[1].split("```")[0].strip()

            conn = duckdb.connect(self.db_path, read_only=True)
            result_df = conn.execute(sql_text).fetchdf()
            conn.close()

            summary_prompt = f"""
User Question: {user_prompt}
SQL Executed: {sql_text}
Result Preview (Top rows):
{result_df.head(10).to_string()}

Provide a clear, conversational business answer summarizing these results.
"""
            summary_response = self.llm.invoke(summary_prompt)

            final_output = f"**Generated SQL:**\n```sql\n{sql_text}\n```\n\n**Result Summary:**\n{summary_response.content}"
            return final_output, None

        except Exception as e:
            return None, f"SQL Agent Error: {str(e)}"