"""
Peer banning logic.

NETWORK SECURITY (TRANSPORT-LOCAL):
- Tracks peer misbehavior
- Applies ban policy

RULES:
- NO protocol logic
- NO node references
- Deterministic, explicit policy
"""

from typing import Dict


class BanManager:
    """
    Simple deterministic ban manager.

    Policy:
    - Peers accumulate failures
    - After threshold, peer is banned
    - Ban decisions are LOCAL to this node
    """

    def __init__(self, failure_threshold: int = 3):
        if failure_threshold <= 0:
            raise ValueError("failure_threshold must be positive")

        self._failure_threshold = failure_threshold
        self._failures: Dict[str, int] = {}
        self._banned: Dict[str, bool] = {}

    # -----------------------------------------------------------------
    # Ban State
    # -----------------------------------------------------------------

    def is_banned(self, peer_id: str) -> bool:
        return self._banned.get(peer_id, False)

    def ban(self, peer_id: str) -> None:
        """
        Permanently ban a peer.
        """

        self._banned[peer_id] = True

    # -----------------------------------------------------------------
    # Failure Tracking
    # -----------------------------------------------------------------

    def report_failure(self, peer_id: str) -> None:
        """
        Record a peer failure.

        Once failures reach threshold, peer is banned.
        """

        count = self._failures.get(peer_id, 0) + 1
        self._failures[peer_id] = count

        if count >= self._failure_threshold:
            self.ban(peer_id)

    def reset_failures(self, peer_id: str) -> None:
        """
        Clear failure count for a peer.
        """

        self._failures.pop(peer_id, None)
