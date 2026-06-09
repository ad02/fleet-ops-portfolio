"""Alert rule registry. Each module exposes RULE_ID and evaluate(site, history)."""
from __future__ import annotations
from . import (bandwidth_spike, mb_per_visit_high, bot_ratio, config_drift,
               hard_thresholds, probe_failure, new_offender, fix_regression,
               collection_gap)

REGISTRY = [bandwidth_spike, mb_per_visit_high, bot_ratio, config_drift,
            hard_thresholds, probe_failure, new_offender, fix_regression,
            collection_gap]


def run_all(site: dict, history: list[dict],
            rule_changes: list[dict] | None = None) -> list:
    """Run every registered rule against one site. Returns a flat list of Alerts.

    `rule_changes` is forwarded only to config_drift (the lone rule that consumes
    them) so analyze.py can keep one clean call instead of iterating manually.
    """
    alerts = []
    for module in REGISTRY:
        if module is config_drift and rule_changes is not None:
            alerts.extend(module.evaluate(site, history, rule_changes=rule_changes))
        else:
            alerts.extend(module.evaluate(site, history))
    return alerts
