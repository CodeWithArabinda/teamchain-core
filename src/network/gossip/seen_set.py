"""
Thread-safe, LRU-bounded deduplication set.

NETWORK LAYER (TRANSPORT ONLY):
- Prevents infinite re-broadcast of blocks and transactions
- O(1) add / contains via OrderedDict
- Evicts oldest entries when capacity is reached

RULES:
- NO consensus logic
- NO protocol logic
- NO node references
"""

import threading
from collections import OrderedDict


class SeenSet:
    """
    LRU deduplication set for block/tx hashes.

    Thread-safe. All operations acquire the internal lock.
    """

    def __init__(self, max_size: int = 10_000):
        if max_size <= 0:
            raise ValueError("max_size must be positive")

        self._max = max_size
        self._set: OrderedDict[bytes, bool] = OrderedDict()
        self._lock = threading.Lock()

    # -----------------------------------------------------------------
    # Public API
    # -----------------------------------------------------------------

    def add(self, item: bytes) -> bool:
        """
        Add an item to the set.

        Returns True if the item is NEW (not previously seen).
        Returns False if the item was already seen.
        """

        with self._lock:
            if item in self._set:
                # Move to end (most recently seen)
                self._set.move_to_end(item)
                return False

            # Evict oldest if at capacity
            if len(self._set) >= self._max:
                self._set.popitem(last=False)

            self._set[item] = True
            return True

    def contains(self, item: bytes) -> bool:
        """Check if item has been seen (without updating LRU order)."""

        with self._lock:
            return item in self._set

    def __len__(self) -> int:
        with self._lock:
            return len(self._set)

    def clear(self) -> None:
        """Remove all entries."""

        with self._lock:
            self._set.clear()
