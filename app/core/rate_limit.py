"""Per-client rate limits with slowapi and in-memory storage.

`memory://` is correct only because the service runs as ONE process; do not change the
storage backend without asking. slowapi decorators bind to a module-level `Limiter`, so the
limit values are callables that read the configuration installed by `create_app`.

The global limit is a `shared_limit` decorator (scope `global`) on every API route rather than
`SlowAPIMiddleware` default limits: slowapi 0.1.10's middleware cannot find route handlers
inside FastAPI's `_IncludedRouter` wrappers, so its default limits silently never apply.
"""

import ipaddress
import math
import time
from dataclasses import dataclass

from fastapi import Request
from fastapi.responses import JSONResponse
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from app.core.config import Settings
from app.core.errors import RateLimitedError, problem_response

STORAGE_URI = "memory://"
GLOBAL_SCOPE = "global"
FALLBACK_RETRY_AFTER_S = 60
# Set by the Caddy reverse proxy to the real client address (see backend/deploy/Caddyfile.*).
REAL_IP_HEADER = "X-Real-IP"


@dataclass(slots=True)
class _RateLimits:
    explain: str
    analyze: str
    feedback: str
    global_: str


def _per_minute(count: int) -> str:
    return f"{count}/minute"


_defaults = Settings.model_construct()
_limits = _RateLimits(
    explain=_per_minute(_defaults.rate_limit_explain_per_minute),
    analyze=_per_minute(_defaults.rate_limit_analyze_per_minute),
    feedback=_per_minute(_defaults.rate_limit_feedback_per_minute),
    global_=_per_minute(_defaults.rate_limit_global_per_minute),
)


def explain_limit() -> str:
    """Limit for POST /explanations."""
    return _limits.explain


def analyze_limit() -> str:
    """Limit for POST /analyze."""
    return _limits.analyze


def feedback_limit() -> str:
    """Limit for POST /explanations/{id}/feedback."""
    return _limits.feedback


def global_limit() -> str:
    """Limit shared by all API routes (health probes excluded)."""
    return _limits.global_


def _strip_port(address: str) -> str:
    """Drop a trailing `:port` from `ip`, `ip:port`, `[ipv6]:port` or `ipv6:port`.

    CloudFront's viewer address puts the port after an unbracketed IPv6 address, so for
    several colons the last `:digits` group is stripped only if what remains is a valid IP.
    """
    if address.startswith("["):
        host, _, _rest = address[1:].partition("]")
        return host
    host, separator, port = address.rpartition(":")
    if not separator or not port.isdigit():
        return address
    if ":" not in host:
        return host
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return address
    return host


def client_key(request: Request) -> str:
    """Rate-limit key: the `X-Real-IP` set by Caddy, else the socket peer address."""
    real_ip = request.headers.get(REAL_IP_HEADER, "").strip()
    if real_ip:
        return _strip_port(real_ip)
    return get_remote_address(request)


limiter = Limiter(key_func=client_key, storage_uri=STORAGE_URI)


def configure_rate_limits(settings: Settings) -> None:
    """Install limits from settings and clear all counters (called by `create_app`)."""
    _limits.explain = _per_minute(settings.rate_limit_explain_per_minute)
    _limits.analyze = _per_minute(settings.rate_limit_analyze_per_minute)
    _limits.feedback = _per_minute(settings.rate_limit_feedback_per_minute)
    _limits.global_ = _per_minute(settings.rate_limit_global_per_minute)
    limiter.reset()


def _retry_after_s(request: Request) -> int:
    view = getattr(request.state, "view_rate_limit", None)
    if not isinstance(view, tuple):
        return FALLBACK_RETRY_AFTER_S
    item, args = view
    reset_at, _remaining = limiter.limiter.get_window_stats(item, *args)
    return max(1, math.ceil(reset_at - time.time()))


async def handle_rate_limit_exceeded(request: Request, exc: Exception) -> JSONResponse:
    """Render slowapi's `RateLimitExceeded` as problem+json with `Retry-After`."""
    retry_after = _retry_after_s(request) if isinstance(exc, RateLimitExceeded) else 1
    error = RateLimitedError("Too many requests. Try again later.", retry_after_s=retry_after)
    return problem_response(
        status=error.status,
        type_slug=error.type_slug,
        title=error.title,
        detail=error.detail,
        extensions=error.extensions,
        headers=error.headers,
    )
