import os
import io
import pandas as pd
import numpy as np
from langchain_groq import ChatGroq

class AICleaner:
    def __init__(self, api_key: str = None, model_name: str = None, model: str = None):
        if not api_key:
            api_key = os.getenv("GROQ_API_KEY")
        chosen_model = model_name or model or "openai/gpt-oss-20b"

        self.llm = ChatGroq(
            model=chosen_model,
            temperature=0,
            api_key=api_key
        )

    def _sanitize_df(self, df: pd.DataFrame) -> pd.DataFrame:
        """Converts unhashable types (dicts, lists) to strings to prevent Pandas type errors."""
        df_clean = df.copy()
        for col in df_clean.columns:
            if df_clean[col].apply(lambda x: isinstance(x, (dict, list))).any():
                df_clean[col] = df_clean[col].astype(str)
        return df_clean

    def analyze_eda(self, df: pd.DataFrame) -> str:
        """Uses Groq AI to perform an Exploratory Data Analysis and data health audit."""
        safe_df = self._sanitize_df(df)
        
        buffer = io.StringIO()
        safe_df.info(buf=buffer)
        df_info_str = buffer.getvalue()
        
        missing_vals = safe_df.isnull().sum().to_dict()
        duplicate_count = safe_df.duplicated().sum()
        
        prompt = f"""
You are an expert Chief Data Scientist. Analyze this raw dataset profile and provide an executive data health audit.

Dataset Shape: {safe_df.shape[0]} rows, {safe_df.shape[1]} columns
Duplicate Rows: {duplicate_count}
Missing Values per Column: {missing_vals}

DataFrame Info:
{df_info_str}

Provide a concise, professional diagnostic report detailing:
1. Structural flaws, data type mismatches, or quality issues detected.
2. Recommendations on how missing values and duplicates should be handled.
3. Suggested data cleaning actions.
"""
        try:
            response = self.llm.invoke(prompt)
            return response.content
        except Exception as e:
            return f"EDA Audit Error: {str(e)}"

    def clean_data_custom(self, df: pd.DataFrame, drop_dupes: bool, missing_strategy: str, custom_instructions: str = "") -> tuple[pd.DataFrame, str]:
        """Cleans data using deterministic Pandas operations combined with AI custom instructions."""
        cleaned_df = self._sanitize_df(df)
        log_msgs = []

        if drop_dupes:
            initial_len = len(cleaned_df)
            cleaned_df = cleaned_df.drop_duplicates()
            dropped = initial_len - len(cleaned_df)
            log_msgs.append(f"Dropped {dropped} duplicate rows.")

        if missing_strategy == "Drop Rows with Missing Values":
            initial_len = len(cleaned_df)
            cleaned_df = cleaned_df.dropna()
            log_msgs.append(f"Dropped {initial_len - len(cleaned_df)} rows containing null values.")
        elif missing_strategy == "Fill Numeric with Mean / Categorical with 'Unknown'":
            for col in cleaned_df.columns:
                if pd.api.types.is_numeric_dtype(cleaned_df[col]):
                    mean_val = cleaned_df[col].mean()
                    cleaned_df[col] = cleaned_df[col].fillna(mean_val)
                else:
                    cleaned_df[col] = cleaned_df[col].fillna("Unknown")
            log_msgs.append("Imputed missing numeric values with mean and categorical with 'Unknown'.")
        elif missing_strategy == "Fill Numeric with Median":
            for col in cleaned_df.columns:
                if pd.api.types.is_numeric_dtype(cleaned_df[col]):
                    median_val = cleaned_df[col].median()
                    cleaned_df[col] = cleaned_df[col].fillna(median_val)
            log_msgs.append("Imputed missing numeric values with median.")

        if custom_instructions.strip():
            prompt = f"""
You are an expert Python Data Engineer. Write a Python function named `clean_data(df: pd.DataFrame) -> pd.DataFrame` based on these instructions:
Instructions: {custom_instructions}

DataFrame Info:
{cleaned_df.head(3).to_string()}

CRITICAL INSTRUCTIONS:
- Return ONLY executable Python code enclosed in a ```python ... ``` block.
- Assume `pd` and `np` are already imported.
- YOU MUST EXPLICITLY RETURN THE DATAFRAME AT THE END OF THE FUNCTION (`return df`).
"""
            try:
                response = self.llm.invoke(prompt)
                code_text = response.content
                if "```python" in code_text:
                    code_text = code_text.split("```python")[1].split("```")[0].strip()
                elif "```" in code_text:
                    code_text = code_text.split("```")[1].split("```")[0].strip()

                globals_dict = {"pd": pd, "np": np}
                local_vars = {}
                exec(code_text, globals_dict, local_vars)

                if "clean_data" in local_vars:
                    cleaned_df = local_vars["clean_data"](cleaned_df)
                    log_msgs.append("Applied AI custom cleaning instructions successfully!")
                else:
                    wrapped = "def clean_data(df):\n" + "\n".join([f"    {line}" for line in code_text.splitlines()]) + "\n    return df\n"
                    local_vars_fb = {}
                    exec(wrapped, globals_dict, local_vars_fb)
                    cleaned_df = local_vars_fb["clean_data"](cleaned_df)
                    log_msgs.append("Applied AI custom instructions (Auto-Wrapped).")
            except Exception as e:
                log_msgs.append(f"AI Custom Instruction warning: {str(e)}")

        summary = " | ".join(log_msgs) if log_msgs else "Data processed successfully."
        return cleaned_df, f"Data Successfully Cleaned! Actions: {summary}"