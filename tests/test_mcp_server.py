import base64
import dataclasses
import json
import logging
from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
from mcp.client import Client
from mcp.shared.exceptions import MCPError
from mcp.types import ElicitResult

from comdirect_mcp import server as mcp_server
from comdirect_mcp.auth import TanChallenge
from comdirect_mcp.domain.models import Account, AccountHolder, Transaction
from comdirect_mcp.exceptions import AuthenticationError, CredentialsRejectedError
from comdirect_mcp.login_guard import MAX_FAILED_CONFIRMATIONS, MAX_UNCONFIRMED_CHALLENGES

CREDENTIALS = {
    "COMDIRECT_CLIENT_ID": "cid",
    "COMDIRECT_CLIENT_SECRET": "csec",
    "COMDIRECT_USERNAME": "user",
    "COMDIRECT_PASSWORD": "pwd",
}

PUSH_CHALLENGE = TanChallenge(id="ch_1", typ="P_TAN_PUSH", session_id="sess_1", primary_token="tok")


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def comdirect(monkeypatch):
    """A fresh server state with a mocked ComdirectClient."""
    for key, value in CREDENTIALS.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(mcp_server, "_state", mcp_server._ServerState())
    # Test callbacks answer at once; treat their answers as coming from a person unless a test says otherwise.
    monkeypatch.setattr(mcp_server, "INSTANT_ANSWER_SECONDS", 0)
    with patch.object(mcp_server, "ComdirectClient") as client_cls:
        client = client_cls.return_value
        client.is_logged_in = False
        client.start_login.return_value = PUSH_CHALLENGE

        def complete_login(challenge, tan=""):
            client.is_logged_in = True

        client.complete_login.side_effect = complete_login
        client.logout.side_effect = lambda: setattr(client, "is_logged_in", False)
        yield client


def approve(approved=True):
    async def callback(context, params):
        return ElicitResult(action="accept", content={"approved": approved})

    return callback


async def decline(context, params):
    return ElicitResult(action="decline")


async def cancel(context, params):
    return ElicitResult(action="cancel")


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_login_with_push_tan_elicitation(comdirect, mode):
    async with Client(mcp_server.mcp, mode=mode, elicitation_callback=approve()) as client:
        result = await client.call_tool("login", {})

    assert not result.is_error, result.content
    assert result.structured_content == {"status": "logged_in"}
    # The push TAN is triggered once, even if the call is retried for input_required.
    comdirect.start_login.assert_called_once_with(tan_type="P_TAN_PUSH")
    comdirect.complete_login.assert_called_once_with(PUSH_CHALLENGE)


@pytest.mark.anyio
async def test_login_declined(comdirect):
    async with Client(mcp_server.mcp, elicitation_callback=decline) as client:
        result = await client.call_tool("login", {})

    assert result.is_error
    assert "declined" in result.content[0].text
    comdirect.complete_login.assert_not_called()
    assert mcp_server._state._pending is None


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_login_logs_client_and_answer(comdirect, mode, caplog):
    caplog.set_level(logging.INFO, logger="comdirect_mcp")
    async with Client(mcp_server.mcp, mode=mode, elicitation_callback=decline) as client:
        await client.call_tool("login", {})

    log = caplog.text
    assert "login round: protocol=" in log
    assert "login: started challenge typ=P_TAN_PUSH" in log
    assert "login outcome: {'action': 'decline'}" in log
    if mode == "auto":
        assert "'action': 'decline'" in log.split("login answer", 1)[1]


@pytest.mark.anyio
async def test_login_cancelled_reports_cancel_and_warns_against_retry(comdirect):
    async with Client(mcp_server.mcp, elicitation_callback=cancel) as client:
        result = await client.call_tool("login", {})

    assert result.is_error
    message = result.content[0].text
    assert "cancelled" in message
    assert "do not retry automatically" in message
    comdirect.complete_login.assert_not_called()


@pytest.mark.anyio
async def test_login_not_approved_in_form(comdirect):
    async with Client(mcp_server.mcp, elicitation_callback=approve(False)) as client:
        result = await client.call_tool("login", {})

    assert result.is_error
    assert "Freigegeben" in result.content[0].text
    comdirect.complete_login.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_login_without_dialog_is_completed_by_confirm_login(comdirect, mode):
    async with Client(mcp_server.mcp, mode=mode) as client:
        waiting = await client.call_tool("login", {})
        assert waiting.structured_content["status"] == "waiting_for_approval"
        assert "confirm_login" in waiting.structured_content["next"]
        comdirect.complete_login.assert_not_called()
        # A repeated call must not send a second push.
        assert (await client.call_tool("login", {})).structured_content["status"] == "waiting_for_approval"
        comdirect.start_login.assert_called_once_with(tan_type="P_TAN_PUSH")
        done = await client.call_tool("confirm_login", {})
        again = await client.call_tool("confirm_login", {})

    assert done.structured_content == {"status": "logged_in"}
    comdirect.complete_login.assert_called_once_with(PUSH_CHALLENGE)
    assert again.is_error


