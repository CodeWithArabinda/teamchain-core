"""
Protocol message handlers.

NETWORK LAYER (TRANSPORT):
- Routes decoded Message objects to appropriate handlers
- Bridges network layer to node layer
- NO consensus logic
- NO state mutation authority

Changing this file does NOT cause a hard fork
but incorrect handling WILL break the node.
"""

import logging
from typing import Optional

from network.protocol.messages import (
    Message,
    MSG_BLOCK,
    MSG_TX,
    MSG_NEW_BLOCK,
    MSG_NEW_TX,
    MSG_GET_BLOCK,
    MSG_BLOCK_RESP,
    MSG_STATUS,
    MSG_GET_PEERS,
    MSG_PEER_LIST,
    MSG_BLOCK_PROPOSAL,
    MSG_VALIDATOR_PREVOTE,
    MSG_VALIDATOR_COMMIT,
)
from core.errors.validation import ValidationError
from core.errors.consensus import ConsensusError
from teamchain_shared.schemas.block_encoding import encode_block
from teamchain_shared.schemas.block_decoding import decode_block
from teamchain_shared.schemas.transaction_decoding import decode_transaction
from consensus.pos import compute_block_hash

logger = logging.getLogger(__name__)


class ProtocolHandlers:
    """
    Message dispatcher.

    Routes decoded messages to the appropriate node methods.
    """

    def __init__(self, node, connection_manager=None):
        self._node = node
        self._conn_mgr = connection_manager

    def set_connection_manager(self, conn_mgr) -> None:
        """Set connection manager (after construction to break circular dep)."""
        self._conn_mgr = conn_mgr

    # -----------------------------------------------------------------
    # Main Dispatch
    # -----------------------------------------------------------------

    def handle(self, msg: Message, peer_id: Optional[str] = None) -> bool:
        """
        Route a message to the appropriate handler.

        Returns True if the message was handled successfully.
        """

        try:
            # Block messages
            if msg.type == MSG_BLOCK:
                return self._handle_block(msg, peer_id)

            if msg.type == MSG_NEW_BLOCK:
                return self._handle_new_block(msg, peer_id)

            if msg.type == MSG_BLOCK_PROPOSAL:
                return self._handle_block_proposal(msg, peer_id)

            # Transaction messages
            if msg.type == MSG_TX:
                return self._handle_tx(msg)

            if msg.type == MSG_NEW_TX:
                return self._handle_new_tx(msg, peer_id)

            # Block request/response
            if msg.type == MSG_GET_BLOCK:
                return self._handle_get_block(msg, peer_id)

            if msg.type == MSG_BLOCK_RESP:
                return self._handle_block_response(msg, peer_id)

            # Status
            if msg.type == MSG_STATUS:
                return self._handle_status(msg, peer_id)

            # Peer Exchange
            if msg.type == MSG_GET_PEERS:
                return self._handle_get_peers(msg, peer_id)

            if msg.type == MSG_PEER_LIST:
                return self._handle_peer_list(msg, peer_id)

            # PoS Consensus Messages
            if msg.type == MSG_VALIDATOR_PREVOTE:
                return self._handle_prevote(msg, peer_id)

            if msg.type == MSG_VALIDATOR_COMMIT:
                return self._handle_commit(msg, peer_id)

            logger.warning(f"Unknown message type: {msg.type}")
            return False

        except ValidationError as e:
            logger.warning(f"Validation error from {peer_id}: {e}")
            return False

        except ConsensusError as e:
            logger.error(f"Consensus violation from {peer_id}: {e}")
            if peer_id and self._node.peers:
                self._node.peers.report_failure(peer_id)
            return False

        except Exception as e:
            logger.error(f"Handler exception for {msg.type} from {peer_id}: {e}")
            return False

    # -----------------------------------------------------------------
    # Block Handlers
    # -----------------------------------------------------------------

    def _handle_block(self, msg: Message, peer_id: Optional[str]) -> bool:
        """Handle legacy BLOCK message (raw block data in payload)."""

        try:
            block_data = bytes.fromhex(msg.payload.get("block_data", ""))
            block = decode_block(block_data)
        except Exception as e:
            logger.warning(f"Failed to decode BLOCK from {peer_id}: {e}")
            return False

        # Route through chain manager if available
        if hasattr(self._node, 'chain_manager') and self._node.chain_manager:
            return self._node.chain_manager.on_received_block(block, peer_id)

        return self._node.receive_block(block)

    def _handle_new_block(self, msg: Message, peer_id: Optional[str]) -> bool:
        """Handle NEW_BLOCK message (with dedup hash)."""

        try:
            block_hash_hex = msg.payload.get("block_hash", "")
            block_data_hex = msg.payload.get("block_data", "")

            block_hash = bytes.fromhex(block_hash_hex)
            block_data = bytes.fromhex(block_data_hex)

            block = decode_block(block_data)
        except Exception as e:
            logger.warning(f"Failed to decode NEW_BLOCK from {peer_id}: {e}")
            return False

        # Verify block hash matches
        computed_hash = compute_block_hash(block.header)
        if computed_hash != block_hash:
            logger.warning(
                f"Block hash mismatch from {peer_id}: "
                f"claimed={block_hash_hex[:16]} computed={computed_hash.hex()[:16]}"
            )
            if self._node.peers:
                self._node.peers.report_failure(peer_id)
            return False

        # Route through chain manager
        if hasattr(self._node, 'chain_manager') and self._node.chain_manager:
            return self._node.chain_manager.on_received_block(block, peer_id)

        return self._node.receive_block(block)

    def _handle_block_proposal(self, msg: Message, peer_id: Optional[str]) -> bool:
        """Handle BLOCK_PROPOSAL message from a teamchain_shared.validator."""

        try:
            block_data_hex = msg.payload.get("block_data", "")
            block_data = bytes.fromhex(block_data_hex)
            block = decode_block(block_data)
        except Exception as e:
            logger.warning(f"Failed to decode BLOCK_PROPOSAL from {peer_id}: {e}")
            return False

        # Route through chain manager if available
        if hasattr(self._node, 'chain_manager') and self._node.chain_manager:
            return self._node.chain_manager.on_received_block(block, peer_id)

        return self._node.receive_block(block)

    # -----------------------------------------------------------------
    # Transaction Handlers
    # -----------------------------------------------------------------

    def _handle_tx(self, msg: Message) -> bool:
        """Handle legacy TX message."""

        try:
            tx_data = bytes.fromhex(msg.payload.get("tx_data", ""))
            tx = decode_transaction(tx_data)
        except Exception as e:
            logger.warning(f"Failed to decode TX: {e}")
            return False

        return self._node.submit_transaction(tx)

    def _handle_new_tx(self, msg: Message, peer_id: Optional[str]) -> bool:
        """Handle NEW_TX message (with dedup hash)."""

        try:
            tx_data_hex = msg.payload.get("tx_data", "")
            tx_data = bytes.fromhex(tx_data_hex)
            tx = decode_transaction(tx_data)
        except Exception as e:
            logger.warning(f"Failed to decode NEW_TX from {peer_id}: {e}")
            return False

        # Dedup via connection manager's seen set
        if self._conn_mgr:
            from teamchain_shared.schemas.encoding import encode_unsigned_transaction
            from teamchain_shared.crypto.hash import hash_bytes
            tx_hash = hash_bytes(encode_unsigned_transaction(tx))
            if not self._conn_mgr.seen_txs.add(tx_hash):
                return False  # already processed

        accepted = self._node.submit_transaction(tx)

        # Re-broadcast to other peers if accepted
        if accepted and self._conn_mgr:
            self._conn_mgr.broadcast_tx(tx, exclude_peer=peer_id)

        return accepted

    # -----------------------------------------------------------------
    # Block Request / Response
    # -----------------------------------------------------------------

    def _handle_get_block(self, msg: Message, peer_id: Optional[str]) -> bool:
        """Handle GET_BLOCK request — return the requested block."""

        by = msg.payload.get("by", "height")

        block = None

        if by == "height":
            height = int(msg.payload.get("height", -1))
            block = self._node.chain.get_block_by_height(height)

        elif by == "hash":
            hash_hex = msg.payload.get("hash", "")
            block_hash = bytes.fromhex(hash_hex)
            block = self._node.chain.get_block_by_hash(block_hash)

        if block is None:
            # Reply with empty response
            if peer_id and self._conn_mgr:
                resp = Message(
                    type=MSG_BLOCK_RESP,
                    payload={"found": False},
                )
                self._conn_mgr.send_to(peer_id, resp)
            return True

        # Send back the block
        if peer_id and self._conn_mgr:
            block_data = encode_block(block)
            block_hash = compute_block_hash(block.header)

            resp = Message(
                type=MSG_BLOCK_RESP,
                payload={
                    "found": True,
                    "block_hash": block_hash.hex(),
                    "block_data": block_data.hex(),
                    "height": block.header.height,
                },
            )
            self._conn_mgr.send_to(peer_id, resp)

        return True

    def _handle_block_response(self, msg: Message, peer_id: Optional[str]) -> bool:
        """Handle BLOCK_RESP — a response to our GET_BLOCK request."""

        if not msg.payload.get("found", False):
            return True  # block not found on remote

        try:
            block_data = bytes.fromhex(msg.payload.get("block_data", ""))
            block = decode_block(block_data)
        except Exception as e:
            logger.warning(f"Failed to decode BLOCK_RESP from {peer_id}: {e}")
            return False

        # Route through chain manager
        if hasattr(self._node, 'chain_manager') and self._node.chain_manager:
            return self._node.chain_manager.on_received_block(block, peer_id)

        return self._node.receive_block(block)

    # -----------------------------------------------------------------
    # Status Handler
    # -----------------------------------------------------------------

    def _handle_status(self, msg: Message, peer_id: Optional[str]) -> bool:
        """Handle STATUS message — may trigger sync."""

        remote_height = msg.payload.get("height", 0)
        local_height = self._node.chain.height

        logger.info(
            f"STATUS from {peer_id}: height={remote_height} "
            f"(local={local_height})"
        )

        # If remote is ahead, trigger sync
        if remote_height > local_height:
            if hasattr(self._node, 'chain_manager') and self._node.chain_manager:
                import threading
                threading.Thread(
                    target=self._node.chain_manager.sync_from_peer,
                    args=(peer_id, remote_height),
                    daemon=True,
                ).start()

        return True

    # -----------------------------------------------------------------
    # Peer Exchange Handlers
    # -----------------------------------------------------------------

    def _handle_get_peers(self, msg: Message, peer_id: Optional[str]) -> bool:
        """Handle GET_PEERS request — return a list of known peers."""

        if not peer_id or not self._conn_mgr:
            return False

        peers = self._node.peers.get_random_addresses(count=100)

        resp = Message(
            type=MSG_PEER_LIST,
            payload={"peers": peers},
        )
        self._conn_mgr.send_to(peer_id, resp)
        return True

    def _handle_peer_list(self, msg: Message, peer_id: Optional[str]) -> bool:
        """Handle PEER_LIST — add discovered peers to our table."""

        peers = msg.payload.get("peers", [])
        if not peers:
            return True

        logger.info(f"Discovered {len(peers)} peers from {peer_id}")
        return True

    # -----------------------------------------------------------------
    # PoS Consensus Handlers
    # -----------------------------------------------------------------

    def _handle_prevote(self, msg: Message, peer_id: Optional[str]) -> bool:
        """Handle VALIDATOR_PREVOTE — pre-vote for a block in finality protocol."""

        block_hash_hex = msg.payload.get("block_hash", "")
        validator_hex = msg.payload.get("validator", "")
        signature_hex = msg.payload.get("signature", "")

        if not block_hash_hex or not validator_hex:
            return False

        logger.info(f"PREVOTE from {validator_hex[:16]} for block {block_hash_hex[:16]}")

        # Route to finality tracker if available
        if hasattr(self._node, 'finality_tracker') and self._node.finality_tracker:
            self._node.finality_tracker.add_vote(
                block_hash=bytes.fromhex(block_hash_hex),
                validator_address=bytes.fromhex(validator_hex),
                vote_type="PREVOTE",
            )

        return True

    def _handle_commit(self, msg: Message, peer_id: Optional[str]) -> bool:
        """Handle VALIDATOR_COMMIT — commit vote for a block in finality protocol."""

        block_hash_hex = msg.payload.get("block_hash", "")
        validator_hex = msg.payload.get("validator", "")
        signature_hex = msg.payload.get("signature", "")

        if not block_hash_hex or not validator_hex:
            return False

        logger.info(f"COMMIT from {validator_hex[:16]} for block {block_hash_hex[:16]}")

        # Route to finality tracker if available
        if hasattr(self._node, 'finality_tracker') and self._node.finality_tracker:
            self._node.finality_tracker.add_vote(
                block_hash=bytes.fromhex(block_hash_hex),
                validator_address=bytes.fromhex(validator_hex),
                vote_type="COMMIT",
            )

        return True
