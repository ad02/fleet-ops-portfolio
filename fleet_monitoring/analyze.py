"""Analyze stage — baselines + rule registry + lifecycle + mutes over the latest snapshot."""
from __future__ import annotations
import argparse
import json
import sys

from .models import SNAPSHOTS_DIR
from .rules import run_all
from .rules.config_drift import load_rule_changes
from .lifecycle import assign_states, load_previous_alerts, save_alerts
from .mutes import apply_mutes, load_mute_entries


def load_snapshots() -> list[dict]:
    """Every snapshot JSON, oldest first."""
    out = []
    for path in sorted(SNAPSHOTS_DIR.glob("*.json")):
        out.append(json.loads(path.read_text(encoding="utf-8")))
    return out


def build_histories(snapshots: list[dict]) -> dict[str, list[dict]]:
    """key -> [site-entry, ...] across the given snapshots, oldest first."""
    hist: dict[str, list[dict]] = {}
    for snap in snapshots:
        for site in snap.get("sites", []):
            hist.setdefault(site["key"], []).append(site)
    return hist


def analyze_snapshot(current: dict, history_snaps: list[dict],
                     previous_alerts: list, mute_entries: list[dict]) -> tuple[dict, list]:
    """Run rules over `current`. Returns (enriched_snapshot, alerts_with_states).

    `history_snaps` are PRIOR snapshots only (current excluded).
    """
    histories = build_histories(history_snaps)
    rule_changes = load_rule_changes()

    all_alerts = []
    for site in current.get("sites", []):
        site_history = histories.get(site["key"], [])
        all_alerts.extend(run_all(site, site_history, rule_changes=rule_changes))

    all_alerts = assign_states(all_alerts, previous_alerts)
    all_alerts = apply_mutes(all_alerts, mute_entries)

    # Recompute counts to exclude muted/resolved from the per-site badge.
    active_counts: dict[str, int] = {}
    for a in all_alerts:
        if a.state in ("new", "ongoing"):
            active_counts[a.site_key] = active_counts.get(a.site_key, 0) + 1
    for site in current.get("sites", []):
        site["alerts_count"] = active_counts.get(site["key"], 0)

    current["alerts"] = [a.to_dict() for a in all_alerts]
    return current, all_alerts


def analyze() -> tuple[dict, list]:
    """Load all snapshots, analyze the latest, write results back. Returns (snapshot, alerts)."""
    snapshots = load_snapshots()
    if not snapshots:
        raise SystemExit("No snapshots found. Run collect first.")
    current = snapshots[-1]
    history = snapshots[:-1]
    enriched, alerts = analyze_snapshot(current, history, load_previous_alerts(),
                                        load_mute_entries())
    # Write the enriched snapshot back
    out = SNAPSHOTS_DIR / f"{enriched['date']}.json"
    out.write_text(json.dumps(enriched, indent=2, default=str), encoding="utf-8")
    save_alerts(alerts)
    new_count = sum(1 for a in alerts if a.state == "new")
    print(f"Analyzed {enriched['date']}: {len(alerts)} alerts, {new_count} new")
    return enriched, alerts


def main():
    argparse.ArgumentParser(description="Fleet monitoring — analyze stage").parse_args()
    try:
        analyze()
    except Exception as e:
        print(f"ANALYZE FAILED: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
