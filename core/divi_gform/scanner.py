"""Per-site scan orchestration: fetch -> detect Divi -> select URLs -> scan each."""
from __future__ import annotations

import asyncio
import random

from core.divi_gform.detector import find_duplicate_gforms, is_divi_site
from core.divi_gform.fetcher import Fetcher
from core.divi_gform.models import PageFinding, Site, SiteResult
from core.divi_gform.sitemap import is_sitemap_index, parse_sitemap_urls, select_urls_to_scan

MAX_URLS_PER_SITE = 10
PAGE_CONCURRENCY = 3
JITTER_SECONDS = 0.1
MAX_CHILD_SITEMAPS = 5  # cap fan-out to the first N child sitemaps


def _https(domain: str) -> str:
    return f"https://{domain}"


async def _fetch_sitemap_urls(fetcher: Fetcher, base: str) -> list[str]:
    """Fetch sitemap.xml or sitemap_index.xml; recurse one level if index.

    Returns a list of page URLs (not sitemap URLs). Empty if no sitemap found.

    Depth-1 recursion only: if a child sitemap is itself a <sitemapindex> (rare,
    non-standard), it is skipped to avoid unbounded recursion.
    """
    for path in ("/sitemap.xml", "/sitemap_index.xml"):
        result = await fetcher.get(f"{base}{path}")
        if not result.ok or not result.text.strip():
            continue
        if is_sitemap_index(result.text):
            child_sitemap_urls = parse_sitemap_urls(result.text)[:MAX_CHILD_SITEMAPS]
            all_page_urls: list[str] = []
            for child_url in child_sitemap_urls:
                child_result = await fetcher.get(child_url)
                if not (child_result.ok and child_result.text.strip()):
                    continue
                if is_sitemap_index(child_result.text):
                    continue  # skip depth-2+ indexes
                all_page_urls.extend(parse_sitemap_urls(child_result.text))
            if all_page_urls:
                return all_page_urls
            continue
        urls = parse_sitemap_urls(result.text)
        if urls:
            return urls
    return []


async def _scan_url(fetcher: Fetcher, url: str) -> list[PageFinding]:
    result = await fetcher.get(url)
    if not result.ok:
        return []
    findings = find_duplicate_gforms(result.text)
    for f in findings:
        f.url = url
    return findings


async def scan_site(site: Site, fetcher: Fetcher) -> SiteResult:
    """Scan one site and return a SiteResult with its status and any findings."""
    base = _https(site.domain)

    # Homepage fetch + Divi check
    homepage = await fetcher.get(f"{base}/")
    if not homepage.ok:
        return SiteResult(
            domain=site.domain,
            status="fetch_failed",
            notes=homepage.error,
        )
    if not is_divi_site(homepage.text):
        return SiteResult(domain=site.domain, status="not_divi")

    # Sitemap
    sitemap_urls = await _fetch_sitemap_urls(fetcher, base)
    sitemap_missing = not sitemap_urls

    urls = select_urls_to_scan(base, sitemap_urls, cap=MAX_URLS_PER_SITE)

    # Homepage findings from already-fetched HTML
    homepage_findings = find_duplicate_gforms(homepage.text)
    for f in homepage_findings:
        f.url = f"{base}/"
    all_findings: list[PageFinding] = list(homepage_findings)

    remaining = [u for u in urls if u != f"{base}/"]
    sem = asyncio.Semaphore(PAGE_CONCURRENCY)

    async def _bounded(u: str) -> list[PageFinding]:
        async with sem:
            await asyncio.sleep(random.uniform(0, JITTER_SECONDS))
            try:
                return await _scan_url(fetcher, u)
            except Exception:  # scanner must not crash on one bad page
                return []

    results = await asyncio.gather(*(_bounded(u) for u in remaining))
    for page_findings in results:
        all_findings.extend(page_findings)

    if all_findings:
        return SiteResult(domain=site.domain, status="affected", findings=all_findings)
    if sitemap_missing:
        return SiteResult(domain=site.domain, status="no_sitemap")
    return SiteResult(domain=site.domain, status="clean")
