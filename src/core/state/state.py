"""
core/state/state.py
===================
TeamChain PoS — Canonical blockchain state container.

PROTOCOL LAW:
  - Deterministic
  - Pure data model; no I/O, no logging, no side effects
  - All mutations return a NEW State — the original is never modified

ACCOUNTING MODEL (Option A — immutable protocol decision):
  - balances[addr]  = total coins owned (liquid + staked)
  - stakes[addr]    = locked subset of balances[addr]
  - available(addr) = balances[addr] - stakes[addr]

  CRITICAL INVARIANT enforced on every mutation:
      0 <= stakes[addr] <= balances[addr]

⚠️  HARD FORK WARNING
    Changing ANY field, type, or semantic in this file constitutes a hard fork.
"""

from dataclasses import dataclass
from typing import Dict

Address = bytes  # 20-byte address


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------

class InsufficientAvailableBalance(Exception):
    """Raised when a spend or stake exceeds the available (unlocked) balance."""

class InsufficientStake(Exception):
    """Raised when an unstake request exceeds the current stake."""

class InvalidAmount(Exception):
    """Raised when a caller supplies a non-positive or non-integer amount."""


# ---------------------------------------------------------------------------
# Mutable State
# ---------------------------------------------------------------------------

class MutableState:
    """
    Mutable version of State for efficient block execution.
    Only copies the dictionaries once, and mutates them in-place.
    """
    def __init__(self, balances: Dict[Address, int], nonces: Dict[Address, int], stakes: Dict[Address, int]):
        self.balances = balances
        self.nonces = nonces
        self.stakes = stakes

    def get_balance(self, addr: Address) -> int:
        return self.balances.get(addr, 0)

    def get_stake(self, addr: Address) -> int:
        return self.stakes.get(addr, 0)

    def get_available(self, addr: Address) -> int:
        return self.get_balance(addr) - self.get_stake(addr)

    def get_nonce(self, addr: Address) -> int:
        return self.nonces.get(addr, 0)

    def can_spend(self, addr: Address, amount: int) -> bool:
        if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
            return False
        return self.get_available(addr) >= amount

    def transfer(self, sender: Address, receiver: Address, amount: int) -> "MutableState":
        _require_positive(amount, "transfer amount")
        available = self.get_available(sender)
        if available < amount:
            raise InsufficientAvailableBalance(
                f"transfer: {sender.hex()} available={available} needs={amount}"
            )
        self.balances[sender] = self.get_balance(sender) - amount
        self.balances[receiver] = self.get_balance(receiver) + amount
        assert self.get_stake(sender) <= self.balances[sender], "transfer post-condition violated: stake > balance"
        return self

    def stake(self, addr: Address, amount: int) -> "MutableState":
        _require_positive(amount, "stake amount")
        available = self.get_available(addr)
        if available < amount:
            raise InsufficientAvailableBalance(
                f"stake: {addr.hex()} available={available} needs={amount}"
            )
        self.stakes[addr] = self.get_stake(addr) + amount
        assert self.stakes[addr] <= self.get_balance(addr), "stake post-condition violated: stake > balance"
        return self

    def unstake(self, addr: Address, amount: int) -> "MutableState":
        _require_positive(amount, "unstake amount")
        current_stake = self.get_stake(addr)
        if current_stake < amount:
            raise InsufficientStake(
                f"unstake: {addr.hex()} stake={current_stake} needs={amount}"
            )
        self.stakes[addr] = current_stake - amount
        return self

    def credit(self, addr: Address, amount: int) -> "MutableState":
        _require_positive(amount, "credit amount")
        self.balances[addr] = self.get_balance(addr) + amount
        return self

    def debit(self, addr: Address, amount: int) -> "MutableState":
        _require_positive(amount, "debit amount")
        available = self.get_available(addr)
        if available < amount:
            raise InsufficientAvailableBalance(
                f"debit: {addr.hex()} available={available} needs={amount}"
            )
        self.balances[addr] = self.get_balance(addr) - amount
        assert self.get_stake(addr) <= self.balances[addr], "debit post-condition violated: stake > balance"
        return self

    def increment_nonce(self, addr: Address) -> "MutableState":
        self.nonces[addr] = self.get_nonce(addr) + 1
        return self

    def to_immutable(self) -> "State":
        return State(balances=self.balances, nonces=self.nonces, stakes=self.stakes)

# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class State:
    """
    Immutable snapshot of the canonical global state.

    balances : total coins owned per address (liquid + staked), in grains
    nonces   : next expected transaction nonce per address
    stakes   : coins currently locked for staking — always <= balances[addr]
    """

    balances: Dict[Address, int]
    nonces:   Dict[Address, int]
    stakes:   Dict[Address, int]

    def to_mutable(self) -> MutableState:
        """Create a mutable copy of the state for efficient batched execution."""
        return MutableState(
            balances=dict(self.balances),
            nonces=dict(self.nonces),
            stakes=dict(self.stakes)
        )

    # =======================================================================
    # READ-ONLY ACCESSORS
    # =======================================================================

    def get_balance(self, addr: Address) -> int:
        """Total coins owned (liquid + staked)."""
        return self.balances.get(addr, 0)

    def get_stake(self, addr: Address) -> int:
        """Coins currently locked for staking."""
        return self.stakes.get(addr, 0)

    def get_available(self, addr: Address) -> int:
        """Spendable (unlocked) coins: balance - stake."""
        return self.get_balance(addr) - self.get_stake(addr)

    def get_nonce(self, addr: Address) -> int:
        """Next expected transaction nonce."""
        return self.nonces.get(addr, 0)

    def can_spend(self, addr: Address, amount: int) -> bool:
        """Return True iff addr has at least `amount` available (unlocked) coins."""
        if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
            return False
        return self.get_available(addr) >= amount

    # =======================================================================
    # TRANSFER
    # =======================================================================

    def transfer(self, sender: Address, receiver: Address, amount: int) -> "State":
        """
        Move `amount` grains from sender to receiver.

        - Only available (unlocked) coins may be transferred.
        - Sender's stake is untouched.
        """
        _require_positive(amount, "transfer amount")

        available = self.get_available(sender)
        if available < amount:
            raise InsufficientAvailableBalance(
                f"transfer: {sender.hex()} available={available} needs={amount}"
            )

        new_balances = dict(self.balances)
        new_balances[sender]   = self.get_balance(sender)   - amount
        new_balances[receiver] = self.get_balance(receiver) + amount

        assert self.get_stake(sender) <= new_balances[sender], (
            "transfer post-condition violated: stake > balance"
        )

        return State(balances=new_balances, nonces=self.nonces, stakes=self.stakes)

    # =======================================================================
    # STAKING
    # =======================================================================

    def stake(self, addr: Address, amount: int) -> "State":
        """
        Lock `amount` additional grains as stake.

        - Only available (unlocked) coins may be staked.
        """
        _require_positive(amount, "stake amount")

        available = self.get_available(addr)
        if available < amount:
            raise InsufficientAvailableBalance(
                f"stake: {addr.hex()} available={available} needs={amount}"
            )

        new_stakes = dict(self.stakes)
        new_stakes[addr] = self.get_stake(addr) + amount

        assert new_stakes[addr] <= self.get_balance(addr), (
            "stake post-condition violated: stake > balance"
        )

        return State(balances=self.balances, nonces=self.nonces, stakes=new_stakes)

    def unstake(self, addr: Address, amount: int) -> "State":
        """
        Release `amount` grains from locked stake back to available.

        - Balance is unchanged; only the locked subset shrinks.
        """
        _require_positive(amount, "unstake amount")

        current_stake = self.get_stake(addr)
        if current_stake < amount:
            raise InsufficientStake(
                f"unstake: {addr.hex()} stake={current_stake} needs={amount}"
            )

        new_stakes = dict(self.stakes)
        new_stakes[addr] = current_stake - amount

        return State(balances=self.balances, nonces=self.nonces, stakes=new_stakes)

    # =======================================================================
    # LOW-LEVEL PRIMITIVES (treasury release, fee rewards, slashing)
    # =======================================================================

    def credit(self, addr: Address, amount: int) -> "State":
        """Add `amount` grains to addr's balance (treasury release, fee reward)."""
        _require_positive(amount, "credit amount")

        new_balances = dict(self.balances)
        new_balances[addr] = self.get_balance(addr) + amount

        return State(balances=new_balances, nonces=self.nonces, stakes=self.stakes)

    def debit(self, addr: Address, amount: int) -> "State":
        """
        Remove `amount` grains from addr's available balance (fee burn, penalty).

        - Does not touch staked coins.
        - For slashing, call unstake() first, then debit().
        """
        _require_positive(amount, "debit amount")

        available = self.get_available(addr)
        if available < amount:
            raise InsufficientAvailableBalance(
                f"debit: {addr.hex()} available={available} needs={amount}"
            )

        new_balances = dict(self.balances)
        new_balances[addr] = self.get_balance(addr) - amount

        assert self.get_stake(addr) <= new_balances[addr], (
            "debit post-condition violated: stake > balance"
        )

        return State(balances=new_balances, nonces=self.nonces, stakes=self.stakes)

    def increment_nonce(self, addr: Address) -> "State":
        """Advance addr's nonce by 1 after successful transaction execution."""
        new_nonces = dict(self.nonces)
        new_nonces[addr] = self.get_nonce(addr) + 1

        return State(balances=self.balances, nonces=new_nonces, stakes=self.stakes)


# ---------------------------------------------------------------------------
# Internal helper
# ---------------------------------------------------------------------------

def _require_positive(amount: int, label: str) -> None:
    """Raise InvalidAmount if amount is not a positive integer."""
    if not isinstance(amount, int) or isinstance(amount, bool):
        raise InvalidAmount(f"{label} must be int, got {type(amount).__name__}")
    if amount <= 0:
        raise InvalidAmount(f"{label} must be > 0, got {amount}")