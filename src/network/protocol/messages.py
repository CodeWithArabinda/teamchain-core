"""
Network protocol message definitions.

NETWORK LAYER (TRANSPORT ONLY):
- Defines wire-level message envelopes
- Serializable, minimal, explicit

RULES:
- NO sockets
- NO node logic
- NO validation
- NO consensus assumptions
"""

from dataclasses import dataclass
from typing import Any, Dict


# ---------------------------------------------------------------------
# Message Type Constants (LOCKED)
# ---------------------------------------------------------------------

MSG_HELLO = "HELLO"          # Handshake (must be first message)
MSG_BLOCK = "BLOCK"          # Block announcement (legacy compat)
MSG_TX = "TX"                # Transaction announcement (legacy compat)
MSG_NEW_BLOCK = "NEW_BLOCK"  # Block broadcast with dedup hash
MSG_NEW_TX = "NEW_TX"        # Transaction gossip with dedup hash
MSG_GET_BLOCK = "GET_BLOCK"  # Request a block by height or hash
MSG_BLOCK_RESP = "BLOCK_RESP"  # Response to GET_BLOCK
MSG_PING = "PING"            # Liveness check
MSG_PONG = "PONG"            # Liveness response
MSG_STATUS = "STATUS"        # Chain status / sync info
MSG_GET_PEERS = "GET_PEERS"  # Request known peers
MSG_PEER_LIST = "PEER_LIST"  # Response with peer list

# ---------------------------------------------------------------------
# PoS Consensus Messages (V2)
# ---------------------------------------------------------------------

MSG_BLOCK_PROPOSAL = "BLOCK_PROPOSAL"       # Block proposal from validator
MSG_VALIDATOR_PREVOTE = "VALIDATOR_PREVOTE"  # Pre-vote for a block
MSG_VALIDATOR_COMMIT = "VALIDATOR_COMMIT"    # Commit vote for a block


# ---------------------------------------------------------------------
# Message Envelope
# ---------------------------------------------------------------------

@dataclass(frozen=True)
class Message:
    """
    Canonical network message envelope.

    The payload is opaque to the network layer.
    Interpretation happens in protocol handlers.
    """

    type: str
    payload: Dict[str, Any]
