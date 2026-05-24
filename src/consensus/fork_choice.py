"""
Fork choice rule.

PROTOCOL LAW:
- Deterministic
- Pure (no I/O, no storage, no networking)
- No timestamps, no local ordering

Determines which chain is canonical when multiple valid forks exist.
Changing ANY behavior here causes a HARD FORK.

FIX 6 — FORK CHOICE HARDENING:
The three selection criteria below are NORMATIVE and ordered strictly:
  1. Highest finalized block height   (safety: don't throw away finality)
  2. Highest cumulative stake-weight  (if weights provided) OR longest chain
  3. Lexicographically smallest head hash  (deterministic tie-break)

Rule 3 eliminates ALL remaining ambiguity.  No two distinct blocks can
have the same hash, so this is a total order over chains.
"""

from typing import Dict, Sequence, Optional

from teamchain_shared.schemas.block import Block
from teamchain_shared.crypto.hash import hash_bytes
from teamchain_shared.schemas.encoding import encode_block_header
from core.errors.consensus import ConsensusError


# -------------------------------------------------------------------
# Fork Choice (DETERMINISTIC — PoS V2)
# -------------------------------------------------------------------
# CRITERIA (ORDERED, NORMATIVE):
#   1. Highest finalized block height in the chain
#   2a. Highest cumulative stake-weight (if weights dict is provided)
#   2b. Longest chain / highest head height (fallback when no weights)
#   3. Lexicographically smallest head hash (tie-break — always unique)


def choose_preferred_chain(
    chains: Sequence[Sequence[Block]],
    finalized_blocks: Optional[set] = None,
    chain_weights: Optional[Dict[bytes, int]] = None,
) -> Sequence[Block]:
    """
    Select the canonical chain from multiple valid candidate chains.

    Parameters
    ----------
    chains          : candidate chain sequences (non-empty)
    finalized_blocks: set of block hashes considered finalized
    chain_weights   : optional map of head_hash -> cumulative stake-weight.
                      When provided, criterion 2 uses weight instead of height.
                      This allows a validator-stake-weighted fork choice rule
                      without requiring a full chain scan at call time.

    RULES (ORDERED, NORMATIVE):
    1. Prefer the chain with the highest finalized block height
    2. If finalized heights are equal:
         (a) if chain_weights provided: prefer highest cumulative weight
         (b) otherwise: prefer longest chain (highest head height)
    3. If still equal, prefer the chain whose head block hash is
       lexicographically smallest (deterministic tie-break — always unique).

    Local arrival time, peer identity, or node preference
    MUST NOT influence this decision.

    FIX 6 — CORRECTNESS:
    - chain_sort_key is computed ONCE per candidate (no repeated hashing).
    - Hash inversion for tie-breaking via byte complement is correct.
    - chain_weights support added for stake-weighted fork choice without
      changing the deterministic fallback behavior when no weights provided.
    """

    if not chains:
        raise ConsensusError("No candidate chains provided")

    finalized = finalized_blocks or set()
    weights = chain_weights or {}

    def chain_sort_key(chain: Sequence[Block]):
        """
        Returns a comparable tuple:
          (highest_finalized, secondary_score, inverted_head_hash)

        max() over this tuple selects the preferred chain by criteria 1->3.
        inverted_head_hash ensures max() picks the SMALLEST original hash.
        """
        if not chain:
            raise ConsensusError("Empty chain candidate")

        head = chain[-1].header
        # Compute head hash once — used for both weight lookup and tie-break
        head_hash = hash_bytes(encode_block_header(head))

        # Criterion 1: highest finalized block in this chain
        highest_finalized = 0
        for block in chain:
            block_hash = hash_bytes(encode_block_header(block.header))
            if block_hash in finalized:
                highest_finalized = max(highest_finalized, block.header.height)

        # Criterion 2: stake weight (if provided) else chain height
        # FIX 6: weight allows stake-weighted fork choice; height is the
        # safe fallback that preserves existing deterministic behavior.
        secondary = weights.get(head_hash, head.height)

        # Criterion 3: invert hash bytes so max() picks smallest original hash
        inverted = bytes(0xFF - b for b in head_hash)

        return (highest_finalized, secondary, inverted)

    preferred = max(chains, key=chain_sort_key)
    return preferred
