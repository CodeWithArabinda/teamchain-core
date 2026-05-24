"""
State rollback logic.

PROTOCOL LAW:
- Deterministic
- Replay-based (no mutation)
- No I/O
- No validation

Rollback is achieved by restoring a previously committed State snapshot.
Changing behavior here causes a HARD FORK.
"""

from typing import Sequence

from core.state.state import State
from core.errors.state import RollbackError


# -------------------------------------------------------------------
# State Rollback (DETERMINISTIC)
# -------------------------------------------------------------------

def rollback_state(
    history: Sequence[State],
    steps: int,
) -> State:
    """
    Roll back state by a given number of blocks.

    Parameters:
    - history: ordered sequence of State snapshots (oldest -> newest)
    - steps: number of blocks to roll back (> 0)

    Returns:
    - Restored State snapshot

    Assumes history is trusted and ordered.
    """

    if steps <= 0:
        raise RollbackError("Rollback steps must be positive")

    if steps >= len(history):
        raise RollbackError("Cannot rollback beyond genesis state")

    # Restore previous committed state snapshot
    return history[-(steps + 1)]
