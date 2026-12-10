from __future__ import annotations

import httpx

from .. import settings
from ..schemas import Endpoint
from . import DeliveryError, DeliveryResult
from .auth import AuthError, outbound_headers, token_cache

_client = httpx.Client(timeout=settings.HTTP_TIMEOUT, follow_redirects=False)


def send(ep: Endpoint, payload: str, content_type: str, extra_headers: dict) -> DeliveryResult:
    if not ep.url:
        raise DeliveryError("outbound.url is not configured", retryable=False)
    try:
        auth = outbound_headers(ep.auth)
    except AuthError as e:
        raise DeliveryError(str(e), retryable=e.status >= 500 and e.status != 500) from e
    headers = {"Content-Type": content_type, **ep.headers, **extra_headers, **auth}
    try:
        r = _client.request(ep.method.upper(), ep.url, content=payload.encode("utf-8"), headers=headers)
    except httpx.HTTPError as e:
        raise DeliveryError(f"HTTP call failed: {e}") from e
    result = DeliveryResult(r.status_code, r.text, r.headers.get("content-type"), dict(r.headers))
    if r.status_code == 401 and ep.auth.type == "oauth2_client_credentials":
        token_cache.clear()  # token may have been revoked; next attempt fetches a fresh one
    if not result.ok:
        raise DeliveryError(f"Target returned HTTP {r.status_code}", result,
                            retryable=r.status_code >= 500 or r.status_code in (401, 408, 429))
    return result
