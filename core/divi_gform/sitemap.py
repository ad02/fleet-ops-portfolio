"""Sitemap parsing and URL filtering. Pure functions."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

_CONTACT_RE = re.compile(
    r"(?:^|[/\-_])(contact|consultation|book|appointment|schedule)(?:[/\-_]|$|\?|#)",
    re.IGNORECASE,
)
_SITEMAP_NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"


def parse_sitemap_urls(xml: str) -> list[str]:
    """Extract all <loc> values from a sitemap XML string. Empty on parse failure."""
    if not xml.strip():
        return []
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return []
    locs = []
    for loc in root.iter(f"{_SITEMAP_NS}loc"):
        if loc.text:
            locs.append(loc.text.strip())
    # Also handle sitemaps without the default namespace
    if not locs:
        for loc in root.iter("loc"):
            if loc.text:
                locs.append(loc.text.strip())
    return locs


def filter_contact_urls(urls: list[str]) -> list[str]:
    """Keep URLs whose path matches contact/consultation/book/appointment/schedule."""
    return [u for u in urls if _CONTACT_RE.search(u)]


def select_urls_to_scan(
    homepage: str, sitemap_urls: list[str], cap: int = 10
) -> list[str]:
    """Return deduped list: homepage first, then contact-like URLs, capped at N."""
    homepage = homepage.rstrip("/") + "/"
    contact = filter_contact_urls(sitemap_urls)
    seen: set[str] = set()
    ordered: list[str] = []
    for u in [homepage, *contact]:
        if u not in seen:
            seen.add(u)
            ordered.append(u)
        if len(ordered) >= cap:
            break
    return ordered


def is_sitemap_index(xml: str) -> bool:
    """Return True if the XML's root element is <sitemapindex>."""
    if not xml.strip():
        return False
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return False
    # Root tag may or may not include the namespace prefix
    return root.tag.endswith("sitemapindex")
