"""
Transaction pre-execution helper (node layer).

NODE LAYER (NON-AUTHORITATIVE):
- Used for mempool admission
- Stateless checks ONLY

RULES:
- NO state mutation
- NO execution
- NO signing
- Delegates validation to core
"""

from teamchain_shared.schemas.transaction import Transaction
from core.validation.transaction import validate_transaction
from core.state.state import State


class TransactionExecutor:
    """
    Stateless transaction checker for node infrastructure.

    This class is used BEFORE execution (e.g. mempool admission).
    """

    @staticmethod
    def precheck(tx: Transaction, state: State, chain_id: int) -> None:
        """
        Perform deterministic, stateless transaction validation.

        Raises protocol errors on failure.
        Returns None on success.
        """

        validate_transaction_v2(
            tx=tx,
            state=state,
            chain_id=chain_id,
        )
