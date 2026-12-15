"""Configurable, bounded sliding-window rate limiter with trusted-proxy-aware IP resolution."""

from __future__ import annotations

import ipaddress
import math
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from typing import Callable, Iterable, Protocol


@dataclass(frozen=True)
class RateLimitDecision:
    """Result of evaluating a single request against a rate-limit rule."""

    allowed: bool
    limit: int
    remaining: int
    reset_epoch: int
    retry_after_seconds: int

    def to_headers(self) -> dict[str, str]:
        """Return standard rate-limit headers for attachment to HTTP responses."""
        headers = {
            "X-RateLimit-Limit": str(self.limit),
            "X-RateLimit-Remaining": str(max(0, self.remaining)),
            "X-RateLimit-Reset": str(self.reset_epoch),
        }
        if not self.allowed:
            headers["Retry-After"] = str(max(1, self.retry_after_seconds))
        return headers


@dataclass(frozen=True)
class RateLimitRule:
    """Rate limit threshold and sliding window duration for a route scope."""

    scope: str
    limit: int
    window_seconds: int


class RateLimitStore(Protocol):
    """Pluggable storage interface for rate-limit counters."""

    def hit(self, key: str, *, limit: int, window_seconds: int, now: float) -> RateLimitDecision:
        ...


class BoundedMemoryRateLimitStore:
    """Thread-safe bounded in-memory sliding-window store with LRU eviction and TTL pruning.

    Trade-off: Suitable for single-process local development and Docker deployments without Redis.
    Limits are not shared across multiple Gunicorn/container workers and reset on process restart.
    """

    def __init__(self, *, max_entries: int = 10_000) -> None:
        if max_entries < 1:
            raise ValueError("max_entries must be >= 1")
        self.max_entries = max_entries
        self._lock = threading.RLock()
        self._buckets: OrderedDict[str, tuple[deque[float], int]] = OrderedDict()

    def __len__(self) -> int:
        with self._lock:
            return len(self._buckets)

    def _prune_expired_if_full(self, now: float) -> None:
        if len(self._buckets) < self.max_entries:
            return
        expired = [
            k
            for k, (dq, win) in self._buckets.items()
            if not dq or (now - dq[-1]) >= win
        ]
        for k in expired:
            self._buckets.pop(k, None)
        while len(self._buckets) >= self.max_entries:
            self._buckets.popitem(last=False)

    def hit(self, key: str, *, limit: int, window_seconds: int, now: float) -> RateLimitDecision:
        cutoff = now - window_seconds
        with self._lock:
            entry = self._buckets.get(key)
            if entry is None:
                self._prune_expired_if_full(now)
                dq: deque[float] = deque()
            else:
                dq, _ = entry
                self._buckets.move_to_end(key)

            while dq and dq[0] <= cutoff:
                dq.popleft()

            if len(dq) >= limit:
                oldest = dq[0] if dq else now
                reset_at = oldest + window_seconds
                retry_after = max(1, math.ceil(reset_at - now))
                self._buckets[key] = (dq, window_seconds)
                return RateLimitDecision(
                    allowed=False,
                    limit=limit,
                    remaining=0,
                    reset_epoch=int(math.ceil(reset_at)),
                    retry_after_seconds=retry_after,
                )

            dq.append(now)
            self._buckets[key] = (dq, window_seconds)
            oldest = dq[0]
            reset_at = oldest + window_seconds
            return RateLimitDecision(
                allowed=True,
                limit=limit,
                remaining=max(0, limit - len(dq)),
                reset_epoch=int(math.ceil(reset_at)),
                retry_after_seconds=0,
            )


def create_rate_limit_store(storage_strategy: str, *, max_entries: int = 10_000) -> RateLimitStore:
    """Instantiate the configured rate-limit storage strategy."""
    normalized = (storage_strategy or "memory").strip().lower()
    if normalized in ("memory", "memory://"):
        return BoundedMemoryRateLimitStore(max_entries=max_entries)
    raise ValueError(
        f"Unsupported RATE_LIMIT_STORAGE='{storage_strategy}'. "
        "Only 'memory' is bundled without external Redis dependencies."
    )


def _parse_ip(raw: str | None) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    if not raw:
        return None
    candidate = raw.strip()
    if not candidate or len(candidate) > 64:
        return None
    # Reject bracketed host:port or malformed tokens cleanly
    try:
        return ipaddress.ip_address(candidate)
    except ValueError:
        return None


def _parse_trusted_networks(
    trusted_proxies: Iterable[str],
) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for item in trusted_proxies:
        cleaned = item.strip()
        if not cleaned:
            continue
        networks.append(ipaddress.ip_network(cleaned, strict=False))
    return networks


def _is_trusted(
    ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address,
    trusted_networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network],
) -> bool:
    return any(ip_obj in net for net in trusted_networks)


def resolve_client_ip(
    remote_addr: str | None,
    *,
    x_forwarded_for: str | None = None,
    x_real_ip: str | None = None,
    trusted_proxies: Iterable[str] = (),
) -> str:
    """Resolve client IP safely without trusting spoofed headers from untrusted peers.

    - When `trusted_proxies` is empty or the direct peer (`remote_addr`) is not in a
      configured trusted proxy CIDR, forwarded headers are ignored completely.
    - When `remote_addr` IS a trusted proxy, `X-Forwarded-For` is parsed right-to-left
      and validated with `ipaddress.ip_address`; any malformed IP causes safe fallback
      to `remote_addr` so malformed headers cannot bypass rate limits or flood keys.
    """
    peer_ip = _parse_ip(remote_addr)
    if peer_ip is None:
        return "unknown-peer"

    networks = _parse_trusted_networks(trusted_proxies)
    if not networks or not _is_trusted(peer_ip, networks):
        return str(peer_ip)

    if x_forwarded_for is not None and x_forwarded_for.strip():
        parts = [p.strip() for p in x_forwarded_for.split(",")]
        parsed_hops: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
        for part in parts:
            hop_ip = _parse_ip(part)
            if hop_ip is None:
                return str(peer_ip)
            parsed_hops.append(hop_ip)

        for hop_ip in reversed(parsed_hops):
            if not _is_trusted(hop_ip, networks):
                return str(hop_ip)
        return str(parsed_hops[0])

    if x_real_ip is not None and x_real_ip.strip():
        real_ip = _parse_ip(x_real_ip)
        if real_ip is not None:
            return str(real_ip)

    return str(peer_ip)


class EndpointRateLimiter:
    """Evaluates endpoint rate limits per client IP and rule scope."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        store: RateLimitStore | None = None,
        trusted_proxies: Iterable[str] = (),
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.enabled = enabled
        self.store: RateLimitStore = (
            store if store is not None else BoundedMemoryRateLimitStore()
        )
        self.trusted_proxies = tuple(trusted_proxies)
        # Validate CIDR syntax early
        _parse_trusted_networks(self.trusted_proxies)
        self._clock = clock

    def check(
        self,
        *,
        rule: RateLimitRule,
        remote_addr: str | None,
        x_forwarded_for: str | None = None,
        x_real_ip: str | None = None,
    ) -> RateLimitDecision | None:
        """Consume one request token for (scope, client_ip) or return None if disabled."""
        if not self.enabled:
            return None
        client_ip = resolve_client_ip(
            remote_addr,
            x_forwarded_for=x_forwarded_for,
            x_real_ip=x_real_ip,
            trusted_proxies=self.trusted_proxies,
        )
        key = f"{rule.scope}:{client_ip}"
        return self.store.hit(
            key,
            limit=rule.limit,
            window_seconds=rule.window_seconds,
            now=self._clock(),
        )
