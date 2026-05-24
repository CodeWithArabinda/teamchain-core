"""
Peer representation.

NETWORK LAYER (TRANSPORT ONLY):
- Represents a remote peer
- Holds connection metadata only

RULES:
- NO sockets
- NO protocol logic
- NO state or consensus authority
"""

from dataclasses import dataclass
from typing import Optional


@dataclass
class Peer:
    """
    Immutable peer identity + mutable connection metadata.

    A Peer is UNTRUSTED by default.
    """

    # Stable identity (node ID / public key hash / etc.)
    peer_id: str

    # Network address (ip:port, multiaddr, etc.)
    address: str

    # Connection metadata (seconds since epoch)
    connected_at: int
    last_seen: int

    # Security flags (network-local only)
    banned: bool = False

    # Optional metadata
    agent: Optional[str] = None

    # -------------------------------------------------
    # Mutations (network-local only)
    # -------------------------------------------------

    def mark_seen(self, now: int) -> None:
        """
        Update last-seen timestamp.
        Time source MUST be injected by caller.
        """

        self.last_seen = now