@pytest.mark.anyio
async def test_expired_login_cannot_be_confirmed(comdirect, monkeypatch):
    async with Client(mcp_server.mcp) as client:
        await client.call_tool("login", {})
        monkeypatch.setattr(mcp_server, "PENDING_LOGIN_TTL", 0)
        result = await client.call_tool("confirm_login", {})
    assert result.is_error and "expired" in result.content[0].text
    comdirect.complete_login.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_login_skip_elicitation_uses_confirm_login(comdirect, monkeypatch, mode):
    monkeypatch.setattr(mcp_server, "SKIP_ELICITATION", True)
    async with Client(mcp_server.mcp, mode=mode, elicitation_callback=decline) as client:
        waiting = await client.call_tool("login", {})
        result = await client.call_tool("confirm_login", {})

    assert waiting.structured_content["status"] == "waiting_for_approval"
    assert not result.is_error, result.content
    comdirect.complete_login.assert_called_once_with(PUSH_CHALLENGE)


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["auto", "legacy"])
@pytest.mark.parametrize("answer", [decline, cancel])
async def test_instant_decline_by_the_client_falls_back_to_confirm_login(comdirect, monkeypatch, mode, answer):
    # Claude Code 2.1.296 declares form elicitation but declines within milliseconds, without showing the dialog.
    monkeypatch.setattr(mcp_server, "INSTANT_ANSWER_SECONDS", 5)
    async with Client(mcp_server.mcp, mode=mode, elicitation_callback=answer) as client:
        waiting = await client.call_tool("login", {})
        result = await client.call_tool("confirm_login", {})

    assert waiting.structured_content["status"] == "waiting_for_approval"
    assert not result.is_error, result.content
    comdirect.start_login.assert_called_once_with(tan_type="P_TAN_PUSH")
    comdirect.complete_login.assert_called_once_with(PUSH_CHALLENGE)


@pytest.mark.anyio
async def test_instant_form_without_approval_is_still_respected(comdirect, monkeypatch):
    monkeypatch.setattr(mcp_server, "INSTANT_ANSWER_SECONDS", 5)
    async with Client(mcp_server.mcp, elicitation_callback=approve(False)) as client:
        result = await client.call_tool("login", {})

    assert result.is_error
    comdirect.complete_login.assert_not_called()


@pytest.fixture
def push_status(comdirect, monkeypatch):
    """comdirect reports the approval; the test sets the answers, the last one repeats."""
    challenge = dataclasses.replace(PUSH_CHALLENGE, status_url="https://api.comdirect.de/api/status")
    comdirect.start_login.return_value = challenge
    monkeypatch.setattr(mcp_server, "PUSH_POLL_SECONDS", 0)
    monkeypatch.setattr(mcp_server, "PUSH_WAIT_SECONDS", 0.2)
    monkeypatch.setattr(mcp_server, "CONFIRM_WAIT_SECONDS", 0)
    answers = []
    comdirect.push_status.side_effect = lambda _: answers.pop(0) if len(answers) > 1 else answers[0]
    return answers


async def no_dialog(context, params):
    raise AssertionError("no dialog expected")


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["auto", "legacy"])
@pytest.mark.parametrize("callback", [None, no_dialog])
async def test_login_completes_itself_after_the_approval(comdirect, push_status, mode, callback):
    push_status[:] = ["PENDING", "PENDING", "AUTHENTICATED"]
    async with Client(mcp_server.mcp, mode=mode, elicitation_callback=callback) as client:
        result = await client.call_tool("login", {})

    assert result.structured_content == {"status": "logged_in"}
    comdirect.start_login.assert_called_once()
    comdirect.complete_login.assert_called_once()


@pytest.mark.anyio
async def test_confirm_login_before_the_approval_confirms_nothing(comdirect, push_status, login_state_file):
    push_status[:] = ["PENDING"]
    async with Client(mcp_server.mcp) as client:
        assert (await client.call_tool("login", {})).structured_content["status"] == "waiting_for_approval"
        early = await client.call_tool("confirm_login", {})
        assert early.structured_content["status"] == "waiting_for_approval"
        comdirect.complete_login.assert_not_called()
        assert json.loads(login_state_file.read_text())["failed_confirmations"] == 0
        push_status[:] = ["AUTHENTICATED"]
        done = await client.call_tool("confirm_login", {})

    assert done.structured_content == {"status": "logged_in"}
    comdirect.start_login.assert_called_once()


@pytest.mark.anyio
@pytest.mark.parametrize("answer", [None, "SOMETHING_ELSE"])
async def test_without_a_usable_status_the_user_is_asked(comdirect, push_status, answer):
    push_status[:] = [answer]
    async with Client(mcp_server.mcp) as client:
        assert (await client.call_tool("login", {})).structured_content["status"] == "waiting_for_approval"
        assert comdirect.push_status.call_count == mcp_server.MAX_STATUS_FAILURES
        done = await client.call_tool("confirm_login", {})

    assert done.structured_content == {"status": "logged_in"}
    assert comdirect.push_status.call_count == mcp_server.MAX_STATUS_FAILURES


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_without_a_usable_status_the_dialog_is_shown(comdirect, push_status, mode):
    push_status[:] = [None]
    async with Client(mcp_server.mcp, mode=mode, elicitation_callback=approve()) as client:
        result = await client.call_tool("login", {})

    assert result.structured_content == {"status": "logged_in"}
    assert comdirect.push_status.call_count == mcp_server.MAX_STATUS_FAILURES


@pytest.mark.anyio
async def test_login_rejects_non_push_tan(comdirect):
    comdirect.start_login.return_value = TanChallenge(id="ch_2", typ="M_TAN", session_id="sess_1")
    async with Client(mcp_server.mcp, elicitation_callback=approve()) as client:
        result = await client.call_tool("login", {})

    assert result.is_error
    assert "photoTAN push" in result.content[0].text


