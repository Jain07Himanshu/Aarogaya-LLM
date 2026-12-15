"""Strict allowlist validation for trusted NVIDIA inference base URLs."""

from __future__ import annotations

from typing import Iterable
from urllib.parse import urlsplit

DEFAULT_TRUSTED_NVIDIA_BASE_URL = "https://integrate.api.nvidia.com/v1"
TRUSTED_NVIDIA_BASE_URLS: frozenset[str] = frozenset({DEFAULT_TRUSTED_NVIDIA_BASE_URL})


def validate_trusted_nvidia_base_url(
    raw_url: str,
    *,
    allowed_base_urls: Iterable[str] = TRUSTED_NVIDIA_BASE_URLS,
) -> str:
    """Validate and normalize an NVIDIA inference base URL against a strict HTTPS allowlist.

    Rejects:
    - blank strings or internal whitespace/control characters
    - non-HTTPS schemes (e.g. http://, file://, ftp://)
    - embedded credentials (username/password)
    - query strings or fragments
    - non-standard ports or hosts/paths outside the trusted allowlist
    """
    if not isinstance(raw_url, str):
        raise ValueError("base_url must be a string.")
    cleaned = raw_url.strip()
    if not cleaned or any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        raise ValueError("base_url must not be empty or contain whitespace/control characters.")

    parsed = urlsplit(cleaned)
    if parsed.scheme.lower() != "https":
        raise ValueError("Untrusted base_url: only HTTPS URLs are permitted.")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise ValueError("Untrusted base_url: embedded credentials are not permitted.")
    if parsed.query or parsed.fragment:
        raise ValueError("Untrusted base_url: query parameters and fragments are not permitted.")
    if not parsed.hostname:
        raise ValueError("Malformed base_url: missing hostname.")
    if parsed.port is not None and parsed.port != 443:
        raise ValueError("Untrusted base_url: non-443 ports are not permitted.")

    normalized_path = parsed.path.rstrip("/")
    normalized = f"https://{parsed.hostname.lower()}{normalized_path}"

    normalized_allowlist = {u.strip().rstrip("/").lower() for u in allowed_base_urls if u and u.strip()}
    if normalized not in normalized_allowlist:
        raise ValueError(
            "Untrusted base_url: endpoint is not in the configured trusted NVIDIA allowlist."
        )
    return normalized
