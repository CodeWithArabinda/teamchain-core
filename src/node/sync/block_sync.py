"""
Block synchronization (node layer).

NODE LAYER (NON-AUTHORITATIVE):
- Responsible for loading blocks from storage
- Replays blocks in canonical order
- Does NOT trust storage blindly

RULES:
- NO execution
- NO validation
- NO networking assumptions

This module only PROVIDES blocks.
Execution happens elsewhere.
"""

from typing import Iterable, List

from teamchain_shared.schemas.block import Block


class BlockSync:
    """
    Block loader for node startup and replay.

    Storage is assumed to be:
    - append-only
    - unordered
    - potentially inconsistent

    This class normalizes block order.
    """

    def __init__(self, storage):
        self._storage = storage

    # -----------------------------------------------------------------
    # Block Replay
    # -----------------------------------------------------------------

    def load_blocks(self) -> Iterable[Block]:
        """
        Yield stored blocks in ascending height order,
        excluding genesis (height = 0).

        Assumes:
        - Genesis block is injected separately
        """

        blocks: List[Block] = list(self._storage.get_all_blocks())

        # Deterministic ordering by height
        blocks.sort(key=lambda b: b.header.height)

        for block in blocks:
            if block.header.height == 0:
                continue
            yield block