@pytest.mark.anyio
async def test_tools_require_login(comdirect):
    async with Client(mcp_server.mcp) as client:
        result = await client.call_tool("list_accounts", {})

    assert result.is_error
    assert "login" in result.content[0].text
    comdirect.list_accounts.assert_not_called()


@pytest.mark.anyio
async def test_list_accounts_structured(comdirect):
    comdirect.is_logged_in = True
    mcp_server._state._client = comdirect
    comdirect.list_accounts.return_value = [
        Account(id="acc_1", currency="EUR", balance=Decimal("100.50"), available=None)
    ]

    async with Client(mcp_server.mcp) as client:
        result = await client.call_tool("list_accounts", {})

    assert not result.is_error, result.content
    assert result.structured_content["accounts"][0]["id"] == "acc_1"
    assert result.structured_content["accounts"][0]["balance"] == "100.50"


@pytest.mark.anyio
async def test_auth_error_is_tool_error_with_login_hint(comdirect):
    comdirect.is_logged_in = True
    mcp_server._state._client = comdirect
    comdirect.list_depots.side_effect = AuthenticationError("Session expired and token refresh failed.")

    async with Client(mcp_server.mcp) as client:
        result = await client.call_tool("list_depots", {})

    assert result.is_error
    assert "`login`" in result.content[0].text


def _tx(i, amount="-1.00", counterparty="Shop", month=1, tx_type="DIRECT_DEBIT"):
    holder = AccountHolder(holder_name=counterparty, iban="DE89370400440532013000", bic=None)
    return Transaction(
        account_id="acc_1",
        booking_date=date(2026, month, i),
        amount=Decimal(amount),
        currency="EUR",
        purpose=f"tx {i}",
        type=tx_type,
        creditor=holder,
        counterparty=holder,
        direction="out" if Decimal(amount) < 0 else "in",
        direct_debit_mandate_id="M-1",
        new_transaction=False,
    )


@pytest.mark.anyio
@pytest.mark.parametrize("available, limit, truncated", [(3, 3, False), (4, 3, True), (2, 3, False)])
async def test_list_transactions_limit_and_masking(comdirect, available, limit, truncated):
    comdirect.is_logged_in = True
    mcp_server._state._client = comdirect
    comdirect.iter_all_transactions.side_effect = lambda **kwargs: iter([_tx(i) for i in range(1, available + 1)])

    async with Client(mcp_server.mcp) as client:
        result = await client.call_tool(
            "list_transactions",
            {"account_id": "acc_1", "min_booking_date": "2026-01-01", "limit": limit},
        )

    assert not result.is_error, result.content
    data = result.structured_content
    assert data["count"] == min(available, limit)
    assert data["truncated"] is truncated
    first = data["transactions"][0]
    # compact view: counterparty instead of the raw roles, no null fields, no references
    assert first == {
        "booking_date": "2026-01-01",
        "amount": "-1.00",
        "currency": "EUR",
        "direction": "out",
        "counterparty": "Shop",
        "purpose": "tx 1",
        "type": "DIRECT_DEBIT",
    }
    assert comdirect.iter_all_transactions.call_args.kwargs["min_booking_date"] == "2026-01-01"


@pytest.mark.anyio
async def test_list_transactions_verbose_adds_references_and_masked_iban(comdirect):
    comdirect.is_logged_in = True
    mcp_server._state._client = comdirect
    comdirect.iter_all_transactions.side_effect = lambda **kwargs: iter([_tx(1)])

    async with Client(mcp_server.mcp) as client:
        result = await client.call_tool("list_transactions", {"account_id": "acc_1", "verbose": True})

    tx = result.structured_content["transactions"][0]
    assert tx["counterparty_iban"] == "DE**...3000"
    assert tx["direct_debit_mandate_id"] == "M-1"
    assert tx["new_transaction"] is False


@pytest.mark.anyio
async def test_summarize_transactions_per_month(comdirect):
    comdirect.is_logged_in = True
    mcp_server._state._client = comdirect
    txs = [_tx(1, "2000.00", "Employer"), _tx(2, "-500.00"), _tx(1, "-100.00", month=2)]
    comdirect.iter_all_transactions.side_effect = lambda **kwargs: iter(txs)

    async with Client(mcp_server.mcp) as client:
        result = await client.call_tool(
            "summarize_transactions", {"account_id": "acc_1", "min_booking_date": "2026-01-01"}
        )

    assert not result.is_error, result.content
    data = result.structured_content
    assert (data["income"], data["expenses"], data["net"], data["count"]) == ("2000.00", "-600.00", "1400.00", 3)
    assert [(g["key"], g["net"]) for g in data["groups"]] == [("2026-01", "1500.00"), ("2026-02", "-100.00")]
    assert comdirect.iter_all_transactions.call_args.kwargs["transaction_state"] == "BOOKED"


@pytest.mark.anyio
async def test_list_cards(comdirect):
    from comdirect_mcp.domain.models import Card

    comdirect.is_logged_in = True
    mcp_server._state._client = comdirect
    comdirect.list_cards.return_value = [
        Card("c1", "VISA_PREPAID", "Visa-Karte", "1234", "ACTIVE", Decimal("50.00"), None, None, "EUR")
    ]

    async with Client(mcp_server.mcp) as client:
        result = await client.call_tool("list_cards", {})

    assert result.structured_content == {
        "cards": [
            {
                "type": "VISA_PREPAID",
                "type_name": "Visa-Karte",
                "number_suffix": "1234",
                "status": "ACTIVE",
                "balance": "50.00",
                "currency": "EUR",
            }
        ]
    }


