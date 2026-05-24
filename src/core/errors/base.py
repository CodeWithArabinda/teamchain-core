"""
Base protocol error definitions.

All protocol errors MUST inherit from ProtocolError.
Errors are part of consensus semantics and MUST be explicit, stable,
and machine-identifiable.
"""

class ProtocolError(Exception):
    """
    Base class for all protocol-level errors.

    - `code` is a stable, machine-readable identifier
    - `message` is a human-readable explanation

    Changing error codes is a CONSENSUS BREAK.
    """

    code: str = "PROTOCOL_ERROR"
    message: str = "Protocol error"

    def __init__(self, message: str | None = None):
        if message is not None:
            self.message = message
        super().__init__(self.message)

    def __str__(self) -> str:
        return f"[{self.code}] {self.message}"
