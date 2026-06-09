"""Shared data structures, severity constants, and filesystem paths."""
from __future__ import annotations
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent
ROOT = PROJECT_DIR.parents[1]                       # d:\wp-fleet-toolkit

DATA_DIR = PROJECT_DIR / "data"
SNAPSHOTS_DIR = DATA_DIR / "snapshots"
TIMESERIES_FILE = DATA_DIR / "timeseries.jsonl"
ROSTER_FILE = DATA_DIR / "roster.json"
ALERTS_LATEST_FILE = DATA_DIR / "alerts-latest.json"
RUN_LOG_FILE = DATA_DIR / "run-log.jsonl"
MUTE_FILE = PROJECT_DIR / "config" / "alerts-mute.yml"
DASHBOARD_FILE = PROJECT_DIR / "dashboard.html"
OVERLAY_FILE = (ROOT / "data" / "reports" / "fleet-bandwidth-audit-2026-04-30"
                / "monitoring" / "fixed-sites.yml")
CF_RULE_CHANGES_GLOB = str(ROOT / "data" / "reports" / "cf-rule-changes-*.jsonl")

SCHEMA_VERSION = 1

SEVERITY_CRITICAL = "critical"
SEVERITY_WARNING = "warning"
SEVERITY_INFO = "info"
SEVERITY_ORDER = {SEVERITY_CRITICAL: 0, SEVERITY_WARNING: 1, SEVERITY_INFO: 2}


@dataclass
class Alert:
    """One detected condition. Rules emit these; the lifecycle stage assigns `state`."""
    site_key: str
    rule: str                                       # rule id, e.g. "bandwidth_spike"
    severity: str                                   # SEVERITY_* constant
    summary: str                                    # human one-liner
    detail: dict = field(default_factory=dict)      # rule-specific structured data
    state: str = "new"                              # new | ongoing | resolved | muted
    mute_reason: str | None = None

    def fingerprint(self) -> str:
        """Stable identity: site + rule + hash of detail. Used for lifecycle diffing."""
        h = hashlib.sha1(json.dumps(self.detail, sort_keys=True, default=str).encode()).hexdigest()[:8]
        return f"{self.site_key}:{self.rule}:{h}"

    def to_dict(self) -> dict:
        return {
            "site_key": self.site_key, "rule": self.rule, "severity": self.severity,
            "summary": self.summary, "detail": self.detail, "state": self.state,
            "mute_reason": self.mute_reason, "fingerprint": self.fingerprint(),
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Alert":
        return cls(site_key=d["site_key"], rule=d["rule"], severity=d["severity"],
                   summary=d["summary"], detail=d.get("detail", {}),
                   state=d.get("state", "new"), mute_reason=d.get("mute_reason"))