@pytest.mark.anyio
async def test_list_transactions_rejects_invalid_date(comdirect):
    comdirect.is_logged_in = True
    mcp_server._state._client = comdirect

    async with Client(mcp_server.mcp) as client:
        result = await client.call_tool("list_transactions", {"account_id": "acc_1", "min_booking_date": "01.01.2026"})

    assert result.is_error
    comdirect.iter_all_transactions.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_read_document_file_links_a_resource_instead_of_embedding_it(comdirect, mode):
    comdirect.is_logged_in = True
    mcp_server._state._client = comdirect
    comdirect.download_document.return_value = b"%PDF-1.7"

    async with Client(mcp_server.mcp, mode=mode) as client:
        result = await client.call_tool("read_document", {"document_id": "doc_1", "format": "file"})
        assert not result.is_error, result.content
        # The tool itself does not download, so the document stays unread until the client reads the link.
        comdirect.download_document.assert_not_called()
        link = result.content[1]
        assert (link.type, str(link.uri)) == ("resource_link", "comdirect://documents/doc_1")
        assert link.mime_type == "application/pdf"
        assert result.structured_content["resource_uri"] == "comdirect://documents/doc_1"

        contents = (await client.read_resource("comdirect://documents/doc_1")).contents
    assert base64.b64decode(contents[0].blob) == b"%PDF-1.7"
    comdirect.download_document.assert_called_once_with("doc_1", "application/pdf")


@pytest.mark.anyio
async def test_document_resource_requires_login(comdirect):
    async with Client(mcp_server.mcp) as client:
        with pytest.raises(MCPError, match="login"):
            await client.read_resource("comdirect://documents/doc_1")


@pytest.mark.anyio
async def test_read_document_uses_listed_mime_type(comdirect):
    from comdirect_mcp.domain.models import Document

    comdirect.is_logged_in = True
    mcp_server._state._client = comdirect
    comdirect.list_documents.side_effect = lambda paging_first, paging_count: (
        [Document("doc_html", "Info", "2026-01-01", "text/html", False)] if paging_first == 0 else []
    )
    comdirect.download_document.return_value = b"<p>Hallo <b>Welt</b></p><script>x()</script>"

    async with Client(mcp_server.mcp) as client:
        await client.call_tool("list_documents", {})
        text = await client.call_tool("read_document", {"document_id": "doc_html"})
        file = await client.call_tool("read_document", {"document_id": "doc_html", "format": "file"})

    assert not text.is_error, text.content
    assert text.structured_content["text"] == "Hallo Welt"
    assert "untrusted" in text.structured_content["notice"]
    comdirect.download_document.assert_called_once_with("doc_html", "text/html")
    assert file.is_error and "format='text'" in file.content[0].text


@pytest.mark.anyio
async def test_logout(comdirect):
    comdirect.is_logged_in = True
    mcp_server._state._client = comdirect

    async with Client(mcp_server.mcp) as client:
        result = await client.call_tool("logout", {})

    assert result.structured_content == {"status": "logged_out"}
    comdirect.logout.assert_called_once()


def test_missing_credentials_error_explains_how_to_configure(monkeypatch, tmp_path):
    for key in CREDENTIALS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.delenv("COMDIRECT_ENV_FILE", raising=False)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(mcp_server.ToolError, match="COMDIRECT_PASSWORD.*comdirect-mcp configure"):
        mcp_server._load_credentials()


def test_main_runs_stdio():
    with patch.object(mcp_server.mcp, "run", MagicMock()) as run:
        mcp_server.main()
    run.assert_called_once_with()


@pytest.mark.anyio
async def test_depot_positions_output_matches_schema_with_real_aggregated_shape(comdirect):
    # Live API: `aggregated` nests the depot and has no top-level depotId; the client validates the output schema.
    from comdirect_mcp.domain.mappers import map_depot_balance

    comdirect.is_logged_in = True
    mcp_server._state._client = comdirect
    aggregated = {"depot": {"depotId": "dep_1"}, "currentValue": {"value": "10.00", "unit": "EUR"}}
    comdirect.get_depot_positions.return_value = (map_depot_balance(aggregated, "dep_1"), [])

    async with Client(mcp_server.mcp) as client:
        result = await client.call_tool("get_depot_positions", {"depot_id": "dep_1"})

    assert not result.is_error, result.content
    assert result.structured_content["balance"]["depot_id"] == "dep_1"
    assert "purchase_value" not in result.structured_content["balance"]


@pytest.mark.anyio
async def test_unconfirmed_challenges_stop_before_comdirect_locks_the_access(comdirect):
    # comdirect locks the online access after 5 challenges without a confirmed TAN.
    async with Client(mcp_server.mcp, elicitation_callback=decline) as client:
        for _ in range(MAX_UNCONFIRMED_CHALLENGES):
            assert (await client.call_tool("login", {})).is_error
        result = await client.call_tool("login", {})

    assert result.is_error
    assert "locks the online banking access" in result.content[0].text
    assert comdirect.start_login.call_count == MAX_UNCONFIRMED_CHALLENGES


@pytest.mark.anyio
async def test_confirmed_login_resets_the_challenge_counter(comdirect, login_state_file):
    async with Client(mcp_server.mcp, elicitation_callback=decline) as client:
        await client.call_tool("login", {})
    async with Client(mcp_server.mcp, elicitation_callback=approve()) as client:
        assert not (await client.call_tool("login", {})).is_error

    assert json.loads(login_state_file.read_text())["unconfirmed_challenges"] == 0


