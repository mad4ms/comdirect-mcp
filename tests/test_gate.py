"""The read-only gate stops every request that is not a login or read operation, before it is sent."""

from unittest.mock import patch

import pytest
import requests
import urllib3

from comdirect_mcp.auth import Authenticator
from comdirect_mcp.client import ComdirectClient
from comdirect_mcp.exceptions import ChallengeStateUnknownError, ReadOnlyViolationError
from comdirect_mcp.gate import TIMEOUT, check_request

API = "https://api.comdirect.de/api"


@pytest.mark.parametrize(
    "method, url",
    [
        ("POST", "https://api.comdirect.de/oauth/token"),
        ("GET", f"{API}/banking/v1/accounts/A1/transactions?paging-first=20"),
        ("GET", f"{API}/session/v1/authentications/A1"),
        ("GET", f"{API}/brokerage/v3/orders/O1"),
        ("GET", f"{API}/brokerage/v1/instruments/%5EGDAXI"),
    ],
)
def test_reads_and_login_pass(method, url):
    check_request(method, url)


@pytest.mark.parametrize(
    "method, url",
    [
        ("POST", f"{API}/brokerage/v3/orders"),
        ("POST", f"{API}/brokerage/v3/orders/validation"),
        ("PATCH", f"{API}/brokerage/v3/orders/O1"),
        ("DELETE", f"{API}/brokerage/v3/orders/O1"),
        ("PATCH", f"{API}/session/v1/authentications/A1"),
        ("GET", f"{API}/unknown"),
        ("GET", f"{API}/banking/v2/accounts/../balances"),
        ("GET", f"{API}/banking/v2/accounts/%2e%2e/balances"),
        ("GET", "http://api.comdirect.de/api/brokerage/v3/orders/O1"),
        ("GET", "https://api.comdirect.de.example.org/api/brokerage/v3/orders/O1"),
        ("GET", "https://user@api.comdirect.de/api/brokerage/v3/orders/O1"),
    ],
)
def test_everything_else_is_blocked_without_exposing_the_url(method, url):
    with pytest.raises(ReadOnlyViolationError) as error:
        check_request(method, url)
    assert "O1" not in str(error.value)


def _client():
    client = ComdirectClient({"client_id": "c", "client_secret": "s", "username": "u", "password": "p"})
    client._set_session("sess", {"access_token": "tok"})
    return client


def test_generated_order_operations_never_reach_the_network():
    client = _client()
    with patch.object(urllib3.PoolManager, "request") as request:
        with pytest.raises(ReadOnlyViolationError):
            client._api_client.call_api("POST", f"{API}/brokerage/v3/orders", body={})
    request.assert_not_called()


def test_data_requests_have_a_timeout_and_do_not_follow_redirects():
    client = _client()
    response = urllib3.HTTPResponse(body=b"{}", status=200, headers={"Content-Type": "application/json"})
    with patch.object(urllib3.PoolManager, "request", return_value=response) as request:
        client.list_accounts()
    timeout = request.call_args.kwargs["timeout"]
    assert (timeout.connect_timeout, timeout._read) == TIMEOUT
    assert client._api_client.rest_client.pool_manager.connection_pool_kw["retries"].redirect == 0


def test_login_requests_have_a_timeout_and_do_not_follow_redirects():
    auth = Authenticator("user", "pwd", "cid", "secret")
    with patch.object(requests.Session, "request", side_effect=requests.Timeout) as request:
        with pytest.raises(Exception, match="Network error"):
            auth.start()
    assert request.call_args.kwargs["timeout"] == TIMEOUT
    assert request.call_args.kwargs["allow_redirects"] is False


def test_timeout_while_requesting_a_challenge_is_reported_as_unknown_state():
    auth = Authenticator("user", "pwd", "cid", "secret")
    with (
        patch.object(auth, "_primary_token", return_value="t"),
        patch.object(auth, "_create_session", return_value="s"),
        patch.object(requests.Session, "request", side_effect=requests.Timeout),
        pytest.raises(ChallengeStateUnknownError),
    ):
        auth.start()
