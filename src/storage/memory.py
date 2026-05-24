"""
In-memory block storage.

STORAGE LAYER (NON-AUTHORITATIVE):
- Reference implementation
- Used for tests, development, and demos

RULES:
- NO validation
- NO consensus logic
- Append-only semantics from node perspective
"""

from typing import Dict, Iterable, Optional

from teamchain_shared.schemas.block import Block
from storage.interface import BlockStorage


class MemoryBlockStorage(BlockStorage):
    """
    In-memory implementation of BlockStorage.

    This storage:
    - Keeps blocks indexed by height
    - Returns exactly what was stored
    - Is NOT persistent across restarts
    """

    def __init__(self):
        self._blocks: Dict[int, Block] = {}

    # -----------------------------------------------------------------
    # Write
    # -----------------------------------------------------------------

    def put_block(self, block: Block) -> None:
        """
        Persist a block in memory.

        Overwrites existing block at same height if present.
        Node is responsible for preventing corruption.
        """

        height = block.header.height
        self._blocks[height] = block

    # -----------------------------------------------------------------
    # Read
    # -----------------------------------------------------------------

    def get_block_by_height(self, height: int) -> Optional[Block]:
        return self._blocks.get(height)

    def get_all_blocks(self) -> Iterable[Block]:
        """
        Return all stored blocks.

        Ordering is NOT guaranteed.
        """

        return self._blocks.values()

    # -----------------------------------------------------------------
    # Introspection
    # -----------------------------------------------------------------

    def highest_block_height(self) -> int:
        if not self._blocks:
            return -1
        return max(self._blocks.keys())

    # -----------------------------------------------------------------
    # Lifecycle
    # -----------------------------------------------------------------

    def close(self) -> None:
        self._blocks.clear()
