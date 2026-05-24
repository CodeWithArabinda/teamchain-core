"""
Peer discovery.

NETWORK LAYER (TRANSPORT ONLY):
- Provides peer addresses to attempt connections
- No sockets
- No protocol logic
- No node references

Discovery is advisory, not authoritative.
"""

from typing import Iterable, List


class DiscoveryService:
    """
    Base discovery service.

    Implementations may include:
    - Static peer lists
    - DNS seeds
    - File-based bootstrap

    This class ONLY returns addresses.
    Connection attempts happen elsewhere.
    """

    def discover(self) -> Iterable[str]:
        """
        Return iterable of peer addresses (e.g. host:port).

        Ordering is NOT guaranteed.
        Duplicates are allowed and handled by caller.
        """

        raise NotImplementedError


class StaticDiscovery(DiscoveryService):
    """
    Static peer discovery.

    Used for:
    - bootstrapping
    - private networks
    - testing
    """

    def __init__(self, peers: List[str] | None = None):
        self._peers = peers or []

    def discover(self) -> Iterable[str]:
        return list(self._peers)


class SeedDiscovery(DiscoveryService):
    """
    Discovery via trusted seed nodes.
    """

    def __init__(self, seeds: List[str] | None = None):
        self._seeds = seeds or [
            "seed-us.teamchain.io:10001",
            "seed-eu.teamchain.io:10001",
            "seed-asia.teamchain.io:10001",
        ]

    def discover(self) -> Iterable[str]:
        return list(self._seeds)
