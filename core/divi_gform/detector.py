"""HTML detection primitives for the Divi Gravity Forms scanner.

Pure functions — no I/O, no network. Input is an HTML string.

The scanner targets the desktop/mobile split-form pattern (Kelsey's bug):
a Divi page contains 2+ Gravity Forms where at least one lives in a
desktop-only section and at least one lives in a mobile-only section.
This breaks reCAPTCHA because the WP page emits 2 <form> tags but
reCAPTCHA binds to the first one only.
"""
from __future__ import annotations

import re

from bs4 import BeautifulSoup, Tag

from core.divi_gform.models import PageFinding

_DIVI_MARKERS = re.compile(
    r"et_pb_section|/wp-content/themes/Divi/|/wp-content/themes/divi-child/",
    re.IGNORECASE,
)

_FORM_ID_RE = re.compile(r"^gform_(\d+)$")
_DIVI_CONTAINERS = ("et_pb_section", "et_pb_row", "et_pb_column")

# Class-based visibility hints emitted by Divi's Disability toggle
_MOBILE_CLASS_HINTS = ("et-hide-on-desktop", "et_pb_section--mobile", "et_pb_row--mobile")
_DESKTOP_CLASS_HINTS = ("et-hide-on-mobile", "et_pb_section--desktop", "et_pb_row--desktop")

# Builder-name hints from team conventions ("desktop contact info / form",
# "!! mobile contact info/form" → become id="..." or class="..." attributes)
_MOBILE_LABEL_HINTS = ("mobile-contact", "mobile-form", "mobile_contact", "contact-mobile")
_DESKTOP_LABEL_HINTS = ("desktop-contact", "desktop-form", "desktop_contact", "contact-desktop")

# Inline @media display:none rules (Divi emits these instead of classes when
# the user toggles disability via the Visibility tab)
_HIDE_RULE_RE = re.compile(
    r"@media[^{]*\(\s*(?P<dir>min|max)-width\s*:\s*(?P<px>\d+)\s*px[^{]*\)\s*\{[^{}]*?"
    r"(?P<sel>[#.][\w-]+)[^{}]*?\{[^{}]*display\s*:\s*none",
    re.IGNORECASE | re.DOTALL,
)


def is_divi_site(html: str) -> bool:
    """Return True if the HTML contains any Divi theme marker."""
    return bool(_DIVI_MARKERS.search(html))


def _ancestor_attrs(tag: Tag) -> list[tuple[str, str]]:
    """Return (id, class-string) for each Divi-container ancestor, innermost first."""
    out: list[tuple[str, str]] = []
    for anc in tag.parents:
        if not isinstance(anc, Tag):
            continue
        cls = anc.get("class") or []
        if not any(c in _DIVI_CONTAINERS for c in cls):
            continue
        sid = (anc.get("id") or "").lower()
        out.append((sid, " ".join(cls).lower()))
    return out


def _hidden_selectors(html: str) -> tuple[set[str], set[str]]:
    """Parse inline <style> @media rules for selectors hidden on mobile/desktop.

    Returns (mobile_hidden, desktop_hidden) where each set contains selectors
    like '#contact-form-desktop' or '.et_pb_section_3'.

    A selector hidden behind `(max-width: <=980px)` rules is mobile-hidden
    (i.e., desktop-only). A selector hidden behind `(min-width: >=981px)`
    rules is desktop-hidden (i.e., mobile-only).
    """
    soup = BeautifulSoup(html, "lxml")
    mobile_hidden: set[str] = set()
    desktop_hidden: set[str] = set()
    for style in soup.find_all("style"):
        text = style.string or ""
        for m in _HIDE_RULE_RE.finditer(text):
            direction = m.group("dir").lower()
            try:
                px = int(m.group("px"))
            except ValueError:
                continue
            sel = m.group("sel").lower()
            # Divi's mobile breakpoint is ~980px
            if direction == "max" and px <= 980:
                # Hidden on small screens → desktop-only
                mobile_hidden.add(sel)
            elif direction == "min" and px >= 981:
                # Hidden on large screens → mobile-only
                desktop_hidden.add(sel)
    return mobile_hidden, desktop_hidden


