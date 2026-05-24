"""
Canonical chain container.

NODE LAYER (NON-AUTHORITATIVE):
- Maintains local view of canonical chain
- Tracks head block and height
- Provides lookup utilities

RULES:
- NO protocol logic
- NO validation
- NO hashing shortcuts
- Uses core utilities ONLY

Changing this file does NOT cause a hard fork,
but bugs here can break a node.
"""

from typing import Dict, Iterable, List, Optional

from teamchain_shared.schemas.block import Block
from teamchain_shared.crypto.hash import hash_bytes
from teamchain_shared.schemas.encoding import encode_block_header, encode_unsigned_transaction


class Chain:
    """
    In-memory canonical chain representation.

    This class:
    - Stores blocks in height order
    - Tracks the canonical head
    - Supports deterministic lookup

    It does NOT:
    - Validate blocks
    - Execute state
    - Choose forks (caller decides)
    """

    def __init__(self, genesis_block: Block):
        # Height-ordered block list
        self._blocks: List[Block] = [genesis_block]

        # Hash → Block index (header hash)
        genesis_hash = hash_bytes(
            encode_block_header(genesis_block.header)
        )
        self._index: Dict[bytes, Block] = {
            genesis_hash: genesis_block
        }
        
        # Transaction Hash (hex) → (block_height, tx_index)
        self._tx_index: Dict[str, tuple[int, int]] = {}

    # -----------------------------------------------------------------
    # Canonical Head Properties
    # -----------------------------------------------------------------

    @property
    def height(self) -> int:
      return self._blocks[-1].header.height


    @property
    def head(self) -> Block:
        return self._blocks[-1]

    @property
    def head_hash(self) -> bytes:
        return hash_bytes(
            encode_block_header(self.head.header)
        )

    # -----------------------------------------------------------------
    # Read-Only Iteration
    # -----------------------------------------------------------------

    def iter_blocks(self) -> Iterable[Block]:
        return iter(self._blocks)

    def iter_blocks_after_genesis(self) -> Iterable[Block]:
        return iter(self._blocks[1:])

    # -----------------------------------------------------------------
    # Mutation (NODE-LOCAL ONLY)
    # -----------------------------------------------------------------





    def append_block(self, block: Block) -> None:
      """
      Append a block to the canonical chain.

      Assumes:
      - Block is already validated
      - Block correctly extends current head
      """

      # Append to ordered list
      self._blocks.append(block)

      # Index by header hash
      block_hash = hash_bytes(
          encode_block_header(block.header)
      )
      self._index[block_hash] = block

      # Index transactions
      for i, tx in enumerate(block.transactions):
          tx_hash = hash_bytes(encode_unsigned_transaction(tx)).hex()
          self._tx_index[tx_hash] = (block.header.height, i)

    def truncate(self, keep_height: int) -> None:
      """
      Truncate the chain to the given height.

      Removes all blocks with height > keep_height.
      Rebuilds the hash index for remaining blocks.

      Used during reorg execution.
      """

      # Keep blocks [0..keep_height]
      self._blocks = self._blocks[:keep_height + 1]

      # Rebuild hash index from scratch
      self._index.clear()
      self._tx_index.clear()
      for block in self._blocks:
          block_hash = hash_bytes(
              encode_block_header(block.header)
          )
          self._index[block_hash] = block
          
          for i, tx in enumerate(block.transactions):
              tx_hash = hash_bytes(encode_unsigned_transaction(tx)).hex()
              self._tx_index[tx_hash] = (block.header.height, i)

    # -----------------------------------------------------------------
    # Lookup Utilities
    # -----------------------------------------------------------------

    def get_block_by_hash(self, block_hash: bytes) -> Optional[Block]:
        return self._index.get(block_hash)

    def get_block_by_height(self, height: int) -> Optional[Block]:
        if height < 0 or height >= len(self._blocks):
            return None
        return self._blocks[height]

    def get_transaction_location(self, tx_hash: str) -> Optional[tuple[int, int]]:
        return self._tx_index.get(tx_hash)
