"""
RocksDB-backed block storage.

STORAGE LAYER (NON-AUTHORITATIVE):
- High-performance persistent storage
- Stores blocks as opaque binary blobs

RULES:
- NO validation
- NO protocol interpretation
- NO ordering guarantees

If RocksDB is unavailable, this module must fail fast.
"""

from typing import Iterable, Optional

try:
    import rocksdb
except ImportError as exc:  # pragma: no cover
    raise RuntimeError("RocksDB is not installed") from exc

from teamchain_shared.schemas.block import Block
from teamchain_shared.schemas.block_encoding import encode_block
from teamchain_shared.schemas.block_decoding import decode_block
from storage.interface import BlockStorage


class RocksDBBlockStorage(BlockStorage):
    """
    RocksDB implementation of BlockStorage.

    Keys:
    - block height (uint64 big-endian)

    Values:
    - opaque canonical block bytes
    """

    def __init__(self, path: str = "data/rocksdb"):
        opts = rocksdb.Options()
        opts.create_if_missing = True
        self._db = rocksdb.DB(path, opts)

    # -----------------------------------------------------------------
    # Write
    # -----------------------------------------------------------------

    def put_block(self, block: Block) -> None:
        key = block.header.height.to_bytes(8, "big", signed=False)
        value = encode_block(block)
        self._db.put(key, value)

    # -----------------------------------------------------------------
    # Read
    # -----------------------------------------------------------------

    def get_block_by_height(self, height: int) -> Optional[Block]:
        key = height.to_bytes(8, "big", signed=False)
        data = self._db.get(key)
        if data is None:
            return None
        return decode_block(data)

    def get_all_blocks(self) -> Iterable[Block]:
        """
        Return all stored blocks.

        Ordering is NOT guaranteed.
        """

        it = self._db.iterkeys()
        it.seek_to_first()

        for key in it:
            data = self._db.get(key)
            if data is None:
                continue
            yield decode_block(data)

    # -----------------------------------------------------------------
    # Introspection
    # -----------------------------------------------------------------

    def highest_block_height(self) -> int:
        it = self._db.iterkeys()
        it.seek_to_last()

        try:
            key = next(it)
        except StopIteration:
            return -1

        return int.from_bytes(key, "big", signed=False)

    # -----------------------------------------------------------------
    # Lifecycle
    # -----------------------------------------------------------------

    def close(self) -> None:
        # RocksDB Python bindings do not require explicit close
        pass
