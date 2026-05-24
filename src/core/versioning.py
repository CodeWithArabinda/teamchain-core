"""
Protocol versioning and fork control.

PROTOCOL LAW:
- Defines how protocol upgrades are identified
- Defines compatibility and hard-fork boundaries
- Used during handshake, sync, and block validation

⚠️ WARNING:
Changing ANY rule here causes a HARD FORK.
"""

from dataclasses import dataclass
from typing import Final


# -------------------------------------------------------------------
# Protocol Version Structure (LOCKED)
# -------------------------------------------------------------------

@dataclass(frozen=True)
class ProtocolVersion:
    """
    Canonical protocol version identifier.

    Versioning semantics:
    - major: hard-fork boundary
    - minor: backward-compatible feature addition
    - patch: implementation-only (no consensus impact)
    """

    major: int
    minor: int
    patch: int

    def __str__(self) -> str:
        return f"{self.major}.{self.minor}.{self.patch}"


# -------------------------------------------------------------------
# Current Protocol Version (AUTHORITATIVE)
# -------------------------------------------------------------------

CURRENT_PROTOCOL_VERSION: Final[ProtocolVersion] = ProtocolVersion(
    major=1,
    minor=0,
    patch=0,
)


# -------------------------------------------------------------------
# Compatibility Rules (CONSENSUS-RELEVANT)
# -------------------------------------------------------------------

def is_compatible(peer_version: ProtocolVersion) -> bool:
    """
    Determine protocol compatibility.

    RULES (NORMATIVE):
    - Same major version => compatible
    - Different major version => HARD FORK (incompatible)

    Minor and patch versions MUST NOT affect consensus.
    """

    return peer_version.major == CURRENT_PROTOCOL_VERSION.major
