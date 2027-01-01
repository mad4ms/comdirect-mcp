"""Subprocess fixture: the real `comdirect-mcp` command line with its arguments, network and keychain forbidden."""

import os
import socket
import sys
from unittest.mock import patch

import keyring
import requests
import urllib3
from keyring.backend import KeyringBackend


class ForbiddenKeyring(KeyringBackend):
    priority = 1  # type: ignore[assignment]

    def get_password(self, service, username):
        raise RuntimeError("Keychain forbidden in demo mode")

    def set_password(self, service, username, password):
        raise RuntimeError("Keychain forbidden in demo mode")

    def delete_password(self, service, username):
        raise RuntimeError("Keychain forbidden in demo mode")


if __name__ == "__main__":
    keyring.set_keyring(ForbiddenKeyring())
    for name in list(os.environ):
        if name.startswith("COMDIRECT_"):
            del os.environ[name]
    forbidden = RuntimeError("Network forbidden in tests")
    with (
        patch.object(urllib3.PoolManager, "request", side_effect=forbidden),
        patch.object(requests.Session, "request", side_effect=forbidden),
        patch.object(socket, "create_connection", side_effect=forbidden),
    ):
        from comdirect_mcp.cli import main

        main(sys.argv[1:])
