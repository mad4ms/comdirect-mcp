"""
Command line entry point.

    comdirect-mcp                   run the MCP server over stdio (what MCP clients start)
    comdirect-mcp --demo            run it with synthetic data, without comdirect account
    comdirect-mcp configure         store the credentials in the OS keychain
    comdirect-mcp configure --delete
    comdirect-mcp reset-login-limit allow logins again after the server stopped them
"""

import argparse
import os
import sys
from getpass import getpass

import keyring
from keyring.errors import KeyringError, PasswordDeleteError

from . import __version__
from .credentials import KEYRING_SERVICE, keyring_get
from .demo import DEMO_ENV
from .exceptions import LoginBlockedError
from .login_guard import LoginGuard

PROMPTS = [
    # (keychain entry, prompt, hide input)
    ("COMDIRECT_CLIENT_ID", "Client ID (Verwaltung > Entwicklerzugang)", False),
    ("COMDIRECT_CLIENT_SECRET", "Client Secret", True),
    ("COMDIRECT_USERNAME", "Zugangsnummer", False),
    ("COMDIRECT_PASSWORD", "PIN", True),
]


def configure(delete: bool = False) -> int:
    try:
        backend = keyring.get_keyring()
        if delete:
            for name, _, _ in PROMPTS:
                try:
                    keyring.delete_password(KEYRING_SERVICE, name)
                except PasswordDeleteError:
                    pass
            print(f"Removed the comdirect credentials from {backend.name}.")
            return 0

        changed = False
        print(f"Storing comdirect credentials in {backend.name}. Press Enter to keep a stored value.")
        for name, label, secret in PROMPTS:
            stored = keyring_get(name)
            prompt = f"{label}{' [stored]' if stored else ''}: "
            value = (getpass(prompt) if secret else input(prompt)).strip()
            if value:
                keyring.set_password(KEYRING_SERVICE, name, value)
                changed = True
            elif not stored:
                print(f"  {name} left empty; set it later or via environment variable.")
    except KeyringError as e:
        print(f"No usable OS keychain ({e}). Use environment variables or a .env file instead.", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nAborted.", file=sys.stderr)
        return 1

    if changed:
        try:
            LoginGuard().credentials_changed()
        except LoginBlockedError as e:
            print(e, file=sys.stderr)
    print("Done. Environment variables still take precedence over the keychain.")
    return 0


def reset_login_limit() -> int:
    print(
        "The server stops logins before comdirect locks your online banking (after 5 TAN challenges without a "
        "confirmed TAN).\nLog in once on comdirect.de and confirm a TAN there first; that resets comdirect's counter."
    )
    try:
        if input("Done? Type yes to allow logins again: ").strip().lower() not in ("yes", "y", "ja", "j"):
            print("Nothing changed.")
            return 1
        LoginGuard().reset()
    except (KeyboardInterrupt, EOFError):
        print("\nAborted.", file=sys.stderr)
        return 1
    except LoginBlockedError as e:
        print(e, file=sys.stderr)
        return 1
    print("Logins are allowed again.")
    return 0


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="comdirect-mcp",
        description="Read-only MCP server for the comdirect banking API. Without a command, runs the server (stdio).",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    demo_help = "serve synthetic demo data: no credentials, no TAN, no connection to comdirect"
    parser.add_argument("--demo", action="store_true", help=demo_help)
    commands = parser.add_subparsers(dest="command")
    serve_parser = commands.add_parser("serve", help="run the MCP server over stdio (default)")
    # SUPPRESS keeps a --demo given before the command.
    serve_parser.add_argument("--demo", action="store_true", default=argparse.SUPPRESS, help=demo_help)
    configure_parser = commands.add_parser("configure", help="store the credentials in the OS keychain")
    configure_parser.add_argument("--delete", action="store_true", help="remove the stored credentials")
    commands.add_parser("reset-login-limit", help="allow logins again after the server stopped them")
    args = parser.parse_args(argv)

    if args.command == "configure":
        if args.demo:
            parser.error("--demo applies to the server, not to configure")
        sys.exit(configure(delete=args.delete))

    if args.command == "reset-login-limit":
        sys.exit(reset_login_limit())

    if args.demo:
        # Read by the server module on import.
        os.environ[DEMO_ENV] = "1"
    from .server import main as serve

    serve()
