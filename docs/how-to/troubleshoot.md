# Troubleshoot

The server logs to stderr. Your MCP client shows these logs: Claude Desktop under *Settings → Developer*, Claude
Code via `/mcp`, VS Code in the *Output* panel (*MCP: List Servers → Show Output*).

## Login

| Message | Cause | Fix |
| --- | --- | --- |
| `Missing credentials: ...` | The listed values are neither in the environment, the keychain nor the file named by `COMDIRECT_ENV_FILE` (a `.env` in the working directory is not read) | `comdirect-mcp configure`, see [Manage credentials](manage-credentials.md) |
| `Primary OAuth failed (HTTP 401)` | Wrong Client ID/Secret, Zugangsnummer or PIN | Check the values; do not retry blindly, repeated failures can lock the access |
| `comdirect offered TAN method M_TAN/P_TAN instead of photoTAN push` | photoTAN Push is not activated, or comdirect ignored the requested method | Activate photoTAN Push and set it as default in the online banking |
| `... TAN challenges were started without a confirmed TAN ...` | Protection against the lock after 5 unconfirmed challenges | Log in once on comdirect.de with a TAN, then run `comdirect-mcp reset-login-limit` in a terminal |
| `comdirect rejected the stored credentials ...` | Wrong Client ID/Secret, Zugangsnummer or PIN; further logins are stopped because repeated wrong PINs lock the access | `comdirect-mcp configure`; with credentials from the environment correct them and run `comdirect-mcp reset-login-limit` |
| `The login counter ... cannot be read/written` | Damaged file or no write access | `comdirect-mcp reset-login-limit`, or set `COMDIRECT_MCP_LOGIN_STATE` to a writable path |
| `No login is waiting for approval, or it has expired` | `confirm_login` without `login`, or more than five minutes after it | Call `login` again when you are ready to approve |
| `Login was not approved by the user. ...` | The dialog was declined, cancelled (some clients cancel without showing it) or submitted without ticking *Freigegeben*; the message names which | Call `login` again only when the user is ready to approve; each attempt counts as an unconfirmed challenge |
| `TAN confirmation failed` | The dialog was confirmed before the push was approved in the app, or the push expired | Approve in the app first, then confirm; call `login` again |
| Dialog approved, but the login reports *declined* | The client sent `decline` | Set `COMDIRECT_MCP_LOG_FILE`, log in once and check the `login round` and `login answer` lines: they show the client, its elicitation capability and its raw answer. A `decline` within milliseconds comes from the client, not from you; the server then waits for `confirm_login` (log line `Client answered decline after ...`). If the client declines later than one second without a dialog, set `COMDIRECT_MCP_SKIP_ELICITATION=1` |
| Login hangs, then the client reports a timeout | `login` waits up to 45 seconds for the approval, and the client gives up earlier | Approve the push, then let the assistant call `confirm_login`; or raise the client's tool timeout |

## During use

| Message | Cause | Fix |
| --- | --- | --- |
| `Not logged in to comdirect. Call the login tool first.` | No session yet, or after `logout` | Let the assistant call `login` |
| `comdirect session is no longer valid` / `token refresh failed` | comdirect ended the session after inactivity | Call `login` again |
| `comdirect API error: HTTP 4xx/5xx` | comdirect rejected or failed the request | Retry later; check the arguments (e.g. an `account_id` from `list_accounts`) |
| `Document is ... bytes, above the limit` | The document exceeds `COMDIRECT_MCP_MAX_DOCUMENT_BYTES` | Raise the limit or download it in the online banking |

## Setup

| Symptom | Fix |
| --- | --- |
| Client cannot start the server (`comdirect-mcp: command not found`) | Use the absolute path in the client config (`which comdirect-mcp`); if your shell does not find it either, run `uv tool update-shell` |
| `No usable OS keychain` when running `configure` | No keychain backend (e.g. Linux without desktop session); use environment variables |
| macOS asks whether Python may access the Keychain | Choose *Always Allow* for the interpreter that runs the server |
| The assistant does not use the tools | Check the server is enabled in the client and the model supports tool calling |

## Still stuck?

Open an [issue](https://github.com/mad4ms/comdirect-mcp/issues/new/choose) with the version, your client and
anonymized logs. Never post credentials or real banking data.
