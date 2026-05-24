"""
core/state/transition.py
========================
TeamChain PoS — State transition logic.

PROTOCOL LAW:
  - Deterministic across all nodes
  - No I/O, no logging, no crypto
  - Every transition returns a NEW immutable State
  - Partial updates are impossible — any failure rejects the entire tx

ACCOUNTING MODEL (Option A):
  - Only available balance (balance - stake) may be spent
  - amount + fee <= available(sender)  is the critical spend check

⚠️  HARD FORK WARNING
    Changing ANY validation rule or application order constitutes a hard fork.
"""

from typing import Union
from teamchain_shared.schemas.transaction import Transaction
from teamchain_shared.schemas.block import Block
from core.state.state import State, MutableState, InsufficientAvailableBalance
from core.economics import validator_reward, newly_unlocked
from teamchain_shared.constants import MIN_FEE

StateT = Union[State, MutableState]

# ---------------------------------------------------------------------------
# Rejection reasons — structured so callers can log/metrics without string parsing
# ---------------------------------------------------------------------------

class TransactionRejected(Exception):
    """
    Raised when a transaction fails validation or application.

    Attributes
    ----------
    reason : str   human-readable rejection cause
    tx     : Transaction   the offending transaction
    """
    def __init__(self, reason: str, tx: Transaction):
        super().__init__(f"tx {tx.hash().hex()}: {reason}")
        self.reason = reason
        self.tx = tx


# ---------------------------------------------------------------------------
# Transaction-level transition
# ---------------------------------------------------------------------------

def apply_transaction(
    state: StateT,
    tx: Transaction,
    proposer: bytes,
) -> StateT:
    """
    Validate and apply a single transaction to state.

    Validation (in order):
      1. sender must be a known address (balance entry exists)
      2. nonce must equal state.get_nonce(sender)
      3. amount must be > 0
      4. amount + fee must be <= available balance (balance - stake)

    Application (atomic — all-or-nothing):
      1. deduct (amount + fee) from sender's available balance
      2. credit amount to receiver
      3. credit fee to proposer
      4. increment sender nonce

    Parameters
    ----------
    state    : current canonical state
    tx       : pre-deserialized, pre-signature-verified transaction
    proposer : address of the block proposer (receives the fee)

    Returns
    -------
    New State with the transaction applied.

    Raises
    ------
    TransactionRejected on any validation failure.
    """

    sender = tx.sender

    # ------------------------------------------------------------------
    # 1. Sender must exist
    # ------------------------------------------------------------------
    if sender not in state.balances:
        raise TransactionRejected("sender not found", tx)

    # ------------------------------------------------------------------
    # 2. Nonce check
    # ------------------------------------------------------------------
    expected_nonce = state.get_nonce(sender)
    if tx.nonce != expected_nonce:
        raise TransactionRejected(
            f"nonce mismatch: expected {expected_nonce}, got {tx.nonce}", tx
        )

    # ------------------------------------------------------------------
    # 3. Amount must be positive
    # ------------------------------------------------------------------
    if not isinstance(tx.value, int) or isinstance(tx.value, bool) or tx.value <= 0:
        raise TransactionRejected(f"invalid amount: {tx.value}", tx)

    # ------------------------------------------------------------------
    # 3b. Fee must meet minimum (CONSENSUS-LEVEL — FIX 10)
    #
    # The mempool enforces MIN_FEE at admission, but a malicious
    # proposer could craft a block with zero-fee transactions.
    # This check is the protocol-level backstop.
    # ------------------------------------------------------------------
    if not isinstance(tx.fee, int) or isinstance(tx.fee, bool) or tx.fee < MIN_FEE:
        raise TransactionRejected(
            f"fee below minimum: {tx.fee} < {MIN_FEE}", tx
        )

    # ------------------------------------------------------------------
    # 4. Available balance must cover amount + fee  (CRITICAL — Option A)
    # ------------------------------------------------------------------
    total_cost = tx.value + tx.fee
    available  = state.get_available(sender)

    if available < total_cost:
        raise TransactionRejected(
            f"insufficient available balance: "
            f"available={available} cost={total_cost} "
            f"(balance={state.get_balance(sender)} stake={state.get_stake(sender)})",
            tx,
        )

    # ------------------------------------------------------------------
    # Apply — all steps operate on the running state variable.
    # If any step raises (which cannot happen given the checks above),
    # the exception propagates and the caller retains the original state.
    # ------------------------------------------------------------------

    # Deduct total cost from sender
    state = state.debit(sender, total_cost)

    # Credit value to receiver (None recipient = burn / protocol sink)
    if tx.recipient is not None:
        state = state.credit(tx.recipient, tx.value)

    # Credit fee to block proposer
    if tx.fee > 0:
        state = state.credit(proposer, tx.fee)

    # Advance sender nonce
    state = state.increment_nonce(sender)

    return state


# ---------------------------------------------------------------------------
# Block-level transition
# ---------------------------------------------------------------------------

def apply_block(
    state: State,
    block: Block,
) -> State:
    """
    Apply all transactions in a block and issue the proposer reward.

    Order (consensus-critical):
      1. Apply each transaction in sequence; reject any invalid tx
      2. Issue validator reward (fees already credited per-tx +
         treasury release for this height) to the proposer

    The reward is issued AFTER transactions so the fee total is final.
    Newly unlocked treasury coins are created here (credited to proposer),
    which is the only point at which new coins enter circulation.

    Parameters
    ----------
    state : canonical state before this block
    block : fully verified block (signatures checked by caller)

    Returns
    -------
    New State with the entire block applied.

    Raises
    ------
    TransactionRejected if any transaction in the block is invalid.
    """

    proposer = block.header.proposer
    height   = block.header.height

    m_state = state.to_mutable()

    # ------------------------------------------------------------------
    # Apply transactions (order is consensus-critical)
    # ------------------------------------------------------------------
    total_fees = 0
    for tx in block.transactions:
        m_state = apply_transaction(m_state, tx, proposer)
        total_fees += tx.fee

    # ------------------------------------------------------------------
    # Validator reward: treasury release for this block.
    # Fees are already credited to the proposer inside apply_transaction,
    # so here we only need to mint the newly unlocked treasury coins.
    # ------------------------------------------------------------------
    release = newly_unlocked(height)
    if release > 0:
        m_state = m_state.credit(proposer, release)

    return m_state.to_immutable()