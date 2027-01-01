# Getting started

In this tutorial you connect your comdirect account to an AI assistant and ask it your first question. It takes
about 15 minutes, most of it at comdirect.

You will:

1. get API access at comdirect,
2. install the server and store your credentials in the OS keychain,
3. add the server to your MCP client,
4. log in with your photoTAN app and ask a question.

> [!NOTE]
> Before you start, read the [privacy explanation](../explanation/privacy-and-security.md): the assistant's model
> receives the data you ask about. A client with a local model keeps it on your machine.

## What you need

- a comdirect account with online banking and the **photoTAN app**
- [uv](https://docs.astral.sh/uv/getting-started/installation/)
- an MCP client, for example Claude Desktop, VS Code with GitHub Copilot, LM Studio, or Ollama with ollmcp

## 1. Get API access at comdirect

1. Log in to the comdirect online banking in your browser.
2. Open **Verwaltung → Entwicklerzugang** and activate access to the comdirect REST API (free for private
   customers). Follow the steps shown there.
3. Note the **Client ID** (starts with `User_`) and the **Client Secret** you receive.
4. Make sure **photoTAN Push** (approval in the app) is activated, ideally as your default TAN method. The MCP
   server supports only this method.

Your login for the API is the same as for the online banking: **Zugangsnummer** and **PIN**.

More details: [Get comdirect API access](../how-to/get-comdirect-api-access.md).

## 2. Install the server and store your credentials

```bash
uv tool install comdirect-mcp==0.7.0 \
  --constraints https://github.com/mad4ms/comdirect-mcp/releases/download/v0.7.0/constraints.txt
```

This fixes the versions of the server and all its dependencies until you
[update](../how-to/install-and-update.md). Then run:

```bash
comdirect-mcp configure
```

Enter the Client ID, Client Secret, Zugangsnummer and PIN. Secret values are not shown while you type. They are
stored in your operating system's keychain (macOS Keychain, Windows Credential Manager, Secret Service on Linux),
not in a file.

## 3. Add the server to your MCP client

The client only needs to know how to start the server; no credentials go into its configuration.

**Claude Desktop**: open *Settings → Developer → Edit Config* and add:

```json
{
  "mcpServers": {
    "comdirect": {
      "command": "comdirect-mcp"
    }
  }
}
```

Restart Claude Desktop. If it does not find the command, use the absolute path that `which comdirect-mcp` prints. For other clients see [Configure MCP clients](../how-to/configure-mcp-clients.md).

## 4. Log in and ask

Ask your assistant:

> Melde dich bei comdirect an und zeig mir meine Konten.

1. The assistant calls the `login` tool. Your phone receives a photoTAN push notification.
2. Approve the login in the photoTAN app.
3. The login completes itself a moment later. If you needed longer than 45 seconds, tell the assistant that you have
   approved the push.
4. The assistant lists your accounts.

Now try:

> Wie haben sich meine Ausgaben im letzten Monat entwickelt?

> Welche Depotposition läuft seit Kauf am schlechtesten?

When you are done, ask the assistant to log out, or just close the client.

## Next steps

- [Use a local model](../how-to/use-a-local-model.md) to keep your data on your machine
- [Tools reference](../reference/tools.md): what the assistant can do
- [Login and sessions](../explanation/login-and-sessions.md): what happens during login
- [Troubleshoot](../how-to/troubleshoot.md) if something does not work
