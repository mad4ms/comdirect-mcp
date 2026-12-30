"""Demo mode: every tool, resource and prompt works with synthetic data, without credentials, keychain or network."""

import base64
import inspect
import logging
import os
import socket
import sys
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import keyring
import pytest
import requests
import urllib3
from mcp.client import Client
from mcp.client.stdio import StdioServerParameters
from stdio_demo_server import ForbiddenKeyring

from comdirect_mcp import cli
from comdirect_mcp import server as mcp_server
from comdirect_mcp.client import ComdirectClient
from comdirect_mcp.demo import DEMO_CATEGORY_RULES, DEMO_ENV, DEPOT_ID, GIRO_ID, DemoComdirectClient
from comdirect_mcp.document_text import pdf_text
from comdirect_mcp.views import find_recurring, own_ibans, summarize


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def demo(monkeypatch):
    """Server state in demo mode; keychain, credentials, the real client and the network are forbidden."""
    for name in list(os.environ):
        if name.startswith("COMDIRECT_") and name != "COMDIRECT_MCP_CATEGORIES":
            monkeypatch.delenv(name)
    keyring.set_keyring(ForbiddenKeyring())  # the conftest fixture restores the previous keychain
    monkeypatch.setattr(mcp_server, "DEMO_MODE", True)
    monkeypatch.setattr(mcp_server, "_state", mcp_server._ServerState())
    forbidden = RuntimeError("Network forbidden in tests")
    with (
        patch.object(mcp_server, "ComdirectClient", side_effect=AssertionError("real client in demo mode")),
        patch.object(mcp_server, "load_credentials", side_effect=AssertionError("credentials in demo mode")),
        patch.object(urllib3.PoolManager, "request", side_effect=forbidden),
        patch.object(requests.Session, "request", side_effect=forbidden),
        patch.object(socket, "create_connection", side_effect=forbidden),
    ):
        yield


def _public_methods(cls):
    return {
        name
        for name, member in inspect.getmembers(cls)
        if not name.startswith("_") and (inspect.isfunction(member) or isinstance(member, property))
    }


def test_demo_client_has_the_interface_of_the_real_client():
    assert _public_methods(DemoComdirectClient) == _public_methods(ComdirectClient)
    for name in _public_methods(ComdirectClient):
        real, fake = getattr(ComdirectClient, name), getattr(DemoComdirectClient, name)
        if isinstance(real, property):
            assert isinstance(fake, property), name
            continue
        assert inspect.signature(fake) == inspect.signature(real), name


def _snapshot(client: DemoComdirectClient):
    client.login()
    accounts = client.list_accounts()
    return (
        accounts,
        [
            client.list_transactions(a.id or "", transaction_state=state)
            for a in accounts
            for state in (None, "NOTBOOKED")
        ],
        client.list_cards(),
        client.get_wealth_overview(),
        client.get_depot_positions(DEPOT_ID),
        client.list_depot_transactions(DEPOT_ID),
        client.list_orders(DEPOT_ID),
        client.list_documents(),
        client.download_document("demo-doc-1", "application/pdf"),
    )


def test_demo_data_is_deterministic():
    assert _snapshot(DemoComdirectClient()) == _snapshot(DemoComdirectClient())


