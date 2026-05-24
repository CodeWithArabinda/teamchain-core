"""
JSON-RPC interface (operator & debug).

NODE LAYER (NON-AUTHORITATIVE):
- Exposes powerful introspection & control
- Intended for operators, not wallets

RULES:
- NO protocol logic
- NO consensus decisions
- Delegates to node orchestration

This is an adapter, not a protocol surface.
"""

from typing import Dict

from teamchain_shared.schemas.block import Block
from teamchain_shared.schemas.transaction import Transaction


class RPC:
    """
    Framework-agnostic JSON-RPC adapter.

    This interface MAY expose more power than REST,
    but still MUST NOT bypass core rules.
    """

    def __init__(self, node):
        self._node = node

    # -----------------------------------------------------------------
    # READ / INTROSPECTION
    # -----------------------------------------------------------------

    def get_height(self) -> int:
        """
        Return current canonical chain height.
        """

        return self._node.chain.height

    def get_head(self) -> Dict[str, int | str]:
        """
        Return information about the chain head.
        """

        head = self._node.chain.head

        return {
            "height": head.header.height,
            "hash": self._node.chain.head_hash.hex(),
        }

    def get_balance(self, address: bytes) -> int:
        """
        Return balance for an address.
        """

        return self._node.state.get_balance(address)

    # -----------------------------------------------------------------
    # WRITE / OPERATOR ACTIONS
    # -----------------------------------------------------------------

    def submit_block(self, block: Block, now: int) -> bool:
        """
        Submit a block to the node for execution.

        Returns True if accepted, False otherwise.
        """

        return self._node.submit_block(block=block, now=now)

    def submit_transaction(self, tx: Transaction) -> bool:
        """
        Submit a transaction to the mempool.
        """

        return self._node.mempool.add_transaction(
            tx=tx,
            state=self._node.state,
            chain_id=self._node.chain_id,
        )
