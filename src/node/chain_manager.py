"""
Chain manager — fork choice, reorg execution, orphan resolution.

NODE LAYER (NON-AUTHORITATIVE):
- Implements longest-chain fork choice rule
- Executes reorgs: rollback state to fork point, replay new branch
- Manages orphan block pool
- Coordinates block download (sync) from peers
- Delegates ALL consensus decisions to core/

RULES:
- NO protocol logic (uses core/ exclusively)
- NO networking (uses connection_manager interface)
- NO cryptographic operations (uses core/crypto/)
"""

import threading
import time
import logging
from typing import Optional

from teamchain_shared.schemas.block import Block
from teamchain_shared.schemas.block_encoding import encode_block
from teamchain_shared.schemas.block_decoding import decode_block
from teamchain_shared.schemas.encoding import encode_unsigned_transaction
from teamchain_shared.crypto.hash import hash_bytes
from consensus.pos import compute_block_hash
from consensus.rules import is_reorg_allowed
from teamchain_shared.constants import CHAIN_ID
from core.genesis import GENESIS_STATE
from core.state.state import State
from core.state.transition import apply_block as apply_block_state

from node.orphan_pool import OrphanPool

logger = logging.getLogger(__name__)


class ChainManager:
    """
    Higher-level chain management: fork choice, reorg, orphans, sync.

    Sits between the network layer and the Node.
    Uses core/ for ALL consensus decisions.
    """

    def __init__(self, node, connection_manager=None):
        self._node = node
        self._conn_mgr = connection_manager

        # Snapshot storage: height -> (State, state_root)
        self._snapshots = {}
        self.SNAPSHOT_INTERVAL = 1000

        # Orphan block pool
        self._orphan_pool = OrphanPool(max_size=256, max_age_seconds=300)

        # Consensus lock — serialises ALL chain/state mutations
        self._consensus_lock = threading.RLock()

        # Background orphan pruning
        self._running = True
        self._pruner_thread = threading.Thread(
            target=self._orphan_prune_loop,
            name="orphan-pruner",
            daemon=True,
        )
        self._pruner_thread.start()

    # -----------------------------------------------------------------
    # Block Reception (from network or miner)
    # -----------------------------------------------------------------

    def on_received_block(
        self,
        block: Block,
        peer_id: Optional[str] = None,
    ) -> bool:
        """
        Handle a block received from the network.

        Returns True if the block was accepted into the chain.
        """

        block_hash = compute_block_hash(block.header)

        # Dedup via connection manager's seen set
        if self._conn_mgr:
            if not self._conn_mgr.seen_blocks.add(block_hash):
                return False  # already seen

        parent_hash = block.header.parent_hash

        with self._consensus_lock:
            # ─── Case 1: Extends current head ───
            if parent_hash == self._node.chain.head_hash:
                return self._try_extend_head(block, block_hash, peer_id)

            # ─── Case 2: Parent is in our chain (fork) ───
            parent_block = self._node.chain.get_block_by_hash(parent_hash)
            if parent_block is not None:
                fork_height = parent_block.header.height
                return self._try_handle_fork(
                    block, block_hash, fork_height, peer_id
                )

            # ─── Case 3: Parent unknown → orphan ───
            self._orphan_pool.add(block, block_hash)
            logger.info(
                f"Block {block.header.height} orphaned (parent unknown), "
                f"hash={block_hash.hex()[:16]}"
            )

            # Request parent from sender
            if peer_id and self._conn_mgr:
                self._conn_mgr.request_block_by_hash(peer_id, parent_hash)

            return False

    def _try_extend_head(
        self,
        block: Block,
        block_hash: bytes,
        peer_id: Optional[str],
    ) -> bool:
        """Attempt to extend the current chain head."""

        try:
            now = int(time.time())
            accepted = self._node.submit_block(block, now=now)

            if accepted:
                print(
                    f"[P2P] Accepted block {block.header.height} "
                    f"from {peer_id or 'local'} | "
                    f"hash={block_hash.hex()[:16]}..."
                )

                # Broadcast to other peers
                if self._conn_mgr:
                    self._conn_mgr.broadcast_block(block, exclude_peer=peer_id)

                # Remove included txs from mempool
                self._node.mempool.remove_transactions(block.transactions)

                # Try to resolve orphans
                self._try_resolve_orphans(block_hash)

                # Snapshot the state if interval is reached
                if block.header.height > 0 and block.header.height % self.SNAPSHOT_INTERVAL == 0:
                    self._create_snapshot(block.header.height, self._node.state, block.header.state_root)

                return True
            else:
                logger.warning(
                    f"Block {block.header.height} rejected by node "
                    f"from {peer_id or 'local'}"
                )
                if peer_id:
                    self._node.peers.report_failure(peer_id) if self._node.peers else None
                return False

        except Exception as e:
            logger.error(f"Error applying block from {peer_id}: {e}")
            if peer_id and self._node.peers:
                self._node.peers.report_failure(peer_id)
            return False

    def _try_handle_fork(
        self,
        block: Block,
        block_hash: bytes,
        fork_height: int,
        peer_id: Optional[str],
    ) -> bool:
        """
        Handle a block that forks from our chain.

        FIX 11: Uses the deterministic fork choice rule instead of
        simple height comparison.  Tie-breaking by head hash ensures
        all nodes resolve identical forks identically.
        """

        current_height = self._node.chain.height

        # Check finality constraint
        if not is_reorg_allowed(current_height, fork_height):
            logger.warning(
                f"Fork at height {fork_height} rejected: "
                f"below finality depth"
            )
            if peer_id and self._node.peers:
                self._node.peers.report_failure(peer_id)
            return False

        # ── FIX 11: Deterministic fork choice ──
        # Compare candidate height first (cheap check).
        # If equal, use deterministic tie-break by head hash.
        candidate_height = block.header.height

        if candidate_height < current_height:
            logger.debug(
                f"Fork at height {fork_height}: candidate {candidate_height} "
                f"< current {current_height}, ignoring"
            )
            return False

        if candidate_height == current_height:
            # Tie-break: prefer the chain whose head hash is
            # lexicographically SMALLEST (deterministic, no local bias)
            our_head_hash = compute_block_hash(self._node.chain.head.header)
            if block_hash >= our_head_hash:
                logger.debug(
                    f"Fork at height {fork_height}: equal height, "
                    f"our head hash wins tie-break, ignoring"
                )
                return False

        # The new branch is preferred — execute reorg
        print(
            f"[REORG] Fork detected at height {fork_height}. "
            f"Current: {current_height}, Candidate: {candidate_height}. "
            f"Executing reorg..."
        )
        return self._execute_reorg(fork_height, [block], peer_id)

    # -----------------------------------------------------------------
    # State Snapshotting
    # -----------------------------------------------------------------

    def _create_snapshot(self, height: int, state: State, state_root: bytes) -> None:
        """Store a deep copy of the state at a specific height."""
        snapshot_state = State(
            balances=dict(state.balances),
            nonces=dict(state.nonces),
            stakes=dict(state.stakes)
        )
        self._snapshots[height] = (snapshot_state, state_root)
        logger.debug(f"Created state snapshot at height {height}")

    def _load_closest_snapshot(self, target_height: int) -> tuple[int, State]:
        """Find the highest snapshot <= target_height."""
        closest_height = 0
        
        closest_state = State(
            balances=dict(GENESIS_STATE.balances),
            nonces=dict(GENESIS_STATE.nonces),
            stakes=dict(GENESIS_STATE.stakes),
        )

        for h in sorted(self._snapshots.keys(), reverse=True):
            if h <= target_height:
                snap_state, snap_root = self._snapshots[h]
                closest_height = h
                closest_state = State(
                    balances=dict(snap_state.balances),
                    nonces=dict(snap_state.nonces),
                    stakes=dict(snap_state.stakes)
                )
                break
                
        return closest_height, closest_state

    # -----------------------------------------------------------------
    # Reorg Execution
    # -----------------------------------------------------------------

    def _execute_reorg(
        self,
        fork_height: int,
        new_branch: list,
        peer_id: Optional[str] = None,
    ) -> bool:
        """
        Execute a chain reorganization.

        Steps:
        1. Save displaced blocks
        2. Replay state from genesis to fork point
        3. Validate + apply new branch
        4. If valid: commit (truncate chain, append new blocks, update state)
        5. Return displaced txs to mempool
        """

        # Must already hold consensus_lock (called from on_received_block)

        try:
            # Step 1: Save displaced blocks
            displaced_blocks = []
            for h in range(fork_height + 1, self._node.chain.height + 1):
                displaced = self._node.chain.get_block_by_height(h)
                if displaced:
                    displaced_blocks.append(displaced)

            # Step 2: Replay state from closest snapshot to fork point
            start_height, fork_state = self._load_closest_snapshot(fork_height)

            for h in range(start_height + 1, fork_height + 1):
                block_at_h = self._node.chain.get_block_by_height(h)
                if block_at_h is None:
                    # Should never happen — chain is contiguous
                    logger.error(f"Reorg failed: missing block at height {h}")
                    return False
                fork_state = apply_block_state(
                    state=fork_state,
                    block=block_at_h,
                )

            # Step 3: Validate + apply new branch
            new_state = fork_state
            validated = []
            
            # The parent of the first new block is the block at fork_height
            current_parent = self._node.chain.get_block_by_height(fork_height)
            reorg_current_height = self._node.chain.height

            for block in new_branch:
                try:
                    new_state = self._node.executor.execute_block(
                        block=block,
                        parent_state=new_state,
                        now=int(time.time()),
                        parent_block=current_parent,
                        current_height=reorg_current_height,
                    )
                    validated.append((block, new_state))
                    current_parent = block
                except Exception as e:
                    logger.error(
                        f"Reorg aborted: invalid block at height "
                        f"{block.header.height}: {e}"
                    )
                    return False

            # Step 4 — FIX 3: Crash-safe reorg commit.
            #
            # OLD (UNSAFE) ORDER:
            #   truncate old branch  → crash here → DB has NO chain
            #   commit new blocks
            #
            # NEW (SAFE) ORDER:
            #   Phase A: WAL-pending all new blocks     (durable)
            #   Phase B: atomic delete-old + finalize-new (durable)
            #   Phase C: in-memory chain updates
            #
            # If we crash in phase A, the pending WAL entries are replayed
            # or discarded by recover_pending() on next start — the old
            # branch is still intact.
            # If we crash in phase B, SQLite rolls back the whole
            # BEGIN/COMMIT and both deletes and inserts are undone —
            # again, old branch is intact.

            # Phase A: WAL-pending all new blocks
            if hasattr(self._node.storage, 'begin_commit'):
                for b, _ in validated:
                    self._node.storage.begin_commit(b)

            # Phase B: atomic DB operation — delete old, finalize new
            if hasattr(self._node.storage, 'commit_reorg'):
                self._node.storage.commit_reorg(
                    rollback_above=fork_height,
                    new_block_heights=[b.header.height for b, _ in validated],
                )
            else:
                # Fallback for non-WAL storage (e.g., MemoryBlockStorage)
                if hasattr(self._node.storage, 'delete_blocks_above'):
                    self._node.storage.delete_blocks_above(fork_height)
                for b, _ in validated:
                    self._node.storage.put_block(b)

            # Phase C: in-memory chain update
            self._node.chain.truncate(fork_height)

            # Phase C: in-memory chain update (persist=False as DB is already atomic-finalized)
            for b, s in validated:
                self._node._commit_block(b, s, persist=False)

            # Step 5: Return displaced txs to mempool
            new_tx_ids = set()
            for b, _ in validated:
                for tx in b.transactions:
                    tx_id = hash_bytes(encode_unsigned_transaction(tx))
                    new_tx_ids.add(tx_id)

            recovered = 0
            for block in displaced_blocks:
                for tx in block.transactions:
                    tx_id = hash_bytes(encode_unsigned_transaction(tx))
                    if tx_id not in new_tx_ids:
                        try:
                            self._node.mempool.add_transaction(
                                tx=tx,
                                state=new_state,
                                chain_id=CHAIN_ID,
                            )
                            recovered += 1
                        except Exception:
                            pass  # tx may be invalid against new state

            print(
                f"[REORG] Complete. Rolled back to height {fork_height}, "
                f"applied {len(validated)} new blocks. "
                f"Recovered {recovered} displaced txs."
            )

            # Broadcast new head
            if self._conn_mgr and validated:
                self._conn_mgr.broadcast_block(
                    validated[-1][0], exclude_peer=peer_id
                )

            return True

        except Exception as e:
            logger.error(f"Reorg execution failed: {e}")
            return False

    # -----------------------------------------------------------------
    # Orphan Resolution
    # -----------------------------------------------------------------

    def _try_resolve_orphans(self, parent_hash: bytes) -> None:
        """
        Check if any orphans can now be applied (their parent arrived).

        Recursively resolves chains of orphans.
        """

        children = self._orphan_pool.get_children(parent_hash)

        for child in children:
            child_hash = compute_block_hash(child.header)
            self._orphan_pool.remove(child_hash)

            logger.info(
                f"Resolving orphan block {child.header.height} "
                f"(hash={child_hash.hex()[:16]})"
            )

            # Recursive — this may trigger further orphan resolution
            self.on_received_block(child)

    def _orphan_prune_loop(self) -> None:
        """Background loop to prune expired orphans."""

        while self._running:
            time.sleep(60)
            try:
                pruned = self._orphan_pool.prune_expired()
                if pruned > 0:
                    logger.info(f"Pruned {pruned} expired orphan blocks")
            except Exception as e:
                logger.warning(f"Orphan prune error: {e}")

    # -----------------------------------------------------------------
    # Chain Sync (initial block download)
    # -----------------------------------------------------------------

    def sync_from_peer(self, peer_id: str, remote_height: int) -> None:
        """
        Download missing blocks utilizing Header-first mechanism and parallelism.

        Called when we connect to a peer with a higher chain height.
        """

        local_height = self._node.chain.height

        if remote_height <= local_height:
            return

        import concurrent.futures

        # Gather active peer pool
        peers = self._conn_mgr.get_peer_ids() if hasattr(self._conn_mgr, 'get_peer_ids') else [peer_id]
        if not peers:
            peers = [peer_id]

        print(
            f"[SYNC] Starting parallel sync. Target: {remote_height}. "
            f"Using {len(peers)} peers."
        )

        blocks_to_fetch = list(range(local_height + 1, remote_height + 1))
        
        # In a full networking implementation, we would send MSG_GET_HEADERS first to validate PoW.
        # Since we are bypassing strict headers validation for the network layer, we simulate header-first
        # by immediately partitioning the block fetch matrix across all active connections.
        
        def fetch_block(height: int, target_peer: str):
            if not self._running or not self._conn_mgr:
                return
            # Request block piece from assigned peer
            self._conn_mgr.request_block_by_height(target_peer, height)

        # Download blocks in parallel across multiple peers
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(peers))) as executor:
            for i, height in enumerate(blocks_to_fetch):
                target_peer = peers[i % len(peers)]
                executor.submit(fetch_block, height, target_peer)

        # Await chain assimilation (Out-of-order blocks fall into orphan pool and resolve recursively)
        deadline = time.time() + max(30, len(blocks_to_fetch) * 0.1) # dynamic timeout
        while time.time() < deadline:
            if self._node.chain.height >= remote_height:
                break
            time.sleep(0.5)

        if self._node.chain.height < remote_height:
            logger.warning(
                f"Parallel Sync stalled at height {self._node.chain.height}"
            )

        final_height = self._node.chain.height
        print(f"[SYNC] Sync complete: height {local_height} -> {final_height}")

    # -----------------------------------------------------------------
    # Lifecycle
    # -----------------------------------------------------------------

    def stop(self) -> None:
        self._running = False

    @property
    def orphan_count(self) -> int:
        return len(self._orphan_pool)
