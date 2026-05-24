"""
Orphan block pool.

NODE LAYER (NON-AUTHORITATIVE):
- Stores blocks whose parent hash is not yet in our chain
- Provides lookup by parent hash for resolution
- FIFO eviction when capacity is reached

RULES:
- NO consensus logic
- NO validation
- NO networking
"""

import threading
import time
from collections import OrderedDict, defaultdict
from typing import Dict, List, Optional

from teamchain_shared.schemas.block import Block


class OrphanPool:
    """
    Thread-safe orphan block storage.

    Blocks are indexed by their own hash AND by their parent hash,
    enabling fast resolution when a parent block arrives.
    """

    def __init__(self, max_size: int = 256, max_age_seconds: int = 300):
        self._max_size = max_size
        self._max_age = max_age_seconds

        # block_hash → (Block, timestamp)
        self._orphans: OrderedDict[bytes, tuple] = OrderedDict()

        # parent_hash → [block_hash, ...]
        self._by_parent: Dict[bytes, List[bytes]] = defaultdict(list)

        self._lock = threading.Lock()

    # -----------------------------------------------------------------
    # Write Operations
    # -----------------------------------------------------------------

    def add(self, block: Block, block_hash: bytes) -> bool:
        """
        Add a block to the orphan pool.

        Returns True if added, False if already present.
        """

        with self._lock:
            if block_hash in self._orphans:
                return False

            # Evict oldest if at capacity
            while len(self._orphans) >= self._max_size:
                self._evict_oldest()

            now = time.time()
            self._orphans[block_hash] = (block, now)

            parent_hash = block.header.parent_hash
            self._by_parent[parent_hash].append(block_hash)

            return True

    def remove(self, block_hash: bytes) -> Optional[Block]:
        """
        Remove and return a block from the orphan pool.

        Returns None if not found.
        """

        with self._lock:
            return self._remove_unlocked(block_hash)

    # -----------------------------------------------------------------
    # Read Operations
    # -----------------------------------------------------------------

    def get_children(self, parent_hash: bytes) -> List[Block]:
        """
        Get all orphan blocks whose parent_hash matches.

        Returns a list of Block objects (does NOT remove them).
        """

        with self._lock:
            child_hashes = self._by_parent.get(parent_hash, [])
            result = []
            for h in child_hashes:
                entry = self._orphans.get(h)
                if entry is not None:
                    result.append(entry[0])
            return result

    def has(self, block_hash: bytes) -> bool:
        """Check if a block hash is in the orphan pool."""

        with self._lock:
            return block_hash in self._orphans

    def __len__(self) -> int:
        with self._lock:
            return len(self._orphans)

    # -----------------------------------------------------------------
    # Maintenance
    # -----------------------------------------------------------------

    def prune_expired(self) -> int:
        """
        Remove orphans older than max_age_seconds.

        Returns the number of orphans pruned.
        """

        now = time.time()
        pruned = 0

        with self._lock:
            expired = [
                bh for bh, (_, ts) in self._orphans.items()
                if now - ts > self._max_age
            ]
            for bh in expired:
                self._remove_unlocked(bh)
                pruned += 1

        return pruned

    def clear(self) -> None:
        """Remove all orphans."""

        with self._lock:
            self._orphans.clear()
            self._by_parent.clear()

    # -----------------------------------------------------------------
    # Internal
    # -----------------------------------------------------------------

    def _evict_oldest(self) -> None:
        """Evict the oldest orphan (FIFO). Must hold lock."""

        if not self._orphans:
            return

        oldest_hash, (oldest_block, _) = next(iter(self._orphans.items()))
        self._remove_unlocked(oldest_hash)

    def _remove_unlocked(self, block_hash: bytes) -> Optional[Block]:
        """Remove a block without acquiring the lock. Caller must hold lock."""

        entry = self._orphans.pop(block_hash, None)
        if entry is None:
            return None

        block, _ = entry
        parent_hash = block.header.parent_hash

        # Clean up parent index
        parent_list = self._by_parent.get(parent_hash, [])
        if block_hash in parent_list:
            parent_list.remove(block_hash)
            if not parent_list:
                self._by_parent.pop(parent_hash, None)

        return block
