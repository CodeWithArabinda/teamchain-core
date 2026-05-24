"""
Storage interface.

STORAGE LAYER (NON-AUTHORITATIVE):
- Defines persistence contract ONLY
- No validation
- No consensus logic
- No protocol interpretation

Changing this file does NOT cause a hard fork,
but BREAKS all storage backends if incorrect.
"""

from abc import ABC, abstractmethod
from typing import Iterable, Optional

from teamchain_shared.schemas.block import Block


class BlockStorage(ABC):
    """
    Abstract interface for block persistence.

    Implementations MUST:
    - Store blocks exactly as provided
    - Return blocks exactly as stored
    - Perform NO validation or interpretation
    """

    # -----------------------------------------------------------------
    # Write
    # -----------------------------------------------------------------

    @abstractmethod
    def put_block(self, block: Block) -> None:
        """
        Persist a block.

        Must be append-only from the node's perspective.
        """

        raise NotImplementedError

    # -----------------------------------------------------------------
    # Read
    # -----------------------------------------------------------------

    @abstractmethod
    def get_block_by_height(self, height: int) -> Optional[Block]:
        """
        Retrieve a block by height.

        Returns None if not found.
        """

        raise NotImplementedError

    @abstractmethod
    def get_all_blocks(self) -> Iterable[Block]:
        """
        Return ALL stored blocks.

        Ordering is NOT guaranteed.
        Node is responsible for ordering.
        """

        raise NotImplementedError

    # -----------------------------------------------------------------
    # Introspection
    # -----------------------------------------------------------------

    @abstractmethod
    def highest_block_height(self) -> int:
        """
        Return highest stored block height.

        Returns -1 if storage is empty.
        """

        raise NotImplementedError

    # -----------------------------------------------------------------
    # Lifecycle
    # -----------------------------------------------------------------

    @abstractmethod
    def close(self) -> None:
        """
        Close storage and release resources.
        """

        raise NotImplementedError
