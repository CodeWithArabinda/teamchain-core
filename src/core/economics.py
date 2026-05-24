"""
core/economics.py
=================
TeamChain PoS — Monetary policy and economic rules.

PROTOCOL LAW:
  - Deterministic across all nodes
  - Integer-only arithmetic (no float64 anywhere)
  - No external dependencies beyond teamchain_shared.constants
  - No randomness; block height is the only clock

⚠️  HARD FORK WARNING
    Changing ANY constant or formula in this file constitutes a hard fork.
    This file defines the money of the protocol.
"""

from teamchain_shared.constants import (
    TOTAL_SUPPLY,
    TOTAL_LOCKED,
    RELEASE_DURATION,
    GRAINS_PER_BLOCK,
    MIN_FEE,
    MIN_VALIDATOR_STAKE,
)

# ===========================================================================
# SECTION 1 — RELEASE (Treasury vesting)
# ===========================================================================

def unlocked_amount(height: int) -> int:
    """
    Total grains released from the treasury up to and including `height`.

    Model:
      - Linear release of TOTAL_LOCKED over RELEASE_DURATION blocks.
      - Before genesis (height < 0) → 0.
      - After the vesting window closes (height >= RELEASE_DURATION) →
        the full TOTAL_LOCKED is considered released.
      - Integer division: any sub-grain remainder from GRAINS_PER_BLOCK
        accumulates implicitly; it is settled at RELEASE_DURATION.

    Deterministic: identical input → identical output on every node.

    Args:
        height: Current canonical chain height (0-indexed).

    Returns:
        Grains unlocked from the treasury at this height.
    """
    if height < 0:
        return 0

    if height >= RELEASE_DURATION:
        return TOTAL_LOCKED

    # Integer multiply — no float involved.
    return GRAINS_PER_BLOCK * height


def newly_unlocked(height: int) -> int:
    """
    Grains released from the treasury specifically at block `height`.

    Defined as the delta between consecutive unlocked_amount values:
        newly_unlocked(h) = unlocked_amount(h) - unlocked_amount(h - 1)

    For every block inside the vesting window this equals GRAINS_PER_BLOCK.
    At height == 0 the delta is measured from the pre-genesis baseline (0).
    After the vesting window closes the delta is 0 (nothing new to release).

    Args:
        height: Current canonical chain height (0-indexed).

    Returns:
        Grains newly released at this specific block.
    """
    if height < 0:
        return 0

    return unlocked_amount(height) - unlocked_amount(height - 1)


# ===========================================================================
# SECTION 2 — REWARDS (Validator compensation)
# ===========================================================================

def validator_reward(height: int, fees: int) -> int:
    """
    Total reward issued to the block proposer at `height`.

    Composition:
        reward = collected transaction fees
               + grains newly released from treasury at this block

    There is no separate block subsidy.  All newly_unlocked coins are
    routed through the proposer reward so the treasury empties deterministically.

    Args:
        height: Current canonical chain height (0-indexed).
        fees:   Sum of transaction fees collected in this block (grains,
                must be a non-negative integer).

    Returns:
        Total grains owed to the block proposer.

    Raises:
        TypeError:  if `fees` is not an int.
        ValueError: if `fees` is negative.
    """
    if not isinstance(fees, int):
        raise TypeError(f"fees must be int, got {type(fees).__name__}")
    if fees < 0:
        raise ValueError(f"fees must be non-negative, got {fees}")

    return fees + newly_unlocked(height)


# ===========================================================================
# SECTION 3 — FEE VALIDATION
# ===========================================================================

def is_fee_valid(fee: int) -> bool:
    """
    Return True iff `fee` is an acceptable transaction fee.

    Rules (consensus-relevant):
      - Must be an exact int (bool subclass rejected — bools are not fees).
      - Must be >= MIN_FEE (the floor defined in constants.py).
      - Floats, None, or any other type → False.

    Args:
        fee: Proposed transaction fee in grains.

    Returns:
        True if the fee satisfies protocol rules.
    """
    # Explicitly reject bool: isinstance(True, int) is True in Python.
    if isinstance(fee, bool):
        return False

    if not isinstance(fee, int):
        return False

    return fee >= MIN_FEE


# ===========================================================================
# SECTION 4 — SUPPLY & STAKE VALIDATION
# ===========================================================================

def is_supply_valid(total_distributed: int) -> bool:
    """
    Return True iff `total_distributed` does not violate the hard supply cap.

    Called by the block-validation layer after applying a block's coinbase
    and fee transfers to assert the invariant:
        Σ(all UTXOs or account balances) <= TOTAL_SUPPLY

    Args:
        total_distributed: Sum of all grains currently in circulation
                           (accounts + treasury remainder), as an int.

    Returns:
        True if the supply invariant holds.
    """
    if not isinstance(total_distributed, int) or isinstance(total_distributed, bool):
        return False

    return 0 <= total_distributed <= TOTAL_SUPPLY


def is_stake_valid(amount: int) -> bool:
    """
    Return True iff `amount` meets the minimum validator stake requirement.

    Rules:
      - Must be an exact int (bool rejected).
      - Must be >= MIN_VALIDATOR_STAKE (defined in constants.py).

    Args:
        amount: Proposed stake in grains.

    Returns:
        True if the stake satisfies protocol rules.
    """
    if isinstance(amount, bool):
        return False

    if not isinstance(amount, int):
        return False

    return amount >= MIN_VALIDATOR_STAKE