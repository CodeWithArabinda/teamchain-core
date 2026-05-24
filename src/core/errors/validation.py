# core/errors/validation.py
"""
Validation errors.

Raised when blocks or transactions violate rules
before state execution.
"""

from .base import ProtocolError


class ValidationError(ProtocolError):
    code = "VALIDATION_ERROR"


class InvalidTransaction(ValidationError):
    code = "INVALID_TRANSACTION"
    message = "Transaction is invalid"


class InvalidBlock(ValidationError):
    code = "INVALID_BLOCK"
    message = "Block is invalid"


class InvalidSignature(InvalidTransaction):
    code = "INVALID_SIGNATURE"
    message = "Invalid transaction signature"



class NonceError(InvalidTransaction):
    code = "INVALID_NONCE"
    message = "Invalid transaction nonce"


class BalanceError(InvalidTransaction):
    code = "INSUFFICIENT_BALANCE"
    message = "Insufficient balance"


class DuplicateTransaction(InvalidTransaction):
    code = "DUPLICATE_TRANSACTION"
    message = "Transaction already in mempool"


class MempoolFull(ValidationError):
    code = "MEMPOOL_FULL"
    message = "Node mempool is full"
