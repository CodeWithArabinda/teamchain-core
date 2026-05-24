# consensus/slashing.py
"""
Slashing mechanism.

Detects and penalizes malicious validator behavior:
    1. Double-signing: same validator signs 2 blocks at same height
    2. Conflicting votes: votes for multiple blocks at same height

Penalties:
    - Reduce validator stake by SLASHING_PENALTY_PERCENT
    - Temporarily remove from validator set

PROTOCOL LAW:
- Deterministic
- No I/O
- Evidence-based only

Changing ANY behavior here causes a HARD FORK.
"""

from dataclasses import dataclass
from typing import Dict, List, Set, Optional
from teamchain_shared.constants import SLASHING_PENALTY_PERCENT
from teamchain_shared.schemas.block import BlockHeader
from teamchain_shared.schemas.encoding import encode_block_header
from teamchain_shared.crypto.hash import hash_bytes


@dataclass
class SlashingEvidence:
    """
    Evidence of a slashable offense.
    """
    validator_address: bytes
    offense_type: str           # "DOUBLE_SIGN" or "CONFLICTING_VOTE"
    height: int
    evidence_hash_1: bytes      # first block/vote hash
    evidence_hash_2: bytes      # conflicting block/vote hash
    penalty_amount: int = 0


class SlashingTracker:
    """
    Tracks block signatures and detects slashable offenses.
    """

    def __init__(self):
        # height -> validator_address -> list of block hashes signed
        self._signatures: Dict[int, Dict[bytes, List[bytes]]] = {}

        # Set of already-slashed (validator, height) pairs to prevent double-punishment
        self._slashed: Set[tuple] = set()

        # Pending slashing evidence
        self._pending_evidence: List[SlashingEvidence] = []

    # -----------------------------------------------------------------
    # Evidence Recording
    # -----------------------------------------------------------------

    def record_block_signature(
        self,
        header: BlockHeader,
    ) -> Optional[SlashingEvidence]:
        """
        Record a block signature for a validator at a height.

        Returns SlashingEvidence if double-signing is detected, None otherwise.
        """

        height = header.height
        validator = header.proposer
        block_hash = hash_bytes(encode_block_header(header))

        if height not in self._signatures:
            self._signatures[height] = {}

        if validator not in self._signatures[height]:
            self._signatures[height][validator] = []

        signed_blocks = self._signatures[height][validator]

        # Check for double-signing
        for existing_hash in signed_blocks:
            if existing_hash != block_hash:
                # Double sign detected!
                evidence = SlashingEvidence(
                    validator_address=validator,
                    offense_type="DOUBLE_SIGN",
                    height=height,
                    evidence_hash_1=existing_hash,
                    evidence_hash_2=block_hash,
                )
                self._pending_evidence.append(evidence)
                return evidence

        signed_blocks.append(block_hash)
        return None

    def record_conflicting_vote(
        self,
        validator_address: bytes,
        height: int,
        block_hash_1: bytes,
        block_hash_2: bytes,
    ) -> Optional[SlashingEvidence]:
        """
        Record evidence of conflicting votes detected by finality tracker.
        """

        if block_hash_1 == block_hash_2:
            return None

        key = (validator_address, height)
        if key in self._slashed:
            return None  # Already slashed for this

        evidence = SlashingEvidence(
            validator_address=validator_address,
            offense_type="CONFLICTING_VOTE",
            height=height,
            evidence_hash_1=block_hash_1,
            evidence_hash_2=block_hash_2,
        )
        self._pending_evidence.append(evidence)
        return evidence

    # -----------------------------------------------------------------
    # Penalty Application
    # -----------------------------------------------------------------

    def apply_pending_slashing(self, validator_set) -> List[SlashingEvidence]:
        """
        Apply all pending slashing evidence to the validator set.

        Returns list of applied evidence.
        """

        applied = []

        for evidence in self._pending_evidence:
            key = (evidence.validator_address, evidence.height)
            if key in self._slashed:
                continue

            validator = validator_set.get_validator(evidence.validator_address)
            if validator is None:
                continue

            # Calculate penalty
            penalty = (teamchain_shared.validator.stake * SLASHING_PENALTY_PERCENT) // 100
            evidence.penalty_amount = penalty

            # Apply penalty
            new_stake = teamchain_shared.validator.stake - penalty
            if new_stake < 0:
                new_stake = 0

            validator_set.update_stake(evidence.validator_address, new_stake)

            # Deactivate validator
            validator_set.deactivate_validator(evidence.validator_address)

            # Mark as slashed
            self._slashed.add(key)
            applied.append(evidence)

            print(
                f"[SLASHING] Validator {evidence.validator_address.hex()[:16]} "
                f"slashed {penalty} for {evidence.offense_type} at height {evidence.height}"
            )

        self._pending_evidence.clear()
        return applied

    # -----------------------------------------------------------------
    # Queries
    # -----------------------------------------------------------------

    def has_pending_evidence(self) -> bool:
        """Check if there is pending slashing evidence."""
        return len(self._pending_evidence) > 0

    def get_pending_evidence(self) -> List[SlashingEvidence]:
        """Get all pending evidence."""
        return list(self._pending_evidence)

    def is_slashed(self, validator_address: bytes, height: int) -> bool:
        """Check if a validator was slashed at a given height."""
        return (validator_address, height) in self._slashed

    # -----------------------------------------------------------------
    # Cleanup
    # -----------------------------------------------------------------

    def cleanup_old_records(self, min_height: int) -> None:
        """Remove records below a certain height to save memory."""
        heights_to_remove = [h for h in self._signatures if h < min_height]
        for h in heights_to_remove:
            del self._signatures[h]
