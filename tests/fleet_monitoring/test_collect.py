from fleet_monitoring.collect import assemble_snapshot


def test_assemble_snapshot_merges_sources_and_records_coverage():
    roster = [
        {"key": "client-d.example.com", "apex": "client-d.example.com", "join_state": "wpe+cf",
         "wpe_install": "client-d", "wpe_account": "a1", "wpe_install_id": "i1",
         "cf_zone_id": "z1"},
        {"key": "cfonly.com", "apex": "cfonly.com", "join_state": "cf-only",
         "wpe_install": None, "wpe_account": None, "wpe_install_id": None,
         "cf_zone_id": "z2"},
    ]
    wpe_metrics = {"i1": {"bandwidth_gb_30d": 113.8, "billable_visits_30d": 3313,
                          "mb_per_visit": 34.4}}
    cf_configs = {"z1": {"settings": {"ssl": "strict"}}, "z2": {"error": "boom"}}
    cf_analytics = {"z1": {"requests_30d": 100, "threats": 5, "cache_hit_rate": 60.0},
                    "z2": {"requests_30d": 0, "threats": 0, "cache_hit_rate": 0.0}}
    overlay_idx = {"client-d.example.com": {"fixed": True, "fix_date": "2026-05-01"}}
    probes = {"client-d.example.com": {"GPTBot": {"http": 200, "expected": 200, "ok": True}}}

    snap = assemble_snapshot("2026-05-16", roster, wpe_metrics, cf_configs,
                             cf_analytics, overlay_idx, probes)

    assert snap["schema_version"] == 1
    assert snap["date"] == "2026-05-16"
    by_key = {s["key"]: s for s in snap["sites"]}
    assert by_key["client-d.example.com"]["wpe"]["bandwidth_gb_30d"] == 113.8
    assert by_key["client-d.example.com"]["overlay"]["fixed"] is True
    assert by_key["client-d.example.com"]["probe"]["GPTBot"]["ok"] is True
    assert by_key["cfonly.com"]["wpe"] is None
    # coverage: client-d cf config ok, cfonly cf config errored
    assert snap["run"]["coverage"]["cf_config"] == "1/2"
    assert snap["run"]["coverage"]["wpe"] == "1/1"   # only 1 site has a wpe install
