from __future__ import annotations

import httpx

from .. import settings, tlsconf
from ..schemas import Endpoint
from . import DeliveryError, DeliveryResult
from .auth import AuthError, outbound_headers, token_cache


_client = httpx.Client(timeout=settings.HTTP_TIMEOUT, follow_redirects=False)


def _client_for(ep: Endpoint) -> httpx.Client:
    """The shared client, or one with this endpoint's client certificate / private CA (item 47)."""
    if ep.tls is None or not ep.tls.used():
        return _client
    try:
        return tlsconf.client(ep.tls, timeout=settings.HTTP_TIMEOUT, follow_redirects=False)
    except tlsconf.TlsError as e:
        raise DeliveryError(str(e), retryable=False) from e


def send(ep: Endpoint, payload: str, content_type: str, extra_headers: dict) -> DeliveryResult:
    if not ep.url:
        raise DeliveryError("outbound.url is not configured", retryable=False)
    try:
        auth = outbound_headers(ep.auth)
    except AuthError as e:
        raise DeliveryError(str(e), retryable=e.status >= 500 and e.status != 500) from e
    body = payload.encode("utf-8")
    if content_type.endswith(";base64"):           # binary output (e.g. a mainframe file): send the bytes
        import base64
        body, content_type = base64.b64decode(payload), content_type[:-7]
    headers = {"Content-Type": content_type, **ep.headers, **extra_headers, **auth}
    try:
        r = _client_for(ep).request(ep.method.upper(), ep.url, content=body, headers=headers)
    except httpx.HTTPError as e:
        raise DeliveryError(f"HTTP call failed: {e}") from e
    result = DeliveryResult(r.status_code, r.text, r.headers.get("content-type"), dict(r.headers))
    if r.status_code == 401 and ep.auth.type == "oauth2_client_credentials":
        token_cache.clear()  # token may have been revoked; next attempt fetches a fresh one
    if not result.ok:
        raise DeliveryError(f"Target returned HTTP {r.status_code}", result,
                            retryable=r.status_code >= 500 or r.status_code in (401, 408, 429))
    return result


def poll(integ, state, emit) -> int:
    """http_poll inbound: GET a partner or SaaS API page by page; each page becomes one message.
    `items` says where the records are, `next` where the next page's URL is, `since_param` adds
    "changed since the last run" to the first request."""
    import json
    from datetime import datetime, timezone
    from urllib.parse import urlencode
    from ..transform.mapping import get
    ep = integ.inbound
    if not ep.url:
        raise DeliveryError("http_poll needs url", retryable=False)
    started = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    url = ep.url
    if ep.since_param and state.watermark:
        url += ("&" if "?" in url else "?") + urlencode({ep.since_param: state.watermark})
    n = pages = 0
    while url and pages < ep.max_pages:
        headers = {"Accept": "application/json", **ep.headers, **outbound_headers(ep.auth)}
        r = _client_for(ep).get(url, headers=headers)
        if r.status_code >= 400:
            raise DeliveryError(f"{url} returned HTTP {r.status_code}")
        page = r.json()
        pick = lambda path: page.get(path) if isinstance(page, dict) and path in page else get(page, path)  # noqa: E731  (@odata.nextLink)
        items = pick(ep.items) if ep.items else page
        count = len(items) if isinstance(items, list) else (1 if items else 0)
        if count:
            emit(json.dumps(page if not ep.items else {"items": items}, ensure_ascii=False), {"page": str(pages + 1)})
            n += count
        pages += 1
        nxt = pick(ep.next) if ep.next else None
        from urllib.parse import urlparse
        same = isinstance(nxt, str) and urlparse(nxt).netloc == urlparse(ep.url).netloc
        url = nxt if same and nxt.startswith(("http://", "https://")) else None   # never follow links to other hosts
    state.watermark = started
    return n
