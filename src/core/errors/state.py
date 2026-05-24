# core/errors/state.py
"""
State errors.

Raised when resulting state violates invariants.
"""

from .base import ProtocolError


class StateError(ProtocolError):
    code = "STATE_ERROR"


class NegativeBalance(StateError):
    code = "NEGATIVE_BALANCE"
    message = "State contains a negative balance"


class NegativeNonce(StateError):
    code = "NEGATIVE_NONCE"
    message = "State contains a negative nonce"


class InvalidState(StateError):
    code = "INVALID_STATE"
    message = "State invariants violated"


class InvalidStateTransition(StateError):
    code = "INVALID_STATE_TRANSITION"
    message = "Invalid state transition"


class RollbackError(StateError):
    code = "ROLLBACK_ERROR"
    message = "State rollback failed"
