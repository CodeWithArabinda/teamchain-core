"""
Transaction validation.

PROTOCOL LAW:
- Deterministic
- No state mutation
- No I/O
- Explicit error taxonomy

Changing validation semantics causes a HARD FORK.
"""

from teamchain_shared.constants import PROTOCOL_VERSION, MIN_FEE
from typing import Optional
from teamchain_shared.schemas.transaction import Transaction
from teamchain_shared.schemas.encoding import encode_unsigned_transaction
from teamchain_shared.crypto.address import public_key_to_address
from teamchain_shared.crypto.signature import verify_signature
from core.errors.validation import (
    InvalidTransaction,
    InvalidSignature,
    NonceError,
    BalanceError,
    ValidationError,
)
from core.state.state import State


# -------------------------------------------------------------------
# Transaction Validation (DETERMINISTIC)
# -------------------------------------------------------------------

def validate_transaction(
    tx: Transaction, 
    state: State, 
    chain_id: int,
    expected_nonce: Optional[int] = None,
) -> None:
    """
    Validate a transaction against protocol rules and current state.
    
    If expected_nonce is provided, it overrides the one from state 
    (useful for mempool validation of sequential TXs).

    Raises a ValidationError subclass on failure.
    Returns None on success.
    """

    # ---------------------------------------------------------------
    # Structural / Version Checks
    # ---------------------------------------------------------------

    if tx.version != PROTOCOL_VERSION:
        raise InvalidTransaction("unsupported_tx_version")

    if tx.chain_id != chain_id:
        raise InvalidTransaction("invalid_chain_id")

    # ---------------------------------------------------------------
    # Public Key -> Address Binding
    # ---------------------------------------------------------------

    derived_address = public_key_to_address(tx.public_key)
    if derived_address != tx.sender:
        raise InvalidTransaction("sender_public_key_mismatch")

    # ---------------------------------------------------------------
    # Signature Verification
    # ---------------------------------------------------------------

    payload = encode_unsigned_transaction(tx)
    sig_valid = verify_signature(tx.public_key, tx.signature, payload)
    
    if not sig_valid:
        raise InvalidSignature()

    # ---------------------------------------------------------------
    # Nonce Validation
    # ---------------------------------------------------------------

    actual_expected_nonce = expected_nonce if expected_nonce is not None else state.get_nonce(tx.sender)
    
    if tx.nonce != actual_expected_nonce:
        raise NonceError(f"Invalid transaction nonce (expected {actual_expected_nonce}, got {tx.nonce})")

    # ---------------------------------------------------------------
    # Balance Validation (CRITICAL: Only available balance can be spent)
    # ---------------------------------------------------------------

    available = state.get_available(tx.sender)
    total_cost = tx.value + tx.fee

    if available < total_cost:
        raise BalanceError(f"Insufficient available balance. Total cost: {total_cost}, available: {available} (total balance: {state.get_balance(tx.sender)})")
