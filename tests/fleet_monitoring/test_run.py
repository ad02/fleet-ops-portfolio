from fleet_monitoring.run import headline, run_log_entry


def test_headline_summarizes_new_alerts():
    snapshot = {"date": "2026-05-16", "roster_summary": {"total": 247}}
    alerts = [
        {"state": "new", "severity": "critical", "site_key": "client-r.com",
         "rule": "config_drift", "summary": "ssl downgraded"},
        {"state": "new", "severity": "warning", "site_key": "x.com",
         "rule": "bot_ratio", "summary": "bots"},
        {"state": "ongoing", "severity": "warning", "site_key": "y.com",
         "rule": "bot_ratio", "summary": "bots"},
    ]
    line = headline(snapshot, alerts)
    assert "247 sites" in line
    assert "2 NEW" in line
    assert "client-r.com" in line          # the critical is named


def test_headline_all_clear():
    line = headline({"date": "2026-05-16", "roster_summary": {"total": 247}}, [])
    assert "0 NEW" in line or "all clear" in line.lower()


def test_run_log_entry_has_required_fields():
    entry = run_log_entry("2026-05-16", duration_s=840, coverage={"wpe": "243/248"},
                          alert_counts={"new": 2, "ongoing": 5})
    assert entry["date"] == "2026-05-16"
    assert entry["duration_s"] == 840
    assert entry["alert_counts"]["new"] == 2
    assert "logged_at" in entry
