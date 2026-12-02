"""Static validation of LLM-generated SQL."""
import re

DEFAULT_MAX_ROWS = 5000


class UnsafeSQLError(ValueError):
    """Raised when generated SQL violates the read-only policy."""


_STR, _IDENT = "\x01", "\x02"

_FORBIDDEN = re.compile(
    r"\b(?:"
    r"insert\s+into|delete\s+from|update\s+\S+\s+set|drop\s+\w+|alter\s+\w+|"
    r"create\s+(?:or\s+replace\s+)?\w+|truncate\b|attach\b|detach\b|"
    r"copy\s+(?:\(?\S+\)?\s+(?:to|from)\b)|pragma\b|export\s+database|import\s+database|install\s+\w+"
    r")|"
    r"\b(?:read_csv(?:_auto)?|read_parquet|read_json(?:_auto)?|read_ndjson|read_text|read_blob|"
    r"parquet_scan|csv_scan|sniff_csv|glob|duckdb_\w+)\s*\(",
    re.I,
)

# `SELECT * FROM 'data.csv'` makes DuckDB read a local file
_FILE_SCAN = re.compile(r"\b(?:from|join)\s*" + _STR, re.I)


def _mask(sql: str) -> str:
    """Return a same-length copy where comments, strings and quoted identifiers are neutralised."""
    out = list(sql)
    i, n = 0, len(sql)
    while i < n:
        c = sql[i]
        if sql.startswith("--", i):
            j = sql.find("\n", i)
            j = n if j == -1 else j
            out[i:j] = [" "] * (j - i)
            i = j
        elif sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            j = n if j == -1 else j + 2
            out[i:j] = [" "] * (j - i)
            i = j
        elif c in ("'", '"'):
            j = i + 1
            while j < n:
                if sql[j] == c:
                    if j + 1 < n and sql[j + 1] == c:
                        j += 2
                        continue
                    break
                j += 1
            end = min(j + 1, n)
            out[i:end] = [_STR if c == "'" else _IDENT] * (end - i)
            i = end
        else:
            i += 1
    return "".join(out)


def validate_sql(sql: str, max_rows: int = DEFAULT_MAX_ROWS) -> str:
    """Validate `sql` and return a safe, row-capped version. Raises UnsafeSQLError."""
    if not sql or not sql.strip():
        raise UnsafeSQLError("The model returned an empty query.")

    sql = sql.strip()
    masked = _mask(sql)

    while masked.rstrip().endswith(";"):
        cut = len(masked.rstrip()) - 1
        sql, masked = sql[:cut], masked[:cut]

    if ";" in masked:
        raise UnsafeSQLError("Only a single SQL statement is allowed.")

    head = masked.lstrip().lstrip("(").lstrip().lower()
    if not re.match(r"^(select|with|from)\b", head):
        raise UnsafeSQLError("Only read-only SELECT / WITH queries are allowed.")

    hit = _FORBIDDEN.search(masked)
    if hit:
        raise UnsafeSQLError(f"Blocked by security policy: `{hit.group(0).strip().upper()}`.")

    if _FILE_SCAN.search(masked):
        raise UnsafeSQLError("Reading files directly from SQL is not allowed.")

    if not re.search(r"\blimit\b", masked, re.I):
        sql = f"{sql}\nLIMIT {int(max_rows)}"

    return sql