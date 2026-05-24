# node/node.py
"""
Node lifecycle and orchestration.

NODE LAYER (NON-AUTHORITATIVE):
- Wires together chain, state, executor, mempool, sync
- Owns local canonical view
- Delegates ALL protocol decisions to core/

⚠️ IMPORTANT:
The node is NOT protocol authority.
The core defines truth.
"""

import logging
import threading
from types import MappingProxyType
from typing import Optional, Set

from teamchain_shared.crypto.hash import hash_bytes
from teamchain_shared.constants import CHAIN_ID, SLOT_DURATION, GENESIS_TIMESTAMP, MIN_FEE
from core.genesis import GENESIS_BLOCK, GENESIS_STATE
from core.state.state import State
from core.state.merkle import compute_state_root
from core.errors.validation import ValidationError
from core.errors.consensus import ConsensusError
from teamchain_shared.schemas.block import Block, BlockHeader
from node.chain import Chain
from node.executor.block_executor import BlockExecutor
from mempool.mempool import Mempool
from node.sync.block_sync import BlockSync
from node.sync.state_sync import StateSync
from node.config import NodeConfig
from teamchain_shared.schemas.encoding import encode_block_header, encode_unsigned_transaction
from storage.memory import MemoryBlockStorage

logger = logging.getLogger(__name__)

# ── FIX 3: Snapshot interval (every N blocks) ──
SNAPSHOT_INTERVAL = 10_000

# ── FIX 5: Mempool full-sweep period (every N blocks) ──
_MEMPOOL_FULL_SWEEP_INTERVAL = 50