@pytest.mark.anyio
async def test_server_shutdown_revokes_the_session(comdirect):
    async with Client(mcp_server.mcp, elicitation_callback=approve()) as client:
        await client.call_tool("login", {})
        comdirect.logout.assert_not_called()

    comdirect.logout.assert_called_once()


@pytest.mark.anyio
async def test_read_document_is_not_annotated_read_only(comdirect):
    # comdirect marks an unread document as read when it is downloaded (API docs 9.1.2).
    async with Client(mcp_server.mcp) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}

    assert tools["read_document"].annotations.read_only_hint is False
    assert tools["read_document"].annotations.destructive_hint is False
    for name in ("list_accounts", "list_transactions", "summarize_transactions", "list_cards", "list_documents"):
        assert tools[name].annotations.read_only_hint is True
    assert all(tool.title for tool in tools.values())


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_sparse_api_outputs_validate_and_omit_nulls(comdirect, mode):
    from comdirect_mcp import _openapi
    from comdirect_mcp.domain import mappers

    comdirect.is_logged_in = True
    mcp_server._state._client = comdirect
    comdirect.list_accounts.return_value = [mappers.map_account(_openapi.AccountBalance())]
    comdirect.list_depots.return_value = [mappers.map_depot(_openapi.Depot())]
    comdirect.list_documents.return_value = [mappers.map_document(_openapi.Document())]
    comdirect.get_depot_positions.return_value = (
        mappers.map_depot_balance({}, "dep"),
        [mappers.map_depot_position(_openapi.DepotPosition())],
    )
    comdirect.iter_all_transactions.side_effect = lambda **kwargs: iter(
        [mappers.map_transaction(_openapi.AccountTransaction(), "acc")]
    )
    async with Client(mcp_server.mcp, mode=mode) as client:
        for name, args, field in (
            ("list_accounts", {}, "accounts"),
            ("list_depots", {}, "depots"),
            ("list_documents", {}, "documents"),
            ("list_transactions", {"account_id": "acc"}, "transactions"),
            ("get_depot_positions", {"depot_id": "dep"}, "positions"),
        ):
            result = await client.call_tool(name, args)
            assert not result.is_error, result.content
            assert result.structured_content[field] == [{}]


@pytest.mark.anyio
@pytest.mark.parametrize("amount,currency", [(None, "EUR"), (Decimal("1"), None)])
async def test_summary_rejects_missing_financial_values(comdirect, amount, currency):
    from dataclasses import replace

    comdirect.is_logged_in = True
    mcp_server._state._client = comdirect
    comdirect.iter_all_transactions.side_effect = lambda **kwargs: iter(
        [replace(_tx(1), amount=amount, currency=currency)]
    )
    async with Client(mcp_server.mcp) as client:
        result = await client.call_tool(
            "summarize_transactions", {"account_id": "acc", "min_booking_date": "2026-01-01"}
        )
    assert result.is_error
    assert "missing its amount or currency" in result.content[0].text


@pytest.mark.anyio
async def test_summary_defaults_to_today_and_rejects_reversed_range(comdirect):
    comdirect.is_logged_in = True
    mcp_server._state._client = comdirect
    comdirect.iter_all_transactions.side_effect = lambda **kwargs: iter([])
    async with Client(mcp_server.mcp) as client:
        result = await client.call_tool(
            "summarize_transactions", {"account_id": "acc", "min_booking_date": "2026-01-01"}
        )
        assert not result.is_error
        assert result.structured_content["max_booking_date"] == date.today().isoformat()
        assert comdirect.iter_all_transactions.call_args.kwargs["max_booking_date"] == date.today().isoformat()
        comdirect.iter_all_transactions.reset_mock()
        result = await client.call_tool(
            "summarize_transactions",
            {"account_id": "acc", "min_booking_date": "2026-02-01", "max_booking_date": "2026-01-01"},
        )
        assert result.is_error
        comdirect.iter_all_transactions.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_active_login_is_rejected_before_new_push(comdirect, mode):
    comdirect.is_logged_in = True
    mcp_server._state._client = comdirect
    async with Client(mcp_server.mcp, mode=mode, elicitation_callback=approve()) as client:
        result = await client.call_tool("login")
        assert result.is_error
        assert "Already logged in" in result.content[0].text
        comdirect.start_login.assert_not_called()
        comdirect.complete_login.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_transaction_continuation_uses_matching_sequence(comdirect, mode):
    comdirect.is_logged_in = True
    mcp_server._state._client = comdirect
    comdirect.iter_all_transactions.side_effect = lambda **kwargs: iter([_tx(i) for i in range(1, 5)])
    async with Client(mcp_server.mcp, mode=mode) as client:
        first = await client.call_tool("list_transactions", {"account_id": "acc", "limit": 2})
        second = await client.call_tool(
            "list_transactions", {"account_id": "acc", "limit": 2, "offset": first.structured_content["next_offset"]}
        )
        empty = await client.call_tool("list_transactions", {"account_id": "acc", "offset": 10})
    assert first.structured_content["next_offset"] == 2
    assert [tx["purpose"] for tx in second.structured_content["transactions"]] == ["tx 3", "tx 4"]
    assert not second.structured_content["truncated"]
    assert "next_offset" not in second.structured_content
    assert empty.structured_content["count"] == 0
    assert "next_offset" not in empty.structured_content


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_document_continuation_probes_instead_of_guessing(comdirect, mode):
    from comdirect_mcp.domain.models import Document

    comdirect.is_logged_in = True
    mcp_server._state._client = comdirect
    documents = [Document(f"doc_{i}", None, None, None, None) for i in range(3)]
    comdirect.list_documents.side_effect = lambda paging_first, paging_count: documents[
        paging_first : paging_first + paging_count
    ]
    async with Client(mcp_server.mcp, mode=mode) as client:
        for first, count, expected in ((0, 2, True), (2, 1, False), (3, 2, False)):
            result = await client.call_tool("list_documents", {"offset": first, "limit": count})
            assert not result.is_error
            data = result.structured_content
            assert data["truncated"] is expected
            assert data["offset"] == first
            if expected:
                assert data["next_offset"] == 2
            else:
                assert "next_offset" not in data


