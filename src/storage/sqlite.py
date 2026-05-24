"""
SQLite-backed block storage.

STORAGE LAYER (NON-AUTHORITATIVE):
- Persists blocks exactly as provided
- No validation
- No protocol interpretation

WAL-STYLE ATOMIC COMMITS (FIX 2):
- Blocks are first written as 'pending' in a commit_log
- After successful in-memory application, they are moved to 'committed'
- On crash recovery, pending entries are replayed or cleaned up

WARNING:
Storage correctness is critical for replay.
"""

import sqlite3
import logging
from typing import Iterable, Optional, List

from teamchain_shared.schemas.block import Block
from teamchain_shared.schemas.block_encoding import encode_block
from teamchain_shared.schemas.block_decoding import decode_block
from storage.interface import BlockStorage

logger = logging.getLogger(__name__)


class SQLiteBlockStorage(BlockStorage):
    """
    SQLite implementation of BlockStorage with WAL-style commit safety.

    Commit protocol:
      1. begin_commit(block)  -> writes block + 'pending' status to commit_log
      2. finalize_commit(h)   -> moves status to 'committed', inserts into blocks table
      3. rollback_commit(h)   -> removes the pending entry (crash recovery)

    On startup, recover_pending() replays or cleans incomplete commits.
    """

    def __init__(self, path: str = "data/chain.db"):
        self._conn = sqlite3.connect(path, check_same_thread=False)
        # Enable WAL mode for better concurrent read performance
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._init_schema()

    # -----------------------------------------------------------------
    # Schema
    # -----------------------------------------------------------------

    def _init_schema(self) -> None:
        cur = self._conn.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS blocks (
                height INTEGER PRIMARY KEY,
                data   BLOB NOT NULL
            )
            """
        )
        # WAL commit log for crash safety
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS commit_log (
                height  INTEGER PRIMARY KEY,
                data    BLOB NOT NULL,
                status  TEXT NOT NULL DEFAULT 'pending'
            )
            """
        )
        self._conn.commit()

    # -----------------------------------------------------------------
    # WAL-Style Atomic Commit (FIX 2)
    # -----------------------------------------------------------------

    def begin_commit(self, block: Block) -> None:
        """
        Phase 1: Write block to commit_log as 'pending'.

        If the process crashes after this but before finalize_commit,
        recover_pending() will detect and handle it on next startup.
        """
        data = encode_block(block)
        cur = self._conn.cursor()
        cur.execute(
            "INSERT OR REPLACE INTO commit_log (height, data, status) VALUES (?, ?, 'pending')",
            (block.header.height, data),
        )
        self._conn.commit()

    def finalize_commit(self, height: int) -> None:
        """
        Phase 2: Atomically move block from pending to committed.

        Both the blocks table insert and the commit_log status update
        happen in a single SQLite transaction -- either both succeed
        or neither does.
        """
        cur = self._conn.cursor()

        # Read pending data
        cur.execute(
            "SELECT data FROM commit_log WHERE height = ? AND status = 'pending'",
            (height,),
        )
        row = cur.fetchone()
        if row is None:
            # Already committed or never started -- idempotent
            return

        data = row[0]

        # Atomic: insert block + mark committed
        cur.execute(
            "INSERT OR REPLACE INTO blocks (height, data) VALUES (?, ?)",
            (height, data),
        )
        cur.execute(
            "UPDATE commit_log SET status = 'committed' WHERE height = ?",
            (height,),
        )
        self._conn.commit()

    def rollback_commit(self, height: int) -> None:
        """
        Abort a pending commit (used during crash recovery if block
        validation fails on replay).
        """
        cur = self._conn.cursor()
        cur.execute(
            "DELETE FROM commit_log WHERE height = ? AND status = 'pending'",
            (height,),
        )
        self._conn.commit()

    def recover_pending(self) -> List[Block]:
        """
        Called on startup: find any blocks left in 'pending' state.

        Returns the list of pending blocks so the node can either
        replay them (if valid) or discard them.
        """
        cur = self._conn.cursor()
        cur.execute(
            "SELECT height, data FROM commit_log WHERE status = 'pending' ORDER BY height ASC"
        )
        pending = []
        for height, data in cur.fetchall():
            try:
                block = decode_block(data)
                pending.append(block)
            except Exception as e:
                logger.warning(f"Corrupt pending block at height {height}, discarding: {e}")
                self.rollback_commit(height)
        return pending

    def cleanup_committed(self) -> None:
        """Remove old committed entries from the commit_log to save space."""
        cur = self._conn.cursor()
        cur.execute("DELETE FROM commit_log WHERE status = 'committed'")
        self._conn.commit()

    # -----------------------------------------------------------------
    # Legacy Write (backward compatible)
    # -----------------------------------------------------------------

    def put_block(self, block: Block) -> None:
        """
        Persist a block (legacy path -- used during replay/bootstrap).

        Overwrites existing block at same height.
        """

        data = encode_block(block)

        cur = self._conn.cursor()
        cur.execute(
            "INSERT OR REPLACE INTO blocks (height, data) VALUES (?, ?)",
            (
                block.header.height,
                data,
            ),
        )
        self._conn.commit()

    # -----------------------------------------------------------------
    # Read
    # -----------------------------------------------------------------

    def get_block_by_height(self, height: int) -> Optional[Block]:
        """
        Retrieve a block by its canonical height.

        Uses the PRIMARY KEY index on height (O(1) B-tree lookup).
        Decodes the stored binary blob using the canonical decoder.

        Returns None if no block exists at the given height.
        """

        cur = self._conn.cursor()
        cur.execute(
            "SELECT data FROM blocks WHERE height = ?",
            (height,),
        )
        row = cur.fetchone()

        if row is None:
            return None

        return decode_block(row[0])

    def get_all_blocks(self) -> Iterable[Block]:
     cur = self._conn.cursor()

     for (data,) in cur.execute(
        "SELECT data FROM blocks ORDER BY height ASC"
     ):
         yield decode_block(data)

    # -----------------------------------------------------------------
    # Reorg Support
    # -----------------------------------------------------------------

    def commit_reorg(self, rollback_above: int, new_block_heights: list) -> None:
        """
        FIX 3 — REORG-SAFE ATOMIC COMMIT:
        Delete the old branch and finalize the new branch in ONE SQLite
        transaction.  Either both succeed or neither does.

        Precondition: begin_commit() has already been called for every
        height in new_block_heights (WAL entries are 'pending').

        Steps (all inside BEGIN...COMMIT):
          1. DELETE blocks above rollback_above        (removes old branch)
          2. DELETE commit_log above rollback_above    (removes stale pending)
          3. For each new height:
               INSERT OR REPLACE INTO blocks (from pending commit_log data)
               UPDATE commit_log status → 'committed'
        """
        cur = self._conn.cursor()
        cur.execute("BEGIN")
        try:
            # 1. Remove old branch from blocks table
            cur.execute("DELETE FROM blocks WHERE height > ?", (rollback_above,))
            # 2. Remove any WAL entries for old branch (could be stale pending)
            cur.execute(
                "DELETE FROM commit_log WHERE height > ? AND status != 'pending'",
                (rollback_above,),
            )

            # 3. Finalize each new block in one atomic sweep
            for height in new_block_heights:
                cur.execute(
                    "SELECT data FROM commit_log WHERE height = ? AND status = 'pending'",
                    (height,),
                )
                row = cur.fetchone()
                if row is None:
                    # Should not happen — caller pre-wrote via begin_commit()
                    raise RuntimeError(
                        f"commit_reorg: no pending WAL entry for height {height}"
                    )
                data = row[0]
                cur.execute(
                    "INSERT OR REPLACE INTO blocks (height, data) VALUES (?, ?)",
                    (height, data),
                )
                cur.execute(
                    "UPDATE commit_log SET status = 'committed' WHERE height = ?",
                    (height,),
                )

            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise

    def delete_blocks_above(self, height: int) -> None:
        """Delete all blocks with height > given value (used during reorg)."""
        cur = self._conn.cursor()
        cur.execute("DELETE FROM blocks WHERE height > ?", (height,))
        cur.execute("DELETE FROM commit_log WHERE height > ?", (height,))
        self._conn.commit()

    # -----------------------------------------------------------------
    # Introspection & Integrity
    # -----------------------------------------------------------------

    def highest_block_height(self) -> int:
        cur = self._conn.cursor()
        cur.execute("SELECT MAX(height) FROM blocks")
        row = cur.fetchone()
        if row is None or row[0] is None:
            return -1
        return int(row[0])

    def verify_integrity(self) -> bool:
        """
        Perform blocking integrity checks on the stored chain.
        - Check that height is strictly sequential (0 to N)
        - Check hash chain continuity (parent_hash matches previous block hash)
        - Check for corrupt blobs (decoding)
        """
        logger.info("Starting storage integrity verification...")
        cur = self._conn.cursor()
        
        # 1. Check for gaps in heights
        cur.execute("SELECT height FROM blocks ORDER BY height ASC")
        heights = [row[0] for row in cur.fetchall()]
        
        if not heights:
            logger.info("Storage is empty, integrity check skipped.")
            return True
            
        if heights[0] != 0:
            logger.error(f"Integrity failure: Chain does not start at height 0 (starts at {heights[0]})")
            return False
            
        for i, h in enumerate(heights):
            if i != h:
                logger.error(f"Integrity failure: Gap in chain at height {i}")
                return False
        
        # 2. Check hash chain continuity (sampling the last 1000 blocks for performance, or all if small)
        # For a full production "verify-all", we should check every block.
        # Given the requirements, we'll do a full check but optimized.
        
        logger.info(f"Verifying hash chain continuity for {len(heights)} blocks...")
        prev_hash = None
        
        from teamchain_shared.crypto.hash import hash_bytes
        from teamchain_shared.schemas.encoding import encode_block_header
        
        for h in heights:
            cur.execute("SELECT data FROM blocks WHERE height = ?", (h,))
            data = cur.fetchone()[0]
            try:
                block = decode_block(data)
            except Exception as e:
                logger.error(f"Integrity failure: Could not decode block at height {h}: {e}")
                return False
                
            if prev_hash is not None:
                if block.header.parent_hash != prev_hash:
                    logger.error(
                        f"Integrity failure: Hash chain broken at height {h}. "
                        f"Expected parent {prev_hash.hex()}, got {block.header.parent_hash.hex()}"
                    )
                    return False
            
            prev_hash = hash_bytes(encode_block_header(block.header))
            
        logger.info("Storage integrity verification successful.")
        return True

    # -----------------------------------------------------------------
    # Lifecycle
    # -----------------------------------------------------------------

    def close(self) -> None:
        self._conn.close()
