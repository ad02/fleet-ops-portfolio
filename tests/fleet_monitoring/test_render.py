# tests/fleet_monitoring/test_render.py
from fleet_monitoring.render import render_html


def _snapshot():
    return {
        "date": "2026-05-16",
        "captured_at": "2026-05-16T06:04:00+00:00",
        "run": {"duration_s": 840, "coverage": {"wpe": "243/248", "cf_config": "266/268"}},
        "roster_summary": {"total": 247, "wpe+cf": 200, "wpe-only": 30, "cf-only": 17},
        "sites": [
            {"key": "client-d.example.com", "join_state": "wpe+cf",
             "wpe": {"account": "a1", "bandwidth_gb_30d": 113.8, "mb_per_visit": 34.4,
                     "billable_visits_30d": 3313},
             "cf": {"analytics": {"cache_hit_rate": 78.0, "threats": 12}},
             "alerts_count": 0},
        ],
        "alerts": [
            {"site_key": "client-r.com", "rule": "config_drift", "severity": "critical",
             "summary": "ssl: strict -> full", "detail": {"kind": "ssl_downgrade",
             "attribution": "external"},
             "state": "new", "mute_reason": None, "fingerprint": "x:y:z"},
        ],
    }


def test_render_html_includes_tabs_and_alert_and_site():
    html = render_html(_snapshot(), timeseries_rows=[])
    assert "<!DOCTYPE html>" in html
    for tab in ("Overview", "Sites", "Trends", "Changelog"):
        assert tab in html
    assert "client-r.com" in html        # the NEW alert shows on Overview
    assert "client-d.example.com" in html              # the site shows in the Sites table
    assert "243/248" in html                # coverage indicator in the header


def test_render_html_has_summary_stat_cards():
    html = render_html(_snapshot(), timeseries_rows=[])
    assert "stat-card" in html              # the KPI cards row
    assert "Total fleet bandwidth" in html
    assert "New alerts" in html


def test_render_html_empty_state_when_no_new_alerts():
    snap = _snapshot()
    snap["alerts"] = []
    html = render_html(snap, timeseries_rows=[])
    assert "All clear" in html


def test_render_html_is_self_contained():
    # no external CSS/JS references — the file must open anywhere
    html = render_html(_snapshot(), timeseries_rows=[])
    assert "<link" not in html
    assert "<script src" not in html


def test_period_delta_compares_30d_rolling_totals_at_two_dates():
    from fleet_monitoring.render import _period_delta, _fleet_total_by_date
    rows = [
        # site a: 30d rolling = 100 GB on day 1, 80 GB on day 16 (improved 20 GB)
        {"date": "2026-01-01", "key": "a.com", "bandwidth_gb": 100.0},
        {"date": "2026-01-16", "key": "a.com", "bandwidth_gb": 80.0},
        # site b: 30d rolling = 50 GB on day 1, 55 GB on day 16 (regressed 5 GB)
        {"date": "2026-01-01", "key": "b.com", "bandwidth_gb": 50.0},
        {"date": "2026-01-16", "key": "b.com", "bandwidth_gb": 55.0},
    ]
    by_date = _fleet_total_by_date(rows)
    d = _period_delta(by_date, period_days=15)
    assert d["current_date"] == "2026-01-16"
    assert d["prev_date"] == "2026-01-01"
    assert d["current_gb"] == 135.0 and d["prev_gb"] == 150.0
    assert d["delta_gb"] == -15.0       # net improvement
    assert d["delta_pct"] == -10.0


def test_period_delta_returns_none_when_not_enough_history():
    from fleet_monitoring.render import _period_delta, _fleet_total_by_date
    rows = [{"date": "2026-01-01", "key": "a.com", "bandwidth_gb": 100.0}]
    assert _period_delta(_fleet_total_by_date(rows), period_days=15) is None