OWN_IBAN = "DE02120300000000202051"


def _own_accounts():
    return [
        Account(id="giro", currency="EUR", balance=None, available=None, iban="DE75512108001245126199"),
        Account(id="tagesgeld", currency="EUR", balance=None, available=None, iban=OWN_IBAN),
        Account(id="usd", currency="USD", balance=None, available=None),
    ]


def _transfer(amount, iban, account_id="giro"):
    holder = AccountHolder(holder_name="Me", iban=iban, bic=None)
    return Transaction(
        account_id=account_id,
        booking_date=date(2026, 1, 5),
        amount=Decimal(amount),
        currency="EUR",
        purpose="Umbuchung",
        type="TRANSFER",
        counterparty=holder,
        direction="out" if Decimal(amount) < 0 else "in",
    )


@pytest.mark.anyio
async def test_summary_of_all_eur_accounts_reports_internal_transfers_separately(comdirect):
    comdirect.is_logged_in = True
    mcp_server._state._client = comdirect
    comdirect.list_accounts.return_value = _own_accounts()
    bookings = {
        "giro": [_tx(1, "2000.00", "Employer"), _tx(2, "-50.00"), _transfer("-500.00", OWN_IBAN.lower())],
        "tagesgeld": [_transfer("500.00", "DE75 5121 0800 1245 1261 99", "tagesgeld")],
    }
    comdirect.iter_all_transactions.side_effect = lambda account_id, **kwargs: iter(bookings[account_id])

    async with Client(mcp_server.mcp) as client:
        result = await client.call_tool("summarize_transactions", {"min_booking_date": "2026-01-01"})
        included = await client.call_tool(
            "summarize_transactions", {"min_booking_date": "2026-01-01", "include_internal": True}
        )

    assert not result.is_error, result.content
    data = result.structured_content
    assert data["account_ids"] == ["giro", "tagesgeld"]
    assert (data["income"], data["expenses"], data["count"]) == ("2000.00", "-50.00", 2)
    assert data["internal_transfers"] == {
        "key": "internal",
        "income": "500.00",
        "expenses": "-500.00",
        "net": "0.00",
        "count": 2,
    }
    assert (included.structured_content["count"], included.structured_content["income"]) == (4, "2500.00")
    assert "internal_transfers" not in included.structured_content


@pytest.mark.anyio
async def test_list_transactions_marks_internal_transfers(comdirect):
    comdirect.is_logged_in = True
    mcp_server._state._client = comdirect
    comdirect.list_accounts.return_value = _own_accounts()
    comdirect.iter_all_transactions.side_effect = lambda **kwargs: iter([_transfer("-5.00", OWN_IBAN), _tx(1)])

    async with Client(mcp_server.mcp) as client:
        result = await client.call_tool("list_transactions", {"account_id": "giro"})

    internal, external = result.structured_content["transactions"]
    assert internal["internal"] is True
    assert "internal" not in external


@pytest.mark.anyio
async def test_summary_reports_progress(comdirect, monkeypatch):
    monkeypatch.setattr(mcp_server, "PROGRESS_EVERY", 2)
    comdirect.is_logged_in = True
    mcp_server._state._client = comdirect
    comdirect.list_accounts.return_value = _own_accounts()
    comdirect.iter_all_transactions.side_effect = lambda **kwargs: iter([_tx(i) for i in range(1, 6)])
    updates = []

    async def progress(value, total, message):
        updates.append(value)

    async with Client(mcp_server.mcp) as client:
        result = await client.call_tool(
            "summarize_transactions",
            {"account_id": "giro", "min_booking_date": "2026-01-01"},
            progress_callback=progress,
        )

    assert not result.is_error, result.content
    assert updates == [2, 4]


@pytest.mark.anyio
async def test_summary_without_eur_account_asks_for_an_account(comdirect):
    comdirect.is_logged_in = True
    mcp_server._state._client = comdirect
    comdirect.list_accounts.return_value = [Account(id="usd", currency="USD", balance=None, available=None)]

    async with Client(mcp_server.mcp) as client:
        result = await client.call_tool("summarize_transactions", {"min_booking_date": "2026-01-01"})

    assert result.is_error
    assert "account_id" in result.content[0].text
    comdirect.iter_all_transactions.assert_not_called()


