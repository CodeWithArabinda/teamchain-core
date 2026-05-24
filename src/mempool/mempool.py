"""
Transaction mempool (node layer).

NODE LAYER (NON-AUTHORITATIVE):
- Holds unconfirmed transactions
- Enforces LOCAL admission & eviction policies

RULES:
- NO execution
- NO state mutation
- NO consensus logic
- Uses core validation ONLY

Mempool behavior does NOT affect consensus.
"""

from typing import Dict, Iterable, List, Set, Optional
import threading
import queue
import time
from collections import OrderedDict

from teamchain_shared.schemas.transaction import Transaction
from core.state.state import State
from core.validation.transaction import validate_transaction
from teamchain_shared.crypto.hash import hash_bytes
from teamchain_shared.schemas.encoding import encode_unsigned_transaction
from core.errors.validation import DuplicateTransaction, MempoolFull, ValidationError
from teamchain_shared.constants import MIN_FEE, MAX_TX_PER_ADDRESS_PER_BLOCK

# FIX 4: Byte cap — maximum total serialized size of all pending txs.
MAX_MEMPOOL_BYTES: int = 32 * 1024 * 1024  # 32 MiB

# FIX 4: Per-address rate limit: max transactions admitted per minute per sender.
RATE_LIMIT_PER_MINUTE: int = MAX_TX_PER_ADDRESS_PER_BLOCK  # reuse protocol constant

# Window size for the rolling per-address rate limiter (seconds).
_RATE_WINDOW_SECONDS: int = 60


