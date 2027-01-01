# Install and update

```bash
uv tool install comdirect-mcp==0.7.0 \
  --constraints https://github.com/mad4ms/comdirect-mcp/releases/download/v0.7.0/constraints.txt
```

This creates a separate environment for `comdirect-mcp` and puts the command on your `PATH`. If your shell does not
find it, run `uv tool update-shell` and open a new terminal.

## Why not only `uvx`

`uvx comdirect-mcp@0.7.0` pins this package, but not its dependencies: uv looks up their newest matching versions
whenever it builds the environment again, for example after its cache was cleared. The server would then run with
versions nobody tested with this release, although your configuration did not change. For software that handles banking
credentials, a fixed installation is the better choice:

- `constraints.txt` is attached to every release from 0.7.0 on. It is exported from the `uv.lock` the tests ran with.
- The environment stays as it is until you install another version.

uv applies the versions in this file, but does not check the hashes it contains. To enforce them, install into your own
environment (on Windows, `python` is in `.venv\Scripts`):

```bash
uv venv comdirect-mcp-env
uv pip install --python comdirect-mcp-env --require-hashes -r constraints.txt
uv pip install --python comdirect-mcp-env --no-deps comdirect-mcp==0.7.0
```

`uvx` is fine for the demo mode, which uses no credentials.

## Update

Read the [changelog](../../CHANGELOG.md), then run the install command with the new version in both places: after
`comdirect-mcp==` and in the address of `constraints.txt`. Restart the MCP client. Your client configuration and the
stored credentials stay valid.

A fixed installation also receives no security fixes on its own, so check for new releases from time to time.

## Switch from `uvx`

Install as above, then replace `uvx` and its arguments in the client configuration with the command `comdirect-mcp`. In
Claude Code, remove the old entry first:

```bash
claude mcp remove --scope user comdirect
```

The credentials in the keychain are kept. macOS may ask once more whether Python may read them.

## Uninstall

```bash
comdirect-mcp configure --delete   # removes the credentials from the keychain
uv tool uninstall comdirect-mcp
```
