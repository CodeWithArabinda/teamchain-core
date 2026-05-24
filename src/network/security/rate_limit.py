"""
Rate limiting.

NETWORK SECURITY (TRANSPORT-LOCAL):
- Limits peer request rate
- Prevents basic spam / abuse

RULES:
- NO protocol logic
- NO node references
- Time source must be injectable
"""

from collections import defaultdict
from typing import Dict, List


class RateLimiter:
    """
    Sliding-window rate limiter per peer.

    All limits are LOCAL and ADVISORY.
    Exceeding a limit does NOT imply protocol invalidity.
    """

    def __init__(self, limit: int, window_seconds: int):
        if limit <= 0:
            raise ValueError("limit must be positive")
        if window_seconds <= 0:
            raise ValueError("window_seconds must be positive")

        self._limit = limit
        self._window = window_seconds
        self._requests: Dict[str, List[int]] = defaultdict(list)

    # -----------------------------------------------------------------
    # Policy
    # -----------------------------------------------------------------

    def allow(self, peer_id: str, now: int) -> bool:
        """
        Check whether a peer is allowed to perform an action.

        Time MUST be provided by caller.
        Returns False if rate limit exceeded.
        """

        window_start = now - self._window

        timestamps = self._requests[peer_id]

        # Prune old entries
        while timestamps and timestamps[0] <= window_start:
            timestamps.pop(0)

        if len(timestamps) >= self._limit:
            return False

        timestamps.append(now)
        return True

    # -----------------------------------------------------------------
    # Maintenance
    # -----------------------------------------------------------------

    def reset(self, peer_id: str) -> None:
        """
        Clear rate limit state for a peer.
        """

        self._requests.pop(peer_id, None)