class Mempool:
    """
    In-memory transaction pool.

    Transactions here are:
    - syntactically valid
    - signature-valid
    - NOT yet confirmed

    Anti-spam features (FIX 4):
    - Minimum fee threshold (consensus-level floor)
    - Per-address rate limiting: rolling 60-second window
    - Count cap + byte cap; eviction drops lowest-fee-first
    - FIFO ordering within fee tier (fair inclusion)
    """

    def __init__(self, max_size: int = 10_000):
        # Use OrderedDict for FIFO ordering; value is (Transaction, tx_size_bytes)
        self._txs: OrderedDict[bytes, Transaction] = OrderedDict()
        self._max_size = max_size

        # FIX 4: track total byte size of all pending txs
        self._total_bytes: int = 0
        # tx_id -> serialized size cache
        self._tx_sizes: Dict[bytes, int] = {}

        # Thread-safety
        self._lock = threading.Lock()

        # Validation Queue
        self._queue = queue.Queue(maxsize=max_size * 2)
        self._seen_hashes: Set[bytes] = set()

        # Pending activity per sender
        self._pending_senders: Set[bytes] = set()
        self._pending_nonces: Dict[bytes, int] = {}  # addr -> next expected nonce

        # FIX 4: Per-address rolling rate limiter
        # Maps address -> deque of admission timestamps (Unix seconds)
        self._address_rate_window: Dict[bytes, list] = {}

        # Legacy per-address count (used for quick read by revalidation)
        self._address_tx_count: Dict[bytes, int] = {}  # addr -> pending tx count

        # Worker control
        self._running = True
        self._worker_thread = threading.Thread(target=self._validation_worker, daemon=True)
        self._worker_thread.start()

    def stop(self):
        """Stop the background validation worker."""
        self._running = False
        # Put a sentinel value to unblock the get()
        self._queue.put(None)
        if self._worker_thread.is_alive():
            self._worker_thread.join(timeout=1.0)

    # -----------------------------------------------------------------
    # Admission
    # -----------------------------------------------------------------

    def _check_rate_limit(self, sender: bytes, now: float) -> None:
        """
        FIX 4 — ROLLING RATE LIMITER:
        Trim timestamps older than _RATE_WINDOW_SECONDS and count
        how many the sender has admitted in the rolling window.
        Raises ValidationError if the limit is exceeded.
        """
        window = self._address_rate_window.setdefault(sender, [])
        cutoff = now - _RATE_WINDOW_SECONDS
        # prune stale entries
        while window and window[0] < cutoff:
            window.pop(0)
        if len(window) >= RATE_LIMIT_PER_MINUTE:
            raise ValidationError(
                f"Rate limit: sender has {len(window)} txs in the last "
                f"{_RATE_WINDOW_SECONDS}s (max {RATE_LIMIT_PER_MINUTE})"
            )

    def _evict_lowest_fee(self) -> None:
        """
        FIX 4 — LOWEST-FEE EVICTION:
        When the mempool is full (by count or bytes), drop the pending
        transaction with the smallest fee to make room for a higher-fee one.
        If all fees are equal, drop the oldest (FIFO head).
        Called only while holding self._lock.
        """
        if not self._txs:
            return
        # Find tx_id with minimum fee
        evict_id = min(self._txs, key=lambda tid: self._txs[tid].fee)
        evict_tx = self._txs.pop(evict_id)
        self._seen_hashes.discard(evict_id)
        evict_size = self._tx_sizes.pop(evict_id, 0)
        self._total_bytes -= evict_size
        if self._total_bytes < 0:
            self._total_bytes = 0
        self._pending_nonces.pop(evict_tx.sender, None)
        self._address_tx_count[evict_tx.sender] = max(
            0, self._address_tx_count.get(evict_tx.sender, 1) - 1
        )

    def add_transaction(
        self,
        tx: Transaction,
        state: State,
        chain_id: int,
    ) -> bool:
        """
        Public entry point for new transactions.
        Now async: pushes to queue for background validation.
        """
        from teamchain_shared.crypto.address import public_key_to_address
        from teamchain_shared.crypto.signature import verify_signature
        from core.errors.validation import InvalidSignature, InvalidTransaction

        # Stateless signature verification MUST happen before ANY rate limits or nonce increments
        derived_address = public_key_to_address(tx.public_key)
        if derived_address != tx.sender:
            raise InvalidTransaction("sender_public_key_mismatch")

        tx_payload = encode_unsigned_transaction(tx)
        if not verify_signature(tx.public_key, tx.signature, tx_payload):
            raise InvalidSignature("Transaction signature is invalid")

        tx_id = hash_bytes(tx_payload)
        tx_size = len(tx_payload)
        now = time.time()

        with self._lock:
            if tx_id in self._txs or tx_id in self._seen_hashes:
                raise DuplicateTransaction()

            # Anti-spam: minimum fee check
            if tx.fee < MIN_FEE:
                raise ValidationError(
                    f"Transaction fee too low: {tx.fee} < {MIN_FEE} minimum"
                )

            # FIX 4: Per-address rolling rate limit
            self._check_rate_limit(tx.sender, now)

            # Sequential nonce support in mempool
            current_state_nonce = state.get_nonce(tx.sender)
            next_mempool_nonce = self._pending_nonces.get(tx.sender, current_state_nonce)

            if tx.nonce != next_mempool_nonce:
                # If it's already in the past, hard reject
                if tx.nonce < current_state_nonce:
                    raise ValidationError(f"Nonce too low (expected {current_state_nonce}, got {tx.nonce})")
                # If it's out of order for the mempool, we currently don't support gaps
                raise ValidationError(f"Nonce gap in mempool (expected {next_mempool_nonce}, got {tx.nonce})")

            # FIX 4: Evict lowest-fee tx if over count or byte limit
            if len(self._txs) >= self._max_size or (self._total_bytes + tx_size) > MAX_MEMPOOL_BYTES:
                # Only evict if the incoming tx has a higher fee than the lowest
                lowest_fee = min((t.fee for t in self._txs.values()), default=0)
                if tx.fee <= lowest_fee:
                    raise MempoolFull()
                self._evict_lowest_fee()

            self._seen_hashes.add(tx_id)
            self._pending_nonces[tx.sender] = tx.nonce + 1
            self._address_tx_count[tx.sender] = self._address_tx_count.get(tx.sender, 0) + 1
            # Record admission timestamp for rate limiter
            self._address_rate_window.setdefault(tx.sender, []).append(now)

        try:
            self._queue.put_nowait((tx, state, chain_id, tx_id, next_mempool_nonce, tx_size))
        except queue.Full:
            with self._lock:
                self._seen_hashes.discard(tx_id)
                self._address_tx_count[tx.sender] = max(0, self._address_tx_count.get(tx.sender, 1) - 1)
            raise MempoolFull()

        return True

    def _validation_worker(self):
        """Background thread that validates and admits transactions."""
        while self._running:
            item = self._queue.get()
            if item is None:
                break

            tx, state, chain_id, tx_id, expected_nonce, tx_size = item

            try:
                # Stateless + state-aware validation (with pending nonces)
                validate_transaction(
                    tx=tx,
                    state=state,
                    chain_id=chain_id,
                    expected_nonce=expected_nonce,
                )

                with self._lock:
                    if len(self._txs) < self._max_size and (self._total_bytes + tx_size) <= MAX_MEMPOOL_BYTES:
                        self._txs[tx_id] = tx
                        self._tx_sizes[tx_id] = tx_size
                        self._total_bytes += tx_size
                    else:
                        self._seen_hashes.discard(tx_id)
                        self._pending_senders.discard(tx.sender)
                        self._address_tx_count[tx.sender] = max(0, self._address_tx_count.get(tx.sender, 1) - 1)

            except ValidationError as e:
                print(f"[MEMPOOL] Validation failed for {tx_id.hex()[:8]}: {str(e)}")
                with self._lock:
                    self._seen_hashes.discard(tx_id)
                    # FIX: Don't pop tracker; it will be re-validated on next block commit
                    # self._pending_nonces.pop(tx.sender, None)
                    self._address_tx_count[tx.sender] = max(0, self._address_tx_count.get(tx.sender, 1) - 1)
            except Exception as e:
                print(f"[MEMPOOL] Unexpected error validating {tx_id.hex()[:8]}: {e}")
                with self._lock:
                    self._seen_hashes.discard(tx_id)
                    # FIX: Don't pop tracker; it will be re-validated on next block commit
                    # self._pending_nonces.pop(tx.sender, None)
                    self._address_tx_count[tx.sender] = max(0, self._address_tx_count.get(tx.sender, 1) - 1)
            finally:
                self._queue.task_done()

    # -----------------------------------------------------------------
    # Removal
    # -----------------------------------------------------------------

    def remove_transaction(self, tx: Transaction) -> None:
        tx_id = hash_bytes(encode_unsigned_transaction(tx))
        with self._lock:
            removed_size = self._tx_sizes.pop(tx_id, 0)
            self._total_bytes = max(0, self._total_bytes - removed_size)
            self._txs.pop(tx_id, None)
            self._seen_hashes.discard(tx_id)
            self._address_tx_count[tx.sender] = max(0, self._address_tx_count.get(tx.sender, 1) - 1)

    def remove_transactions(self, txs: Iterable[Transaction]) -> None:
        with self._lock:
            for tx in txs:
                tx_id = hash_bytes(encode_unsigned_transaction(tx))
                removed_size = self._tx_sizes.pop(tx_id, 0)
                self._total_bytes = max(0, self._total_bytes - removed_size)
                self._txs.pop(tx_id, None)
                self._seen_hashes.discard(tx_id)
                self._pending_nonces.pop(tx.sender, None)
                self._address_tx_count[tx.sender] = max(0, self._address_tx_count.get(tx.sender, 1) - 1)

    # -----------------------------------------------------------------
    # Selection (FIFO — Fair Inclusion)
    # -----------------------------------------------------------------

    def select_for_block(self, max_count: int) -> List[Transaction]:
        """
        Select transactions for block inclusion using FIFO ordering.

        Fair inclusion: first-come-first-served.
        No fee-priority bias.
        """
        with self._lock:
            # FIFO ordering via OrderedDict
            result = []
            for tx_id, tx in self._txs.items():
                if len(result) >= max_count:
                    break
                result.append(tx)
            return result

    # -----------------------------------------------------------------
    # Introspection
    # -----------------------------------------------------------------

    def size(self) -> int:
        with self._lock:
            return len(self._txs)

    def all_transactions(self) -> List[Transaction]:
        with self._lock:
            return list(self._txs.values())

    def bytes_used(self) -> int:
        """Total serialized size of all pending transactions in bytes."""
        with self._lock:
            return self._total_bytes
