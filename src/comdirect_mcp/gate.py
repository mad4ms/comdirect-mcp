"""
Read-only gate: every HTTP request to comdirect is checked against this allowlist before it is sent.

An approved comdirect session can do more than read (e.g. place orders), and the generated API client contains those
operations. The gate makes "read-only" a property of the transport instead of a convention.
"""

import re
from urllib.parse import unquote, urlsplit

import requests

from .exceptions import ReadOnlyViolationError

HOST = "api.comdirect.de"

# (connect, read) in seconds. Without a timeout a silent server would block the login lock, and all tools with it.
TIMEOUT = (10.0, 30.0)

_ID = r"[^/]+"

_AUTH = (
    ("POST", r"/oauth/token"),
    ("DELETE", r"/oauth/revoke"),
    ("GET", r"/api/session/clients/user/v1/sessions"),
    ("POST", rf"/api/session/clients/user/v1/sessions/{_ID}/validate"),
    ("PATCH", rf"/api/session/clients/user/v1/sessions/{_ID}"),
    # Whether a push was approved: linked in the challenge, not in the API documentation.
    ("GET", rf"/api/session/v1/authentications/{_ID}"),
)
_DATA = tuple(
    ("GET", path)
    for path in (
        r"/api/banking/clients/user/v2/accounts/balances",
        rf"/api/banking/v2/accounts/{_ID}/balances",
        rf"/api/banking/v1/accounts/{_ID}/transactions",
        r"/api/brokerage/clients/user/v3/depots",
        rf"/api/brokerage/v3/depots/{_ID}/positions",
        rf"/api/brokerage/v3/depots/{_ID}/positions/{_ID}",
        rf"/api/brokerage/v3/depots/{_ID}/transactions",
        rf"/api/brokerage/v1/instruments/{_ID}",
        rf"/api/brokerage/depots/{_ID}/v3/orders",
        r"/api/brokerage/v3/orders/dimensions",
        rf"/api/brokerage/v3/orders/{_ID}",
        r"/api/messages/clients/user/v2/documents",
        rf"/api/messages/v2/documents/{_ID}",
        rf"/api/messages/v2/documents/{_ID}/predocument",
        r"/api/reports/participants/user/v1/allbalances",
    )
)
_ALLOWED = tuple((method, re.compile(path)) for method, path in _AUTH + _DATA)


def is_allowed(method: str, url: str) -> bool:
    parts = urlsplit(url)
    traversal = any(unquote(segment) in (".", "..") for segment in parts.path.split("/"))
    return (
        (parts.scheme, parts.netloc) == ("https", HOST)
        and not traversal
        and any(method.upper() == m and path.fullmatch(parts.path) for m, path in _ALLOWED)
    )


def check_request(method: str, url: str) -> None:
    """Raises ReadOnlyViolationError unless the request is one of the login or read operations of this package."""
    if is_allowed(method, url):
        return
    # The path is left out: it can contain account ids.
    raise ReadOnlyViolationError(f"Blocked by the read-only gate: {method.upper()} request is not on the allowlist.")


class GatedSession(requests.Session):
    """A requests session for the login endpoints: gated, with a timeout, without following redirects."""

    def request(self, method, url, **kwargs):  # type: ignore[override]
        check_request(method, url)
        kwargs.setdefault("timeout", TIMEOUT)
        kwargs["allow_redirects"] = False
        return super().request(method, url, **kwargs)
