"""Lightweight query audit log & observability."""
import json
from datetime import datetime, timezone
from pathlib import Path
import pandas as pd

LOG_PATH = Path("logs") / "query_audit.jsonl"


def log_event(**fields) -> None:
    """Append one event. Logging must never break the app, so failures are swallowed."""
    try:
        LOG_PATH.parent.mkdir(exist_ok=True)
        record = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), **fields}
        for key in ("question", "sql", "error"):
            if isinstance(record.get(key), str):
                record[key] = record[key][:1000]
        with LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, default=str) + "\n")
    except Exception:
        pass


def load_audit_log(limit: int = 500) -> pd.DataFrame:
    if not LOG_PATH.exists():
        return pd.DataFrame()
    try:
        df = pd.read_json(LOG_PATH, lines=True)
        return df.tail(limit).reset_index(drop=True)
    except Exception:
        return pd.DataFrame()


def summarize_audit(df: pd.DataFrame) -> dict:
    if df.empty or "ok" not in df:
        return {}
    ok = df["ok"].astype(bool)
    lat = pd.to_numeric(df.get("latency_s"), errors="coerce").dropna()
    att = pd.to_numeric(df.get("attempts"), errors="coerce").dropna()
    return {
        "total": int(len(df)),
        "success_rate": float(ok.mean() * 100),
        "avg_latency": float(lat.mean()) if len(lat) else 0.0,
        "p95_latency": float(lat.quantile(0.95)) if len(lat) else 0.0,
        "first_try_rate": float((att == 1).mean() * 100) if len(att) else 0.0,
    }