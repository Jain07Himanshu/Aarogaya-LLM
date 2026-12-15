"""Constant-time administrative token verification helpers."""

from __future__ import annotations

import hmac


def verify_admin_token(provided_token: str | None, expected_token: str | None) -> bool:
    """Compare caller-supplied admin token against configured secret in constant time.

    Fails closed if either token is missing, empty, or whitespace-only.
    """
    if not expected_token or not expected_token.strip():
        return False
    if not provided_token:
        return False
    return hmac.compare_digest(
        provided_token.encode("utf-8"),
        expected_token.encode("utf-8"),
    )
