"""
REST interface (framework-agnostic).

NODE LAYER (NON-AUTHORITATIVE):
- Read-only introspection by default
- Adapts external requests to node logic

RULES:
- NO protocol logic
- NO state mutation (except mempool admission)
- NO framework dependencies

This is an adapter, not a controller.
"""

from typing import Dict

from teamchain_shared.schemas.transaction import Transaction


class RestAPI:
    """
    Framework-agnostic REST adapter.

    This class exposes SAFE node operations.
    It does not handle authentication, transport, or serialization.
    """

    def __init__(self, node):
        self._node = node

    # -----------------------------------------------------------------
    # READ-ONLY ENDPOINTS
    # -----------------------------------------------------------------

    def get_status(self) -> Dict[str, int]:
        """
        Return basic node status.
        """

        chain = self._node.chain

        return {
            "height": chain.height,
            "head_height": chain.head.header.height,
        }

    def get_balance(self, address: bytes) -> Dict[str, str | int]:
        """
        Return balance for an address.
        """

        balance = self._node.state.get_balance(address)

        return {
            "address": address.hex(),
            "balance": balance,
        }

    # -----------------------------------------------------------------
    # WRITE (MEMPOOL ONLY)
    # -----------------------------------------------------------------

    def submit_transaction(self, tx: Transaction) -> bool:
        """
        Submit a signed transaction to the mempool.

        Guarantees:
        - Does NOT mutate canonical state
        - Does NOT mine
        - Does NOT broadcast
        - Admission is local-only
        """

        return self._node.mempool.add_transaction(
            tx=tx,
            state=self._node.state,
            chain_id=self._node.chain_id,
        )
