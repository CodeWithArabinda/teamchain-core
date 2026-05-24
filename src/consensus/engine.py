"""
Consensus execution engine.

PROTOCOL LAW:
- Deterministic
- No I/O
- No storage
- No networking
- No side effects outside returned State

Changing ANY behavior here causes a HARD FORK.
"""

from teamchain_shared.schemas.block import Block
from core.state.state import State
from core.state.transition import apply_block
from core.state.merkle import compute_state_root
from teamchain_shared.crypto.merkle import compute_tx_root
from core.validation.block import validate_block
from consensus.rules import is_reorg_allowed
from core.errors.consensus import ConsensusError


class ConsensusEngine:
    """
    Deterministic consensus executor.
    """

    @staticmethod
    def apply_block(
        block: Block,
        parent_block: Block,
        parent_state: State,
        now: int,
        current_height: int,
        get_block_header_by_height: callable,
        validator_set=None,
    ) -> State:
        """
        Validate and apply a block.

        Returns NEW State if accepted.
        """

        # -----------------------------------------------------------
        # Finality / Reorg Enforcement
        # -----------------------------------------------------------

        if not is_reorg_allowed(current_height, parent_block.header.height):
            raise ConsensusError("Reorganization beyond finality depth")

        # -----------------------------------------------------------
        # Block Validation (NO MUTATION)
        # -----------------------------------------------------------

        validate_block(
            block=block,
            parent_block=parent_block,
            state=parent_state,
            now=now,
            get_block_header_by_height=get_block_header_by_height,
            validator_set=validator_set,
        )

        # -----------------------------------------------------------
        # Deterministic State Transition
        # (coinbase + tx execution happens INSIDE apply_block)
        # -----------------------------------------------------------

        new_state = apply_block(
            state=parent_state,
            block=block,
        )

        # -----------------------------------------------------------
        # State Root Validation (CONSENSUS CRITICAL)
        # -----------------------------------------------------------

        if block.header.height > 0:
            expected_tx_root = compute_tx_root(block.transactions)
            if block.header.tx_root != expected_tx_root:
                raise ConsensusError(f"TX root mismatch: header={block.header.tx_root.hex()} computed={expected_tx_root.hex()}")
                
            expected_root = compute_state_root(new_state)
            if block.header.state_root != expected_root:
                raise ConsensusError(
                    f"State root mismatch: "
                    f"header={block.header.state_root.hex()[:16]}... "
                    f"computed={expected_root.hex()[:16]}..."
                )

        return new_state
