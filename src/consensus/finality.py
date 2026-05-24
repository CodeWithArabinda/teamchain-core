# consensus/finality.py
"""
BFT-style finality tracker.

Implements a simple 2-phase commit protocol:
    Phase 1: PRE-VOTE — validators signal support for a block
    Phase 2: COMMIT   — validators commit to a block

A block is finalized when >= 2/3 of active validators COMMIT.

PROTOCOL LAW:
- Deterministic
- One vote per validator per phase per block
- Duplicate and conflicting votes are rejected
- Finalized blocks cannot be reverted

Changing ANY behavior here causes a HARD FORK.
"""

import time
from dataclasses import dataclass, field
from typing import Dict, Set, Optional
from teamchain_shared.constants import FINALITY_NUMERATOR, FINALITY_DENOMINATOR


@dataclass
class VoteRecord:
    """Tracks votes for a single block."""
    block_hash: bytes
    height: int
    prevotes: Set[bytes] = field(default_factory=set)     # validator addresses
    commits: Set[bytes] = field(default_factory=set)      # validator addresses
    created_at: float = field(default_factory=time.time)
    finalized: bool = False


class FinalityTracker:
    """
    Tracks BFT-style votes and determines finality.

    Thread-safe: all mutations should be done under the consensus lock.
    """

    def __init__(self, round_timeout: float = 30.0):
        # block_hash -> VoteRecord
        self._votes: Dict[bytes, VoteRecord] = {}

        # finalized block hashes (set for O(1) lookup)
        self._finalized: Set[bytes] = set()

        # Track which validators voted for which block at each height
        # height -> validator_address -> block_hash (for double-vote detection)
        self._height_votes: Dict[int, Dict[bytes, bytes]] = {}

        # Timeout for each voting round
        self._round_timeout = round_timeout

    # -----------------------------------------------------------------
    # Vote Management
    # -----------------------------------------------------------------

    def add_vote(
        self,
        block_hash: bytes,
        validator_address: bytes,
        vote_type: str,
        height: int = 0,
        total_validators: int = 0,
    ) -> bool:
        """
        Add a vote for a block.

        vote_type: "PREVOTE" or "COMMIT"

        Returns True if vote was accepted, False if rejected
        (duplicate, conflicting, or block already finalized).
        """

        # Already finalized — no more votes needed
        if block_hash in self._finalized:
            return False

        # Check for conflicting votes at the same height
        if height > 0 and vote_type == "COMMIT":
            if not self._check_no_conflict(height, validator_address, block_hash):
                return False  # Conflicting vote detected

        # Get or create vote record
        if block_hash not in self._votes:
            self._votes[block_hash] = VoteRecord(
                block_hash=block_hash,
                height=height,
            )

        record = self._votes[block_hash]

        # Check round timeout
        if time.time() - record.created_at > self._round_timeout:
            return False  # Round expired

        # Apply vote (one vote per validator per phase)
        if vote_type == "PREVOTE":
            if validator_address in record.prevotes:
                return False  # Duplicate
            record.prevotes.add(validator_address)

        elif vote_type == "COMMIT":
            if validator_address in record.commits:
                return False  # Duplicate
            record.commits.add(validator_address)

            # Track height-level votes for double-vote detection
            if height > 0:
                if height not in self._height_votes:
                    self._height_votes[height] = {}
                self._height_votes[height][validator_address] = block_hash

        else:
            return False  # Unknown vote type

        # Check if block can be finalized
        if total_validators > 0:
            self._try_finalize(block_hash, total_validators)

        return True

    def _check_no_conflict(
        self,
        height: int,
        validator_address: bytes,
        block_hash: bytes,
    ) -> bool:
        """
        Check that validator hasn't already voted for a DIFFERENT block
        at the same height.

        Returns True if no conflict, False if conflicting vote exists.
        """

        if height not in self._height_votes:
            return True

        existing_vote = self._height_votes[height].get(validator_address)
        if existing_vote is None:
            return True

        # Conflicting if voting for a different block at same height
        return existing_vote == block_hash

    def _try_finalize(self, block_hash: bytes, total_validators: int) -> None:
        """
        Check if a block has enough COMMIT votes to be finalized.

        Requires >= 2/3 of total validators.
        """

        record = self._votes.get(block_hash)
        if record is None or record.finalized:
            return

        commit_count = len(record.commits)
        threshold = (total_validators * FINALITY_NUMERATOR + FINALITY_DENOMINATOR - 1) // FINALITY_DENOMINATOR

        if commit_count >= threshold:
            record.finalized = True
            self._finalized.add(block_hash)

    # -----------------------------------------------------------------
    # Queries
    # -----------------------------------------------------------------

    def is_finalized(self, block_hash: bytes) -> bool:
        """Check if a block has been finalized."""
        return block_hash in self._finalized

    def get_commit_count(self, block_hash: bytes) -> int:
        """Get the number of COMMIT votes for a block."""
        record = self._votes.get(block_hash)
        return len(record.commits) if record else 0

    def get_prevote_count(self, block_hash: bytes) -> int:
        """Get the number of PRE-VOTE votes for a block."""
        record = self._votes.get(block_hash)
        return len(record.prevotes) if record else 0

    def get_conflicting_validators(self, height: int) -> Set[bytes]:
        """
        Get validators who voted for multiple blocks at the same height.
        Used by slashing logic.
        """

        if height not in self._height_votes:
            return set()

        # This method checks against ALL vote records at this height
        # A validator is conflicting if they appear in commits for 2+ blocks
        validator_blocks: Dict[bytes, Set[bytes]] = {}

        for block_hash, record in self._votes.items():
            if record.height == height:
                for v in record.commits:
                    if v not in validator_blocks:
                        validator_blocks[v] = set()
                    validator_blocks[v].add(block_hash)

        return {v for v, blocks in validator_blocks.items() if len(blocks) > 1}

    # -----------------------------------------------------------------
    # Cleanup
    # -----------------------------------------------------------------

    def cleanup_old_records(self, min_height: int) -> None:
        """Remove vote records below a certain height to save memory."""

        to_remove = []
        for block_hash, record in self._votes.items():
            if record.height < min_height and record.finalized:
                to_remove.append(block_hash)

        for bh in to_remove:
            del self._votes[bh]

        # Clean up height votes
        heights_to_remove = [h for h in self._height_votes if h < min_height]
        for h in heights_to_remove:
            del self._height_votes[h]
