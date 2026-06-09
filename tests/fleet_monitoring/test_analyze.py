from fleet_monitoring.analyze import build_histories, analyze_snapshot


def test_build_histories_groups_prior_entries_by_key_oldest_first():
    older = {"date": "2026-05-14", "sites": [{"key": "a.com", "wpe": {"bandwidth_gb_30d": 10}}]}
    newer = {"date": "2026-05-15", "sites": [{"key": "a.com", "wpe": {"bandwidth_gb_30d": 20}}]}
    hist = build_histories([older, newer])
    assert [h["wpe"]["bandwidth_gb_30d"] for h in hist["a.com"]] == [10, 20]


def test_analyze_snapshot_attaches_alerts_and_counts():
    history_snaps = [
        {"date": f"2026-05-{d:02d}", "sites": [{"key": "x.com",
         "wpe": {"bandwidth_gb_30d": 40}}]} for d in range(1, 9)
    ]
    current = {"date": "2026-05-09", "schema_version": 1, "sites": [
        {"key": "x.com", "join_state": "wpe-only",
         "wpe": {"bandwidth_gb_30d": 90}, "cf": None, "probe": None, "overlay": None},
    ]}
    enriched, alerts = analyze_snapshot(current, history_snaps,
                                        previous_alerts=[], mute_entries=[])
    assert enriched["sites"][0]["alerts_count"] >= 1
    assert any(a.rule == "bandwidth_spike" for a in alerts)
    assert all(a.state in ("new", "ongoing", "resolved", "muted") for a in alerts)