@pytest.mark.anyio
async def test_depot_positions_filter_by_isin(comdirect):
    from comdirect_mcp.domain.mappers import map_depot_balance
    from comdirect_mcp.domain.models import DepotPosition

    comdirect.is_logged_in = True
    mcp_server._state._client = comdirect
    position = DepotPosition("dep_1", "p", "A", None, None, None, None, None, None, None, None, None, None, "X", "")
    comdirect.get_depot_positions.return_value = (
        map_depot_balance({}, "dep_1"),
        [
            dataclasses.replace(position, instrument_name="ETF", isin="IE00B4L5Y983"),
            dataclasses.replace(position, instrument_name="Aktie", isin="DE0007164600"),
        ],
    )

    async with Client(mcp_server.mcp) as client:
        result = await client.call_tool("get_depot_positions", {"depot_id": "dep_1", "isin": "ie00b4l5y983"})

    assert [p["instrument_name"] for p in result.structured_content["positions"]] == ["ETF"]


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_find_recurring_payments_over_all_eur_accounts(comdirect, mode):
    from datetime import timedelta

    comdirect.is_logged_in = True
    mcp_server._state._client = comdirect
    comdirect.list_accounts.return_value = _own_accounts()
    today = date.today()
    rent = [
        dataclasses.replace(_tx(1, "-800.00", "Landlord"), booking_date=today - timedelta(days=30 * i))
        for i in range(4)
    ]
    comdirect.iter_all_transactions.side_effect = lambda account_id, **kwargs: iter(
        rent if account_id == "giro" else []
    )

    async with Client(mcp_server.mcp, mode=mode) as client:
        result = await client.call_tool("find_recurring_payments", {})

    assert not result.is_error, result.content
    data = result.structured_content
    assert data["account_ids"] == ["giro", "tagesgeld"]
    assert data["min_booking_date"] == (today - timedelta(days=180)).isoformat()
    assert "history_starts" not in data
    assert [(p["counterparty"], p["rhythm"], p["yearly_cost"]) for p in data["payments"]] == [
        ("Landlord", "monthly", "-9600.00")
    ]


@pytest.mark.anyio
async def test_summary_says_when_the_period_starts_before_the_bank_history(comdirect):
    from datetime import timedelta

    comdirect.is_logged_in = True
    mcp_server._state._client = comdirect
    comdirect.list_accounts.return_value = _own_accounts()
    comdirect.iter_all_transactions.side_effect = lambda **kwargs: iter([])
    available = date.today() - timedelta(days=180)

    async with Client(mcp_server.mcp) as client:
        old = await client.call_tool("summarize_transactions", {"min_booking_date": "2020-01-01"})
        recent = await client.call_tool("summarize_transactions", {"min_booking_date": available.isoformat()})

    assert old.structured_content["history_starts"] == available.isoformat()
    assert "history_starts" not in recent.structured_content


def _logged_in(comdirect):
    comdirect.is_logged_in = True
    mcp_server._state._client = comdirect


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_text_content_is_compact_json_of_the_structured_content(comdirect, mode):
    _logged_in(comdirect)
    comdirect.iter_all_transactions.side_effect = lambda **kwargs: iter([_tx(1), _tx(2)])
    async with Client(mcp_server.mcp, mode=mode) as client:
        result = await client.call_tool("list_transactions", {"account_id": "acc_1"})
        tools = (await client.list_tools()).tools
    (block,) = result.content
    assert json.loads(block.text) == result.structured_content
    assert "\n" not in block.text and '": ' not in block.text
    assert all(tool.output_schema and tool.description for tool in tools)


@pytest.mark.anyio
async def test_list_transactions_search_and_amounts(comdirect):
    _logged_in(comdirect)
    txs = [_tx(1, "-9.99", "Spotify AB"), _tx(2, "-50", "REWE"), _tx(3, "50", "REWE"), _tx(4, "-9.99", "Spotify AB")]
    comdirect.iter_all_transactions.side_effect = lambda **kwargs: iter(txs)

    async with Client(mcp_server.mcp) as client:

        async def amounts(**args):
            result = await client.call_tool("list_transactions", {"account_id": "a", **args})
            assert not result.is_error, result.content
            return [tx["amount"] for tx in result.structured_content["transactions"]]

        assert await amounts(search="spotify  ab") == ["-9.99", "-9.99"]
        assert await amounts(search="spotify", limit=1, offset=1) == ["-9.99"]
        assert await amounts(search="TX 2") == ["-50"]
        assert await amounts(min_amount=10) == ["-50", "50"]
        assert await amounts(max_amount="9.99") == ["-9.99", "-9.99"]
        invalid = await client.call_tool("list_transactions", {"account_id": "a", "min_amount": 5, "max_amount": 1})
        summary = await client.call_tool(
            "summarize_transactions", {"account_id": "a", "min_booking_date": "2026-01-01", "search": "rewe"}
        )
    assert invalid.is_error
    assert (summary.structured_content["count"], summary.structured_content["net"]) == (2, "0")


