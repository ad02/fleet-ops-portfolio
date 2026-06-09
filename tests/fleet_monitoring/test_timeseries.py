import json
from fleet_monitoring.timeseries import rollup_rows, append_rollup, read_series


def test_rollup_rows_extracts_one_row_per_site():
    snapshot = {
        "date": "2026-05-16",
        "sites": [
            {"key": "client-d.example.com",
             "wpe": {"bandwidth_gb_30d": 113.8, "billable_visits_30d": 3313, "mb_per_visit": 34.4},
             "cf": {"analytics": {"cache_hit_rate": 78.0, "threats": 12}},
             "alerts_count": 1},
        ],
    }
    rows = rollup_rows(snapshot)
    assert rows == [{"date": "2026-05-16", "key": "client-d.example.com", "bandwidth_gb": 113.8,
                     "billable_visits": 3313, "mb_per_visit": 34.4,
                     "cache_hit_rate": 78.0, "threats": 12, "alert_count": 1}]


def test_append_and_read_roundtrip(tmp_path, monkeypatch):
    import fleet_monitoring.timeseries as ts
    f = tmp_path / "timeseries.jsonl"
    monkeypatch.setattr(ts, "TIMESERIES_FILE", f)
    append_rollup([{"date": "2026-05-16", "key": "client-d.example.com", "bandwidth_gb": 113.8,
                    "billable_visits": 3313, "mb_per_visit": 34.4,
                    "cache_hit_rate": 78.0, "threats": 12, "alert_count": 1}])
    series = read_series("client-d.example.com")
    assert len(series) == 1 and series[0]["bandwidth_gb"] == 113.8
