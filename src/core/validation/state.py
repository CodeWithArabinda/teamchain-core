"""
State validation.

PROTOCOL LAW:
- Deterministic
- No state mutation
- No I/O

- Explicit error taxonomy

Changing validation semantics causes a HARD FORK.
"""

from core.state.state import State
from teamchain_shared.constants import TOTAL_SUPPLY
from core.economics import is_supply_valid
from core.errors.state import (
    StateInvariantViolation,
    NegativeBalance,
    NegativeNonce,
)


# -------------------------------------------------------------------
# State Validation (DETERMINISTIC)
# -------------------------------------------------------------------

def validate_state(state: State) -> None:
    """
    Validate global state invariants.

    Raises StateError subclasses on failure.
    Returns None on success.
    """

    total_distributed = 0

    # ---------------------------------------------------------------
    # Balance & Stake Invariants
    # ---------------------------------------------------------------

    for address, balance in state.balances.items():
        if not isinstance(balance, int):
            raise StateInvariantViolation("Balance must be integer")

        if balance < 0:
            raise NegativeBalance()
        
        total_distributed += balance

        # Check stake consistency for this address
        stake = state.get_stake(address)
        if not isinstance(stake, int):
            raise StateInvariantViolation("Stake must be integer")

        if stake < 0:
            raise StateInvariantViolation(f"Negative stake for {address.hex()}")

        if stake > balance:
            raise StateInvariantViolation(
                f"Stake exceeds balance for {address.hex()}: stake={stake}, balance={balance}"
            )

    # ---------------------------------------------------------------
    # Supply Invariant
    # ---------------------------------------------------------------

    if not is_supply_valid(total_distributed):
        raise StateInvariantViolation(
            f"Supply invariant violation: total={total_distributed}, cap={TOTAL_SUPPLY}"
        )

    # ---------------------------------------------------------------
    # Nonce Invariants
    # ---------------------------------------------------------------

    for address, nonce in state.nonces.items():
        if not isinstance(nonce, int):
            raise StateInvariantViolation("Nonce must be integer")

        if nonce < 0:
            raise NegativeNonce()

    # ---------------------------------------------------------------
    # Account Consistency
    # ---------------------------------------------------------------

    for address in state.nonces.keys():
        if address not in state.balances:
            raise StateInvariantViolation(
                "Nonce exists for address without balance"
            )
