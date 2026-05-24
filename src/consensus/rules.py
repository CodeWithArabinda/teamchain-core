# core/consensus/rules.py
"""
Consensus rules.

PROTOCOL LAW:
- Deterministic
- No state mutation
- No execution
- No networking
- No storage

This module defines WHAT is allowed by the protocol.
Execution is handled elsewhere.

Changing ANY rule here causes a HARD FORK.
"""

from teamchain_shared.constants import (
    MAX_TX_PER_BLOCK,
    MAX_BLOCK_SIZE,
    FINALITY_DEPTH,
)
from teamchain_shared.schemas.block import Block
from core.errors.consensus import (
    ConsensusError,
)


# -------------------------------------------------------------------
# Block-Level Consensus Rules
# -------------------------------------------------------------------

def check_block_tx_count(block: Block) -> None:
    """
    Ensure block does not exceed maximum transaction count.
    """

    if len(block.transactions) > MAX_TX_PER_BLOCK:
        raise ConsensusError("Block exceeds maximum transaction count")


# -------------------------------------------------------------------
# Structural Consensus Rules
# -------------------------------------------------------------------

def check_block_size(encoded_block: bytes) -> None:
    """
    Ensure encoded block size is within protocol limits.

    NOTE:
    - Encoding MUST be canonical
    - Size check is consensus-relevant
    """

    if len(encoded_block) > MAX_BLOCK_SIZE:
        raise ConsensusError("Block exceeds maximum size")


# -------------------------------------------------------------------
# Finality Rules (PoS V2)
# -------------------------------------------------------------------

def is_reorg_allowed(current_height: int, target_height: int) -> bool:
    """
    Determine whether a chain reorganization is allowed.

    In PoS V2, finalized blocks cannot be reverted.
    Reorgs beyond FINALITY_DEPTH are forbidden.
    """

    if current_height - target_height > FINALITY_DEPTH:
        return False

    return True
