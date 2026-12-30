class ComdirectError(Exception):
    """Base exception for all comdirect API errors."""


class AuthenticationError(ComdirectError):
    pass


class TanError(AuthenticationError):
    pass


class ChallengeStateUnknownError(AuthenticationError):
    """The connection failed while a TAN challenge was requested; comdirect may have started and counted it."""


class TransactionFilterError(ComdirectError):
    """A transaction filter is invalid or cannot be applied to incomplete data."""


class DataError(ComdirectError):
    """An API result is ambiguous or incomplete and cannot be used safely."""


class ReadOnlyViolationError(ComdirectError):
    """A request that is not on the read-only allowlist was stopped before it was sent."""
