from fleet_monitoring.wpe_api import parse_usage_rollup


def test_parse_usage_rollup_extracts_bandwidth_split_and_visits():
    raw = {
        "metrics_rollup": {
            "network_total_bytes": {"sum": 113822289247},
            "network_origin_bytes": {"sum": 3833459439},
            "network_cdn_bytes": {"sum": 109988829808},
            "billable_visits": {"sum": 3313},
            "visit_count": {"sum": 26481},
            "storage_file_bytes": {"latest": {"value": 1000000000}},
            "storage_database_bytes": {"latest": {"value": 716338688}},
        }
    }
    m = parse_usage_rollup(raw)
    assert m["bandwidth_gb_30d"] == 113.82
    assert m["origin_gb_30d"] == 3.83
    assert m["cdn_gb_30d"] == 109.99
    assert m["billable_visits_30d"] == 3313
    assert m["total_visits_30d"] == 26481
    assert m["storage_gb"] == 1.72
    assert m["mb_per_visit"] == 34.4


def test_parse_usage_rollup_handles_missing_metrics():
    assert parse_usage_rollup({}) is None
    assert parse_usage_rollup({"metrics_rollup": {}}) is not None  # zeros, not None
