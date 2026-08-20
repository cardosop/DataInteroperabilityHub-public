"""
Core API-key rate-limit throttle (single identity — D2).

The auth api-keys endpoint is the single-identity API key surface, so it
carries its own core-owned throttle. Keyed on tenant_id so tenant A's
exhaustion never affects tenant B's quota (Phase 273 throttle contract:
``throttle_{name}_{tenant_id}``). Emits ``RateLimit-*`` response headers on
every request (not only on 429) per IETF draft-ietf-httpapi-ratelimit-headers,
via the project-wide ``RateLimitHeadersMiddleware``.

The paid BaaS portal keeps its own ``BaaSAPIKeyThrottle`` for the paid views;
the two buckets are independent by design.
"""

from __future__ import annotations

import contextlib

from django.conf import settings
from rest_framework.throttling import UserRateThrottle


class APIKeyThrottle(UserRateThrottle):
    """Per-tenant rate throttle for the auth API key management endpoints."""

    scope = "auth_api_key"

    def __init__(self):
        super().__init__()
        self.rate = getattr(settings, "AUTH_API_KEY_RATE_LIMIT", "60/min")

    def get_cache_key(self, request, view):
        if request.user and request.user.is_authenticated:
            tenant_id = getattr(request.user, "tenant_id", None)
            if tenant_id:
                return f"throttle_auth_api_key_{tenant_id}"
        return self.get_ident(request)

    def allow_request(self, request, view):
        """Check rate limit AND emit RateLimit-* META keys on every request.

        DRF's base ``allow_request`` only records history; we additionally
        populate ``request.META`` so that ``RateLimitHeadersMiddleware`` can
        inject standard ``RateLimit-Limit``, ``RateLimit-Remaining``, and
        ``RateLimit-Reset`` response headers on every response (per IETF
        draft-ietf-httpapi-ratelimit-headers), not only on 429s.
        """
        allowed = super().allow_request(request, view)
        try:
            rate_str = self.get_rate()
            num_req, period_sec = self.parse_rate(rate_str)
            history = self.history or []
            remaining = max(0, num_req - len(history))

            # Calculate reset time: when the oldest entry in the history
            # falls outside the window, the bucket refills.
            now = self.timer()
            if history:
                oldest = history[-1]
                elapsed = now - oldest
                reset_in = max(0, int(period_sec - elapsed))
            else:
                reset_in = int(period_sec)

            request.META["_ratelimit_limit"] = str(num_req)
            request.META["_ratelimit_remaining"] = str(remaining)
            request.META["_ratelimit_reset"] = str(reset_in)
        except Exception:
            pass
        return allowed

    def throttled(self, request, wait):
        """Emit rate-limit headers (already set in allow_request) and audit event on 429."""
        # Headers are already set by allow_request(); refresh with the exact
        # wait time returned by the parent for the 429 case.
        with contextlib.suppress(Exception):
            request.META["_ratelimit_reset"] = str(int(wait))
        try:
            from hub.apps.audit.event_types import SEARCH_RATE_LIMIT_EXCEEDED
            from hub.apps.audit.utils import create_audit_event

            create_audit_event(
                resource_type="API_KEY",
                action=SEARCH_RATE_LIMIT_EXCEEDED,
                actor_user=request.user if request.user.is_authenticated else None,
                tenant=(
                    getattr(request.user, "tenant", None) if request.user.is_authenticated else None
                ),
                resource_id=None,
                result="THROTTLED",
                details={
                    "remote_addr": request.META.get("REMOTE_ADDR", ""),
                    "wait_seconds": int(wait),
                },
                infer_tenant_from_actor=True,
            )
        except Exception:
            pass
        super().throttled(request, wait)
