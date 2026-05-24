# consensus/staking.py
"""
Staking operations.

Manages validator registration, stake deposits, and withdrawals.
"""

from typing import Optional
from teamchain_shared.constants import MIN_VALIDATOR_STAKE
from consensus.validator_set import ValidatorSet, ValidatorInfo


class StakingManager:
    """
    Manages staking operations for validators.
    """

    def __init__(self, validator_set: ValidatorSet):
        self.validator_set = validator_set

    def register_validator(
        self,
        address: bytes,
        stake: int,
        public_key: bytes,
    ) -> bool:
        """
        Register a new validator with the given stake.

        Returns True if successful.
        Raises ValueError if stake is below minimum.
        """

        if stake < MIN_VALIDATOR_STAKE:
            raise ValueError(
                f"Insufficient stake: {stake} < {MIN_VALIDATOR_STAKE} minimum"
            )

        if len(address) != 20:
            raise ValueError(f"Invalid address length: {len(address)}")

        if len(public_key) != 33:
            raise ValueError(f"Invalid public key length: {len(public_key)}")

        return self.validator_set.add_validator(address, stake, public_key)

    def unregister_validator(self, address: bytes) -> bool:
        """
        Remove a validator from the active set.
        """
        return self.validator_set.remove_validator(address)

    def get_validator_stake(self, address: bytes) -> int:
        """
        Get the current stake for a teamchain_shared.validator.
        Returns 0 if not registered.
        """
        v = self.validator_set.get_validator(address)
        return v.stake if v else 0

    def increase_stake(self, address: bytes, amount: int) -> bool:
        """
        Increase a validator's stake.

        ⚠️  INCONSISTENCY WARNING:
        This updates the ValidatorSet stake but NOT the State.stakes.
        In a fully synchronized model, this should be triggered by a
        staking transaction applied to the global State.
        """
        v = self.validator_set.get_validator(address)
        if v is None:
            return False

        self.validator_set.update_stake(address, v.stake + amount)
        return True

    def decrease_stake(self, address: bytes, amount: int) -> bool:
        """
        Decrease a validator's stake.
        If stake falls below minimum, deactivate the teamchain_shared.validator.
        """
        v = self.validator_set.get_validator(address)
        if v is None:
            return False

        new_stake = v.stake - amount
        if new_stake < 0:
            new_stake = 0

        self.validator_set.update_stake(address, new_stake)

        if new_stake < MIN_VALIDATOR_STAKE:
            self.validator_set.deactivate_validator(address)

        return True
