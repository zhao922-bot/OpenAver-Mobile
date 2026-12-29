"""Small provenance tokens for credits. Never store source URLs or credentials."""

import re


def site_id(value):
    if not isinstance(value, str):
        return ""
    name = value.strip()
    if name.lower() in {"auto", "scraper", "unknown", "none", "mixed"}:
        return ""
    return name if re.fullmatch(r"[A-Za-z0-9_-]{1,40}", name) else ""


def credit_source(kind, site):
    label = site_id(site)
    return f"{kind}:{label}" if label else kind


def stored_source(value):
    if value == "nfo":
        return value
    kind, _, site = str(value or "").partition(":")
    return credit_source(kind, site) if kind in {"search", "scrape"} else "unknown"
