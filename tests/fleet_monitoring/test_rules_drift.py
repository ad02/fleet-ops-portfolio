from datetime import datetime, timezone, timedelta
from unittest.mock import patch
from fleet_monitoring.rules import config_drift, hard_thresholds


def test_config_drift_fires_per_change_with_severity():
    prev = {"cf": {"config": {"settings": {"ssl": "strict", "min_tls_version": "1.2"},
                              "bot": {}, "waf_rules": [], "cache_rules": [],
                              "dns_proxy_apex": None, "dns_proxy_www": True}}}
    site = {"key": "x.com",
            "cf": {"config": {"settings": {"ssl": "full", "min_tls_version": "1.2"},
                              "bot": {}, "waf_rules": [], "cache_rules": [],
                              "dns_proxy_apex": None, "dns_proxy_www": True}}}
    alerts = config_drift.evaluate(site, [prev], rule_changes=[])
    assert len(alerts) == 1
    assert alerts[0].rule == "config_drift"
    assert alerts[0].severity == "critical"          # ssl downgrade
    assert alerts[0].detail["attribution"] == "external"   # no matching log entry


def test_config_drift_attributes_our_own_changes():
    prev = {"cf": {"config": {"settings": {"ssl": "strict"}, "bot": {}, "waf_rules": [],
                              "cache_rules": [], "dns_proxy_apex": None, "dns_proxy_www": None}}}
    site = {"key": "x.com",
            "cf": {"config": {"settings": {"ssl": "full"}, "bot": {}, "waf_rules": [],
                              "cache_rules": [], "dns_proxy_apex": None, "dns_proxy_www": None}}}
    # Use a timestamp 1 hour ago relative to a fixed "now" so the window check is deterministic.
    fixed_now = datetime(2026, 6, 10, 12, 0, 0, tzinfo=timezone.utc)
    recent_ts = (fixed_now - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    rule_changes = [{"domain": "x.com", "timestamp": recent_ts}]
    with patch("fleet_monitoring.rules.config_drift.datetime") as mock_dt:
        mock_dt.now.return_value = fixed_now
        mock_dt.fromisoformat = datetime.fromisoformat
        alerts = config_drift.evaluate(site, [prev], rule_changes=rule_changes)
    assert alerts[0].detail["attribution"] == "us"


def test_hard_thresholds_flag_insecure_tls():
    site = {"key": "x.com", "cf": {"config": {"settings": {"min_tls_version": "1.0"}}}}
    alerts = hard_thresholds.evaluate(site, [])
    assert any(a.rule == "insecure_tls" for a in alerts)
    assert all(a.severity == "critical" for a in alerts)
