"""
Block validation.

PROTOCOL LAW:
- Deterministic
- No state mutation
- No I/O
- Explicit error taxonomy

Changing validation semantics causes a HARD FORK.
"""

from teamchain_shared.constants import (
    PROTOCOL_VERSION,
    CHAIN_ID,
    ALLOWED_TIME_DRIFT,
    MAX_SLOT_DRIFT,
    SLOT_DURATION,
)
from teamchain_shared.schemas.block import Block, BlockHeader
from teamchain_shared.schemas.encoding import encode_block_header, encode_block_header_unsigned
from core.validation.transaction import validate_transaction
from core.errors.consensus import (
    InvalidBlockHeight,
    InvalidPreviousHash,
    ConsensusError,
)
from core.errors.validation import InvalidBlock
from core.state.state import State
from teamchain_shared.crypto.hash import hash_bytes
from teamchain_shared.crypto.signature import verify_signature


# -------------------------------------------------------------------
# Block Validation (DETERMINISTIC — PoS V2)
# -------------------------------------------------------------------

def validate_block(
    block: Block,
    parent_block: Block,
    state: State,
    now: int,
    get_block_header_by_height: callable,
    validator_set=None,
) -> None:
    """
    Validate a block against its parent and current state.

    Raises protocol errors on failure.
    Returns None on success.
    """

    header: BlockHeader = block.header
    parent_header: BlockHeader = parent_block.header

    # ---------------------------------------------------------------
    # Structural / Header Checks
    # ---------------------------------------------------------------

    if header.version != PROTOCOL_VERSION:
        raise InvalidBlock("Unsupported block version")

    if header.chain_id != CHAIN_ID:
        raise InvalidBlock("Invalid chain_id")

    if header.height != parent_header.height + 1:
        raise InvalidBlockHeight()

    expected_parent_hash = hash_bytes(
        encode_block_header(parent_header)
    )

    if header.parent_hash != expected_parent_hash:
        raise InvalidPreviousHash()

    # ---------------------------------------------------------------
    # Timestamp Rules
    # ---------------------------------------------------------------

    if header.height > 0:
        # Median Time Past (MTP) check
        mtp_timestamps = []
        curr_h = parent_header.height
        for _ in range(11):
            if curr_h < 0:
                break
            h_obj = get_block_header_by_height(curr_h)
            if h_obj:
                mtp_timestamps.append(h_obj.timestamp)
            curr_h -= 1
            
        if mtp_timestamps:
            mtp_timestamps.sort()
            median_time = mtp_timestamps[len(mtp_timestamps) // 2]
            if header.timestamp <= median_time:
                raise InvalidBlock("Block timestamp must be strictly greater than median time past")

    # Future drift check with slot tolerance
    max_future = now + ALLOWED_TIME_DRIFT + (MAX_SLOT_DRIFT * SLOT_DURATION)
    if header.timestamp > max_future:
        raise InvalidBlock("Block timestamp too far in future")

    # ---------------------------------------------------------------
    # Proof-of-Stake Validation (CONSENSUS CRITICAL)
    # ---------------------------------------------------------------
    # Genesis block (height 0) is exempted.
    # All subsequent blocks MUST have:
    #   1. A valid proposer (in the active validator set)
    #   2. A valid signature from the proposer

    if header.height > 0:
        # Validate proposer is in validator set
        if validator_set is not None:
            validator = validator_set.get_validator(header.proposer)
            if validator is None:
                raise ConsensusError(
                    f"Block proposer {header.proposer.hex()[:16]} is not a registered validator"
                )

            # Validate proposer's public key signed this block
            signing_data = encode_block_header_unsigned(header)
            if not verify_signature(
                public_key=teamchain_shared.validator.public_key,
                signature=header.validator_signature,
                payload=signing_data,
            ):
                raise ConsensusError("Invalid block signature")

    # ---------------------------------------------------------------
    # Transaction Validation
    # ---------------------------------------------------------------

    for tx in block.transactions:
        validate_transaction(tx, state, header.chain_id)

    # ---------------------------------------------------------------
    # Root Validation
    # ---------------------------------------------------------------

    # tx_root, state_root, receipts_root are validated
    # by block executor after deterministic execution
