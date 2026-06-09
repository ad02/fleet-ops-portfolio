"""Data models for the Divi Gravity Forms scanner."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

ScanStatus = Literal["affected", "clean", "not_divi", "no_sitemap", "fetch_failed"]


@dataclass
class Site:
    """A single site to scan."""
    domain: str
    account_name: str = ""


@dataclass
class PageFinding:
    """A single duplicate-form finding on one URL."""
    url: str
    form_id: str
    occurrences: int
    desktop_container: str
    mobile_container: str
    notes: str = ""


@dataclass
class SiteResult:
    """Aggregated scan outcome for one site."""
    domain: str
    status: ScanStatus
    findings: list[PageFinding] = field(default_factory=list)
    notes: str = ""
