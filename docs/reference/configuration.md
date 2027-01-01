# Configuration

## Command line

| Command | Description |
| --- | --- |
| `comdirect-mcp` | Runs the MCP server over stdio (what MCP clients start) |
| `comdirect-mcp serve` | Same, explicit |
| `comdirect-mcp --demo`, `comdirect-mcp serve --demo` | Runs the server with synthetic demo data: no credentials, no keychain, no TAN, no network (sets `COMDIRECT_MCP_DEMO=1`) |
| `comdirect-mcp configure` | Stores the credentials in the OS keychain (prompts; Enter keeps a stored value) |
| `comdirect-mcp configure --delete` | Removes the stored credentials from the keychain |
| `comdirect-mcp reset-login-limit` | Allows logins again after the server stopped them; asks whether a TAN was confirmed on comdirect.de first |
| `comdirect-mcp --version` | Prints the version |
| `python -m comdirect_mcp [...]` | Same as `comdirect-mcp [...]` |

Installation: [Install and update](../how-to/install-and-update.md). Run without installing: `uvx comdirect-mcp@0.7.0 [...]`;
the versions of the dependencies are not fixed then.

## Credentials

| Variable / keychain entry | Description |
| --- | --- |
| `COMDIRECT_CLIENT_ID` | API client id (developer access, starts with `User_`) |
| `COMDIRECT_CLIENT_SECRET` | API client secret |
| `COMDIRECT_USERNAME` | Zugangsnummer |
| `COMDIRECT_PASSWORD` | PIN |

Lookup order per value: environment variable → OS keychain (service `comdirect-mcp`, entry = variable name) →
dotenv file named by `COMDIRECT_ENV_FILE` (opt-in). Details: [Manage credentials](../how-to/manage-credentials.md).

## Server options

Environment variables, read when the server starts:

| Variable | Default | Description |
| --- | --- | --- |
| `COMDIRECT_MCP_DEMO` | unset | `true`, `1` or `yes` serves synthetic data of a fictitious customer instead of a comdirect account: `login` succeeds without TAN, credentials and keychain are not read, built-in sample category rules replace the local rules file |
| `COMDIRECT_MCP_LOGIN_STATE` | `$XDG_STATE_HOME/comdirect-mcp/login.json`, else `~/.local/state/comdirect-mcp/login.json` | File with the login counters that protect against locking the online access; no credentials or account data |
| `COMDIRECT_MCP_SKIP_ELICITATION` | unset | `1`: never show the confirmation dialog, which is only used if comdirect does not report the approval; `confirm_login` completes the login instead. Rarely needed: a decline within one second is already treated as a client that did not show the dialog |
| `COMDIRECT_MCP_LOG_FILE` | unset (stderr) | File the server appends its log to; useful when the client hides stderr |
| `COMDIRECT_MCP_LOG_LEVEL` | `INFO` | Log level of the server; the MCP SDK never logs below `INFO`, since its debug output contains account data |
| `COMDIRECT_MCP_UNMASK_IBANS` | unset | `true`, `1` or `yes` returns IBANs and account numbers unmasked; otherwise they are masked (`DE**...3000`, `...7890`), IBANs also inside payment and document texts |
| `COMDIRECT_MCP_MASK_NAMES` | unset | `true`, `1` or `yes` replaces counterparty names with pseudonyms (`Counterparty 3f9a1c`), stable within one server run; payment texts may still contain names |
| `COMDIRECT_ENV_FILE` | unset | Path to a dotenv file with the credentials (opt-in) |
| `COMDIRECT_MCP_MAX_DOCUMENT_BYTES` | `10485760` | Size limit for documents read with `read_document` or the document resource, in bytes |
| `COMDIRECT_MCP_CACHE_TTL` | `60` | Seconds the server keeps bank results (accounts, transaction pages, positions, orders, documents) within a session, so continuing a list or a follow-up question does not reload them; `0` disables the cache. Logout clears it |
| `COMDIRECT_MCP_CATEGORIES` | `$XDG_CONFIG_HOME/comdirect-mcp/categories.toml`, else `~/.config/comdirect-mcp/categories.toml` | Category rules file for `summarize_transactions(group_by="category")`; read on every call. Format: [Categorize transactions](../how-to/categorize-transactions.md) |

## Protocol

| Property | Value |
| --- | --- |
| MCP specification | 2026-07-28; older revisions (2025-11-25 and earlier) via version negotiation |
| Transport | stdio |
| Server name / title | `comdirect` / `comdirect` |
| Capabilities used | tools (with annotations and output schemas), elicitation (form) for the login |
| Registry name | `io.github.mad4ms/comdirect-mcp` ([server.json](../../server.json)) |
