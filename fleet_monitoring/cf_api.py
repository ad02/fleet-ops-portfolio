"""Cloudflare fetch helpers — wraps skills/cloudflare/client.py.

Every fetch is failure-isolated: on any exception it returns an empty/partial
structure plus an "error" marker, so one bad zone never aborts a fleet run.
"""
from __future__ import annotations
from datetime import datetime, timedelta, timezone

from skills.cloudflare.client import CloudflareClient
from .digest import build_digest

_ANALYTICS_QUERY = """
{
  viewer {
    zones(filter: {zoneTag: "%s"}) {
      httpRequests1dGroups(filter: {date_geq: "%s", date_leq: "%s"}, limit: 31) {
        sum { requests cachedRequests threats }
        dimensions { date }
      }
    }
  }
}
"""


def parse_analytics_response(raw: dict) -> dict:
    """Reduce a GraphQL httpRequests1dGroups response to fleet metrics."""
    groups = (raw.get("data", {}).get("viewer", {}).get("zones") or [{}])[0] \
        .get("httpRequests1dGroups", []) or []
    requests = sum(g["sum"]["requests"] for g in groups)
    cached = sum(g["sum"]["cachedRequests"] for g in groups)
    threats = sum(g["sum"]["threats"] for g in groups)
    return {
        "requests_30d": requests,
        "threats": threats,
        "cache_hit_rate": round(cached / requests * 100, 1) if requests else 0.0,
    }


def dns_proxy_state(records: list[dict], apex: str) -> tuple[bool | None, bool | None]:
    """Return (apex_proxied, www_proxied). None if the record is absent."""
    apex_p, www_p = None, None
    for rec in records or []:
        name = rec.get("name", "")
        if name == apex and rec.get("type") in ("A", "AAAA", "CNAME"):
            apex_p = bool(rec.get("proxied"))
        elif name == f"www.{apex}" and rec.get("type") in ("A", "AAAA", "CNAME"):
            www_p = bool(rec.get("proxied"))
    return apex_p, www_p


async def fetch_zone_config(client: CloudflareClient, zone_id: str, apex: str) -> dict:
    """Fetch a zone's full config digest. Failure-isolated — returns {error: ...} on failure."""
    try:
        settings = await client.get_zone_settings(zone_id)
    except Exception as e:
        return {"error": f"settings: {e}"}
    try:
        bm = await client.get(f"/zones/{zone_id}/bot_management")
        bot = bm.get("result", {}) or {}
    except Exception:
        bot = {}
    try:
        waf = await client.get_ruleset(zone_id, "http_request_firewall_custom")
        waf_rules = (waf or {}).get("rules", []) or []
    except Exception:
        waf_rules = []
    try:
        cache = await client.get_ruleset(zone_id, "http_request_cache_settings")
        cache_rules = (cache or {}).get("rules", []) or []
    except Exception:
        cache_rules = []
    try:
        dns = await client.get(f"/zones/{zone_id}/dns_records?per_page=100")
        apex_p, www_p = dns_proxy_state(dns.get("result", []), apex)
    except Exception:
        apex_p, www_p = None, None
    return build_digest(settings, bot, waf_rules, cache_rules, apex_p, www_p)


async def fetch_zone_analytics(client: CloudflareClient, zone_id: str) -> dict:
    """Fetch 30-day zone analytics. Failure-isolated — returns zeros on failure."""
    end = datetime.now(timezone.utc).date() - timedelta(days=1)
    start = end - timedelta(days=29)
    try:
        raw = await client.graphql(_ANALYTICS_QUERY % (
            zone_id, start.isoformat(), end.isoformat()))
        return parse_analytics_response(raw)
    except Exception:
        return {"requests_30d": 0, "threats": 0, "cache_hit_rate": 0.0, "error": True}
