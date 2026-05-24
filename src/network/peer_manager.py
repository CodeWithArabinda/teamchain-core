"""
Peer manager.

NETWORK LAYER (TRANSPORT ONLY):
- Tracks known peers
- Handles safe message dispatch

RULES:
- NO consensus logic
- NO state mutation authority
- NO protocol validation
"""

from threading import Lock
import random
from typing import Dict, Iterable, List

from network.peer import Peer
from network.security.banning import BanManager


class PeerManager:
    """
    Manages peer lifecycle and routing.

    This class:
    - maintains peer registry
    - applies ban policy
    - exposes iteration helpers

    It does NOT:
    - open sockets
    - send bytes
    - validate protocol messages
    """

    def __init__(self, ban_manager: BanManager | None = None):
        self._peers: Dict[str, Peer] = {}
        self._lock = Lock()
        self._ban_manager = ban_manager or BanManager()
    
    # -----------------------------------------------------------------
    # Peer Registry
    # -----------------------------------------------------------------

    def add_peer(self, peer: Peer) -> bool:
        """
        Register a peer.

        Returns False if peer is banned.
        """

        if self._ban_manager.is_banned(peer.peer_id):
            return False

        with self._lock:
            self._peers[peer.peer_id] = peer

        return True

    def remove_peer(self, peer_id: str) -> None:
        with self._lock:
            self._peers.pop(peer_id, None)

    def get_peer(self, peer_id: str) -> Peer | None:
        with self._lock:
            return self._peers.get(peer_id)

    def all_peers(self) -> Iterable[Peer]:
        with self._lock:
            return list(self._peers.values())

    def all_addresses(self) -> List[str]:
        """Return a list of all known peer addresses."""
        with self._lock:
            return [peer.address for peer in self._peers.values()]

    def get_random_addresses(self, count: int) -> List[str]:
        """Return a random subset of known peer addresses."""
        with self._lock:
            addrs = [peer.address for peer in self._peers.values()]
            if len(addrs) <= count:
                return addrs
            return random.sample(addrs, count)

    # -----------------------------------------------------------------
    # Security Integration
    # -----------------------------------------------------------------

    def report_failure(self, peer_id: str) -> None:
        self._ban_manager.report_failure(peer_id)

    def is_banned(self, peer_id: str) -> bool:
        return self._ban_manager.is_banned(peer_id)
