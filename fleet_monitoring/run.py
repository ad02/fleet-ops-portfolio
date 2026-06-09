"""Orchestrator — chain collect → analyze → render, append timeseries, log the run.

Usage:
    python fleet_monitoring/run.py                 # all three stages
    python fleet_monitoring/run.py --collect       # one or more stages
    python fleet_monitoring/run.py --analyze --render
    python fleet_monitoring/run.py --no-probes     # collect without probes
"""
from __future__ import annotations

# Script-mode bootstrap: when invoked as `python fleet_monitoring/run.py`
# (not as `-m`), __package__ is empty and relative imports below would fail.
# Adding the repo root to sys.path + naming the package makes both invocations work.
if __package__ in (None, ""):
    import sys as _sys
    from pathlib import Path as _Path
    _sys.path.insert(0, str(_Path(__file__).resolve().parents[2]))
    __package__ = "fleet_monitoring"

# Load .env BEFORE the relative imports — wpe_api.py reads WPE_API_USER /
# WPE_API_PASSWORD at module-import time, so the env must be populated first.
from pathlib import Path as _RootPath
from dotenv import load_dotenv as _load_dotenv
_load_dotenv(_RootPath(__file__).resolve().parents[2] / ".env")

import argparse
import asyncio
import json
import sys
from datetime import datetime, timezone

from .models import RUN_LOG_FILE
from . import collect as collect_mod
from . import analyze as analyze_mod
from . import render as render_mod
from .timeseries import rollup_rows, append_rollup


def headline(snapshot: dict, alerts: list[dict]) -> str:
    """One-line terminal summary printed after a run."""
    total = snapshot.get("roster_summary", {}).get("total", "?")
    new = [a for a in alerts if a.get("state") == "new"]
    crits = [a for a in new if a.get("severity") == "critical"]
    base = f"Fleet monitor: {total} sites · {len(new)} NEW"
    if crits:
        c = crits[0]
        more = f" +{len(crits)-1} more" if len(crits) > 1 else ""
        return f"{base} ({len(crits)} critical: {c['site_key']} {c['rule']}{more})"
    if not new:
        return f"{base} — all clear"
    return base


def run_log_entry(date_str: str, duration_s: int, coverage: dict,
                  alert_counts: dict) -> dict:
    return {
        "logged_at": datetime.now(timezone.utc).isoformat(),
        "date": date_str,
        "duration_s": duration_s,
        "coverage": coverage,
        "alert_counts": alert_counts,
    }


def _append_run_log(entry: dict) -> None:
    RUN_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    with RUN_LOG_FILE.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


def main():
    p = argparse.ArgumentParser(description="Fleet monitoring orchestrator")
    p.add_argument("--collect", action="store_true")
    p.add_argument("--analyze", action="store_true")
    p.add_argument("--render", action="store_true")
    p.add_argument("--no-probes", action="store_true", help="collect without bot probes")
    args = p.parse_args()
    do_all = not (args.collect or args.analyze or args.render)

    try:
        if do_all or args.collect:
            asyncio.run(collect_mod.collect(run_probes=not args.no_probes))

        alerts: list[dict] = []
        snapshot: dict = {}
        if do_all or args.analyze:
            snapshot, alert_objs = analyze_mod.analyze()
            alerts = [a.to_dict() for a in alert_objs]
            # timeseries rollup append (after analyze so alerts_count is populated)
            append_rollup(rollup_rows(snapshot))
            # run log
            counts = {"new": sum(1 for a in alerts if a["state"] == "new"),
                      "ongoing": sum(1 for a in alerts if a["state"] == "ongoing"),
                      "resolved": sum(1 for a in alerts if a["state"] == "resolved"),
                      "muted": sum(1 for a in alerts if a["state"] == "muted")}
            _append_run_log(run_log_entry(
                snapshot["date"], snapshot.get("run", {}).get("duration_s", 0),
                snapshot.get("run", {}).get("coverage", {}), counts))

        if do_all or args.render:
            render_mod.render()

        if snapshot:
            print(headline(snapshot, alerts))
    except Exception as e:
        print(f"RUN FAILED: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
