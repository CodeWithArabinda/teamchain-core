"""
State synchronization (node layer).

NODE LAYER (NON-AUTHORITATIVE):
- Supports fast bootstrap via state snapshots
- OPTIONAL optimization
- NOT required for correctness

RULES:
- NO execution
- NO validation of blocks
- MUST verify state root before use

This module is intentionally minimal.
"""

from typing import Optional

from core.state.state import State


class StateSync:
    """
    State snapshot loader.

    This class:
    - advertises snapshot availability
    - loads a snapshot if present

    Snapshot trust and transport are handled elsewhere.
    """

    def __init__(self):
        self._snapshot: Optional[State] = None

    # -----------------------------------------------------------------
    # Snapshot Introspection
    # -----------------------------------------------------------------

    def snapshot_available(self) -> bool:
        """
        Return True if a snapshot is available locally.
        """

        return self._snapshot is not None

    # -----------------------------------------------------------------
    # Snapshot Loading
    # -----------------------------------------------------------------

    def load_snapshot(self) -> State:
        """
        Load and return a trusted state snapshot.

        The caller MUST verify:
        - snapshot state_root matches a trusted block header

        Raises RuntimeError if no snapshot exists.
        """

        if self._snapshot is None:
            raise RuntimeError("No state snapshot available")

        return self._snapshot

    # -----------------------------------------------------------------
    # Snapshot Injection (NODE-LOCAL)
    # -----------------------------------------------------------------

    def inject_snapshot(self, state: State) -> None:
        """
        Inject a trusted snapshot (node-local operation).
        """

        self._snapshot = state
