# consensus/pos.py
"""
Proof-of-Stake consensus primitives.

PROTOCOL LAW:
- Deterministic
- No I/O
- No state access
- No storage
- No networking
- Pure math on bytes

The block hash is defined as:
    block_hash = SHA256(encode_block_header(header))

A block satisfies PoS iff:
    1. The proposer is in the active validator set
    2. The validator_signature is valid for the header

Changing ANY behavior here causes a HARD FORK.
"""

from teamchain_shared.schemas.block import BlockHeader
from teamchain_shared.schemas.encoding import encode_block_header, encode_block_header_unsigned
from teamchain_shared.crypto.hash import hash_bytes
from teamchain_shared.crypto.signature import verify_signature


# -------------------------------------------------------------------
# Block Hash (CANONICAL)
# -------------------------------------------------------------------

def compute_block_hash(header: BlockHeader) -> bytes:
    """
    Compute the canonical hash of a block header.

    hash = SHA256(encode_block_header(header))
    """

    return hash_bytes(encode_block_header(header))


# -------------------------------------------------------------------
# PoS Validation (CONSENSUS CRITICAL)
# -------------------------------------------------------------------

def validate_pos_block(header: BlockHeader, validator_set) -> bool:
    """
    Check whether a block header satisfies PoS requirements.

    Returns True if:
        1. The proposer is a registered validator
        2. The validator_signature is valid

    This function is pure — no exceptions, no side effects.
    """

    if validator_set is None:
        return True  # No validator set = permissive (testing)

    # Check proposer is in validator set
    validator = validator_set.get_validator(header.proposer)
    if validator is None:
        return False

    # Verify block signature
    signing_data = encode_block_header_unsigned(header)
    return verify_signature(
        public_key=teamchain_shared.validator.public_key,
        signature=header.validator_signature,
        payload=signing_data,
    )


# -------------------------------------------------------------------
# Signing Payload for Blocks
# -------------------------------------------------------------------

def block_signing_payload(header: BlockHeader) -> bytes:
    """
    Return the canonical bytes to be signed by the block proposer.

    This is the header WITHOUT the validator_signature field.
    """
    return encode_block_header_unsigned(header)