@pytest.mark.parametrize(
    "today",
    [date(2026, 1, 1), date(2026, 2, 28), date(2026, 3, 31), date(2027, 2, 14), date(2028, 2, 29), date(2026, 12, 31)],
)
def test_demo_data_fits_any_day(today):
    client = DemoComdirectClient(today=today)
    client.login()
    accounts = client.list_accounts()
    start = today - timedelta(days=180)
    transactions = [
        tx for a in accounts for tx in client.iter_all_transactions(a.id or "", min_booking_date=start.isoformat())
    ]
    assert all(start <= (tx.booking_date or start) <= today for tx in transactions)
    last_month = (today.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    assert any(tx.booking_date and tx.booking_date.strftime("%Y-%m") == last_month for tx in transactions)

    own = own_ibans(accounts)
    recurring = {p.counterparty: p for p in find_recurring([], transactions, start, today, 50, own).payments}
    assert recurring["Netflix International B.V."].previous_amount is not None
    assert recurring["Spotify AB"].via == "PayPal"
    assert recurring["Disney Plus"].ended
    assert not recurring["Hausverwaltung Sonnenhof GmbH"].ended
    assert not any(name.startswith(("REWE", "EDEKA", "ARAL")) for name in recurring)
    assert HOLDER_NAME not in recurring  # transfers to the own Tagesgeld account are internal

    summary = summarize([], transactions, "category", 30, categories=DEMO_CATEGORY_RULES, exclude_internal=own)
    assert summary.uncategorized is None
    assert summary.internal_transfers is not None
    assert all(
        document.date_creation and document.date_creation <= today.isoformat() for document in client.list_documents()
    )
    assert all(tx.booking_date and tx.booking_date <= today for tx in client.list_depot_transactions(DEPOT_ID))


HOLDER_NAME = "Max Mustermann"


def test_demo_documents_are_extractable_pdfs():
    client = DemoComdirectClient()
    client.login()
    for document in client.list_documents():
        content = client.download_document(document.id or "", document.mime_type or "")
        if document.mime_type == "application/pdf":
            text = pdf_text(content, 0, 5, 5000)["text"]
            assert HOLDER_NAME in text or "Demo" in text, document.name
        else:
            assert b"Demo" in content
    assert "Kapitalerträge" in pdf_text(client.download_document("demo-doc-5", "application/pdf"), 0, 1, 5000)["text"]


def test_demo_client_requires_login_and_rejects_unknown_ids():
    from comdirect_mcp.exceptions import AuthenticationError, DataError

    client = DemoComdirectClient()
    with pytest.raises(AuthenticationError):
        client.list_accounts()
    client.login()
    with pytest.raises(DataError):
        list(client.iter_all_transactions("unknown"))
    with pytest.raises(DataError):
        client.get_instrument("XX0000000000")
    with pytest.raises(DataError):
        client.get_order("unknown")
    assert client.get_instrument("a0rpwh").isin == "IE00B4L5Y983"
    assert client.get_depot_position(DEPOT_ID, "demo-pos-1").wkn == "A0RPWH"
    assert client.get_account_balance(GIRO_ID).iban == "DE00200411110123456700"
    assert client.get_order_dimensions("865985", side="BUY", order_type="QUOTE").venues
    client.logout()
    assert not client.is_logged_in


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_every_tool_resource_and_prompt_in_demo_mode(demo, mode):
    called: set[str] = set()

    async with Client(mcp_server.mcp, mode=mode) as client:

        async def call(name, args=None):
            result = await client.call_tool(name, args or {})
            assert not result.is_error, (name, args, result.content)
            called.add(name)
            return result.structured_content

        assert (await client.call_tool("list_accounts", {})).is_error
        # No elicitation callback: the demo login must not ask.
        assert await call("login") == {"status": "logged_in"}

        accounts = (await call("list_accounts"))["accounts"]
        assert [a["type_name"] for a in accounts] == ["Girokonto (Demo)", "Tagesgeld PLUS-Konto (Demo)"]
        assert accounts[0]["iban"] == "DE**...6700"
        giro = accounts[0]["id"]

        transactions = await call("list_transactions", {"account_id": giro, "limit": 20})
        assert transactions["count"] == 20 and transactions["next_offset"] == 20
        await call("list_transactions", {"account_id": giro, "offset": 20, "verbose": True})
        pending = await call("list_transactions", {"account_id": giro, "transaction_state": "NOTBOOKED"})
        assert pending["transactions"][0]["pending"] is True
        incoming = await call("list_transactions", {"account_id": giro, "transaction_direction": "INCOMING"})
        assert all(tx["direction"] == "in" for tx in incoming["transactions"])
        everything = await call("list_transactions", {"account_id": giro, "limit": 2000})
        assert any(tx.get("internal") for tx in everything["transactions"])
        assert any(tx.get("via") == "PayPal" for tx in everything["transactions"])

        start = (date.today() - timedelta(days=90)).isoformat()
        for group_by in ("month", "counterparty", "type", "category"):
            summary = await call("summarize_transactions", {"min_booking_date": start, "group_by": group_by})
            assert summary["count"] > 0
            assert "internal_transfers" in summary
        assert "uncategorized" not in summary

        recurring = await call("find_recurring_payments")
        names = {p["counterparty"] for p in recurring["payments"]}
        assert {"Netflix International B.V.", "Spotify AB", "Disney Plus"} <= names

        assert "Spotify AB" in {
            tx["counterparty"]
            for tx in (await call("list_transactions", {"account_id": giro, "search": "spotify"}))["transactions"]
        }
        income = await call("list_investment_income")
        assert "dividend" in {total["kind"] for total in income["totals"]}

        cards = await call("list_cards")
        assert cards["cards"][0]["type_name"] == "Visa-Karte (Demo)"
        depot = (await call("list_depots"))["depots"][0]["id"]
        positions = await call("get_depot_positions", {"depot_id": depot, "verbose": True})
        assert len(positions["positions"]) == 6
        await call("get_depot_positions", {"depot_id": depot, "isin": "US0378331005"})
        await call("list_depot_transactions", {"depot_id": depot, "isin": "IE00B4L5Y983", "verbose": True})
        portfolio = await call("summarize_portfolio", {"depot_id": depot})
        assert portfolio["currencies"][0]["positions"][0]["isin"] == "IE00B4L5Y983"
        performance = await call("summarize_depot_performance", {"depot_id": depot})
        assert performance["return_unavailable"]  # the demo movements cover one year only
        wealth = await call("get_wealth_overview", {"verbose": True})
        assert wealth["products_complete"] is True
        instrument = await call(
            "get_instrument", {"identifier": "A0RPWH", "verbose": True, "include_order_dimensions": True}
        )
        assert instrument["fund"]["total_expense_ratio"] == "0.20"
        assert instrument["order_dimensions"]["count"] == 3
        orders = await call("list_orders", {"depot_id": depot})
        assert {o["status"] for o in orders["orders"]} == {"OPEN", "EXECUTED"}
        await call("list_orders", {"depot_id": depot, "status": "OPEN", "side": "BUY", "order_type": "LIMIT"})
        await call("get_order", {"order_id": orders["orders"][1]["id"], "verbose": True})

        documents = (await call("list_documents"))["documents"]
        assert all(d["name"].endswith("(Demo)") for d in documents)
        statement = next(d for d in documents if d["name"].startswith("Finanzreport"))
        assert statement["already_read"] is False
        skipped = await call("search_documents", {"query": HOLDER_NAME, "name_contains": "Finanzreport"})
        assert skipped["skipped_unread"] >= 1
        text = await call("read_document", {"document_id": statement["document_id"]})
        assert HOLDER_NAME in text["text"] and "notice" in text
        await call("read_document", {"document_id": statement["document_id"], "format": "cover"})
        html = next(d for d in documents if d["mime_type"] == "text/html")
        await call("read_document", {"document_id": html["document_id"]})
        file = await call("read_document", {"document_id": statement["document_id"], "format": "file"})
        contents = (await client.read_resource(file["resource_uri"])).contents
        assert base64.b64decode(contents[0].blob).startswith(b"%PDF")  # type: ignore[union-attr]
        assert (await call("list_documents"))["documents"][documents.index(statement)]["already_read"] is True

        categories = (await client.read_resource("comdirect://categories")).contents[0].text  # type: ignore[union-attr]
        assert "Demo mode" in categories and "Lebensmittel" in categories

        last_month = (date.today().replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
        review = await client.get_prompt("monthly_review", {"month": last_month})
        assert 'group_by="category"' in review.messages[0].content.text  # type: ignore[union-attr]
        await client.get_prompt("find_subscriptions", {})
        await client.get_prompt("tax_documents", {})

        assert await call("logout") == {"status": "logged_out"}
        assert (await client.call_tool("list_accounts", {})).is_error

        tools = {tool.name for tool in (await client.list_tools()).tools}
    # The demo login never waits, so there is nothing to confirm.
    assert called == tools - {"confirm_login"}


def test_demo_log_line(monkeypatch, caplog):
    monkeypatch.setattr(mcp_server, "DEMO_MODE", True)
    monkeypatch.setattr(mcp_server, "_configure_logging", lambda: None)
    caplog.set_level(logging.INFO, logger="comdirect_mcp")
    with patch.object(mcp_server.mcp, "run") as run:
        mcp_server.main()
    run.assert_called_once()
    assert "DEMO MODE – synthetic data, no connection to comdirect" in caplog.text


@pytest.mark.parametrize("argv", [["--demo"], ["serve", "--demo"], ["--demo", "serve"]])
def test_cli_demo_flag_sets_demo_mode(monkeypatch, argv):
    monkeypatch.setenv(DEMO_ENV, "")
    with patch.object(mcp_server, "main") as serve:
        cli.main(argv)
    serve.assert_called_once()
    assert os.environ[DEMO_ENV] == "1"


def test_cli_without_demo_flag_leaves_demo_mode_off(monkeypatch):
    monkeypatch.delenv(DEMO_ENV, raising=False)
    with patch.object(mcp_server, "main"):
        cli.main(["serve"])
    assert DEMO_ENV not in os.environ


def test_cli_demo_flag_is_rejected_for_configure():
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["--demo", "configure"])
    assert exit_info.value.code == 2


@pytest.mark.anyio
async def test_demo_server_through_stdio():
    command = StdioServerParameters(
        command=sys.executable, args=[str(Path(__file__).with_name("stdio_demo_server.py")), "--demo"]
    )
    async with Client(command) as client:
        assert "DEMO MODE" in (client.instructions or "")
        assert not (await client.call_tool("login", {})).is_error
        accounts = await client.call_tool("list_accounts", {})
        assert not accounts.is_error
        assert accounts.structured_content["accounts"][0]["type_name"] == "Girokonto (Demo)"  # type: ignore[index]
        result = await client.call_tool("read_document", {"document_id": "demo-doc-1"})
        assert not result.is_error and HOLDER_NAME in result.structured_content["text"]  # type: ignore[index]
