# core/state/merkle.py
"""
Deterministic state Merkle root computation.

PROTOCOL LAW:
- Deterministic
- No I/O
- No state mutation
- No external libraries
- Pure math on bytes

The state root is a binary Merkle tree over ALL accounts
in sorted (deterministic) address order.

Leaf encoding:
    leaf = SHA256(address(20) || balance_u64_be(8) || nonce_u64_be(8) || stake_u64_be(8))

Tree construction:
    - Leaves are sorted by address (lexicographic bytes order)
    - If leaf count is odd, the last leaf is duplicated
    - Internal nodes: SHA256(left || right)
    - Empty tree: 32 zero bytes

FIX 1 — DETERMINISM:
    - All numeric fields are validated as non-negative int before packing.
    - validator_root binding uses `is not None` (not truthiness) so that
      an all-zero validator_root is still applied, preventing a split where
      nodes with zero-hash validator roots diverge from nodes that skip it.
    - Values are clamped to u64 range; overflow raises immediately rather
      than producing a silent wrong hash on some Python builds.

Changing ANY behavior here causes a HARD FORK.
"""

from typing import List

from teamchain_shared.crypto.hash import hash_bytes
from core.state.state import State


# -------------------------------------------------------------------
# Leaf Encoding (CANONICAL)
# -------------------------------------------------------------------

EMPTY_ROOT = b"\x00" * 32


# Maximum value encodable in a u64 field (8 bytes big-endian)
_U64_MAX: int = (1 << 64) - 1
_U128_MAX: int = (1 << 128) - 1


def _pack_u64(value: int, label: str) -> bytes:
    """
    FIX 1 — DETERMINISM GUARD:
    Validate that `value` is a non-negative plain int that fits in u64
    before packing.  Any violation raises immediately so divergence is
    caught at the consensus boundary, not silently hashed differently.
    """
    if not isinstance(value, int) or isinstance(value, bool):
        raise TypeError(f"state_root: {label} must be int, got {type(value).__name__}")
    if value < 0 or value > _U64_MAX:
        raise OverflowError(f"state_root: {label}={value} out of u64 range [0, {_U64_MAX}]")
    return value.to_bytes(8, "big")


def _pack_u128(value: int, label: str) -> bytes:
    if not isinstance(value, int) or isinstance(value, bool):
        raise TypeError(f"state_root: {label} must be int, got {type(value).__name__}")
    if value < 0 or value > _U128_MAX:
        raise OverflowError(f"state_root: {label}={value} out of u128 range [0, {_U128_MAX}]")
    return value.to_bytes(16, "big")


def encode_account_leaf(address: bytes, balance: int, nonce: int, stake: int) -> bytes:
    """
    Encode a single account into a Merkle leaf.

    leaf_data = address(20) || balance_u128_be(16) || nonce_u64_be(8) || stake_u128_be(16)
    leaf_hash = SHA256(leaf_data)

    This is deterministic and canonical.
    All numeric arguments are validated by _pack_u64 or _pack_u128.
    """

    leaf_data = (
        address +
        _pack_u128(balance, "balance") +
        _pack_u64(nonce,   "nonce") +
        _pack_u128(stake,   "stake")
    )

    return hash_bytes(leaf_data)


# -------------------------------------------------------------------
# Binary Merkle Tree (CANONICAL)
# -------------------------------------------------------------------

def merkle_root(leaves: List[bytes]) -> bytes:
    """
    Compute binary Merkle root from a list of 32-byte leaf hashes.

    Rules:
    - Empty list → 32 zero bytes
    - Single leaf → that leaf hash
    - Odd count → duplicate last leaf
    - Internal node = SHA256(left || right)

    Returns 32-byte root hash.
    """

    if not leaves:
        return EMPTY_ROOT

    # Work on a copy to avoid mutating caller's list
    level = list(leaves)

    while len(level) > 1:
        # Duplicate last if odd
        if len(level) % 2 != 0:
            level.append(level[-1])

        next_level: List[bytes] = []
        for i in range(0, len(level), 2):
            parent = hash_bytes(level[i] + level[i + 1])
            next_level.append(parent)

        level = next_level

    return level[0]


# -------------------------------------------------------------------
# State Root Computation (CONSENSUS CRITICAL)
# -------------------------------------------------------------------

def compute_state_root(state: State, validator_root: bytes = None) -> bytes:
    """
    Compute the deterministic Merkle root of the entire state.

    1. Collect ALL addresses that have any balance, nonce, or stake
    2. Sort addresses lexicographically (bytes order)
    3. Encode each account as a leaf
    4. Compute binary Merkle root
    5. Optionally bind validator_root if passed.

    Returns 32-byte state root.
    """

    # Collect all known addresses (union of balance, nonce and stake maps)
    all_addresses = set(state.balances.keys()) | set(state.nonces.keys()) | set(state.stakes.keys())

    # Sort deterministically (bytes are compared lexicographically)
    sorted_addresses = sorted(all_addresses)

    # Build leaf hashes
    leaves: List[bytes] = []
    for addr in sorted_addresses:
        balance = state.get_balance(addr)
        nonce = state.get_nonce(addr)
        stake = state.get_stake(addr)
        leaf = encode_account_leaf(addr, balance, nonce, stake)
        leaves.append(leaf)

    base_root = merkle_root(leaves)

    # FIX 1 — DETERMINISM: use `is not None` so an all-zero validator_root
    # (32 null bytes) is still applied.  Truthiness check `if validator_root`
    # would silently skip it, causing state_root divergence between nodes
    # that have a zero validator root and those that have no root at all.
    if validator_root is not None:
        if len(validator_root) != 32:
            raise ValueError(
                f"validator_root must be 32 bytes, got {len(validator_root)}"
            )
        return hash_bytes(base_root + validator_root)

    return base_root
