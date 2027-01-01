# Security Policy

This project handles banking credentials and financial data. Please treat security issues accordingly.

## Reporting a vulnerability

**Do not open a public issue.** Report vulnerabilities privately via
[GitHub private vulnerability reporting](https://github.com/mad4ms/comdirect-mcp/security/advisories/new)
or by email to m@ad4ms.de. You will get an answer within a few days.

Only the latest release is supported with fixes.

## Threat model

`comdirect-mcp` runs locally as a stdio process started by your MCP client. It talks to
`api.comdirect.de` only and has no network listener.

| Asset | Protection |
| --- | --- |
| Credentials (client id/secret, Zugangsnummer, PIN) | Read from the OS keychain, the environment or an explicitly named dotenv file (`COMDIRECT_ENV_FILE`); never logged or returned by tools |
| Session activation | Requires the push TAN to be approved in the photoTAN app (2FA). The TAN never passes through the language model |
| Money | The server uses read-only endpoints only, enforced by an HTTP allowlist (`gate.py`) below the tools. There is no tool that can place orders or transfer money |
| Access tokens | Kept in memory only; refreshed automatically. On `logout` and server shutdown the session is revoked at comdirect: it cannot be extended, the last access token expires within 10 minutes |
| Online banking access | Logins stop after three unconfirmed TAN challenges (comdirect locks at five), two failed confirmations or rejected credentials. The counters survive restarts and only the user can reset them |

## Known risks when used with AI assistants

- **Data leaves your machine.** Account data, transactions and documents are sent to the model
  provider of your MCP client and may end up in logs or telemetry. Use a client with a local model to
  keep them on your machine (see [Use a local model](docs/how-to/use-a-local-model.md)).
- **Prompt injection.** Payment references, counterparty names and documents are third-party
  content. They can contain text that tries to manipulate the assistant. The server marks them as
  untrusted in its instructions, but no model is immune.
- **Personal data.** IBANs (also inside texts) and account numbers are masked by default, names only on request
  (`COMDIRECT_MCP_MASK_NAMES`); amounts and other personal data in payment texts and documents are not.
- **Supply chain.** `uvx comdirect-mcp@0.7.0` pins this package, but not its dependencies. Install it with the
  `constraints.txt` of the release instead ([Install and update](docs/how-to/install-and-update.md)), and review changes
  before upgrading.

## Safeguards in this repository

- Secret scanning with gitleaks in CI and as a pre-commit hook.
- GitHub Actions pinned to commit SHAs, minimal workflow permissions, Dependabot updates.
- Releases via PyPI trusted publishing (OIDC), no long-lived tokens; each release has a `constraints.txt` with the tested
  dependency versions.
- Tests never touch the real API; `scripts/live_check.py` prints structure only, never values.
