# comdirect-mcp

<!-- mcp-name: io.github.mad4ms/comdirect-mcp -->

[![PyPI](https://img.shields.io/pypi/v/comdirect-mcp?cacheSeconds=3600)](https://pypi.org/project/comdirect-mcp/)
[![Python](https://img.shields.io/pypi/pyversions/comdirect-mcp?cacheSeconds=3600)](https://pypi.org/project/comdirect-mcp/)
[![Tests](https://github.com/mad4ms/comdirect-mcp/actions/workflows/tests.yml/badge.svg)](https://github.com/mad4ms/comdirect-mcp/actions/workflows/tests.yml)
[![MCP](https://img.shields.io/badge/MCP-2026--07--28-blue)](https://modelcontextprotocol.io/specification/2026-07-28)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](https://github.com/mad4ms/comdirect-mcp/blob/main/LICENSE)

Read-only [MCP](https://modelcontextprotocol.io) server and typed Python client for the
[comdirect REST API](https://www.comdirect.de/cms/kontakt-zugaenge-api.html).

`comdirect-mcp` gives MCP clients such as Claude, GitHub Copilot and LM Studio read access to comdirect accounts,
transactions, depots and postbox documents. It runs on your machine and connects only to comdirect. Every login has to
be approved in the photoTAN app, and the server has no operation that transfers money or places orders.

![LM Studio with a local model answers „Welche Abos zahle ich, und was kosten sie im Jahr?“ (synthetic sample data)](https://raw.githubusercontent.com/mad4ms/comdirect-mcp/main/docs/assets/demo.gif)

> [!WARNING]
> Unofficial project, not affiliated with comdirect. It handles your banking credentials, and your MCP client passes
> every tool result to its language model. With a cloud model, your financial data leaves your computer; with a
> [local model](https://github.com/mad4ms/comdirect-mcp/blob/main/docs/how-to/use-a-local-model.md) it does not. Read [Security](#security) before you connect an account.

## Features

- **Accounts:** balances, transactions with text search, and cash flow per month, counterparty, type or
  [category](https://github.com/mad4ms/comdirect-mcp/blob/main/docs/how-to/categorize-transactions.md). Transfers between your own accounts are not counted as spending.
- **Recurring payments:** subscriptions, contracts and standing orders with price changes and projected yearly cost
- **Securities:** positions, allocation, order book, dividends and interest, estimated realised gains
- **Postbox:** list, search and read documents
- **Python client:** typed access to the same data for your own scripts

Totals are calculated by the server, not by the language model.

## Quickstart

Requirements:

- [uv](https://docs.astral.sh/uv/getting-started/installation/)
- comdirect API access with Client ID and Client Secret ([how to get it](https://github.com/mad4ms/comdirect-mcp/blob/main/docs/how-to/get-comdirect-api-access.md))
- photoTAN Push, activated in the comdirect photoTAN app

**1. Install** this version together with the dependency versions it was tested with:

```bash
uv tool install comdirect-mcp==0.7.0 \
  --constraints https://github.com/mad4ms/comdirect-mcp/releases/download/v0.7.0/constraints.txt
```

**2. Store the credentials** in the keychain of your operating system:

```bash
comdirect-mcp configure
```

**3. Add the server to your MCP client.** Claude Code:

```bash
claude mcp add --transport stdio --scope user comdirect -- comdirect-mcp
```

Claude Desktop, LM Studio and other clients with an `mcpServers` configuration:

```json
{
  "mcpServers": {
    "comdirect": {
      "command": "comdirect-mcp"
    }
  }
}
```

**4. Ask a question**, for example *„Welche Abos zahle ich, und was kosten sie im Jahr?“* The assistant calls `login`,
you approve the push in the photoTAN app, and the login completes.

If a client does not find the command, use the absolute path that `which comdirect-mcp` prints.

More: [step-by-step tutorial](https://github.com/mad4ms/comdirect-mcp/blob/main/docs/tutorials/getting-started.md) ·
[updates](https://github.com/mad4ms/comdirect-mcp/blob/main/docs/how-to/install-and-update.md) ·
[VS Code, Ollama and other clients](https://github.com/mad4ms/comdirect-mcp/blob/main/docs/how-to/configure-mcp-clients.md) ·
[troubleshooting](https://github.com/mad4ms/comdirect-mcp/blob/main/docs/how-to/troubleshoot.md)

### Demo mode

`--demo` serves synthetic data of a fictitious customer. It needs no comdirect account, no credentials and no TAN, and
it makes no network requests to comdirect.

```bash
claude mcp add --transport stdio --scope user comdirect-demo -- uvx comdirect-mcp@0.7.0 --demo
```

In an `mcpServers` configuration, use `"command": "uvx"` and `"args": ["comdirect-mcp@0.7.0", "--demo"]`.

## Security

- **Read-only:** an [HTTP allowlist](https://github.com/mad4ms/comdirect-mcp/blob/main/src/comdirect_mcp/gate.py) below the tools blocks every request that is not a
  login or read operation. The only change a tool can cause is that an opened postbox document counts as read.
- **Login:** each session needs your approval by photoTAN Push. The server refuses further logins after three
  unconfirmed challenges, because comdirect locks the access after five. `logout` and shutdown revoke the session.
- **Credentials:** stored in the OS keychain, not in the configuration of the MCP client.
- **Data minimisation:** IBANs and account numbers are masked by default; counterparty names can be replaced with
  pseudonyms.
- **Supply chain:** the install command fixes the versions of all dependencies until you update. Releases are published
  from GitHub Actions with PyPI attestations.
- **Untrusted content:** payment texts and documents are written by third parties and can contain prompt injections.

Details: [SECURITY.md](https://github.com/mad4ms/comdirect-mcp/blob/main/SECURITY.md) · [Privacy and security](https://github.com/mad4ms/comdirect-mcp/blob/main/docs/explanation/privacy-and-security.md)

## Warnung (auf Deutsch, weil comdirect)

Leute, hier geht es um euer Geld. Nutzt das nur, wenn ihr den Code versteht und die Risiken kennt. MIT-Lizenz:
Jeder darf damit machen, was er/sie will (auch ihr, comdirect 👀), aber ohne Gewährleistung und ohne Haftung.

Transparenz: Ein Teil des Codes stammt von Opus 5.5 und gpt-6.1-sol, ich habe reviewed, getestet und weise
genickt. Genau deshalb: Code verstehen.

Der Server nutzt nur lesende Endpunkte, aber Fehler passieren trotzdem: comdirect kann die API ändern,
Dependencies können kompromittiert werden, und 2FA ist kein Freifahrtschein. Deshalb:

- Nur lokal auf dem eigenen Rechner nutzen, Zugangsdaten niemandem geben.
- Zugangsdaten in den OS-Schlüsselbund (`comdirect-mcp configure`). Eine `.env` enthält das Passwort im Klartext:
  niemals committen.
- Updates nicht blind einspielen: Version pinnen, Änderungen anschauen.

**MCP-Server**: Hängt ihr ihn an einen Cloud-Client, **verlassen eure Daten euren Rechner** und können in Logs
landen. Verwendungszwecke und Dokumente können Prompt-Injections enthalten. Also nur in Umgebungen nutzen, denen
ihr vertraut.

Wer seine Kontoauszüge eh schon in ChatGPT kopiert: Macht, was ihr wollt, aber **auf eigene Verantwortung**!

## Limitations

- comdirect returns account transactions of the last 180 days only. Depot movements covered about five months in a live
  check, so gains and returns are not available for older purchases.
- The API has no card transactions. Card payments appear only as settlements or top-ups on the account.
- photoTAN Push is the only TAN method the MCP server supports.

## Tools

| Tool | Purpose |
| --- | --- |
| `login`, `confirm_login`, `logout` | Start a session (push TAN), complete it after a late approval, end and revoke it |
| `list_accounts`, `list_cards`, `get_wealth_overview` | Balances of accounts, cards and all products |
| `list_transactions` | Individual transactions, with text search and amount filters |
| `summarize_transactions` | Income, expenses and net per month, counterparty, type or category |
| `find_recurring_payments` | Subscriptions, contracts and standing orders |
| `list_investment_income` | Dividends and interest |
| `list_depots`, `get_depot_positions`, `summarize_portfolio`, `summarize_depot_performance` | Depot positions, allocation, realised gains and return |
| `list_depot_transactions`, `list_orders`, `get_order`, `get_instrument` | Securities movements, order book, security data |
| `list_documents`, `search_documents`, `read_document` | Postbox documents: filter, full-text search, text or PDF (reading marks them as read) |

Prompts: `monthly_review`, `find_subscriptions`, `tax_documents`. Arguments and results:
[Tools reference](https://github.com/mad4ms/comdirect-mcp/blob/main/docs/reference/tools.md).

## Python client

```python
from comdirect_mcp import ComdirectClient
from comdirect_mcp.utils import default_push_tan_callback

client = ComdirectClient(
    {"client_id": "...", "client_secret": "...", "username": "...", "password": "..."},
    {"push_tan_cb": default_push_tan_callback},
)
client.login()  # approve the push TAN, then press Enter
for account in client.list_accounts():
    print(account.id, account.balance, account.currency)
```

See [Use the Python library](https://github.com/mad4ms/comdirect-mcp/blob/main/docs/how-to/use-the-python-library.md).

## Documentation

[Overview](https://github.com/mad4ms/comdirect-mcp/blob/main/docs/README.md) · [Configuration](https://github.com/mad4ms/comdirect-mcp/blob/main/docs/reference/configuration.md) · [Changelog](https://github.com/mad4ms/comdirect-mcp/blob/main/CHANGELOG.md) ·
[Contributing](https://github.com/mad4ms/comdirect-mcp/blob/main/CONTRIBUTING.md) · [Instructions for AI coding agents](https://github.com/mad4ms/comdirect-mcp/blob/main/AGENTS.md)

## License

[MIT](https://github.com/mad4ms/comdirect-mcp/blob/main/LICENSE)
