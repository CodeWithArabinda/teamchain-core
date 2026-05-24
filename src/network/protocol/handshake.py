# network/protocol/handshake.py
"""
P2P handshake protocol.

NETWORK LAYER (TRANSPORT):
- Validates peer identity before message exchange
- Rejects peers on wrong chain or incompatible protocol
- No encryption (yet)
- No redesign of transport layer

HANDSHAKE FLOW:
    Initiator → Responder:  HELLO message
    Responder → Initiator:  HELLO message
    Both sides validate chain_id and protocol_version.
    If validation fails, connection is dropped.

MESSAGE SCHEMA:
    {
        "type":     "HELLO",
        "chain_id":  <int>,        # MUST match local chain_id
        "version":   <int>,        # protocol version
        "height":    <int>,        # current chain height (informational)
        "agent":     <str>,        # software identifier (informational)
    }

RULES:
- HELLO must be the first message in both directions
- chain_id mismatch → immediate disconnect + ban
- version mismatch → immediate disconnect (no ban, just incompatible)
- No timeout enforcement here (transport layer handles that)
"""

from dataclasses import dataclass
from typing import Optional


# -------------------------------------------------------------------
# Message Type (LOCKED)
# -------------------------------------------------------------------

MSG_HELLO = "HELLO"


# -------------------------------------------------------------------
# Hello Message (CANONICAL)
# -------------------------------------------------------------------

@dataclass(frozen=True)
class HelloMessage:
    """
    Handshake message exchanged on connection open.

    Contains identity and chain state summary.
    """

    chain_id: int           # MUST match — consensus-critical
    version: int            # protocol version — MUST be compatible
    height: int             # informational — current chain height
    agent: str = "teamchain/1.0"  # software identifier


# -------------------------------------------------------------------
# Handshake Validation (DETERMINISTIC)
# -------------------------------------------------------------------

@dataclass(frozen=True)
class HandshakeResult:
    """
    Result of handshake validation.
    """

    accepted: bool
    reason: Optional[str] = None
    ban: bool = False       # True if peer should be banned


def validate_handshake(
    local_chain_id: int,
    local_version: int,
    remote: HelloMessage,
) -> HandshakeResult:
    """
    Validate a received HELLO message against local parameters.

    Checks:
    1. chain_id must match exactly (wrong chain = ban)
    2. protocol_version must match exactly (incompatible = disconnect, no ban)

    Returns HandshakeResult indicating acceptance or rejection.
    """

    # -----------------------------------------------------------
    # Chain ID (CONSENSUS CRITICAL)
    # -----------------------------------------------------------
    # A peer on a different chain_id is either:
    # - On a different network (mainnet vs testnet)
    # - On a forked chain
    # Either way, they MUST be rejected and banned.

    if remote.chain_id != local_chain_id:
        return HandshakeResult(
            accepted=False,
            reason=f"Chain ID mismatch: local={local_chain_id} remote={remote.chain_id}",
            ban=True,
        )

    # -----------------------------------------------------------
    # Protocol Version (COMPATIBILITY)
    # -----------------------------------------------------------
    # Peers must agree on the protocol version.
    # Version mismatch means incompatible message formats.
    # No ban — they might upgrade later.

    if remote.version != local_version:
        return HandshakeResult(
            accepted=False,
            reason=f"Version mismatch: local={local_version} remote={remote.version}",
            ban=False,
        )

    # -----------------------------------------------------------
    # Accepted
    # -----------------------------------------------------------

    return HandshakeResult(accepted=True)


# -------------------------------------------------------------------
# Encoding / Decoding (JSON-compatible dict)
# -------------------------------------------------------------------

def encode_hello(msg: HelloMessage) -> dict:
    """
    Encode a HelloMessage into a JSON-serializable dict
    for transmission via the existing Message envelope.
    """

    return {
        "type": MSG_HELLO,
        "chain_id": msg.chain_id,
        "version": msg.version,
        "height": msg.height,
        "agent": msg.agent,
    }


def decode_hello(payload: dict) -> Optional[HelloMessage]:
    """
    Decode a dict payload into a HelloMessage.

    Returns None if the payload is malformed.
    """

    try:
        return HelloMessage(
            chain_id=int(payload["chain_id"]),
            version=int(payload["version"]),
            height=int(payload.get("height", 0)),
            agent=str(payload.get("agent", "unknown")),
        )
    except (KeyError, TypeError, ValueError):
        return None
