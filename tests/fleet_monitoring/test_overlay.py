from fleet_monitoring.overlay import build_overlay_index


def test_build_overlay_index_keys_by_apex():
    tracker = {"sites": [
        {"install": "client-d", "apex": "client-d.example.com", "fix_date": "2026-05-01",
         "pre_fix_bandwidth_gb_30d": 167.6, "pre_fix_mb_per_visit": 37.6,
         "skip_country_challenge": False},
    ]}
    idx = build_overlay_index(tracker)
    assert "client-d.example.com" in idx
    assert idx["client-d.example.com"]["fixed"] is True
    assert idx["client-d.example.com"]["fix_date"] == "2026-05-01"
    assert idx["client-d.example.com"]["pre_fix_bandwidth_gb_30d"] == 167.6
