"""Compact append-only per-site daily rollup. Charts read this, never the raw snapshots."""
from __future__ import annotations
import json

from .models import TIMESERIES_FILE


def rollup_rows(snapshot: dict) -> list[dict]:
    """One compact row per site from a full snapshot."""
    rows = []
    for s in snapshot.get("sites", []):
        wpe = s.get("wpe") or {}
        cf_an = (s.get("cf") or {}).get("analytics") or {}
        rows.append({
            "date": snapshot["date"],
            "key": s["key"],
            "bandwidth_gb": wpe.get("bandwidth_gb_30d"),
            "billable_visits": wpe.get("billable_visits_30d"),
            "mb_per_visit": wpe.get("mb_per_visit"),
            "cache_hit_rate": cf_an.get("cache_hit_rate"),
            "threats": cf_an.get("threats"),
            "alert_count": s.get("alerts_count", 0),
        })
    return rows


def append_rollup(rows: list[dict]) -> None:
    """Append rollup rows to timeseries.jsonl (one JSON object per line)."""
    TIMESERIES_FILE.parent.mkdir(parents=True, exist_ok=True)
    with TIMESERIES_FILE.open("a", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row) + "\n")


def read_all() -> list[dict]:
    """Read every rollup row. Cheap — the file is one short line per site per day."""
    if not TIMESERIES_FILE.exists():
        return []
    out = []
    for line in TIMESERIES_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


def read_series(key: str) -> list[dict]:
    """All rollup rows for one site, oldest first."""
    return [r for r in read_all() if r.get("key") == key]