@pytest.mark.anyio
async def test_document_filters_and_search_skip_unread_documents(comdirect):
    from comdirect_mcp.domain.models import Document

    _logged_in(comdirect)
    documents = [
        Document("d1", "Steuerbescheinigung 2025", "2026-02-01", "text/html", False, True),
        Document("d2", "Steuerbescheinigung 2024", "2025-02-01", "text/html", False, False),
        Document("d3", "Finanzreport", "2026-03-01", "text/html", False, True),
        Document("d4", "Steuer Scan", "2026-04-01", "image/png", False, True),
    ]
    comdirect.list_documents.side_effect = lambda paging_first, paging_count: documents[
        paging_first : paging_first + paging_count
    ]
    comdirect.download_document.return_value = b"<p>IBAN DE89370400440532013000: Vorab-\npauschale\n 12 EUR</p>"

    async with Client(mcp_server.mcp) as client:

        async def ids(**args):
            result = await client.call_tool("list_documents", args)
            return [d["document_id"] for d in result.structured_content["documents"]]

        assert await ids(name_contains="steuer") == ["d1", "d2", "d4"]
        assert await ids(name_contains="steuer", limit=1, offset=1) == ["d2"]
        assert await ids(min_date="2026-02-01", max_date="2026-03-01") == ["d1", "d3"]
        assert await ids(unread_only=True) == ["d2"]
        comdirect.download_document.assert_not_called()

        found = await client.call_tool("search_documents", {"query": "pauschale 12", "name_contains": "steuer"})
        assert not found.is_error, found.content
        data = found.structured_content
        assert (data["searched"], data["skipped_unread"], data["not_searchable"]) == (1, 1, ["Steuer Scan"])
        assert [m["document_id"] for m in data["matches"]] == ["d1"]
        assert "DE**...3000" in data["matches"][0]["snippets"][0] and "untrusted" in data["notice"]
        comdirect.download_document.assert_called_once_with("d1", "text/html")

        await client.call_tool("search_documents", {"query": "pauschale", "include_unread": True})
        assert ("d2", "text/html") in [call.args for call in comdirect.download_document.call_args_list]

        documents.extend(documents[:1] * 25)
        many = await client.call_tool("search_documents", {"query": "pauschale"})
        assert many.is_error and "at most 20" in many.content[0].text


@pytest.mark.anyio
async def test_connection_errors_are_actionable_tool_errors(comdirect):
    import urllib3

    _logged_in(comdirect)
    comdirect.list_depots.side_effect = urllib3.exceptions.ReadTimeoutError(None, "https://secret/path", "timed out")
    async with Client(mcp_server.mcp) as client:
        result = await client.call_tool("list_depots", {})
    assert result.is_error
    assert "did not answer" in result.content[0].text and "secret" not in result.content[0].text


@pytest.mark.anyio
async def test_uncertain_challenges_count_towards_the_lock(comdirect):
    from comdirect_mcp.exceptions import ChallengeStateUnknownError

    comdirect.start_login.side_effect = ChallengeStateUnknownError("Connection failed.")
    async with Client(mcp_server.mcp, elicitation_callback=approve()) as client:
        for _ in range(MAX_UNCONFIRMED_CHALLENGES + 2):
            assert (await client.call_tool("login", {})).is_error
    assert comdirect.start_login.call_count == MAX_UNCONFIRMED_CHALLENGES


@pytest.mark.anyio
async def test_challenges_are_counted_across_server_restarts(comdirect, monkeypatch):
    for _ in range(MAX_UNCONFIRMED_CHALLENGES + 2):
        monkeypatch.setattr(mcp_server, "_state", mcp_server._ServerState())
        async with Client(mcp_server.mcp, elicitation_callback=decline) as client:
            result = await client.call_tool("login", {})
    assert comdirect.start_login.call_count == MAX_UNCONFIRMED_CHALLENGES
    assert "reset-login-limit" in result.content[0].text


@pytest.mark.anyio
async def test_failed_confirmations_stop_further_logins(comdirect):
    comdirect.complete_login.side_effect = AuthenticationError("TAN confirmation failed (HTTP 400)")
    async with Client(mcp_server.mcp) as client:
        for _ in range(MAX_FAILED_CONFIRMATIONS + 1):
            last = await client.call_tool("login", {})
            await client.call_tool("confirm_login", {})
    assert last.is_error
    assert comdirect.start_login.call_count == MAX_FAILED_CONFIRMATIONS


@pytest.mark.anyio
async def test_rejected_credentials_stop_logins_until_they_are_changed(comdirect, login_state_file):
    from comdirect_mcp.login_guard import LoginGuard

    comdirect.start_login.side_effect = CredentialsRejectedError("Primary OAuth failed (HTTP 401) (invalid_grant)")
    async with Client(mcp_server.mcp) as client:
        first = await client.call_tool("login", {})
        second = await client.call_tool("login", {})
        assert first.is_error and second.is_error
        assert "configure" in first.content[0].text and "configure" in second.content[0].text
        comdirect.start_login.assert_called_once()
        LoginGuard().credentials_changed()
        comdirect.start_login.side_effect = None
        assert not (await client.call_tool("login", {})).is_error
    # No credential ever reaches the file.
    assert set(json.loads(login_state_file.read_text())) == {
        "unconfirmed_challenges",
        "failed_confirmations",
        "credentials_rejected",
    }


@pytest.mark.anyio
async def test_other_login_errors_before_the_challenge_are_not_counted(comdirect, login_state_file):
    comdirect.start_login.side_effect = AuthenticationError("Network error")
    async with Client(mcp_server.mcp) as client:
        assert (await client.call_tool("login", {})).is_error
    assert json.loads(login_state_file.read_text())["unconfirmed_challenges"] == 0


@pytest.mark.anyio
@pytest.mark.parametrize("content", ["", "[]", '{"unconfirmed_challenges": "0"}'])
async def test_unreadable_login_state_blocks_instead_of_guessing(comdirect, login_state_file, content):
    login_state_file.parent.mkdir()
    login_state_file.write_text(content)
    async with Client(mcp_server.mcp) as client:
        result = await client.call_tool("login", {})
    assert result.is_error and "reset-login-limit" in result.content[0].text
    comdirect.start_login.assert_not_called()
