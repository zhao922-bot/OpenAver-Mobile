"""Connection defaults and one-time migration for independent AI services."""
from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlsplit

DEFAULT_BASE_URLS = {
    "ollama": "http://localhost:11434",
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
    "claude": "https://api.anthropic.com",
    "openai_official": "https://api.openai.com/v1",
    "openai": "",
}

_BLOCKED_METADATA_HOSTS = frozenset({
    "metadata.google.internal",
    "metadata.goog",
    "instance-data",
    "metadata",
})


def _is_unsafe_ai_ip(addr) -> bool:
    addr = getattr(addr, "ipv4_mapped", None) or addr
    return (
        addr.is_link_local
        or addr.is_unspecified
        or addr.is_multicast
        or addr.is_reserved
    )


def validate_ai_base_url(url: str) -> str | None:
    """Validate an AI/translate endpoint URL while allowing local loopback/LAN servers."""
    raw = (url or "").strip()
    if not raw:
        return "invalid_url"
    try:
        parsed = urlsplit(raw)
        scheme = parsed.scheme.lower()
        host = parsed.hostname
        _ = parsed.port
    except (ValueError, AttributeError, TypeError):
        return "invalid_url"
    if scheme not in ("http", "https") or not host:
        return "invalid_url"
    if not host.isascii():
        return "invalid_url"
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        return "invalid_url"
    if "\\" in parsed.netloc:
        return "invalid_url"
    host_lower = host.rstrip(".").lower()
    if host_lower in _BLOCKED_METADATA_HOSTS:
        return "invalid_url"
    try:
        literal = ipaddress.ip_address(host_lower)
    except ValueError:
        literal = None
    if literal is not None:
        return "invalid_url" if _is_unsafe_ai_ip(literal) else None
    if host_lower in ("localhost",) or host_lower.endswith(".localhost"):
        return None
    try:
        infos = socket.getaddrinfo(host_lower, None)
    except (OSError, UnicodeError):
        return None
    for info in infos:
        text = str(info[4][0]).split("%", 1)[0]
        try:
            addr = ipaddress.ip_address(text)
        except ValueError:
            continue
        if _is_unsafe_ai_ip(addr):
            return "invalid_url"
    return None


def provider_base_url(provider: str, config: dict) -> str:
    key = "url" if provider == "ollama" else "base_url"
    return str(config.get(key) or DEFAULT_BASE_URLS.get(provider, "")).strip().rstrip("/")


def requires_api_key(provider: str, base_url: str) -> bool:
    return provider in ("gemini", "claude", "openai_official") and (
        not base_url.strip() or base_url.strip().rstrip("/") == DEFAULT_BASE_URLS[provider]
    )


def migrate_tags_connection(config: dict) -> bool:
    tags = config.setdefault("ai_services", {}).setdefault("tags", {})
    if tags.get("connection_version", 0) >= 1:
        return False
    provider = str(tags.get("provider") or "")
    source = (config.get("translate") or {}).get(provider) or {}
    # Explicit empty values are intentional; only legacy missing fields inherit.
    tags.setdefault("base_url", provider_base_url(provider, source))
    tags.setdefault("api_key", str(source.get("api_key") or ""))
    tags["connection_version"] = 1
    return True


async def fetch_provider_models(provider: str, base_url: str, api_key: str) -> list[str]:
    """Query only the supplied connection; never read another feature's config."""
    import httpx
    from core import anthropic_client, gemini_client
    from core.cloud_translate import build_error
    if validate_ai_base_url(base_url) is not None:
        raise ValueError("invalid_url")
    if provider == "claude":
        data = await anthropic_client.list_models(api_key, timeout=10, base_url=base_url)
        items = data.get("data") or []
        return sorted({str(item["id"]) for item in items if isinstance(item, dict) and item.get("id")})
    base = base_url.rstrip("/")
    if provider == "gemini":
        url = base + "/models"
        headers = gemini_client.build_headers(api_key)
    else:
        url = base + ("/api/tags" if provider == "ollama" else "/models")
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
        try:
            response = await client.get(url, headers=headers)
        except (httpx.LocalProtocolError, UnicodeEncodeError):
            raise build_error(provider, "auth_failed", None, "invalid_api_key_format",
                              "API key contains an invalid header character") from None
        response.raise_for_status()
    data = response.json()
    if data is None:
        return []
    field = "models" if provider in ("gemini", "ollama") else "data"
    key = "name" if field == "models" else "id"
    return sorted({str(item[key]).removeprefix("models/") for item in (data.get(field) or [])
                   if isinstance(item, dict) and item.get(key)})
