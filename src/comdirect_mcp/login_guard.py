"""
Protection against locking the online access, kept on disk.

comdirect locks the access after five TAN challenges without a confirmed TAN in between, and after repeated wrong
TANs or PINs. MCP clients start a new server process for every session, so counters in memory would start at zero
each time. The file holds two counters and a flag, never credentials or account data.
"""

import json
import os
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path

from .exceptions import LoginBlockedError

STATE_ENV = "COMDIRECT_MCP_LOGIN_STATE"

# The server stops well before comdirect's limits.
MAX_UNCONFIRMED_CHALLENGES = 3
# It is not documented whether confirming a push that was not approved counts as a wrong TAN.
MAX_FAILED_CONFIRMATIONS = 2

RESET_COMMAND = "comdirect-mcp reset-login-limit"


@dataclass(frozen=True)
class _State:
    unconfirmed_challenges: int = 0
    failed_confirmations: int = 0
    credentials_rejected: bool = False


def state_path() -> Path:
    if path := os.environ.get(STATE_ENV):
        return Path(path).expanduser()
    state_home = os.environ.get("XDG_STATE_HOME") or "~/.local/state"
    return Path(state_home).expanduser() / "comdirect-mcp" / "login.json"


class LoginGuard:
    """Counts login attempts across server processes. Every failure to read or write the file blocks the login."""

    @property
    def _path(self) -> Path:
        return state_path()

    def check(self) -> None:
        """Raises LoginBlockedError if another login could lock the access."""
        state = self._read()
        if state.credentials_rejected:
            raise LoginBlockedError(
                "comdirect rejected the stored credentials, so this server starts no further logins: repeated wrong "
                "PINs lock the access. Ask the user to run `comdirect-mcp configure`, or, if the credentials come "
                f"from the environment, to correct them and run `{RESET_COMMAND}`."
            )
        if (
            state.unconfirmed_challenges >= MAX_UNCONFIRMED_CHALLENGES
            or state.failed_confirmations >= MAX_FAILED_CONFIRMATIONS
        ):
            raise LoginBlockedError(
                f"{state.unconfirmed_challenges} TAN challenges were started without a confirmed TAN. comdirect locks "
                "the online banking access after 5, so this server starts no further logins. Ask the user to log in "
                f"once on comdirect.de with a TAN (this resets comdirect's counter) and then to run `{RESET_COMMAND}` "
                "in a terminal."
            )

    def challenge_requested(self) -> None:
        state = self._read()
        self._write(replace(state, unconfirmed_challenges=state.unconfirmed_challenges + 1))

    def challenge_not_started(self) -> None:
        """Takes back `challenge_requested` if comdirect certainly started none."""
        state = self._read()
        self._write(replace(state, unconfirmed_challenges=max(0, state.unconfirmed_challenges - 1)))

    def confirmation_failed(self) -> None:
        state = self._read()
        self._write(replace(state, failed_confirmations=state.failed_confirmations + 1))

    def credentials_rejected(self) -> None:
        self._write(replace(self._read(), credentials_rejected=True))

    def credentials_changed(self) -> None:
        state = self._read()
        if state.credentials_rejected:
            self._write(replace(state, credentials_rejected=False))

    def reset(self) -> None:
        self._write(_State())

    def _read(self) -> _State:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            state = _State(**{field.name: data[field.name] for field in fields(_State)})
            if type(state.credentials_rejected) is bool and all(
                type(count) is int and count >= 0
                for count in (state.unconfirmed_challenges, state.failed_confirmations)
            ):
                return state
        except FileNotFoundError:
            return _State()
        except (OSError, ValueError, KeyError, TypeError):
            pass
        raise LoginBlockedError(
            f"The login counter {self._path} cannot be read, so it is unknown whether another login is safe. Ask the "
            f"user to run `{RESET_COMMAND}`."
        )

    def _write(self, state: _State) -> None:
        temporary = self._path.with_name(f"{self._path.name}.{os.getpid()}.tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            temporary.write_text(json.dumps(asdict(state)), encoding="utf-8")
            temporary.replace(self._path)
        except OSError as e:
            raise LoginBlockedError(
                f"The login counter {self._path} cannot be written ({e.strerror}). Set {STATE_ENV} to a writable path."
            ) from e
