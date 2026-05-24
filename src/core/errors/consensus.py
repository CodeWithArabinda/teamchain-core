# core/errors/consensus.py
"""
Consensus errors.

Raised when protocol consensus rules are violated.
These errors indicate fork-risk conditions.
"""

from .base import ProtocolError


class ConsensusError(ProtocolError):
    """Base class for consensus-related errors."""

    code = "CONSENSUS_ERROR"
    message = "Consensus error"


class InvalidBlockHeight(ConsensusError):
    code = "INVALID_BLOCK_HEIGHT"
    message = "Block height is invalid"


class InvalidPreviousHash(ConsensusError):
    code = "INVALID_PREVIOUS_HASH"
    message = "Previous block hash mismatch"


class InvalidBlockReward(ConsensusError):
    code = "INVALID_BLOCK_REWARD"
    message = "Block reward is invalid"


class InvalidProofOfWork(ConsensusError):
    code = "INVALID_PROOF_OF_WORK"
    message = "Block does not satisfy proof-of-work requirement"
