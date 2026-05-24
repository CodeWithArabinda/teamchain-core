"""
Block execution engine (node layer).

NODE LAYER (NON-AUTHORITATIVE):
- Orchestrates validation + execution
- Delegates ALL protocol decisions to core/

RULES:
- No consensus logic
- No fork choice
- No networking
- No storage

Bugs here affect node behavior, NOT protocol law.
"""
from teamchain_shared.schemas.block import Block
from core.state.state import State
from consensus.engine import ConsensusEngine


class BlockExecutor:
    """
    Executes blocks against the canonical chain and state.
    """

    def __init__(self, chain):
        self.chain = chain

    def execute_block(
        self,
        block: Block,
        parent_state: State,
        now: int,
        parent_block: Block = None,
        current_height: int = None,
        validator_set=None,
    ) -> State:
        """
        Validate and apply a block.

        Returns a NEW State if accepted.
        Raises protocol errors if rejected.
        """

        if parent_block is None:
            parent_block = self.chain.head
        if current_height is None:
            current_height = self.chain.height

        new_state = ConsensusEngine.apply_block(
            block=block,
            parent_block=parent_block,
            parent_state=parent_state,
            now=now,
            current_height=current_height,
            get_block_header_by_height=lambda h: self.chain.get_block_by_height(h).header if self.chain.get_block_by_height(h) else None,
            validator_set=validator_set,
        )

        return new_state
