"""Opaque credential inventory, masking, and resolve helpers (TASK-114c-T1).

All public symbols are pure functions / constants — zero I/O, zero import of web.
Consumers load config themselves and pass dicts in.
"""

from __future__ import annotations

import copy
from typing import Any, Optional
from urllib.parse import urlsplit

# Single inventory for opaque secrets rendered to the browser.
SECRET_FIELDS: tuple[str, ...] = (
    "translate.ollama.api_key",
    "translate.gemini.api_key",
    "translate.openai.api_key",
    "translate.openai_official.api_key",
    "translate.claude.api_key",
    "metatube.token",
    "ai_services.image_similar.api_key",
    "ai_services.faces.api_key",
    "ai_services.tags.api_key",
)

# CD-114c-2: U+2022 BULLET × 4 (not ASCII *, not U+25CF).
_BULLET = "\u2022"
_MASK4 = _BULLET * 4


def mask_secret(value: str) -> str:
    """Project a secret for GET responses.

    - empty → empty (UI must distinguish unset vs set)
    - len ≤ 4 → full mask (no length leak)
    - else → mask + last 4 chars (user can recognise which key)
    """
    if not value:
        return ""
    if len(value) <= 4:
        return _MASK4
    return _MASK4 + value[-4:]


def is_masked_placeholder(value: str) -> bool:
    """Return True if *value* uses the masked bullet placeholder prefix."""
    return isinstance(value, str) and value.startswith(_MASK4)


def secret_origin(url: str) -> Optional[tuple[str, str, int]]:
    """Normalize an HTTP/HTTPS URL to ``(scheme, host, port)`` or ``None``."""
    raw = (url or "").strip()
    if not raw:
        return None
    parts = urlsplit(raw)
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        return None
    host = (parts.hostname or "").lower()
    if not host:
        return None
    try:
        port = parts.port
    except ValueError:
        return None
    if port is None:
        port = 443 if scheme == "https" else 80
    return (scheme, host, port)


def resolve_secret_for_url(
    incoming: str,
    stored: str,
    target_url: str,
    stored_url: str,
) -> str:
    """Resolve an opaque secret, refusing to replay *stored* to another origin."""
    if not incoming or is_masked_placeholder(incoming):
        target_origin = secret_origin(target_url)
        stored_origin = secret_origin(stored_url)
        if stored and target_origin is not None and target_origin == stored_origin:
            return stored
        return ""
    return incoming


def resolve_config_secret_for_url(
    incoming: str,
    stored: str,
    target_url: str,
    stored_url: str,
) -> str:
    """Resolve an opaque secret in config persistence (empty string clears)."""
    if not incoming:
        return ""
    if is_masked_placeholder(incoming) or (stored and incoming == mask_secret(stored)):
        target_origin = secret_origin(target_url)
        stored_origin = secret_origin(stored_url)
        if stored and target_origin is not None and target_origin == stored_origin:
            return stored
        return ""
    return incoming


def secret_effective_url(cfg: dict, dotted: str) -> str:
    """Return the effective service base URL associated with a secret field."""
    from core.ai_services.connections import provider_base_url

    if not isinstance(cfg, dict):
        return ""
    translate = cfg.get("translate") or {}
    ai_services = cfg.get("ai_services") or {}
    if dotted == "translate.ollama.api_key":
        return provider_base_url("ollama", translate.get("ollama") or {})
    if dotted == "translate.gemini.api_key":
        return provider_base_url("gemini", translate.get("gemini") or {})
    if dotted == "translate.openai.api_key":
        return provider_base_url("openai", translate.get("openai") or {})
    if dotted == "translate.openai_official.api_key":
        return provider_base_url("openai_official", translate.get("openai_official") or {})
    if dotted == "translate.claude.api_key":
        return provider_base_url("claude", translate.get("claude") or {})
    if dotted == "metatube.token":
        return str((cfg.get("metatube") or {}).get("url") or "").strip().rstrip("/")
    if dotted == "ai_services.image_similar.api_key":
        return str((ai_services.get("image_similar") or {}).get("url") or "").strip().rstrip("/")
    if dotted == "ai_services.faces.api_key":
        return str((ai_services.get("faces") or {}).get("url") or "").strip().rstrip("/")
    if dotted == "ai_services.tags.api_key":
        tags = ai_services.get("tags") or {}
        provider = str(tags.get("provider") or "").strip()
        raw_base = str(tags.get("base_url") or tags.get("url") or "")
        return provider_base_url(
            provider,
            {"url": raw_base, "base_url": raw_base},
        )
    return ""


def resolve_secret(incoming: str, stored: str) -> str:
    """Browser may re-submit mask_secret(stored) when the user did not edit.

    Three-state pure function (wiring to PUT/connect/test endpoints is T2):
    - sentinel (incoming == mask(stored)) → keep stored
    - new plaintext → adopt incoming
    - empty string → clear (mask of non-empty is never "")
    """
    return stored if incoming == mask_secret(stored) else incoming


def read_secret(cfg: dict, dotted: str) -> str:
    """Read a dotted-path secret from a config dict.

    Missing intermediate / terminal keys, or a non-str value → \"\".
    Answers only \"what is the value\" — no masking, no validation.
    """
    node: Any = cfg
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return ""
        node = node[part]
    if not isinstance(node, str):
        return ""
    return node


def render_config_secrets(cfg: dict) -> dict:
    """Deep-copy cfg and mask every path in SECRET_FIELDS.

    Does not mutate the input. Missing paths are skipped (no empty nests created).
    """
    out = copy.deepcopy(cfg)
    for dotted in SECRET_FIELDS:
        parts = dotted.split(".")
        node: Any = out
        for part in parts[:-1]:
            if not isinstance(node, dict) or part not in node:
                node = None
                break
            node = node[part]
        if not isinstance(node, dict):
            continue
        leaf = parts[-1]
        if leaf not in node:
            continue
        value = node[leaf]
        if isinstance(value, str):
            node[leaf] = mask_secret(value)
    return out