def _form_visibility(form: Tag, mobile_hidden: set[str], desktop_hidden: set[str]) -> str:
    """Return 'desktop', 'mobile', or 'unknown' for a single form's ancestors.

    Walks up Divi container ancestors checking class hints, label hints in
    id/class attributes, and inline-@media-driven hidden-selector lookups.
    Innermost hint wins; falls back to 'unknown' if nothing matches.
    """
    for sid, cls in _ancestor_attrs(form):
        # Class-based explicit hints
        if any(h in cls for h in _MOBILE_CLASS_HINTS):
            return "mobile"
        if any(h in cls for h in _DESKTOP_CLASS_HINTS):
            return "desktop"
        # Label-based hints in id / class
        haystack = f"{sid} {cls}"
        if any(h in haystack for h in _MOBILE_LABEL_HINTS):
            return "mobile"
        if any(h in haystack for h in _DESKTOP_LABEL_HINTS):
            return "desktop"
        # Inline @media hide rules — match on id selector or any class selector
        sel_id = f"#{sid}" if sid else None
        sel_classes = [f".{c}" for c in cls.split() if c]
        candidates = [s for s in (sel_id, *sel_classes) if s]
        if any(s in desktop_hidden for s in candidates):
            return "mobile"  # hidden on desktop ⇒ mobile-only
        if any(s in mobile_hidden for s in candidates):
            return "desktop"  # hidden on mobile ⇒ desktop-only
    return "unknown"


def _form_id(form: Tag) -> str | None:
    fid = form.get("id") or ""
    return fid if _FORM_ID_RE.match(fid) else None


def _container_label(form: Tag) -> str:
    """Return a short label for the form's nearest et_pb_section ancestor.

    Sections carry the visibility hints (et-hide-on-*), so labeling at section
    granularity makes the report most useful for triage. Falls back to the
    nearest Divi container of any kind if no section ancestor is found.
    """
    nearest_any: Tag | None = None
    for anc in form.parents:
        if not isinstance(anc, Tag):
            continue
        cls = anc.get("class") or []
        if not any(c in _DIVI_CONTAINERS for c in cls):
            continue
        if nearest_any is None:
            nearest_any = anc
        if "et_pb_section" in cls:
            sid = anc.get("id") or ""
            return ("#" + sid + " " if sid else "") + "." + ".".join(cls)
    if nearest_any is not None:
        cls = nearest_any.get("class") or []
        sid = nearest_any.get("id") or ""
        return ("#" + sid + " " if sid else "") + "." + ".".join(cls)
    return ""


def find_duplicate_gforms(html: str) -> list[PageFinding]:
    """Return at most one PageFinding per page when the desktop/mobile split
    pattern is detected.

    Trigger: page contains 2+ <form id="gform_*"> AND at least one is in a
    desktop-only container AND at least one is in a mobile-only container.

    The form IDs do NOT need to match — the bug is structural (two forms
    rendered in the HTML on every page load), not ID-related.
    """
    soup = BeautifulSoup(html, "lxml")
    forms = [f for f in soup.find_all("form") if _form_id(f)]
    if len(forms) < 2:
        return []

    mobile_hidden, desktop_hidden = _hidden_selectors(html)

    classified: list[tuple[Tag, str, str]] = []
    for f in forms:
        kind = _form_visibility(f, mobile_hidden, desktop_hidden)
        classified.append((f, _form_id(f) or "", kind))

    desktop_forms = [(f, fid) for f, fid, k in classified if k == "desktop"]
    mobile_forms = [(f, fid) for f, fid, k in classified if k == "mobile"]
    if not (desktop_forms and mobile_forms):
        return []

    desktop_ids = sorted({fid for _, fid in desktop_forms})
    mobile_ids = sorted({fid for _, fid in mobile_forms})
    all_ids = sorted(set(desktop_ids) | set(mobile_ids))

    return [PageFinding(
        url="",  # filled in by scanner
        form_id=",".join(all_ids),
        occurrences=len(desktop_forms) + len(mobile_forms),
        desktop_container=_container_label(desktop_forms[0][0]),
        mobile_container=_container_label(mobile_forms[0][0]),
        notes=f"desktop_ids={','.join(desktop_ids)};mobile_ids={','.join(mobile_ids)}",
    )]
