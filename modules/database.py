import os
import duckdb
import pandas as pd


class DatabaseManager:
    def __init__(self, db_path: str = "warehouse.duckdb"):
        self.db_path = db_path

    def get_tables(self) -> list:
        """Returns a list of all tables currently stored in the DuckDB warehouse."""
        if not os.path.exists(self.db_path):
            return []
        try:
            conn = duckdb.connect(self.db_path, read_only=True)
            tables = conn.execute("SHOW TABLES").fetchall()
            conn.close()
            return [t[0] for t in tables]
        except Exception:
            return []

    def preview_table(self, table_name: str, limit: int = 100) -> pd.DataFrame:
        """Previews a specific table from the warehouse."""
        try:
            conn = duckdb.connect(self.db_path, read_only=True)
            df = conn.execute(f"SELECT * FROM {table_name} LIMIT {limit}").fetchdf()
            conn.close()
            return df
        except Exception:
            return pd.DataFrame()

    def get_table_schema(self, table_name: str) -> str:
        """Fetches schema definition for a specific table."""
        try:
            conn = duckdb.connect(self.db_path, read_only=True)
            schema = conn.execute(f"DESCRIBE {table_name}").fetchall()
            conn.close()
            schema_str = f"Table: {table_name}\nColumns:\n"
            for col in schema:
                schema_str += f"  - {col[0]} ({col[1]})\n"
            return schema_str
        except Exception:
            return ""