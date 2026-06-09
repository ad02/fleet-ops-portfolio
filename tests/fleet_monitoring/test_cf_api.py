import asyncio
from fleet_monitoring.cf_api import parse_analytics_response, dns_proxy_state


def test_parse_analytics_response_sums_day_groups():
    raw = {"data": {"viewer": {"zones": [{"httpRequests1dGroups": [
        {"sum": {"requests": 100, "cachedRequests": 60, "threats": 5}, "dimensions": {"date": "2026-05-14"}},
        {"sum": {"requests": 200, "cachedRequests": 100, "threats": 15}, "dimensions": {"date": "2026-05-15"}},
    ]}]}}}
    a = parse_analytics_response(raw)
    assert a["requests_30d"] == 300
    assert a["threats"] == 20
    assert a["cache_hit_rate"] == 53.3   # 160/300


def test_parse_analytics_response_handles_empty():
    assert parse_analytics_response({})["requests_30d"] == 0


def test_dns_proxy_state_reads_apex_and_www():
    records = [
        {"name": "example.com", "type": "A", "proxied": False},
        {"name": "www.example.com", "type": "CNAME", "proxied": True},
    ]
    apex, www = dns_proxy_state(records, "example.com")
    assert apex is False and www is True