class Node:
    """
    TeamChain node.

    Responsibilities:
    - Maintain canonical chain & state (locally)
    - Replay blocks from storage
    - Accept blocks & transactions

    This class does NOT:
    - Define protocol rules
    - Decide consensus
    - Custody keys
    """

    def __init__(
        self,
        config: Optional[NodeConfig] = None,
        storage=None,
    ):
        self.config = config or NodeConfig()

        # -----------------------------------------------------------------
        # Chain identity (CONSENSUS LAW)
        # -----------------------------------------------------------------

        self.chain_id = CHAIN_ID

        # -----------------------------------------------------------------
        # Persistence (non-authoritative)
        # -----------------------------------------------------------------

        self.storage = storage or MemoryBlockStorage()

        # -----------------------------------------------------------------
        # Canonical chain & state (genesis anchored)
        # -----------------------------------------------------------------

        self.chain = Chain(GENESIS_BLOCK)

        self.state = State(
            balances=dict(GENESIS_STATE.balances),
            nonces=dict(GENESIS_STATE.nonces),
            stakes=dict(GENESIS_STATE.stakes),
        )

        # -----------------------------------------------------------------
        # Subsystems
        # -----------------------------------------------------------------

        self.mempool = Mempool(max_size=self.config.mempool_max_size)
        self.executor = BlockExecutor(self.chain)
        self.block_sync = BlockSync(self.storage)
        self.state_sync = StateSync()

        # -----------------------------------------------------------------
        # P2P Integration
        # -----------------------------------------------------------------

        self.peers = None              # PeerManager — attached externally
        self.chain_manager = None      # ChainManager — attached externally
        self.connection_manager = None # ConnectionManager — attached externally

        # -----------------------------------------------------------------
        # PoS: Validator Set (attached externally)
        # -----------------------------------------------------------------

        self.validator_set = None

        # Consensus lock — serialises chain/state mutations
        self._consensus_lock = threading.RLock()

        # ── FIX 5+6: Deep-immutable state snapshot for RPC reads ──
        # _rpc_snapshot holds a consistent (height, state, head_hash) tuple
        # that RPC endpoints read WITHOUT acquiring the consensus lock.
        # Updated atomically (reference assignment) AFTER finalize_commit.
        #
        # FIX 6: State is deep-copied into a fresh frozen State with
        # MappingProxyType dicts to prevent mutation leakage.
        self._rpc_snapshot = self._build_rpc_snapshot(
            height=0,
            state=self.state,
            head_hash=self.chain.head_hash,
        )

        # ── FIX 5: block counter for periodic full mempool sweep ──
        self._blocks_committed: int = 0

        # -----------------------------------------------------------------
        # Bootstrap
        # -----------------------------------------------------------------

        self._bootstrap()

    # -----------------------------------------------------------------
    # BOOTSTRAP (FIX 2 + FIX 3)
    # -----------------------------------------------------------------

    def _bootstrap(self) -> None:
        """
        Replay persisted blocks on top of genesis.

        FIX 2: Recover any pending WAL commits from a prior crash.
        FIX 3: Load from latest state snapshot if available, then
               replay only the blocks after that height.
        """

        # ── FIX 2: Crash recovery — handle pending WAL entries ──
        if hasattr(self.storage, 'recover_pending'):
            pending_blocks = self.storage.recover_pending()
            for block in pending_blocks:
                try:
                    self._apply_block(block, persist=False, replay=True)
                    # Block applied successfully — finalize it
                    self.storage.finalize_commit(block.header.height)
                    logger.info(
                        f"Recovered pending block at height {block.header.height}"
                    )
                except Exception as e:
                    # Block is invalid (consensus changed?) — discard it
                    logger.warning(
                        f"Discarding invalid pending block at height "
                        f"{block.header.height}: {e}"
                    )
                    self.storage.rollback_commit(block.header.height)

            # Clean up old committed entries
            if hasattr(self.storage, 'cleanup_committed'):
                self.storage.cleanup_committed()

        # ── FIX 3: Load latest snapshot, then replay remaining blocks ──
        snapshot_height = self._load_latest_snapshot()

        replayed = 0
        all_blocks = list(self.storage.get_all_blocks())
        
        # If storage is empty, persist the genesis block
        if not all_blocks and snapshot_height == 0:
            logger.info("Storage is empty, persisting genesis block.")
            self.storage.put_block(GENESIS_BLOCK)
            all_blocks = [GENESIS_BLOCK]

        for block in all_blocks:
            if block.header.height <= snapshot_height:
                continue  # skip genesis and already-snapshotted blocks

            self._apply_block(block, persist=False, replay=True)
            replayed += 1

        if snapshot_height > 0:
            print(
                f"[BOOTSTRAP] Loaded snapshot at height {snapshot_height}, "
                f"replayed {replayed} subsequent blocks"
            )


    # -----------------------------------------------------------------
    # PUBLIC API
    # -----------------------------------------------------------------

    def submit_block(self, block, now: int) -> bool:
        """
        Submit a block for validation and commitment.

        Returns:
        - True if accepted
        - False if rejected

        Raises:
        - ConsensusError on fatal protocol violation
        """

        with self._consensus_lock:
            try:
                new_state = self.executor.execute_block(
                    block=block,
                    parent_state=self.state,
                    now=now,
                    validator_set=self.validator_set,
                )
            except ValidationError:
                return False
            except ConsensusError:
                raise
            except Exception as e:
                print("[BLOCK ERROR]", e)
                return False

            self._commit_block(block, new_state, persist=True)
            return True

    def receive_block(self, block) -> bool:
        """
        Receive block from network.

        Network has ZERO authority.
        """

        # Route through chain manager if available
        if self.chain_manager:
            return self.chain_manager.on_received_block(block)

        return self.submit_block(block, now=block.header.timestamp)

    def submit_transaction(self, tx) -> bool:
        """
        Submit a transaction to the mempool.
        """

        return self.mempool.add_transaction(
            tx=tx,
            state=self.state,
            chain_id=self.chain_id,
        )

    # ── FIX 5+6: Deep-immutable snapshot API for RPC ──

    @staticmethod
    def _build_rpc_snapshot(height: int, state: State, head_hash: bytes) -> dict:
        """
        Build a deeply immutable RPC snapshot.

        FIX 2 — IMMUTABILITY BOUNDARY:
        State is a frozen dataclass, but its three dict fields (balances,
        nonces, stakes) are ordinary mutable dicts.  A caller holding a
        reference to the snapshot's State could mutate those dicts and
        corrupt what other RPC readers see — a subtle race with no lock.

        Defence: wrap each dict in MappingProxyType.  Any attempted write
        raises TypeError immediately, making the boundary explicit.

        The snapshot dict itself is a fresh allocation so the atomic
        reference swap (CPython GIL) publishes a fully consistent view.
        """
        frozen_state = State(
            balances=MappingProxyType(dict(state.balances)),
            nonces=MappingProxyType(dict(state.nonces)),
            stakes=MappingProxyType(dict(state.stakes)),
        )
        return {
            "height": height,
            "state": frozen_state,
            "head_hash": bytes(head_hash),  # copy to prevent slice aliasing
        }

    def get_rpc_snapshot(self) -> dict:
        """
        Return a consistent, lock-free snapshot for RPC reads.

        The returned dict contains:
          - "height": int
          - "state": State (deeply copied, safe to share)
          - "head_hash": bytes

        This is safe to call without the consensus lock because
        dict reference assignment in CPython is atomic, and the
        State contained herein is a deep copy made at publish time.
        """
        return self._rpc_snapshot

    # -----------------------------------------------------------------
    # INTERNALS
    # -----------------------------------------------------------------

    def append_block(self, block: Block) -> None:
        """
        Append a block to the canonical chain.
        """

        self._blocks.append(block)

        block_hash = hash_bytes(
            encode_block_header(block.header)
        )
        self._index[block_hash] = block


    # -----------------------------------------------------------------
    # INTERNAL APPLY (REPLAY / SYNC)
    # -----------------------------------------------------------------

    def _apply_block(self, block, persist: bool, replay: bool) -> None:
        """
        Apply block during replay or sync.
        """

        new_state = self.executor.execute_block(
            block=block,
            parent_state=self.state,
            now=block.header.timestamp,
            validator_set=self.validator_set,
        )

        self._commit_block(
            block=block,
            new_state=new_state,
            persist=persist,
        )


    def _commit_block(self, block, new_state: State, persist: bool) -> None:
        """
        Commit block and state with WAL-style crash safety.

        FIX 1: Updates validator activity tracking deterministically.
        FIX 2: Uses begin_commit/finalize_commit for persistence.
        FIX 3: Creates state snapshots at regular intervals.
        FIX 5+6: Updates a deeply-immutable RPC snapshot.
        FIX 7: RPC snapshot is published ONLY after finalize_commit.
        FIX 8: Mempool is re-validated against post-commit state.

        Commit order (crash-safe, RPC-safe):
          1. Write block to WAL as 'pending'       (durable)
          2. Apply to in-memory chain + state      (volatile)
          3. Finalize WAL entry → 'committed'      (durable)
          4. Update validator activity              (volatile, deterministic)
          5. Periodic state snapshot                (durable)
          6. Publish deep-immutable RPC snapshot    (volatile — AFTER step 3)
          7. Re-validate mempool                    (volatile)

        FIX 7: RPC snapshot is updated AFTER finalize_commit (step 3)
        so RPC readers never see uncommitted state.  If the process
        crashes between steps 2-3, recover_pending replays the block
        and the snapshot is rebuilt on bootstrap.
        """

        # ── FIX 2: Phase 1 — Write-ahead log ──
        if persist and hasattr(self.storage, 'begin_commit'):
            self.storage.begin_commit(block)

        # Apply to in-memory chain

        # Update canonical state

        # ── FIX 2: Phase 2 — Finalize (atomic DB transaction) ──
        if persist:
            if hasattr(self.storage, 'finalize_commit'):
                self.storage.finalize_commit(block.header.height)
            else:
                # Fallback for non-WAL storage backends (e.g., MemoryBlockStorage)
                self.storage.put_block(block)

        # -- PHASE 3: In-memory update (ONLY after durable commit) --
        self.chain.append_block(block)
        self.state = new_state

        # ── FIX 1: Consensus-critical activity tracking ──
        # Every node must update the proposer's last_active_slot
        # using the block's own timestamp (deterministic consensus data),
        # NOT the local clock.  This ensures identical validator
        # selection across all nodes.
        if self.validator_set is not None and block.header.height > 0:
            slot = (block.header.timestamp - GENESIS_TIMESTAMP) // SLOT_DURATION
            self.validator_set.record_activity(
                block.header.proposer, slot
            )

        # ── FIX 3: Periodic state snapshots ──
        if block.header.height > 0 and block.header.height % SNAPSHOT_INTERVAL == 0:
            self._save_state_snapshot(block.header.height)

        # ── FIX 5+6+7: Deep-immutable RPC snapshot AFTER durable commit ──
        # This is the ONLY place the RPC snapshot is updated.
        # By placing it after finalize_commit, we guarantee RPC readers
        # never see state that hasn't been durably committed.
        self._rpc_snapshot = self._build_rpc_snapshot(
            height=block.header.height,
            state=self.state,
            head_hash=self.chain.head_hash,
        )

        # ── FIX 8: Re-validate mempool after state change ──
        # FIX 5: Only recheck affected accounts; full sweep every N blocks.
        affected = set()
        for tx in block.transactions:
            affected.add(tx.sender)
            if tx.recipient is not None:
                affected.add(tx.recipient)
        if block.header.proposer:
            affected.add(block.header.proposer)

        self._blocks_committed += 1
        full_sweep = (self._blocks_committed % _MEMPOOL_FULL_SWEEP_INTERVAL == 0)
        self._revalidate_mempool(affected_addresses=affected, full_sweep=full_sweep)

        # ── FIX 7: Deterministic state bloat pruning ──
        self._prune_zero_accounts()

    # -----------------------------------------------------------------
    # FIX 8: MEMPOOL RE-VALIDATION
    # -----------------------------------------------------------------

    def _revalidate_mempool(self, affected_addresses: Optional[Set[bytes]] = None, full_sweep: bool = False) -> None:
        """
        Purge mempool transactions that are invalid against the current state.

        FIX 5 — MEMPOOL OPTIMIZATION:
        On each block commit, only transactions whose sender (or recipient)
        appears in `affected_addresses` need re-checking — their nonce or
        balance may have changed.  A full sweep over every pending tx
        is done every _MEMPOOL_FULL_SWEEP_INTERVAL blocks to catch anything
        the incremental pass could miss (e.g., MIN_FEE hard-fork changes).

        PERFORMANCE:
        Incremental pass is O(K) where K = |affected_addresses| × mempool.
        Full sweep is O(N).  Neither path has O(N²) behaviour.
        """
        current_state = self.state
        to_remove = []

        with self.mempool._lock:
            for tx_id, tx in list(self.mempool._txs.items()):
                # Incremental: skip senders not touched by this block
                if not full_sweep and affected_addresses is not None:
                    if tx.sender not in affected_addresses:
                        continue

                # Check 1: nonce — if tx.nonce < state nonce, it's stale
                expected_nonce = current_state.get_nonce(tx.sender)
                if tx.nonce < expected_nonce:
                    to_remove.append((tx_id, tx))
                    continue

                # Check 2: balance — total cost must be coverable
                total_cost = tx.value + tx.fee
                available = current_state.get_available(tx.sender)
                if available < total_cost:
                    to_remove.append((tx_id, tx))
                    continue

                # Check 3: fee floor
                if tx.fee < MIN_FEE:
                    to_remove.append((tx_id, tx))
                    continue

            # Evict invalid transactions
            for tx_id, tx in to_remove:
                self.mempool._txs.pop(tx_id, None)
                self.mempool._seen_hashes.discard(tx_id)
                self.mempool._pending_nonces.pop(tx.sender, None)
                self.mempool._address_tx_count[tx.sender] = max(
                    0, self.mempool._address_tx_count.get(tx.sender, 1) - 1
                )

        if to_remove:
            logger.info(
                f"[MEMPOOL] Re-validation evicted {len(to_remove)} "
                f"stale transactions after block commit "
                f"({'full sweep' if full_sweep else 'incremental'})"
            )

    # -----------------------------------------------------------------
    # FIX 7: DETERMINISTIC STATE BLOAT PRUNING
    # -----------------------------------------------------------------

    def _prune_zero_accounts(self) -> None:
        """
        Drop accounts that have never transacted AND hold no value.

        FIX 7 — STATE BLOAT:
        An account is pruneable iff:
          - balance == 0  (no coins)
          - nonce   == 0  (never sent a transaction — no replay risk)
          - stake   == 0  (not a validator)

        DETERMINISM:
        All nodes apply this rule identically after every block commit
        (same state → same set of zero accounts → same pruning).
        The prune is pure: it never touches non-zero accounts and never
        changes balances.

        NOTE: This intentionally does NOT prune accounts that have a
        zero balance but a non-zero nonce — their nonce history must be
        retained to prevent replay of previously-included transactions.
        """
        state = self.state
        to_prune = [
            addr
            for addr in list(state.balances.keys())
            if (
                state.get_balance(addr) == 0
                and state.get_nonce(addr) == 0
                and state.get_stake(addr) == 0
            )
        ]

        if not to_prune:
            return

        new_balances = {k: v for k, v in state.balances.items() if k not in to_prune}
        new_nonces   = {k: v for k, v in state.nonces.items()   if k not in to_prune}
        new_stakes   = {k: v for k, v in state.stakes.items()   if k not in to_prune}

        self.state = State(
            balances=new_balances,
            nonces=new_nonces,
            stakes=new_stakes,
        )

        logger.debug(
            f"[PRUNE] Removed {len(to_prune)} zero-balance/nonce accounts "
            f"from state at height {self.chain.height}"
        )

    # -----------------------------------------------------------------
    # FIX 3: STATE SNAPSHOTTING (DETERMINISTIC SERIALIZATION)
    # -----------------------------------------------------------------

    def _save_state_snapshot(self, height: int) -> None:
        """
        Persist a full state snapshot at the given height.

        Snapshot is verified by computing the state root and storing it
        alongside the serialized state data.

        FIX 3b — DETERMINISTIC SERIALIZATION:
        JSON keys are sorted and encoding is explicit (ensure_ascii=True,
        separators without spaces) to guarantee byte-identical output
        across all nodes and Python versions.
        """
        if not hasattr(self.storage, '_conn'):
            return  # Only supported with SQLite storage

        import json

        state = self.state
        state_root = compute_state_root(state)

        # Canonical serialization: sorted keys, no whitespace variance
        snapshot_data = json.dumps({
            "balances": {k.hex(): v for k, v in sorted(state.balances.items())},
            "nonces": {k.hex(): v for k, v in sorted(state.nonces.items())},
            "stakes": {k.hex(): v for k, v in sorted(state.stakes.items())},
        }, sort_keys=True, ensure_ascii=True, separators=(',', ':'))

        conn = self.storage._conn
        cur = conn.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS state_snapshots (
                height      INTEGER PRIMARY KEY,
                state_root  BLOB NOT NULL,
                state_data  TEXT NOT NULL
            )
            """
        )
        cur.execute(
            "INSERT OR REPLACE INTO state_snapshots (height, state_root, state_data) "
            "VALUES (?, ?, ?)",
            (height, state_root, snapshot_data),
        )

        # Keep only the latest 3 snapshots to bound disk usage
        cur.execute(
            "DELETE FROM state_snapshots WHERE height NOT IN "
            "(SELECT height FROM state_snapshots ORDER BY height DESC LIMIT 3)"
        )

        # ── FIX 9: Persist validator set alongside state snapshot ──
        self._save_validator_set(cur, height)

        conn.commit()

        print(f"[SNAPSHOT] Saved state snapshot at height {height}")

    def _load_latest_snapshot(self) -> int:
        """
        Load the most recent verified state snapshot.

        Returns the snapshot height (0 if no snapshot found).
        The chain and state are fast-forwarded to the snapshot point.
        """
        if not hasattr(self.storage, '_conn'):
            return 0

        import json

        conn = self.storage._conn
        cur = conn.cursor()

        # Check if table exists
        cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='state_snapshots'"
        )
        if cur.fetchone() is None:
            return 0

        cur.execute(
            "SELECT height, state_root, state_data FROM state_snapshots "
            "ORDER BY height DESC LIMIT 1"
        )
        row = cur.fetchone()
        if row is None:
            return 0

        snap_height, snap_root, snap_data = row

        try:
            data = json.loads(snap_data)
            restored_state = State(
                balances={bytes.fromhex(k): v for k, v in data["balances"].items()},
                nonces={bytes.fromhex(k): v for k, v in data["nonces"].items()},
                stakes={bytes.fromhex(k): v for k, v in data["stakes"].items()},
            )

            # Verify state root matches
            computed_root = compute_state_root(restored_state)
            if computed_root != snap_root:
                logger.warning(
                    f"Snapshot at height {snap_height} has mismatched state root, "
                    f"falling back to full replay"
                )
                return 0

            # Restore state
            self.state = restored_state

            # Replay chain structure up to snapshot height
            # (we need the chain object to know the head for parent_hash checks)
            for block in self.storage.get_all_blocks():
                if block.header.height == 0:
                    continue
                if block.header.height > snap_height:
                    break
                self.chain.append_block(block)

                # Also restore validator activity during chain replay
                if self.validator_set is not None and block.header.height > 0:
                    slot = (block.header.timestamp - GENESIS_TIMESTAMP) // SLOT_DURATION
                    self.validator_set.record_activity(
                        block.header.proposer, slot
                    )

            # ── FIX 9: Restore validator set from snapshot ──
            self._load_validator_set(snap_height)

            # ── FIX 7: Rebuild RPC snapshot from restored state ──
            self._rpc_snapshot = self._build_rpc_snapshot(
                height=snap_height,
                state=self.state,
                head_hash=self.chain.head_hash,
            )

            logger.info(f"Loaded state snapshot at height {snap_height}")
            return snap_height

        except Exception as e:
            logger.warning(f"Failed to load snapshot: {e}, falling back to full replay")
            return 0

    # -----------------------------------------------------------------
    # FIX 9: VALIDATOR SET PERSISTENCE
    # -----------------------------------------------------------------

    def _save_validator_set(self, cur, height: int) -> None:
        """
        Persist the current validator set to SQLite.

        FIX 9: Validator set is stored alongside state snapshots so
        that on bootstrap, the node can restore the full validator
        registry without replaying every block from genesis.

        Schema:
          validators(height, address, stake, public_key, active, last_active_slot)

        We store the complete set at the snapshot height and prune
        older entries to bound disk usage.
        """
        if self.validator_set is None:
            return

        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS validators (
                height           INTEGER NOT NULL,
                address          BLOB NOT NULL,
                stake            INTEGER NOT NULL,
                public_key       BLOB NOT NULL,
                active           INTEGER NOT NULL,
                last_active_slot INTEGER NOT NULL,
                PRIMARY KEY (height, address)
            )
            """
        )

        # Delete any existing entries for this height (idempotent)
        cur.execute("DELETE FROM validators WHERE height = ?", (height,))

        for v in self.validator_set.get_all_validators():
            cur.execute(
                "INSERT INTO validators "
                "(height, address, stake, public_key, active, last_active_slot) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    height,
                    v.address,
                    v.stake,
                    v.public_key,
                    1 if v.active else 0,
                    v.last_active_slot,
                ),
            )

        # Prune old validator snapshots — keep latest 3 heights
        cur.execute(
            "DELETE FROM validators WHERE height NOT IN "
            "(SELECT DISTINCT height FROM validators ORDER BY height DESC LIMIT 3)"
        )

        logger.debug(f"Persisted {len(self.validator_set.get_all_validators())} validators at height {height}")

    def _load_validator_set(self, snap_height: int) -> None:
        """
        Restore validator set from the latest persisted snapshot.

        Called during bootstrap after state snapshot is loaded.
        If no validator data exists, the set remains as-is (empty or
        externally populated).
        """
        if self.validator_set is None:
            return
        if not hasattr(self.storage, '_conn'):
            return

        from consensus.validator_set import ValidatorInfo

        conn = self.storage._conn
        cur = conn.cursor()

        # Check if table exists
        cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='validators'"
        )
        if cur.fetchone() is None:
            return

        cur.execute(
            "SELECT address, stake, public_key, active, last_active_slot "
            "FROM validators WHERE height = ? ORDER BY address",
            (snap_height,),
        )
        rows = cur.fetchall()

        if not rows:
            return

        # Clear existing set and reload
        self.validator_set._validators.clear()
        for address, stake, public_key, active, last_active_slot in rows:
            # Ensure bytes types (SQLite may return memoryview)
            addr = bytes(address)
            pk = bytes(public_key)
            self.validator_set._validators[addr] = ValidatorInfo(
                address=addr,
                stake=stake,
                public_key=pk,
                active=bool(active),
                last_active_slot=last_active_slot,
            )

        logger.info(
            f"Restored {len(rows)} validators from snapshot at height {snap_height}"
        )

    # -----------------------------------------------------------------
    # ATTACHMENTS
    # -----------------------------------------------------------------

    def attach_peer_manager(self, peer_manager) -> None:
        self.peers = peer_manager

    def attach_chain_manager(self, chain_manager) -> None:
        self.chain_manager = chain_manager

    def attach_connection_manager(self, connection_manager) -> None:
        self.connection_manager = connection_manager

    def attach_validator_set(self, validator_set) -> None:
        """Attach the PoS validator set."""
        self.validator_set = validator_set

    def broadcast_block(self, block) -> None:
        """Broadcast a block to all connected peers."""
        if self.connection_manager is not None:
            self.connection_manager.broadcast_block(block)
        elif self.peers is not None:
            self.peers.broadcast_block(block)

    def broadcast_tx(self, tx) -> None:
        """Broadcast a transaction to all connected peers."""
        if self.connection_manager is not None:
            self.connection_manager.broadcast_tx(tx)
