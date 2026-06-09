"""CSV report writer for scanner results."""
from __future__ import annotations

import csv
from pathlib import Path

from core.divi_gform.models import SiteResult

COLUMNS = [
    "domain",
    "url",
    "form_id",
    "occurrences",
    "desktop_container",
    "mobile_container",
    "scan_status",
    "notes",
]


def write_report(results: list[SiteResult], csv_path: Path) -> None:
    """Write one row per finding (affected sites) or one summary row per site."""
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with Path(csv_path).open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        for result in results:
            if result.status == "affected" and result.findings:
                for finding in result.findings:
                    writer.writerow({
                        "domain": result.domain,
                        "url": finding.url,
                        "form_id": finding.form_id,
                        "occurrences": finding.occurrences,
                        "desktop_container": finding.desktop_container,
                        "mobile_container": finding.mobile_container,
                        "scan_status": result.status,
                        "notes": finding.notes or result.notes,
                    })
            else:
                writer.writerow({
                    "domain": result.domain,
                    "url": "",
                    "form_id": "",
                    "occurrences": "",
                    "desktop_container": "",
                    "mobile_container": "",
                    "scan_status": result.status,
                    "notes": result.notes,
                })
