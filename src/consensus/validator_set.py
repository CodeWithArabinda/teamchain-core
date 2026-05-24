# consensus/validator_set.py
"""
Validator registry and deterministic selection.

PROTOCOL LAW:
- Deterministic validator selection
- Same input → same validator on ALL nodes
- No randomness without seed
- Independent of local system state

Changing ANY behavior here causes a HARD FORK.
"""

from dataclasses import dataclass
from typing import Dict, List, Optional
import hashlib


@dataclass
class ValidatorInfo:
    """
    Represents a registered teamchain_shared.validator.
    """
    address: bytes        # bytes<20>
    stake: int            # stake amount in base units
    public_key: bytes     # bytes<33> compressed secp256k1
    active: bool = True   # whether validator is active
    last_active_slot: int = 0  # last slot where validator produced a block


class ValidatorSet:
    """
    Maintains the active validator set.

    Thread-safe for reads. Mutations should be serialised
    by the consensus lock.
    """

    def __init__(self):
        self._validators: Dict[bytes, ValidatorInfo] = {}

    # -----------------------------------------------------------------
    # Registry
    # -----------------------------------------------------------------

    def add_validator(self, address: bytes, stake: int, public_key: bytes) -> bool:
        """
        Register a new teamchain_shared.validator.
        Returns True if added, False if already exists.
        """
        if address in self._validators:
            return False

        self._validators[address] = ValidatorInfo(
            address=address,
            stake=stake,
            public_key=public_key,
            active=True,
            last_active_slot=0,
        )
        return True

    def remove_validator(self, address: bytes) -> bool:
        """Remove a validator from the set."""
        if address not in self._validators:
            return False
        del self._validators[address]
        return True

    def deactivate_validator(self, address: bytes) -> None:
        """Temporarily deactivate a validator (e.g., after slashing)."""
        if address in self._validators:
            self._validators[address].active = False

    def reactivate_validator(self, address: bytes) -> None:
        """Reactivate a previously deactivated teamchain_shared.validator."""
        if address in self._validators:
            self._validators[address].active = True

    def get_validator(self, address: bytes) -> Optional[ValidatorInfo]:
        """Get validator info by address."""
        v = self._validators.get(address)
        if v and v.active:
            return v
        return None

    def get_all_validators(self) -> List[ValidatorInfo]:
        """Get all validators (including inactive)."""
        return list(self._validators.values())

    def get_active_validators(self) -> List[ValidatorInfo]:
        """Get only active validators, sorted by address for determinism."""
        active = [v for v in self._validators.values() if v.active]
        active.sort(key=lambda v: v.address)
        return active

    def total_active_stake(self) -> int:
        """Sum of all active validator stakes."""
        return sum(v.stake for v in self._validators.values() if v.active)

    def active_count(self) -> int:
        """Number of active validators."""
        return sum(1 for v in self._validators.values() if v.active)

    def update_stake(self, address: bytes, new_stake: int) -> None:
        """Update a validator's stake (e.g., after slashing)."""
        if address in self._validators:
            self._validators[address].stake = new_stake

    def record_activity(self, address: bytes, slot: int) -> None:
        """Record that a validator was active at a given slot."""
        if address in self._validators:
            self._validators[address].last_active_slot = slot

    # -----------------------------------------------------------------
    # Deterministic Validator Selection (CONSENSUS CRITICAL)
    # -----------------------------------------------------------------

    @staticmethod
    def select_validator(
        validators: List[ValidatorInfo],
        previous_block_hash: bytes,
        slot_number: int,
    ) -> Optional[ValidatorInfo]:
        """
        Deterministically select a validator for a given slot.

        seed = SHA256(previous_block_hash + slot_number_bytes)

        Selection is stake-weighted:
        - Compute seed as integer
        - Map to [0, total_stake) range
        - Walk through validators in sorted order
        - Select validator whose cumulative stake range contains the point

        CONSENSUS CRITICAL:
        Same input → same validator on ALL nodes.
        """

        if not validators:
            return None

        # Sort validators deterministically by address
        sorted_validators = sorted(validators, key=lambda v: v.address)

        total_stake = sum(v.stake for v in sorted_validators)
        if total_stake == 0:
            return None

        # Compute deterministic seed
        seed_input = previous_block_hash + slot_number.to_bytes(8, "big")
        seed_hash = hashlib.sha256(seed_input).digest()
        seed_int = int.from_bytes(seed_hash, "big")

        # Map seed to [0, total_stake)
        target = seed_int % total_stake

        # Walk through validators
        cumulative = 0
        for v in sorted_validators:
            cumulative += v.stake
            if target < cumulative:
                return v

        # Fallback (should not reach here)
        return sorted_validators[-1]

    @staticmethod
    def select_validator_with_skip(
        validators: List[ValidatorInfo],
        previous_block_hash: bytes,
        slot_number: int,
        inactive_slots: int,
        inactivity_timeout: int,
        current_slot: int,
    ) -> Optional[ValidatorInfo]:
        """
        Select validator with liveness check — skip inactive validators.

        If the selected validator has been inactive for too long,
        rotate to the next validator deterministically.
        """

        if not validators:
            return None

        # Filter out validators inactive for too long
        active_validators = [
            v for v in validators
            if v.active and (
                current_slot - v.last_active_slot < inactivity_timeout
                or v.last_active_slot == 0  # never produced = still eligible
            )
        ]

        if not active_validators:
            # If all are inactive, fall back to full set
            active_validators = [v for v in validators if v.active]

        if not active_validators:
            return None

        return ValidatorSet.select_validator(
            active_validators, previous_block_hash, slot_number
        )
