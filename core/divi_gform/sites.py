"""Read active Divi sites from a CSV snapshot."""
from __future__ import annotations

import csv
from pathlib import Path

from core.divi_gform.models import Site


def _normalize_domain(raw: str) -> str:
    """Lowercase, strip whitespace, strip scheme (http://, https://), strip trailing slash.

    Does NOT strip www., does NOT remove paths/ports/queries. Assumes input is
    already a bare domain as produced by the active-divi-sites CSV pipeline.
    """
    d = raw.strip().lower()
    for prefix in ("https://", "http://"):
        if d.startswith(prefix):
            d = d[len(prefix):]
    return d.rstrip("/").strip()


def read_active_divi_sites(csv_path: Path) -> list[Site]:
    """Read the active-divi-sites CSV and return Divi-enabled sites.

    Expected columns: "Domain" (required), "Divi" (optional, values "Yes"/"No").
    If the Divi column is absent, all rows are included.
    """
    sites: list[Site] = []
    with Path(csv_path).open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        has_divi = reader.fieldnames is not None and "Divi" in reader.fieldnames
        for row in reader:
            domain = _normalize_domain(row.get("Domain", ""))
            if not domain:
                continue
            if has_divi and row.get("Divi", "").strip().lower() != "yes":
                continue
            sites.append(Site(domain=domain))
    return sites
