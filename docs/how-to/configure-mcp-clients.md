# Configure MCP clients

`comdirect-mcp` is a local stdio server: the client starts it with the command `comdirect-mcp`. These examples
assume that it is installed ([Install and update](install-and-update.md)) and that your credentials are in the OS
keychain ([Manage credentials](manage-credentials.md)), so the configs contain no secrets.

If a client cannot find `comdirect-mcp`, use its absolute path (`which comdirect-mcp`, e.g.
`/Users/you/.local/bin/comdirect-mcp`).

## Claude Desktop

*Settings → Developer → Edit Config* opens `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "comdirect": {
      "command": "comdirect-mcp"
    }
  }
}
```

Restart Claude Desktop after saving.

## Claude Code

```bash
claude mcp add --transport stdio --scope user comdirect -- comdirect-mcp
```

`--scope user` makes the server available in all projects. Check it with `claude mcp list` or `/mcp`.

## VS Code (GitHub Copilot)

1. With **Copilot** selected, run *Chat: Open Customizations* and select *MCP Servers*.
2. Select *Add Server* (**+**) in the *User* group, then *Command (stdio)*.
3. Enter the command `comdirect-mcp` and the server ID `comdirect`.
4. Select *Global*, then *Copilot Global*.

This writes `~/.copilot/mcp-config.json`, which Copilot CLI uses too. You can also edit the file yourself:

```json
{
  "mcpServers": {
    "comdirect": {
      "type": "stdio",
      "command": "comdirect-mcp",
      "args": [],
      "tools": ["*"]
    }
  }
}
```

`.vscode/mcp.json` and the `servers` format belong to VS Code's older *Local* harness, which is deprecated. Its
`${input:...}` prompts for secrets do not work in the new configuration; use the keychain. Reference:
[MCP configuration in VS Code](https://code.visualstudio.com/docs/agents/reference/mcp-configuration).

The server is also listed in the [MCP Registry](https://registry.modelcontextprotocol.io) as
`io.github.mad4ms/comdirect-mcp`; clients with a registry-backed server gallery (e.g. VS Code: *MCP: Browse MCP
Servers*) can install it from there. Such an entry starts the server with `uvx`, so the versions of its dependencies are not fixed.

## LM Studio (local model)

LM Studio runs models on your machine and reads MCP servers from `mcp.json` (*Program* tab in the right sidebar
→ *Install* → *Edit mcp.json*), in the same `mcpServers` format as Claude Desktop:

```json
{
  "mcpServers": {
    "comdirect": {
      "command": "comdirect-mcp"
    }
  }
}
```

See [Use a local model](use-a-local-model.md).

## Ollama (local model)

Ollama needs an MCP client in between; [ollmcp](https://github.com/jonigl/mcp-client-for-ollama) works:

```bash
uvx ollmcp mcp add --scope user comdirect -- comdirect-mcp
uvx ollmcp -m <model>
```

Approve the push in the app; the login then completes itself. Details:
[Use a local model](use-a-local-model.md#with-ollama).

## Other clients

Any MCP client that can start a stdio server works: command `comdirect-mcp`, no arguments.
Alternatives: `python -m comdirect_mcp`, or `uvx comdirect-mcp@0.7.0` without an installation.

## Login dialog support

No dialog is needed: `login` notices when you approve the push in the app. If that takes longer than 45 seconds, tell
the assistant, which then calls `confirm_login`. Only if comdirect does not report the approval, clients with MCP
*elicitation* show a dialog. See [Login and sessions](../explanation/login-and-sessions.md).

## From a source checkout

For development, point the client to the checkout's virtual environment (`uv sync` creates it):

```json
{
  "command": "/path/to/comdirect-mcp/.venv/bin/comdirect-mcp"
}
```

This repository's [.vscode/mcp.json](../../.vscode/mcp.json) does exactly that and loads credentials from `.env`.
