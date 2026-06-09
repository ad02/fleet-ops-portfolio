from fleet_monitoring.models import Alert, SEVERITY_CRITICAL, SEVERITY_ORDER


def test_alert_fingerprint_is_stable_and_detail_sensitive():
    a1 = Alert(site_key="client-d.example.com", rule="bandwidth_spike",
               severity=SEVERITY_CRITICAL, summary="spike", detail={"gb": 113})
    a2 = Alert(site_key="client-d.example.com", rule="bandwidth_spike",
               severity=SEVERITY_CRITICAL, summary="spike", detail={"gb": 113})
    a3 = Alert(site_key="client-d.example.com", rule="bandwidth_spike",
               severity=SEVERITY_CRITICAL, summary="spike", detail={"gb": 999})
    assert a1.fingerprint() == a2.fingerprint()      # same inputs -> same fp
    assert a1.fingerprint() != a3.fingerprint()      # different detail -> different fp
    assert a1.state == "new"                          # default state
    assert SEVERITY_ORDER[SEVERITY_CRITICAL] == 0     # critical sorts first
